#!/usr/bin/env python3
"""`umbra update` and the update notices, against releases served on 127.0.0.1.

Each test installs a copy of the build in a scratch folder and updates that copy, never the
installed app; the release is the same build re-signed as version 9.9.9."""
import hashlib
import json
import plistlib
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_umbra as base
from server import Server
from test_daemon import daemon_pids, press, texts, wait_for

BUILD = Path(base.UMBRA).resolve().parent.parent.parent  # build/Umbra.app
NEXT = '9.9.9'


def version(app):
    return plistlib.loads((app / 'Contents/Info.plist').read_bytes())['CFBundleShortVersionString']


def release_zip(folder, as_version=NEXT):
    """The build as a release (9.9.9 unless told): Info.plist changed, signed again as make does, zipped as make release does."""
    app = folder / 'Umbra.app'
    shutil.copytree(BUILD, app, symlinks=True)
    info = app / 'Contents/Info.plist'
    plist = plistlib.loads(info.read_bytes())
    plist['CFBundleShortVersionString'] = as_version
    info.write_bytes(plistlib.dumps(plist))
    subprocess.run(['codesign', '--force', '--sign', '-', '--identifier', 'com.randyren.umbra', str(app)], check=True, capture_output=True)
    zip = folder / f'Umbra-{as_version}.zip'
    subprocess.run(['ditto', '-c', '-k', '--norsrc', '--noextattr', '--keepParent', str(app), str(zip)], check=True)
    return zip.read_bytes()


class UpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.zip = release_zip(Path(base.tempfile.mkdtemp(dir=base.TMP)))
        cls.srv = srv = Server()
        cls.sha = hashlib.sha256(cls.zip).hexdigest()
        srv.route('/latest')(lambda h: h.reply(200, json.dumps({'tag_name': f'v{NEXT}', 'assets': [
            {'name': f'Umbra-{NEXT}.zip', 'browser_download_url': srv.url('/zip')},
            {'name': f'Umbra-{NEXT}.zip.sha256', 'browser_download_url': srv.url('/sha')}]}), 'application/json'))
        srv.route('/zip')(lambda h: h.reply(200, cls.zip, 'application/zip'))
        srv.route('/sha')(lambda h: h.reply(200, f'{cls.sha}  Umbra-{NEXT}.zip\n', 'text/plain'))
        srv.page('/bad-sha', f'{"0" * 64}  Umbra-{NEXT}.zip\n', ctype='text/plain')
        srv.route('/latest-bad')(lambda h: h.reply(200, json.dumps({'tag_name': f'v{NEXT}', 'assets': [
            {'name': f'Umbra-{NEXT}.zip', 'browser_download_url': srv.url('/zip')},
            {'name': f'Umbra-{NEXT}.zip.sha256', 'browser_download_url': srv.url('/bad-sha')}]}), 'application/json'))
        this = version(BUILD)
        srv.route('/latest-same')(lambda h: h.reply(200, json.dumps({'tag_name': f'v{this}', 'assets': [
            {'name': f'Umbra-{this}.zip', 'browser_download_url': srv.url('/zip')},
            {'name': f'Umbra-{this}.zip.sha256', 'browser_download_url': srv.url('/sha')}]}), 'application/json'))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        self.profile = base.new_profile()
        self.tmp = Path(base.tempfile.mkdtemp(dir=base.TMP))
        self.app = self.tmp / 'Applications/Umbra.app'
        shutil.copytree(BUILD, self.app, symlinks=True)
        # People run the link install.sh and make install leave in ~/.local/bin, so the tests do too.
        self.bin = self.tmp / 'bin/umbra'
        self.bin.parent.mkdir()
        self.bin.symlink_to(self.app / 'Contents/MacOS/umbra')
        self.state = self.tmp / 'updates.json'
        self.env = {'UMBRA_UPDATES': self.srv.url('/latest'), 'UMBRA_UPDATES_STATE': str(self.state)}

    def tearDown(self):
        base.umbra('stop', profile=self.profile, binary=str(self.app / 'Contents/MacOS/umbra'))

    def umbra(self, *args, env=None, **kwargs):
        return base.umbra(*args, profile=self.profile, binary=str(self.bin),
                          env={**self.env, **(env or {})}, **kwargs)

    def daemon_running(self):
        return self.umbra('status').out.decode().startswith('no daemon') is False

    def test_check_says_a_newer_release_exists_and_changes_nothing(self):
        r = self.umbra('update', '--check')
        self.assertEqual((r.code, r.out.decode()), (0, f'Umbra {NEXT} is available (this is {version(BUILD)}): run umbra update\n'), r.err)
        self.assertEqual(version(self.app), version(BUILD))
        self.assertEqual(json.loads(self.state.read_text())['latest'], NEXT)

    def test_agents_hear_of_it_over_mcp_and_once_a_day_on_stderr(self):
        self.state.write_text(json.dumps({'latest': NEXT, 'checked': time.time()}))
        first, second = self.umbra('status'), self.umbra('status')
        self.assertIn(f'Umbra {NEXT} is available (this is {version(BUILD)})', first.err)
        self.assertNotIn('available', second.err)
        init = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                           'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}}})
        r = self.umbra('mcp', input=init + '\n', timeout=20)
        reply = json.loads(r.out.decode().splitlines()[0])
        self.assertIn(f'Umbra {NEXT} is available', reply['result']['instructions'])
        self.assertIn('umbra update', reply['result']['instructions'])

    @unittest.skipUnless(base.window_server(), 'no window server (not in an Aqua session): skipping the sign-in window')
    def test_opening_the_accounts_window_asks_again_after_an_hour(self):
        # The daemon asks once a day; a person opening the window gets an answer at most an hour old.
        for age, asks in [(600, False), (7200, True)]:
            with self.subTest(age=age):
                self.state.write_text(json.dumps({'latest': version(BUILD), 'checked': time.time() - age}))
                asked = len(self.srv.requests('/latest'))
                r = self.umbra('sign-in', sites=base.write_sites([]))  # opens the window, empty, and returns
                self.assertEqual(r.code, 0, r.err)
                if asks:
                    self.srv.wait_for('/latest', count=asked + 1, timeout=10)
                    deadline = time.monotonic() + 5
                    while json.loads(self.state.read_text())['latest'] != NEXT and time.monotonic() < deadline:
                        time.sleep(0.1)
                    self.assertEqual(json.loads(self.state.read_text())['latest'], NEXT)  # so the banner shows
                else:
                    time.sleep(1.5)
                    self.assertEqual(len(self.srv.requests('/latest')), asked)
                self.umbra('stop')

    @unittest.skipUnless(base.window_server(), 'no window server (not in an Aqua session): skipping the sign-in window')
    def test_check_for_updates_in_the_accounts_window_asks_now(self):
        # Asked a minute ago, so opening the window doesn't ask; Settings' button asks anyway.
        for route, after in [('/latest-same', ('AXStaticText', f'Umbra {version(BUILD)} is up to date')),
                             ('/latest', ('AXStaticText', f'Umbra {NEXT} is available'))]:
            with self.subTest(route=route):
                self.state.write_text(json.dumps({'latest': version(BUILD), 'checked': time.time() - 60}))
                env = {'UMBRA_UPDATES': self.srv.url(route)}
                self.assertEqual(self.umbra('sign-in', sites=base.write_sites([]), env=env).code, 0)
                [pid] = daemon_pids(self.profile)
                if texts(pid) is None:
                    self.skipTest('native controls need Accessibility permission')
                self.assertTrue(wait_for(lambda: ('AXButton', 'Settings') in texts(pid), 10), texts(pid))
                self.assertNotIn(('AXButton', 'Check for Updates'), texts(pid))  # on the Settings page, not Home
                self.assertTrue(press(pid, 'Settings'))
                self.assertTrue(wait_for(lambda: ('AXButton', 'Check for Updates') in texts(pid), 10), texts(pid))
                asked = len(self.srv.requests(route))
                self.assertTrue(press(pid, 'Check for Updates'))
                self.srv.wait_for(route, count=asked + 1, timeout=10)
                self.assertTrue(wait_for(lambda: after in texts(pid), 10), texts(pid))
                self.umbra('stop')

    def test_updates_off_says_nothing_and_installs_nothing(self):
        self.state.write_text(json.dumps({'latest': NEXT, 'checked': time.time()}))
        off, asked = {'UMBRA_UPDATES': 'off'}, len(self.srv.requests('/latest'))
        self.assertNotIn('available', self.umbra('status', env=off).err)
        r = self.umbra('update', env=off)
        self.assertEqual(r.code, 1)
        self.assertIn('UMBRA_UPDATES=off', r.err)
        self.assertEqual(len(self.srv.requests('/latest')), asked)

    def test_a_source_build_never_replaces_itself(self):
        env = {k: v for k, v in base.environment(self.profile, None).items() if k != 'UMBRA_UPDATES'}
        env['UMBRA_UPDATES_STATE'] = str(self.state)
        proc = subprocess.run([str(self.bin), 'update'], env=env, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 1)
        self.assertIn('git pull && make install', proc.stderr.decode())
        self.assertEqual(version(self.app), version(BUILD))

    def test_a_download_that_fails_its_sha256_changes_nothing(self):
        r = self.umbra('update', env={'UMBRA_UPDATES': self.srv.url('/latest-bad')})
        self.assertEqual(r.code, 4, r.err)
        self.assertIn('sha256', r.err)
        self.assertEqual(version(self.app), version(BUILD))
        self.assertFalse((self.app.parent / 'Umbra.app.new').exists() or (self.app.parent / 'Umbra.app.old').exists())

    def test_update_swaps_the_app_in_place_and_stops_its_daemon(self):
        self.assertEqual(self.umbra('tabs').code, 0)  # starts this copy's daemon
        self.assertTrue(self.daemon_running())
        r = self.umbra('update', timeout=120)
        self.assertEqual((r.code, r.out.decode()), (0, f'Updated Umbra {version(BUILD)} → {NEXT}\n'), r.err)
        self.assertEqual(version(self.app), NEXT)
        self.assertEqual(self.umbra('--version').out.decode(), f'umbra {NEXT}\n')
        self.assertEqual(subprocess.run(['codesign', '--verify', '--strict', str(self.app)]).returncode, 0)
        self.assertEqual(sorted(p.name for p in self.app.parent.iterdir()), ['Umbra.app'])
        self.assertFalse(self.daemon_running())
        r = self.umbra('update')
        self.assertEqual((r.code, r.out.decode()), (0, f'Umbra {NEXT} is up to date\n'), r.err)

    def test_auto_never_installs_a_staged_app_that_changed_after_its_check(self):
        staged = self.tmp / 'staged/Umbra.app'
        shutil.copytree(self.app, staged, symlinks=True)
        info = staged / 'Contents/Info.plist'
        plist = plistlib.loads(info.read_bytes())
        plist['CFBundleShortVersionString'] = NEXT
        info.write_bytes(plistlib.dumps(plist))  # the signature no longer covers it
        self.state.write_text(json.dumps({'auto': True, 'latest': NEXT, 'checked': time.time(),
                                          'staged': NEXT, 'stagedApp': str(staged)}))
        self.assertEqual(self.umbra('tabs', env={'UMBRA_IDLE': '3'}).code, 0)
        deadline = time.monotonic() + 40
        while self.daemon_running() and time.monotonic() < deadline:
            time.sleep(0.5)
        self.assertFalse(self.daemon_running())
        self.assertEqual(version(self.app), version(BUILD))
        self.assertEqual(subprocess.run(['codesign', '--verify', '--strict', str(self.app)]).returncode, 0)

    def test_auto_installs_once_the_daemon_is_idle(self):
        self.state.write_text(json.dumps({'latest': NEXT, 'checked': time.time()}))  # turning auto on asks again anyway
        r = self.umbra('update', '--auto', 'on')
        self.assertEqual(r.code, 0, r.err)
        self.assertIs(json.loads(self.state.read_text())['auto'], True)
        self.assertEqual(self.umbra('tabs', env={'UMBRA_IDLE': '3'}).code, 0)  # the daemon checks, then gets 9.9.9 ready
        deadline = time.monotonic() + 60
        while version(self.app) != NEXT and time.monotonic() < deadline:
            time.sleep(0.5)
        self.assertEqual(version(self.app), NEXT)
        self.assertEqual(subprocess.run(['codesign', '--verify', '--strict', str(self.app)]).returncode, 0)
        self.assertEqual(self.umbra('update', '--auto', 'off').code, 0)
        self.assertIs(json.loads(self.state.read_text())['auto'], False)


if __name__ == '__main__':
    base.main()
