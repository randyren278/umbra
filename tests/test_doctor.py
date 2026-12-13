"""`umbra doctor`: one case per known problem, planted with a sites file, fake logs, links on PATH or a
127.0.0.1 page, asserting the finding's code, its fix and the exit code; a healthy install exits 0.
Doctor is read-only (the sites file, the daemon, its tabs and the launch agents are as they were, and no
window opens) and prints no secret, with --report or without. tests/golden/doctor-report.txt is what
--report prints, ports, paths and versions aside.

    python3 tests/test_doctor.py [-v] [-k PATTERN]
    UMBRA_UPDATE_GOLDEN=1 python3 tests/test_doctor.py     rewrite the golden
"""
import json
import os
import re
import subprocess
from pathlib import Path

import test_umbra as base
from server import CANARY, Server, free_port

GOLDEN = base.REPO / 'tests/golden/doctor-report.txt'
UPDATE = os.environ.get('UMBRA_UPDATE_GOLDEN') == '1'


def release(version):
    return {'tag_name': f'v{version}', 'assets': [{'name': f'Umbra-{version}.zip', 'browser_download_url': 'http://127.0.0.1:9/u.zip'},
                                                   {'name': f'Umbra-{version}.zip.sha256', 'browser_download_url': 'http://127.0.0.1:9/u.sha256'}]}


class DoctorTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        srv.page('/ok', '<title>Fine</title><p>fine</p>')
        srv.page('/login', '<title>Log in</title><input type=password>')
        srv.page('/set', 'ok', headers=[('Set-Cookie', 'sess=on; Path=/; Max-Age=86400')])
        srv.page('/set-session', 'ok', headers=[('Set-Cookie', 'sess=on; Path=/')])
        srv.page('/missing', 'gone', status=404)
        srv.page('/latest', json.dumps(release('99.0.0')), ctype='application/json')

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / 'bin'
        self.bin.mkdir()
        (self.bin / 'umbra').symlink_to(base.UMBRA)
        self.addCleanup(lambda: base.umbra('stop', profile=self.profile))

    def sites(self, **extra):
        return base.write_sites([{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url('/login'), 'cookie': 'sess', **extra}])

    def doctor(self, *flags, sites=None, path=None, env=None, page='/ok'):
        args = ['doctor', '--json', *flags]
        if page and '--page' not in flags:
            args += ['--page', self.srv.url(page)]
        if '--offline' not in flags and not (env or {}).get('UMBRA_UPDATES'):
            args.append('--offline')
        r = self.umbra(*args, sites=sites, env={'PATH': path or f'{self.bin}:/usr/bin:/bin', **(env or {})})
        r.json = json.loads(r.out) if r.out.strip() else None
        return r

    def codes(self, r):
        return [f['code'] for f in r.json['findings']]

    def finding(self, r, code):
        [found] = [f for f in r.json['findings'] if f['code'] == code]
        return found

    def assertFinding(self, r, code, exit, fix=None):
        self.assertIsNotNone(r.json, r.err)
        self.assertIn(code, self.codes(r), json.dumps(r.json, indent=1)[:2000])
        self.assertExit(r, exit)
        self.assertEqual(r.json['exit'], exit)
        self.assertFalse(r.json['healthy'])
        found = self.finding(r, code)
        self.assertTrue(found['evidence'])
        self.assertTrue(found['fix'])
        if fix:
            self.assertTrue(any(fix in step for step in found['fix']), found['fix'])
        return found

    def signed_in(self, sites, path='/set'):
        self.assertExit(self.umbra('open', self.srv.url(path), sites=sites), 0)

    def state(self, name, r):
        [check] = [c for c in r.json['checks'] if c['check'] == name]
        return check

    # A healthy install

    def test_a_healthy_install_exits_0(self):
        sites = self.sites()
        self.signed_in(sites)  # through the daemon, which now holds the cookie
        r = self.doctor(sites=sites)
        self.assertExit(r, 0)
        self.assertEqual((r.json['healthy'], r.json['exit'], r.json['findings']), (True, 0, []), r.out[:2000])
        names = [c['check'] for c in r.json['checks']]
        self.assertEqual(names, ['system', 'path', 'version', 'update', 'sites', 'daemon', 'cookies', 'log', 'keep-signed-in', 'page'])
        for check in r.json['checks']:
            self.assertIn(check['state'], ('ok', 'unknown'), check)
            if check['state'] == 'unknown':
                self.assertTrue(check['reason'], check)
        self.assertEqual(self.state('update', r)['state'], 'unknown')  # --offline
        self.assertIn('running', self.state('daemon', r)['detail'])
        self.assertIn('sess', self.state('cookies', r)['detail'])

    def test_with_no_daemon_doctor_runs_here_and_starts_none(self):
        r = self.doctor(sites=base.write_sites([]))
        self.assertExit(r, 0)
        self.assertIn('no daemon', self.state('daemon', r)['detail'])
        self.assertEqual([pid for pid, name in base.daemons().items() if name == self.profile], [], 'doctor starts no daemon')

    def test_text_names_each_check_and_each_finding_with_its_fix(self):
        sites = self.sites()
        r = self.umbra('doctor', '--offline', '--page', self.srv.url('/ok'), sites=sites, env={'PATH': f'{self.bin}:/usr/bin:/bin'})
        self.assertExit(r, 3)  # never signed in: idle-sign-out
        for word in ['system', 'path', 'version', 'sites', 'daemon', 'cookies', 'page', 'idle-sign-out', "umbra sign-in 'Shop'"]:
            self.assertIn(word, r.text)
        self.assertNotIn('Umbra bug report', r.text)

    def test_the_text_ends_with_the_report_when_asked(self):
        r = self.umbra('doctor', '--offline', '--report', '--page', self.srv.url('/ok'), sites=self.sites(), env={'PATH': f'{self.bin}:/usr/bin:/bin'})
        self.assertExit(r, 3)
        self.assertIn('idle-sign-out', r.text)
        self.assertIn('\nUmbra bug report\nProblem: ', r.text)

    # One case per known problem

    def test_a_sites_file_that_doesnt_parse(self):
        broken = base.TMP / 'doctor-broken.json'
        broken.write_text('[{"name": "x", "domain": "a.test"}]')  # no login
        r = self.doctor(sites=broken)
        found = self.assertFinding(r, 'sites-file', 78)
        self.assertIn('login', found['evidence'])
        self.assertEqual(self.state('version', r)['state'], 'ok', 'doctor still says its version')

    def test_an_entry_whose_domain_is_a_scheme(self):
        sites = base.write_sites([{'name': 'Shop', 'domain': 'https', 'login': 'https://https://127.0.0.1:9/login?utm_source=mail', 'cookie': 'sess'}])
        found = self.assertFinding(self.doctor(sites=sites), 'domain-is-scheme', 78, fix="umbra sign-in 'https://127.0.0.1:9/login' --save 'Shop'")
        self.assertIn('Remove Account', found['fix'][0], 'the safest step comes first: the broken entry goes')
        self.assertEqual(found['site'], 'Shop')

    def test_an_entry_that_isnt_a_bare_host(self):
        sites = base.write_sites([{'name': 'Shop', 'domain': '127.0.0.1/login', 'login': self.srv.url('/login'), 'cookie': 'sess'}])
        self.assertFinding(self.doctor(sites=sites), 'site-entry', 78)

    def test_a_site_with_no_check(self):
        sites = base.write_sites([{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url('/login')}])
        self.assertFinding(self.doctor(sites=sites), 'no-check', 3, fix="umbra sign-in 'Shop'")

    def test_a_page_that_cant_be_reached(self):
        r = self.doctor('--page', f'http://127.0.0.1:{free_port()}/', sites=base.write_sites([]))
        found = self.assertFinding(r, 'page-network', 4)
        self.assertEqual(self.state('page', r)['state'], 'finding')
        self.assertNotIn('bad-link', self.codes(r))
        self.assertTrue(found['evidence'])

    def test_a_bad_link(self):
        r = self.doctor(sites=base.write_sites([]), page='/missing')
        found = self.assertFinding(r, 'bad-link', 4)
        self.assertIn('404', found['evidence'])
        self.assertNotIn('page-network', self.codes(r))

    def test_a_site_that_couldnt_be_checked(self):
        sites = self.sites(keepSignedIn=True)
        self.signed_in(sites)
        log = base.LOCKS / f'keep-signed-in-{self.profile}.log'
        log.write_text('2026-12-13T07:00:00Z Shop: signed in\n2026-12-13T07:10:00Z Shop: couldn\'t check (HTTP 503)\n')
        found = self.assertFinding(self.doctor(sites=sites), 'couldnt-check', 4)
        self.assertIn('HTTP 503', found['evidence'])
        self.assertEqual(found['site'], 'Shop')

    def test_a_session_only_sign_in_cookie(self):
        sites = self.sites()
        self.signed_in(sites, '/set-session')
        found = self.assertFinding(self.doctor(sites=sites), 'session-expiry', 3, fix='"keepSession": true')
        self.assertEqual(found['site'], 'Shop')
        r = self.doctor(sites=self.sites(keepSession=True))
        self.assertNotIn('session-expiry', self.codes(r), 'keepSession is the fix')

    def test_a_site_signed_out_after_sitting_idle(self):
        found = self.assertFinding(self.doctor(sites=self.sites()), 'idle-sign-out', 3, fix="umbra keep-signed-in 'Shop'")
        self.assertEqual(found['fix'][0], "umbra sign-in 'Shop'")

    def test_an_old_version(self):
        r = self.doctor(sites=base.write_sites([]), env={'UMBRA_UPDATES': self.srv.url('/latest')})
        found = self.assertFinding(r, 'old-version', 1)
        self.assertIn('99.0.0', found['evidence'])
        self.assertEqual(self.state('update', r)['state'], 'finding')

    def test_an_update_check_that_cant_reach_the_server_couldnt_check(self):
        r = self.doctor(sites=base.write_sites([]), env={'UMBRA_UPDATES': f'http://127.0.0.1:{free_port()}/latest'})
        self.assertExit(r, 0)
        self.assertEqual(self.state('update', r)['state'], 'unknown')
        self.assertTrue(self.state('update', r)['reason'])

    def test_umbra_not_on_path(self):
        self.assertFinding(self.doctor(sites=base.write_sites([]), path='/usr/bin:/bin'), 'not-on-path', 1)

    def test_a_link_into_a_moved_app(self):
        moved = self.tmp / 'moved'
        moved.mkdir()
        (moved / 'umbra').symlink_to(self.tmp / 'Gone/Umbra.app/Contents/MacOS/umbra')
        found = self.assertFinding(self.doctor(sites=base.write_sites([]), path=f'{self.bin}:{moved}:/usr/bin:/bin'), 'wrong-copy', 1)
        self.assertIn(str(moved / 'umbra'), found['evidence'])

    def test_two_copies_on_path(self):
        other = self.tmp / 'Other/Umbra.app/Contents/MacOS'
        other.mkdir(parents=True)
        (other / 'umbra').write_text('#!/bin/sh\n')
        (other / 'umbra').chmod(0o755)
        self.assertFinding(self.doctor(sites=base.write_sites([]), path=f'{self.bin}:{other}:/usr/bin:/bin'), 'wrong-copy', 1)
        twice = self.doctor(sites=base.write_sites([]), path=f'{self.bin}:{self.bin}:/usr/bin:/bin')
        self.assertNotIn('wrong-copy', self.codes(twice), 'one copy listed twice in PATH is one copy')

    def test_the_most_severe_finding_sets_the_exit_code(self):
        broken = base.write_sites([{'name': 'Shop', 'domain': 'https', 'login': 'https://https://127.0.0.1:9/', 'cookie': 'sess'}])
        r = self.doctor(sites=broken, page='/missing', path='/usr/bin:/bin')
        self.assertEqual(self.codes(r)[:2], ['domain-is-scheme', 'not-on-path'])
        self.assertExit(r, 78)

    def test_site_narrows_the_site_checks(self):
        sites = base.write_sites([{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url('/login'), 'cookie': 'sess'},
                                  {'name': 'Other', 'domain': 'localhost', 'login': self.srv.url('/login', 'localhost'), 'cookie': 'o'}])
        self.signed_in(sites)
        r = self.doctor('--site', 'Shop', sites=sites)
        self.assertExit(r, 0)
        self.assertNotIn('Other', self.state('cookies', r)['detail'])
        r = self.doctor('--site', 'Nope', sites=sites)
        self.assertExit(r, 64)

    # Read-only, and nothing secret

    def test_doctor_changes_nothing_and_opens_no_window(self):
        import test_daemon
        sites = self.sites(keepSignedIn=True)
        self.signed_in(sites)
        before_sites = sites.read_bytes()
        before_agents = sorted((p.name, p.read_bytes()) for p in base.AGENTS.iterdir() if p.is_file())
        [pid] = test_daemon.daemon_pids(self.profile)
        tabs = self.umbra('tabs', sites=sites).out
        loaded = base.agent_loaded(self.profile)
        cookies = self.umbra('cookies', '127.0.0.1', sites=sites).out
        for flags in [(), ('--report',)]:
            r = self.doctor(*flags, sites=sites)
            self.assertIn(r.code, (0, 3, 4), r.err)
        self.assertEqual(sites.read_bytes(), before_sites)
        self.assertEqual(sorted((p.name, p.read_bytes()) for p in base.AGENTS.iterdir() if p.is_file()), before_agents)
        self.assertEqual(test_daemon.daemon_pids(self.profile), [pid], 'doctor never stops or restarts the daemon')
        self.assertEqual(self.umbra('tabs', sites=sites).out, tabs, 'doctor opens no tab in the daemon')
        self.assertEqual(base.agent_loaded(self.profile), loaded)
        self.assertEqual(self.umbra('cookies', '127.0.0.1', sites=sites).out, cookies)
        self.assertEqual(test_daemon.shown([pid]), [], 'doctor opens no window')

    def test_no_secret_reaches_doctor_or_its_report(self):
        # Every secret here holds CANARY: base.Result fails the run the moment one is printed.
        sites = base.write_sites([{'name': 'Shop', 'domain': '127.0.0.1', 'cookie': 'sess',
                                   'login': self.srv.url(f'/login?next=/a&token={CANARY}tok#{CANARY}frag')}])
        self.signed_in(sites)
        daemon_log = base.LOCKS / f'daemon-{self.profile}.log'
        keep_log = base.LOCKS / f'keep-signed-in-{self.profile}.log'
        planted = [f'Cookie: sess={CANARY}a; other={CANARY}b', f'Authorization: Bearer {CANARY}bearer',
                   f'GET {self.srv.url("/x")}?access_token={CANARY}q 200', f'set-cookie: sess={CANARY}c; Path=/',
                   'sandbox_extension_issue_file noise']
        with open(daemon_log, 'a') as f:
            f.write('\n'.join(planted) + '\n')
        keep_log.write_text(f'2026-12-13T07:00:00Z Shop: couldn\'t check (token={CANARY}k)\n')
        # The harness's own scan fails a test whose daemon log holds a cookie value: these are planted.
        self.addCleanup(lambda: [log.write_text('') for log in (daemon_log, keep_log)])
        for flags in [(), ('--report',)]:
            r = self.doctor(*flags, sites=sites)
            self.assertNotIn(b'sandbox_extension_issue_file', r.out)
            self.assertNotIn(CANARY.encode(), r.out)
        report = r.json['report']
        self.assertIn('Umbra bug report', report)
        self.assertIn(self.srv.url('/login'), report)
        self.assertNotIn('next=', report, 'a login link loses its query string')
        mcp = self.mcp_doctor(sites)
        self.assertNotIn(CANARY, mcp)

    def mcp_doctor(self, sites):
        messages = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                     'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'doctor', 'version': '1'}}},
                    {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                    {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                     'params': {'name': 'doctor', 'arguments': {'report': True, 'offline': True, 'page': self.srv.url('/ok')}}}]
        r = self.umbra('mcp', input=''.join(json.dumps(m) + '\n' for m in messages), sites=sites, timeout=90)
        replies = [json.loads(line) for line in r.text.splitlines() if line.strip()]
        [answer] = [m for m in replies if m.get('id') == 2]
        self.assertIn('result', answer, answer)
        return json.dumps(answer)

    # The report's golden

    def test_the_report_matches_its_golden(self):
        sites = base.write_sites([{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url('/login?next=/a'), 'cookie': 'sess', 'keepSession': True},
                                  {'name': 'Bad', 'domain': 'https', 'login': 'https://https://127.0.0.1:9/login', 'cookie': 'c'}])
        r = self.doctor('--report', sites=sites, page='/missing')
        self.assertIsNotNone(r.json, r.err)
        report = normalized(r.json['report'], self)
        if UPDATE:
            GOLDEN.write_text(report)
        self.assertEqual(report, GOLDEN.read_text(), 'UMBRA_UPDATE_GOLDEN=1 python3 tests/test_doctor.py rewrites it')


def normalized(text, test):
    text = text.replace(str(test.tmp), '$TMP').replace(str(base.TMP), '$TMP').replace(str(base.REPO), '$REPO').replace(str(Path.home()), '~')
    text = text.replace(base.UMBRA, '$UMBRA').replace(str(Path(base.UMBRA).resolve()), '$UMBRA').replace(test.profile, '$PROFILE')
    text = re.sub(r'127\.0\.0\.1:(?!9/)\d+', '127.0.0.1:$PORT', text)
    version = subprocess.run([base.UMBRA, '--version'], capture_output=True, text=True, env={**os.environ, 'UMBRA_SITES': '/nonexistent'}).stdout.split()[-1]
    text = text.replace(version, '$VERSION')
    text = re.sub(r'macOS: .*', 'macOS: $MACOS', text)
    text = re.sub(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', '$TIME', text)
    return text


if __name__ == '__main__':
    base.main()
