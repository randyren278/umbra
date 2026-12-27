"""Sessions that stay signed in, whatever ends them: the cookies Umbra keeps, what it learns about each
kept site, the action it picks for each (ping, render, sso, remind) and the notice when one lapses.
Every site here is a 127.0.0.1 fixture that ends sessions in one generic way, in seconds: after
sitting idle, at a fixed age, when a rotating single-use token is spent twice, or until an identity
provider's own session sends it back in.

    python3 tests/test_keepalive.py [-v] [TestClass.test_name ...]
"""
import datetime
import http.server
import json
import os
import secrets
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_umbra as base
from server import Local, Server

LOGIN = '<title>Log in</title><form><input name=user></form>'


class Clock:
    """The fixtures' clock, and Umbra's for what keep-signed-in remembers (UMBRA_CLOCK). Only the test moves
    it, so a session lives exactly the seconds the test says, however slow the machine."""

    def __init__(self):
        fd, name = tempfile.mkstemp(prefix='umbra-clock-')
        os.close(fd)
        self.path = Path(name)
        self.time = float(int(time.time()))
        self.path.write_text(repr(self.time))

    def now(self):
        return self.time

    def advance(self, seconds):
        self.time += seconds
        self.path.write_text(repr(self.time))


class KeepAliveCase(base.UmbraCase):
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        os.environ['UMBRA_CLOCK'] = str(self.clock.path)
        self.srv = Server()
        self.srv.page('/login', LOGIN)

    def tearDown(self):
        self.srv.close()
        super().tearDown()
        del os.environ['UMBRA_CLOCK']
        self.clock.path.unlink()

    def site(self, name='Kept', **fields):
        return {'name': name, 'domain': '127.0.0.1', 'login': self.srv.url('/login'), 'probe': '/api/me', 'keepSignedIn': True, **fields}

    def sign_in(self, sites, path):
        self.assertExit(self.umbra('read', self.srv.url(path), input='return 1', sites=sites), 0)

    def keep(self, sites, expect=None, env=None):
        """One scheduled-style run; returns the per-site rows (also from a failing run's error)."""
        r = self.umbra('keep-signed-in', '--json', sites=sites, env=env, timeout=150)
        if expect is not None:
            self.assertExit(r, expect)
        if r.code == 0:
            return {s['site']: s for s in json.loads(r.out)['sites']}
        return {s['site']: s for s in json.loads(r.err.strip().splitlines()[-1])['error']['sites']}

    def notices(self, kind=None):
        path = base.LOCKS / f'notifications-{self.profile}.log'
        lines = [line.split('\t') for line in path.read_text().splitlines()] if path.exists() else []
        return [line for line in lines if kind in (None, line[1])]

    def cookies(self):
        r = self.umbra('cookies', '127.0.0.1')
        self.assertExit(r, 0)
        return {line.split('\t')[0]: line.split('\t')[2] for line in r.text.splitlines()}


class CookieTests(KeepAliveCase):
    def test_a_converted_session_cookie_is_renewed_on_every_persist(self):
        self.srv.page('/set-session', '<title>in</title>', headers=[('Set-Cookie', 'sess=on; Path=/')])
        sites = base.write_sites([self.site('Strava', cookie='sess', probe=None)])
        self.sign_in(sites, '/set-session')
        self.keep(sites, 0)
        first = self.cookies()['sess']
        self.assertNotEqual(first, 'session', 'stamped with an expiry')
        self.clock.advance(2.2)
        self.keep(sites, 0)
        second = self.cookies()['sess']
        self.assertGreater(base.expiry(second), base.expiry(first), 'the later persist moved the expiry forward')

    def test_a_cookie_the_site_set_again_is_left_alone(self):
        self.srv.page('/set-session', '<title>in</title>', headers=[('Set-Cookie', 'sess=on; Path=/')])
        self.srv.page('/set-long', '<title>in</title>', headers=[('Set-Cookie', 'sess=on; Path=/; Max-Age=600')])
        sites = base.write_sites([self.site(cookie='sess', probe=None)])
        self.sign_in(sites, '/set-session')
        self.keep(sites, 0)
        self.sign_in(sites, '/set-long')  # the site now sets its own 10-minute expiry
        self.keep(sites, 0)
        left = base.expiry(self.cookies()['sess']) - datetime.datetime.now(datetime.timezone.utc)
        self.assertLess(left.total_seconds(), 3600)

    def test_session_files_are_readable_by_their_owner_only(self):
        log = base.LOCKS / f'keep-signed-in-{self.profile}.log'
        log.write_text('')
        os.chmod(log, 0o644)
        self.srv.page('/set-session', '<title>in</title>', headers=[('Set-Cookie', 'sess=on; Path=/')])
        self.srv.route('/api/me')(lambda h: h.reply(200, '{}', 'application/json'))
        sites = base.write_sites([self.site(cookie='sess')])
        self.sign_in(sites, '/set-session')
        self.keep(sites, 0)
        for name in ('keep-signed-in', 'sessions', 'converted-cookies'):
            path = next(base.LOCKS.glob(f'{name}-{self.profile}.*'))
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, path.name)
        self.assertNotIn('on', json.dumps(json.loads(next(base.LOCKS.glob(f'converted-cookies-{self.profile}.json')).read_text())),
                         'names and expiries, never values')

    @unittest.skipUnless(base.window_server(), 'no window server (not in an Aqua session): no gui launchd domain')
    def test_marking_a_site_makes_the_agents_log_private(self):
        log = base.LOCKS / f'keep-signed-in-{self.profile}.log'
        log.write_text('')
        os.chmod(log, 0o644)
        self.srv.route('/api/me')(lambda h: h.reply(200, '{}', 'application/json'))
        sites = base.write_sites([self.site(keepSignedIn=None)])
        agents = self.tmp / 'agents'
        agents.mkdir()
        try:
            self.assertExit(self.umbra('keep-signed-in', 'Kept', sites=sites, env={'UMBRA_AGENTS': str(agents)}), 0)
            self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
        finally:
            base.bootout(self.profile)


class RunTests(KeepAliveCase):
    def test_upgrade_keeps_learned_session_limits(self):
        self.srv.route('/api/me')(lambda h: h.reply(200, '{}', 'application/json'))
        sites = base.write_sites([self.site()])
        now = self.clock.now()
        # The 0.8.0 record predates idpDomains. A check of this site must also keep the other site's history.
        lapse = {'at': now - 2400, 'gap': 3600, 'lived': 7200, 'strategy': 'ping', 'recovered': False}
        old = {'state': 'signedIn', 'strategy': 'render', 'signedInAt': now - 1800, 'lastContact': now - 60,
               'lastYes': now - 60, 'checkedAt': now - 60, 'survived': 900, 'fatal': 3600, 'lapses': [lapse],
               'notified': False, 'reminded': False, 'moved': False}
        other = {**old, 'idpDomains': ['localhost']}
        path = base.LOCKS / f'sessions-{self.profile}.json'
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(json.dumps({'Kept': old, 'Other': other}))

        row = self.keep(sites, 0)['Kept']
        self.assertEqual((row['interval'], row['lapses'], row['strategy']), (1200, 1, 'render'))
        self.assertEqual(row['idleLimit'], {'over': 900, 'upTo': 3600})
        saved = json.loads(path.read_text())
        self.assertEqual(saved['Kept']['lapses'], [lapse])
        self.assertEqual(saved['Kept']['idpDomains'], [])
        self.assertEqual(saved['Other'], other)

    def test_a_run_queued_behind_other_work_still_checks_every_site(self):
        self.srv.route('/api/me')(lambda h: h.reply(200, '{}', 'application/json'))
        sites = base.write_sites([self.site('One'), self.site('Two')])
        env = {'UMBRA_ACTIVE': '1'}  # one request at a time: anything else waits its turn
        self.assertExit(self.umbra('open', self.srv.url('/login'), '--tab', 'busy', sites=sites, env=env), 0)
        slow = base.spawn('eval', 'await new Promise(r => setTimeout(r, 9000))', '--tab', 'busy', '--timeout', '30', profile=self.profile, sites=sites, env=env)
        time.sleep(1.5)
        r = self.umbra('keep-signed-in', '--timeout', '5', sites=sites, env=env, timeout=40)
        self.assertExit(r, 0)
        self.assertEqual([line.partition(' ')[2] for line in r.text.splitlines()], ['One: signed in', 'Two: signed in'])
        self.assertLess(r.elapsed, 8, 'it ran at once, not after the slow request')
        slow.wait(timeout=40)
        self.umbra('stop', sites=sites)

    def test_a_check_queued_behind_another_of_the_same_site_leaves_the_daemon_running(self):
        def slow(h):
            time.sleep(3)
            h.reply(200, '{}', 'application/json')
        self.srv.route('/api/me')(slow)
        sites = base.write_sites([self.site()])
        self.assertExit(self.umbra('open', self.srv.url('/login'), sites=sites), 0)
        [daemon] = [pid for pid, name in base.daemons().items() if name == self.profile]
        first = base.spawn('keep-signed-in', profile=self.profile, sites=sites)
        time.sleep(0.5)  # the first holds the site's turn while its probe waits
        second = self.umbra('keep-signed-in', sites=sites, timeout=40)
        first.communicate(timeout=40)
        self.assertEqual(first.returncode, 0)
        self.assertExit(second, 0)
        self.assertTrue(base.alive(daemon), 'the daemon died when the queued check ended')
        self.umbra('stop', sites=sites)

    def test_overlapping_runs_for_different_sites_keep_both_sites_memories(self):
        # Regression: a run loaded sessions.json before its sites' turns and saved the whole file at
        # its end, so a run that finished in between lost what it had learned.
        def slow(h):
            time.sleep(3)
            h.reply(200, '{}', 'application/json')
        self.srv.route('/api/slow')(slow)
        self.srv.route('/api/me')(lambda h: h.reply(200, '{}', 'application/json'))
        one = base.write_sites([self.site('One', probe='/api/slow')])
        two = base.write_sites([self.site('Two')])
        self.assertExit(self.umbra('open', self.srv.url('/login'), sites=one), 0)
        first = base.spawn('keep-signed-in', profile=self.profile, sites=one)
        time.sleep(0.5)  # the first has loaded the file and waits on its slow probe
        self.assertExit(self.umbra('keep-signed-in', sites=two, timeout=40), 0)
        first.communicate(timeout=40)
        self.assertEqual(first.returncode, 0)
        memory = json.loads((base.LOCKS / f'sessions-{self.profile}.json').read_text())
        self.assertEqual(sorted(memory), ['One', 'Two'])
        self.umbra('stop', sites=one)

    def test_a_run_while_offline_is_not_contact(self):
        self.srv.route('/api/me')(lambda h: h.reply(200, '{}', 'application/json'))
        sites = base.write_sites([self.site()])
        first = self.keep(sites, 0)['Kept']
        self.assertEqual(first['state'], 'signedIn')
        self.srv.close()
        self.clock.advance(1.2)
        again = self.keep(sites, 4)['Kept']
        self.assertEqual(again['state'], 'unknown', 'no answer is not a sign-out')
        self.assertEqual(again['lastContact'], first['lastContact'], 'an unreachable site was not contacted')
        self.assertEqual(again['signedOutAt'], None)
        self.assertEqual(self.notices(), [])
        self.srv = Server()  # for tearDown


class IdleLimit(KeepAliveCase):
    """A session that ends after N seconds without a request."""

    def fixture(self, limit):
        state = {'sid': None, 'last': 0.0}
        self.state = state

        @self.srv.route('/idle/in')
        def sign_in(h):
            state.update(sid=secrets.token_hex(4), last=self.clock.now())
            h.reply(200, '<title>in</title>', headers=[('Set-Cookie', f'sid={state["sid"]}; Path=/; Max-Age=3600')])

        @self.srv.route('/idle/api')
        def api(h):
            alive = state['sid'] and h.req.cookies.get('sid') == state['sid'] and self.clock.now() - state['last'] <= limit
            if alive:
                state['last'] = self.clock.now()
            h.reply(200 if alive else 401, '{}', 'application/json')

    def test_pings_keep_an_idle_limited_session_signed_in_with_the_ping_strategy(self):
        self.fixture(7)
        sites = base.write_sites([self.site(probe='/idle/api')])
        self.sign_in(sites, '/idle/in')
        for _ in range(5):
            row = self.keep(sites, 0)['Kept']
            self.clock.advance(1)
        self.assertEqual((row['state'], row['strategy']), ('signedIn', 'ping'))
        self.assertEqual(self.notices(), [])

    def test_a_lapse_teaches_the_idle_limit_and_moves_to_render(self):
        self.fixture(5)
        sites = base.write_sites([self.site(probe='/idle/api')])
        self.sign_in(sites, '/idle/in')
        self.keep(sites, 0)
        self.clock.advance(1)
        row = self.keep(sites, 0)['Kept']
        self.assertEqual(row['strategy'], 'ping')
        self.assertNotIn('idleLimit', row, 'one gap known, no sign-out yet')
        self.clock.advance(8)  # idle past the limit: a gap the session can't live through
        row = self.keep(sites, 3)['Kept']
        self.assertEqual(row['state'], 'signedOut')
        limit = row['idleLimit']
        self.assertLess(limit['over'], 5, row)
        self.assertGreater(limit['upTo'], 5, row)
        self.assertLess(limit['over'], limit['upTo'])
        self.assertEqual(row['strategy'], 'render', 'a ping did not keep it: render next')
        self.assertEqual(row['lapses'], 1)


class RotatingToken(KeepAliveCase):
    """An access token that lasts 4 seconds, renewed only by the page's own JavaScript, which spends
    a single-use refresh token (slowly). Spending an old one a second time revokes the session."""

    def setUp(self):
        super().setUp()
        self.s = s = {'acc': None, 'exp': 0.0, 'rt': None, 'old': set(), 'revoked': False, 'reused': 0, 'refreshes': 0}
        srv = self.srv
        srv.page('/', '<title>app</title><script>fetch("/rot/refresh", {method: "POST"}).then(r => r.text())</script>')

        @srv.route('/rot/in')
        def sign_in(h):
            s.update(acc=secrets.token_hex(4), exp=self.clock.now() + 4, rt=secrets.token_hex(4), revoked=False)
            h.reply(200, '<title>in</title>', headers=[('Set-Cookie', f'acc={s["acc"]}; Path=/; Max-Age=3600'),
                                                       ('Set-Cookie', f'rt={s["rt"]}; Path=/; Max-Age=3600')])

        @srv.route('/rot/api')
        def api(h):
            ok = not s['revoked'] and h.req.cookies.get('acc') == s['acc'] and self.clock.now() < s['exp']
            h.reply(200 if ok else 401, '{}', 'application/json')

        @srv.route('/rot/refresh')
        def refresh(h):
            token = h.req.cookies.get('rt')
            if s['revoked'] or token != s['rt']:
                if token in s['old']:
                    s['reused'] += 1
                    s['revoked'] = True
                return h.reply(401, '{}', 'application/json')
            s['old'].add(token)
            s.update(rt=secrets.token_hex(4), acc=secrets.token_hex(4), exp=self.clock.now() + 4)
            s['refreshes'] += 1
            time.sleep(1.2)  # the response takes a moment: a page cut off meanwhile never sees its new token
            h.reply(200, '{}', 'application/json', [('Set-Cookie', f'acc={s["acc"]}; Path=/; Max-Age=3600'),
                                                    ('Set-Cookie', f'rt={s["rt"]}; Path=/; Max-Age=3600')])

    def test_the_page_refreshes_the_session_and_is_never_cut_off_mid_refresh(self):
        sites = base.write_sites([self.site(probe='/rot/api')])
        self.sign_in(sites, '/rot/in')
        self.assertEqual(self.keep(sites, 0)['Kept']['strategy'], 'ping')
        self.clock.advance(5)  # the access token is gone; pings can't renew it
        row = self.keep(sites, 0)['Kept']
        self.assertEqual((row['state'], row['strategy']), ('signedIn', 'render'), 'the page got the session back')
        for _ in range(3):
            self.clock.advance(2.5)
            row = self.keep(sites, 0)['Kept']
            self.assertEqual((row['state'], row['strategy']), ('signedIn', 'render'))
        self.assertEqual(self.s['reused'], 0, 'no token was spent twice')
        self.assertGreaterEqual(self.s['refreshes'], 4)
        self.assertEqual(self.notices('signed-out'), [])


class RenderOverlap(KeepAliveCase):
    """A hidden page has already started renewing when the agent asks to open the same site."""

    @contextmanager
    def pending_open(self, timeout=20, queue_second=False):
        release = threading.Event()
        ordered = threading.Event()
        self.srv.page('/', '''<title>app</title><script>
            fetch("/renew").then(r => r.text()).then(step => { localStorage.renewalStep = step })
        </script>''')
        self.srv.page('/api/me', '{}', ctype='application/json')
        self.srv.page('/visit', '<script>document.title = localStorage.renewalStep || "early"</script>')
        self.srv.page('/other', '<title>other</title>')

        @self.srv.route('/renew')
        def renew(h):
            first = len(self.srv.requests('/renew')) == 1
            if release.wait(15) and first and not self.srv.requests('/visit'):
                ordered.set()
            step = 'renewed' if first else 'renewed twice'
            h.reply(200, step, 'text/plain')

        def wait_running(request):
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                tasks = self.umbra('tasks', '--json', sites=self.sites, timeout=4)
                self.assertEqual(tasks.code, 0)
                self.assertEqual(len(self.srv.requests('/visit')), 0, 'open raced the hidden renewal')
                if any(job['request'] == request and job['state'] == 'running' for job in json.loads(tasks.out)['pending']):
                    break
                time.sleep(.02)
            else:
                self.fail(f'{request} did not enter the running state')

        # Start the daemon first, or keep-signed-in runs in its own process.
        self.sites = base.write_sites([self.site(keepAlive='render')])
        self.assertEqual(self.umbra('tabs', sites=self.sites, timeout=10).code, 0)
        self.addCleanup(self.umbra, 'stop', sites=self.sites, timeout=10)
        if queue_second:
            # A new tab has no URL for the busy check. Reuse a matching tab after the
            # three-second grace period for a recently completed load.
            self.srv.page('/idle', '<title>idle</title>')
            idle = self.umbra('open', self.srv.url('/idle'), '--tab', 'live', sites=self.sites, timeout=10)
            self.assertEqual(idle.code, 0)
            time.sleep(3.1)
        with ThreadPoolExecutor(max_workers=3) as pool:
            keep = pool.submit(self.umbra, 'keep-signed-in', '--json', sites=self.sites, timeout=35)
            try:
                self.srv.wait_for('/renew', timeout=10)
                if queue_second:
                    second = pool.submit(self.umbra, 'keep-signed-in', '--request', 'second', '--json',
                                         sites=self.sites, timeout=35)
                    wait_running('second')
                visit = pool.submit(self.umbra, 'open', self.srv.url('/visit'), '--tab', 'live',
                                    '--request', 'visit', '--timeout', str(timeout), '--json', sites=self.sites, timeout=25)
                wait_running('visit')
                other = self.umbra('open', self.srv.url('/other', host='localhost'), '--tab', 'other',
                                   '--timeout', '5', sites=self.sites, timeout=8)
                self.assertEqual(other.code, 0, 'an unrelated site must stay usable')
                self.assertEqual(len(self.srv.requests('/other')), 1)
                self.assertEqual(len(self.srv.requests('/visit')), 0, 'open raced the hidden renewal')
                yield visit
                self.assertEqual(len(self.srv.requests('/renew')), 1, 'a second render started before release')
                self.assertFalse(keep.done(), 'renewal ended before release')
            finally:
                release.set()
            if queue_second:
                self.assertEqual(second.result(timeout=30).code, 0)
            result = keep.result(timeout=30)
            self.assertEqual(result.code, 0)
            self.assertEqual(json.loads(result.out)['sites'][0]['state'], 'signedIn')
            self.assertTrue(ordered.is_set(), 'renewal timed out or the visit arrived before its response')

    def test_same_site_open_waits_for_hidden_renewal(self):
        with self.pending_open() as visit:
            self.assertFalse(visit.done())
        opened = visit.result(timeout=5)
        self.assertEqual(opened.code, 0)
        self.assertEqual(json.loads(opened.out)['title'], 'renewed')
        self.assertEqual(len(self.srv.requests('/visit')), 1)

    def test_queued_renewal_does_not_wait_on_the_visit_behind_it(self):
        # Counting the waiting tab as busy would make the second pass skip its render.
        with self.pending_open(queue_second=True) as visit:
            self.assertFalse(visit.done())
        opened = visit.result(timeout=5)
        self.assertEqual(opened.code, 0)
        self.assertEqual(json.loads(opened.out)['title'], 'renewed twice')
        self.assertEqual(len(self.srv.requests('/renew')), 2)
        self.assertEqual(len(self.srv.requests('/visit')), 1)

    def test_cancelled_open_never_navigates_after_renewal(self):
        with self.pending_open() as visit:
            self.assertEqual(self.umbra('cancel', 'visit', sites=self.sites, timeout=4).code, 0)
            self.assertEqual(visit.result(timeout=4).code, 2)
        self.assert_fresh_visit()

    def test_timed_out_open_never_navigates_after_renewal(self):
        with self.pending_open(timeout=5) as visit:
            self.assertTimedOut(visit.result(timeout=10), 5)
        self.assert_fresh_visit()

    def assert_fresh_visit(self):
        self.srv.page('/fresh', '<title>fresh</title>')
        fresh = self.umbra('open', self.srv.url('/fresh'), '--tab', 'live', sites=self.sites, timeout=10)
        self.assertEqual(fresh.code, 0)
        self.assertEqual(len(self.srv.requests('/fresh')), 1)
        self.assertEqual(len(self.srv.requests('/visit')), 0)


class FixedLifetime(KeepAliveCase):
    """Sessions that end a fixed time after sign-in, whatever Umbra does."""
    LIFE = 16

    def setUp(self):
        super().setUp()
        self.born = 0.0

        @self.srv.route('/fix/in')
        def sign_in(h):
            self.born = self.clock.now()
            self.sid = secrets.token_hex(4)
            h.reply(200, '<title>in</title>', headers=[('Set-Cookie', f'sid={self.sid}; Path=/; Max-Age=3600')])

        @self.srv.route('/fix/api')
        def api(h):
            ok = h.req.cookies.get('sid') == getattr(self, 'sid', None) and self.clock.now() - self.born < self.LIFE
            h.reply(200 if ok else 401, '{}', 'application/json')

    def until(self, age):
        self.clock.advance(max(0, self.born + age - self.clock.now()))

    def test_a_fixed_lifetime_ends_in_remind_and_each_lapse_is_told_once(self):
        sites = base.write_sites([self.site(probe='/fix/api')])
        self.sign_in(sites, '/fix/in')
        self.assertEqual(self.keep(sites, 0)['Kept']['strategy'], 'ping')
        self.until(self.LIFE + 0.6)
        row = self.keep(sites, 3)['Kept']
        self.assertEqual((row['state'], row['strategy']), ('signedOut', 'render'))
        self.assertEqual(len(self.notices('signed-out')), 1)
        self.assertIn('umbra sign-in Kept', self.notices('signed-out')[0][3])
        self.keep(sites, 3)
        self.keep(sites, 3)
        self.assertEqual(len(self.notices('signed-out')), 1, 'once per lapse, not once per run')

        self.sign_in(sites, '/fix/in')
        row = self.keep(sites, 0)['Kept']
        self.assertEqual((row['state'], row['notified']), ('signedIn', False), 'signing in again clears it')
        self.assertEqual(len(self.notices('recovered')), 1)
        self.until(self.LIFE + 0.6)
        row = self.keep(sites, 3)['Kept']
        self.assertEqual(row['strategy'], 'remind', 'render did not move an expiry and it ended at the same age again')
        self.assertAlmostEqual(row['lifetime'], self.LIFE + 0.6, delta=4)
        self.assertEqual(len(self.notices('signed-out')), 2, 'a second lapse is a second notice')

        self.sign_in(sites, '/fix/in')
        self.keep(sites, 0)
        self.until(8)
        while not self.notices('remind') and self.clock.now() - self.born < self.LIFE + 2:
            row = self.keep(sites)['Kept']
            self.clock.advance(1)
            self.assertEqual(row['state'], 'signedIn' if self.notices('remind') else row['state'])
        self.assertTrue(self.notices('remind'), 'told before it ended')
        self.assertEqual(row['state'], 'signedIn', 'while the session was still alive')
        self.assertEqual(len(self.notices('remind')), 1)


class SingleSignOn(KeepAliveCase):
    """An app session of 6 seconds that its login URL gives again while the identity provider's cookie lives."""

    def setUp(self):
        super().setUp()
        self.app = {'sid': None, 'exp': 0.0}
        app = self.app
        srv = self.srv

        def issue():
            app.update(sid=secrets.token_hex(4), exp=self.clock.now() + 6)
            return ('Set-Cookie', f'app={app["sid"]}; Path=/; Max-Age=3600')

        @srv.route('/sso/in')
        def sign_in(h):
            h.reply(200, '<title>in</title>', headers=[issue(), ('Set-Cookie', 'idp=1; Path=/; Max-Age=3600')])

        @srv.route('/login')
        def login(h):
            if h.req.cookies.get('idp') == '1':
                return h.redirect('/home', headers=[issue()])
            h.reply(200, LOGIN)

        srv.page('/home', '<title>home</title>')

        @srv.route('/sso/api')
        def api(h):
            ok = h.req.cookies.get('app') == app['sid'] and self.clock.now() < app['exp']
            h.reply(200 if ok else 401, '{}', 'application/json')

    def test_a_lapsed_session_is_recovered_through_the_login_url(self):
        sites = base.write_sites([self.site(probe='/sso/api')])
        self.sign_in(sites, '/sso/in')
        self.assertEqual(self.keep(sites, 0)['Kept']['strategy'], 'ping')
        for _ in range(2):
            self.clock.advance(7)  # the app session ends
            row = self.keep(sites, 0)['Kept']
            self.assertEqual((row['state'], row['strategy']), ('signedIn', 'sso'))
        self.assertEqual(self.notices('signed-out'), [], 'it never reached the person')

    def test_without_the_identity_providers_session_it_is_a_lapse(self):
        sites = base.write_sites([self.site(probe='/sso/api')])
        self.srv.page('/sso/app-only', '<title>in</title>', headers=[('Set-Cookie', 'app=x; Path=/; Max-Age=3600')])
        self.app.update(sid='x', exp=self.clock.now() + 6)
        self.sign_in(sites, '/sso/app-only')
        self.keep(sites, 0)
        self.clock.advance(7)
        self.assertEqual(self.keep(sites, 3)['Kept']['state'], 'signedOut')
        self.assertEqual(len(self.notices('signed-out')), 1)


class Notices(KeepAliveCase):
    def setUp(self):
        super().setUp()
        self.alive = True
        self.srv.route('/api/me')(lambda h: h.reply(200 if self.alive else 401, '{}', 'application/json'))

    def test_one_notice_per_lapse_and_recovery_clears_it(self):
        sites = base.write_sites([self.site('Canvas')])
        self.assertEqual(self.keep(sites, 0)['Canvas']['notified'], False)
        self.alive = False
        for _ in range(3):
            self.assertEqual(self.keep(sites, 3)['Canvas']['notified'], True)
        [notice] = self.notices('signed-out')
        self.assertEqual(notice[2], 'Canvas')
        self.assertIn('umbra sign-in Canvas', notice[3])
        self.alive = True
        self.assertEqual(self.keep(sites, 0)['Canvas']['notified'], False)
        self.assertEqual(len(self.notices('recovered')), 1)
        self.alive = False
        self.keep(sites, 3)
        self.assertEqual(len(self.notices('signed-out')), 2)

    def test_a_scheduled_run_checks_a_signed_out_site_hourly_not_every_ten_minutes(self):
        sites = base.write_sites([self.site('Canvas')])
        self.alive = False
        scheduled = {'XPC_SERVICE_NAME': 'com.randyren.umbra.keep-signed-in.' + self.profile}
        self.assertEqual(self.keep(sites, 3, scheduled)['Canvas']['state'], 'signedOut')
        asked = len(self.srv.requests('/api/me'))
        r = self.umbra('keep-signed-in', sites=sites, env=scheduled)
        self.assertExit(r, 3)
        self.assertIn('not due', r.err)
        self.assertEqual(len(self.srv.requests('/api/me')), asked, 'left alone')
        self.assertExit(self.umbra('keep-signed-in', sites=sites), 3)
        self.assertGreater(len(self.srv.requests('/api/me')), asked, 'a person asking checks at once')

    def test_keepalive_in_the_sites_file_overrides_the_choice(self):
        self.srv.page('/', '<title>app</title>')
        sites = base.write_sites([self.site('Canvas', keepAlive='render')])
        row = self.keep(sites, 0)['Canvas']
        self.assertEqual(row['strategy'], 'render')
        self.assertTrue(self.srv.requests('/'), 'the site itself was loaded')
        bad = base.write_sites([self.site('Canvas', keepAlive='sometimes')])
        self.assertExit(self.umbra('keep-signed-in', sites=bad), 78)


class AuthModelMatrix(KeepAliveCase):
    """Evidence matrix for the 7 modern web auth models against Umbra's current keep-signed-in."""

    def test_1_idle_timeout_cookie_survives_ping(self):
        state = {'sid': None, 'last': 0.0}

        @self.srv.route('/m1/in')
        def sign_in(h):
            state.update(sid=secrets.token_hex(4), last=self.clock.now())
            h.reply(200, '<title>in</title>', headers=[('Set-Cookie', f'sid={state["sid"]}; Path=/; Max-Age=3600')])

        @self.srv.route('/m1/api')
        def api(h):
            ok = state['sid'] and h.req.cookies.get('sid') == state['sid'] and self.clock.now() - state['last'] <= 7
            if ok:
                state['last'] = self.clock.now()
            h.reply(200 if ok else 401, '{}', 'application/json')

        sites = base.write_sites([self.site('M1Idle', probe='/m1/api')])
        self.sign_in(sites, '/m1/in')
        for _ in range(3):
            row = self.keep(sites, 0)['M1Idle']
            self.clock.advance(4)
        row = self.keep(sites, 0)['M1Idle']
        self.assertEqual((row['state'], row['strategy'], row['lapses']), ('signedIn', 'ping', 0))
        self.assertEqual(self.notices(), [])

    def test_2_session_only_cookie_survives_daemon_restart(self):
        sid = secrets.token_hex(4)
        self.srv.page('/m2/in', '<title>in</title>', headers=[('Set-Cookie', f'sess={sid}; Path=/')])

        @self.srv.route('/m2/api')
        def api(h):
            h.reply(200 if h.req.cookies.get('sess') == sid else 401, '{}', 'application/json')

        sites = base.write_sites([self.site('M2Session', cookie='sess', probe='/m2/api')])
        # Sign in inside a running daemon, stop it cleanly, then verify a fresh process stays signed in.
        self.assertExit(self.umbra('open', self.srv.url('/m2/in'), sites=sites), 0)
        self.umbra('stop', sites=sites)
        row = self.keep(sites, 0)['M2Session']
        self.assertEqual((row['state'], row['strategy'], row['lapses']), ('signedIn', 'ping', 0))
        self.assertEqual(self.notices(), [])
        sess_expiry = self.cookies().get('sess')
        self.assertNotEqual(sess_expiry, 'session')
        self.assertGreater(base.expiry(sess_expiry), datetime.datetime.now(datetime.timezone.utc))

    def test_3_rotating_refresh_token_under_concurrent_tab_and_keepalive(self):
        s = {'acc': None, 'exp': 0.0, 'rt': None, 'old': set(), 'revoked': False, 'reused': 0, 'refreshes': 0}
        app_html = '<title>app</title><script>setTimeout(() => fetch("/m3/refresh", {method: "POST"}), 150)</script>'
        self.srv.page('/', app_html)
        self.srv.page('/m3/app', app_html)

        @self.srv.route('/m3/in')
        def sign_in(h):
            s.update(acc=secrets.token_hex(4), exp=self.clock.now() + 4, rt=secrets.token_hex(4), revoked=False)
            h.reply(200, '<title>in</title>', headers=[
                ('Set-Cookie', f'acc={s["acc"]}; Path=/; Max-Age=3600'),
                ('Set-Cookie', f'rt={s["rt"]}; Path=/; Max-Age=3600'),
            ])

        @self.srv.route('/m3/api')
        def api(h):
            ok = not s['revoked'] and h.req.cookies.get('acc') == s['acc'] and self.clock.now() < s['exp']
            h.reply(200 if ok else 401, '{}', 'application/json')

        @self.srv.route('/m3/refresh')
        def refresh(h):
            token = h.req.cookies.get('rt')
            if s['revoked'] or token != s['rt']:
                if token in s['old']:
                    s['reused'] += 1
                    s['revoked'] = True
                return h.reply(401, '{}', 'application/json')
            s['old'].add(token)
            s.update(rt=secrets.token_hex(4), acc=secrets.token_hex(4), exp=self.clock.now() + 4)
            s['refreshes'] += 1
            time.sleep(1.0)
            h.reply(200, '{}', 'application/json', [
                ('Set-Cookie', f'acc={s["acc"]}; Path=/; Max-Age=3600'),
                ('Set-Cookie', f'rt={s["rt"]}; Path=/; Max-Age=3600'),
            ])

        sites = base.write_sites([self.site('M3Rotate', probe='/m3/api', keepAlive='render')])
        self.assertExit(self.umbra('open', self.srv.url('/m3/in'), '--tab', 'live', sites=sites), 0)
        self.assertEqual(self.keep(sites, 0)['M3Rotate']['state'], 'signedIn')
        self.clock.advance(5)
        # Concurrent live agent tab navigation + scheduled keep-signed-in in the same daemon.
        tab = base.spawn('open', self.srv.url('/m3/app'), '--tab', 'live', profile=self.profile, sites=sites)
        keep_proc = base.spawn('keep-signed-in', '--json', profile=self.profile, sites=sites)
        tab.communicate(timeout=40)
        keep_out, keep_err = keep_proc.communicate(timeout=40)
        self.umbra('stop', sites=sites)
        self.assertEqual(s['reused'], 0, f'rotating refresh token reused and revoked (reused={s["reused"]}, refreshes={s["refreshes"]})')
        self.assertEqual(keep_proc.returncode, 0, f'keep-signed-in failed: {keep_err}')

    def test_4_spa_localstorage_token_refresh_and_demotion(self):
        # SPA stores its session token only in localStorage (no persistent HTTP cookies set).
        # expiryMark() sees 0 before and 0 after Refresh, so moved stays False and 2 lapses demote it to remind.
        self.srv.page('/m4/in', '<title>in</title><script>localStorage.setItem("tok", "t1"); localStorage.setItem("exp", "100");</script>')
        self.srv.page('/m4/app', '''<title>spa</title><script>
            if (localStorage.getItem("tok")) {
                localStorage.setItem("tok", "t" + (parseInt(localStorage.getItem("exp") || "0", 10) + 10));
                localStorage.setItem("exp", String(parseInt(localStorage.getItem("exp") || "0", 10) + 10));
            }
        </script>''')
        probe_script = 'return Boolean(localStorage.getItem("tok"));'
        sites = base.write_sites([self.site('M4SPA', login=self.srv.url('/m4/app'), probe=None, probeScript=probe_script, keepAlive='render')])
        self.assertExit(self.umbra('open', self.srv.url('/m4/in'), sites=sites), 0)
        self.umbra('stop', sites=sites)
        row = self.keep(sites, 0)['M4SPA']
        self.assertEqual(row['state'], 'signedIn')
        first_mem = json.loads((base.LOCKS / f'sessions-{self.profile}.json').read_text())['M4SPA']
        self.assertFalse(first_mem.get('moved'), 'first baseline capture must not mark moved without prior hash')
        self.assertEqual(len(first_mem.get('storageHash') or ''), 64)
        row = self.keep(sites, 0)['M4SPA']
        self.assertEqual(row['state'], 'signedIn')
        second_mem = json.loads((base.LOCKS / f'sessions-{self.profile}.json').read_text())['M4SPA']
        self.assertTrue(second_mem.get('moved'), f'expiryMark missed localStorage renewal: moved={second_mem.get("moved")}')
        self.assertNotEqual(second_mem.get('storageHash'), first_mem.get('storageHash'))

    def test_5_separate_origin_idp_session_cookie_and_silent_sso(self):
        # RP is on 127.0.0.1; IdP is on localhost (separate loopback origin/domain).
        # IdP issues a session-only cookie; Umbra must learn 'localhost' in idpDomains and keep its cookie across restart.
        idp = Server()
        try:
            app_sid = {'val': None}

            def issue_app():
                app_sid['val'] = secrets.token_hex(4)
                return ('Set-Cookie', f'app={app_sid["val"]}; Path=/; Max-Age=60')

            idp.page('/idp/in', '<title>idp in</title>', headers=[('Set-Cookie', 'idp_sess=alive; Path=/')])

            @idp.route('/idp/auth')
            def idp_auth(h):
                if h.req.cookies.get('idp_sess') == 'alive':
                    return h.redirect(self.srv.url('/m5/callback?code=ok'))
                h.reply(200, LOGIN)

            @self.srv.route('/m5/login')
            def rp_login(h):
                h.redirect(idp.url('/idp/auth', host='localhost'))

            @self.srv.route('/m5/callback')
            def rp_cb(h):
                h.reply(200, '<title>home</title>', headers=[issue_app()])

            @self.srv.route('/m5/api')
            def rp_api(h):
                h.reply(200 if h.req.cookies.get('app') == app_sid['val'] else 401, '{}', 'application/json')

            sites = base.write_sites([self.site('M5SSO', login=self.srv.url('/m5/login'), probe='/m5/api')])
            self.assertExit(self.umbra('open', idp.url('/idp/in', host='localhost'), sites=sites), 0)
            self.assertExit(self.umbra('open', self.srv.url('/m5/login'), sites=sites), 0)
            self.umbra('stop', sites=sites)
            app_sid['val'] = 'expired'
            row = self.keep(sites, 0)['M5SSO']
            self.assertEqual((row['state'], row['strategy'], row['idpDomains']), ('signedIn', 'sso', ['localhost']))
            self.assertEqual(self.notices('signed-out'), [])
        finally:
            idp.close()

    def test_6_mfa_wall_classification_and_single_notice(self):
        # App redirects to /mfa?reason=interaction_required instead of /login.
        # Current code reports generic signedOut without classifying interaction_required / MFA.
        self.srv.page('/mfa', '<title>Verify identity</title><form><input name=otp></form>')

        @self.srv.route('/m6/api')
        def api(h):
            h.redirect('/mfa')

        sites = base.write_sites([self.site('M6MFA', probe='/m6/api')])
        row = self.keep(sites, 3)['M6MFA']
        self.assertEqual(row['state'], 'signedOut')
        self.assertEqual(row['reason'], 'interaction_required')
        self.assertEqual(len(self.notices('signed-out')), 1)

    def test_7_transient_503_does_not_lapse_or_notify(self):
        status = {'code': 200}

        @self.srv.route('/m7/api')
        def api(h):
            h.reply(status['code'], '{}', 'application/json')

        sites = base.write_sites([self.site('M7Flaky', probe='/m7/api')])
        first = self.keep(sites, 0)['M7Flaky']
        self.assertEqual(first['state'], 'signedIn')
        status['code'] = 503
        self.clock.advance(2)
        second = self.keep(sites, 4)['M7Flaky']
        self.assertEqual(second['state'], 'unknown')
        self.assertEqual(second['lastKnownState'], 'signedIn')
        self.assertEqual(second['reason'], 'server_error')
        self.assertEqual(second['lastContact'], first['lastContact'])
        self.assertEqual(self.notices('signed-out'), [])


class LostSessions(KeepAliveCase):
    """Ways a kept site was reported wrongly or lost while its session, or its identity provider's, was still good."""

    def memory(self, name='Kept'):
        return json.loads((base.LOCKS / f'sessions-{self.profile}.json').read_text())[name]

    def app_page(self, signed_out):
        """An app saved by its own address, as a mail app is: signed in, it stays there."""
        self.srv.page('/set', '<title>in</title>', headers=[('Set-Cookie', 'sess=on; Path=/; Max-Age=3600')])
        self.srv.route('/mail/u/0')(lambda h: h.reply(200, '<title>Inbox</title><p>3 messages</p><a href="/out" hidden>Sign out</a>')
                                    if h.req.cookies.get('sess') == 'on' else signed_out(h))
        return base.write_sites([self.site(login=self.srv.url('/mail/u/0'), probe=None)])

    def test_an_app_saved_by_its_own_address_reads_signed_in(self):
        self.srv.page('/accounts/login', LOGIN)
        sites = self.app_page(lambda h: h.redirect('/accounts/login'))
        self.assertEqual(self.keep(sites, 3)['Kept']['state'], 'signedOut')
        self.sign_in(sites, '/set')
        self.assertEqual(self.keep(sites, 0)['Kept']['state'], 'signedIn')

    def test_an_app_address_that_offers_a_way_in_reads_signed_out(self):
        for page in ['<p>Welcome</p><a href="/x">Sign in</a>', '<p>Welcome</p><input name=username>', '<p>Welcome</p><input type=email>', '']:
            with self.subTest(page):
                sites = self.app_page(lambda h, page=page: h.reply(200, '<title>Mail</title>' + page))
                self.assertEqual(self.keep(sites, 3)['Kept']['state'], 'signedOut')

    def test_an_oauth_code_challenge_is_not_an_mfa_wall(self):
        app = {'sid': None}
        self.srv.page('/in', '<title>in</title>', headers=[('Set-Cookie', 'app=first; Path=/; Max-Age=3600'), ('Set-Cookie', 'idp=1; Path=/; Max-Age=3600')])
        self.srv.page('/oauth/authorize', LOGIN)
        self.srv.page('/home', '<title>home</title>')
        self.srv.route('/login')(lambda h: h.redirect('/home', headers=[('Set-Cookie', f'app={app["sid"]}; Path=/; Max-Age=3600')])
                                 if h.req.cookies.get('idp') == '1' else h.reply(200, LOGIN))
        self.srv.route('/api/me')(lambda h: h.reply(200, '{}', 'application/json') if h.req.cookies.get('app') == app['sid']
                                  else h.redirect('/oauth/authorize?code_challenge=abc&code_challenge_method=S256'))
        sites = base.write_sites([self.site()])
        app['sid'] = 'first'
        self.sign_in(sites, '/in')
        self.keep(sites, 0)
        app['sid'] = 'second'  # the app's session ends; the identity provider's has not
        row = self.keep(sites, 0)['Kept']
        self.assertEqual((row['state'], row['strategy']), ('signedIn', 'sso'))
        self.assertEqual(self.notices('signed-out'), [])

    def test_an_identity_provider_met_during_a_visit_is_remembered_and_brings_the_site_back(self):
        idp = Server()
        try:
            alive = {'idp': False, 'app': True}
            idp.route('/auth')(lambda h: h.redirect(self.srv.url('/callback')) if alive['idp'] else h.reply(200, LOGIN))
            self.srv.route('/login')(lambda h: h.redirect(idp.url('/auth', host='localhost')))

            @self.srv.route('/callback')
            def callback(h):
                alive['app'] = True
                h.reply(200, '<title>home</title>')

            self.srv.route('/api/me')(lambda h: h.reply(200 if alive['app'] else 401, '{}', 'application/json'))
            sites = base.write_sites([self.site()])
            self.keep(sites, 0)
            alive['app'] = False
            self.assertEqual(self.keep(sites, 3)['Kept']['idpDomains'], ['localhost'])
            self.assertEqual(self.memory()['idpDomains'], ['localhost'], 'the visit that met it kept it')
            alive['idp'] = True  # signed in to the provider again, for another site
            self.assertEqual(self.keep(sites, 0)['Kept']['state'], 'signedIn')
        finally:
            idp.close()

    def test_a_page_with_an_endless_request_does_not_use_up_the_visit(self):
        gone = threading.Event()
        self.addCleanup(gone.set)
        page = '<title>app</title><script>fetch("/stream")</script>'
        self.srv.page('/', page)
        self.srv.page('/login', page + LOGIN)
        self.srv.route('/stream')(lambda h: gone.wait(150))
        alive = {'on': True}
        self.srv.route('/api/me')(lambda h: h.reply(200 if alive['on'] else 401, '{}', 'application/json'))
        sites = base.write_sites([self.site()])
        self.keep(sites, 0)
        alive['on'] = False
        self.assertEqual(self.keep(sites, 3)['Kept']['state'], 'signedOut', 'settled, not "no answer in 110 seconds"')

    def test_a_visit_as_the_network_comes_back_waits_for_it(self):
        self.srv.route('/api/me')(lambda h: h.reply(200, '{}', 'application/json'))
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        sites = base.write_sites([self.site(login=f'http://127.0.0.1:{port}/login')])
        run = base.spawn('keep-signed-in', profile=self.profile, sites=sites)
        time.sleep(3)
        back = Local(('127.0.0.1', port), Fine)
        threading.Thread(target=back.serve_forever, daemon=True).start()
        try:
            out, err = run.communicate(timeout=60)
            self.assertEqual(run.returncode, 0, out + err)
        finally:
            back.shutdown()
            back.server_close()

    def test_the_mac_is_held_awake_for_a_visit_and_no_longer(self):
        started = threading.Event()

        @self.srv.route('/api/me')
        def slow(h):
            started.set()
            time.sleep(4)
            h.reply(200, '{}', 'application/json')

        held = lambda: [line for line in subprocess.run(['pmset', '-g', 'assertions'], capture_output=True, text=True, timeout=20).stdout.splitlines()
                        if f'Umbra keep-signed-in {self.profile}' in line]
        run = base.spawn('keep-signed-in', profile=self.profile, sites=base.write_sites([self.site()]))
        self.assertTrue(started.wait(30))
        during = held()
        run.communicate(timeout=60)
        self.assertEqual(run.returncode, 0)
        self.assertTrue(during, 'nothing kept the Mac awake mid-visit')
        self.assertEqual(held(), [])

    def test_a_cookie_alone_does_not_say_signed_in_when_the_site_was_not_reached(self):
        self.srv.page('/set', '<title>in</title>', headers=[('Set-Cookie', 'sess=on; Path=/; Max-Age=3600')])
        self.srv.page('/', '<title>home</title>')
        sites = base.write_sites([self.site(probe=None, cookie='sess')])
        self.sign_in(sites, '/set')
        self.assertEqual(self.keep(sites, 0)['Kept']['state'], 'signedIn')
        self.srv.close()
        row = self.keep(sites, 4)['Kept']
        self.assertEqual((row['state'], row['lastKnownState']), ('unknown', 'signedIn'))
        self.assertEqual(self.notices(), [])
        self.srv = Server()  # for tearDown

    def test_a_cookie_left_behind_by_an_ended_session_reads_signed_out(self):
        self.srv.page('/set', '<title>in</title>', headers=[('Set-Cookie', 'sess=on; Path=/; Max-Age=3600')])
        self.srv.route('/')(lambda h: h.redirect('/login'))
        sites = base.write_sites([self.site(probe=None, cookie='sess')])
        self.sign_in(sites, '/set')
        self.assertEqual(self.keep(sites, 3)['Kept']['state'], 'signedOut')

    def test_a_cookie_site_whose_root_opens_its_saved_app_page_reads_signed_in(self):
        self.srv.page('/set', '<title>in</title>', headers=[('Set-Cookie', 'sess=on; Path=/; Max-Age=3600')])
        self.srv.route('/')(lambda h: h.redirect('/inbox'))
        self.srv.page('/inbox', '<title>Inbox</title>')
        sites = base.write_sites([self.site(login=self.srv.url('/inbox'), probe=None, cookie='sess')])
        self.sign_in(sites, '/set')
        self.assertEqual(self.keep(sites, 0)['Kept']['state'], 'signedIn')


class Fine(http.server.BaseHTTPRequestHandler):
    """Answers every request 200."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Length', '0')
        self.end_headers()


if __name__ == '__main__':
    unittest.main(testLoader=base.ShareLoader())
