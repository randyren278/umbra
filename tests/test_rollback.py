#!/usr/bin/env python3
"""`umbra update --to VERSION`: installs that release, older ones included, so a bad release can be rolled
back; a plain `umbra update` still installs only a newer one. Releases are served on 127.0.0.1 and each test
updates a scratch copy of the build, never the installed app."""
import hashlib
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_umbra as base
from server import Server
from test_update import BUILD, release_zip, version

OLD = '0.0.1'


class RollbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.this = this = version(BUILD)
        cls.srv = srv = Server()
        folder = Path(base.tempfile.mkdtemp(dir=base.TMP))

        def release(v):
            return json.dumps({'tag_name': f'v{v}', 'assets': [
                {'name': f'Umbra-{v}.zip', 'browser_download_url': srv.url(f'/zip/{v}')},
                {'name': f'Umbra-{v}.zip.sha256', 'browser_download_url': srv.url(f'/sha/{v}')}]})
        for v in (OLD, this):
            data = release_zip(folder / v, v)
            sha = hashlib.sha256(data).hexdigest()
            srv.route(f'/zip/{v}')(lambda h, data=data: h.reply(200, data, 'application/zip'))
            srv.route(f'/sha/{v}')(lambda h, v=v, sha=sha: h.reply(200, f'{sha}  Umbra-{v}.zip\n', 'text/plain'))
            srv.route(f'/releases/tags/v{v}')(lambda h, v=v: h.reply(200, release(v), 'application/json'))
        # The latest release is older than this build, as after a release was withdrawn.
        srv.route('/releases/latest')(lambda h: h.reply(200, release(OLD), 'application/json'))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        self.profile = base.new_profile()
        self.tmp = Path(base.tempfile.mkdtemp(dir=base.TMP))
        self.app = self.tmp / 'scratch/Umbra.app'  # a copy, never the installed app
        shutil.copytree(BUILD, self.app, symlinks=True)
        self.state = self.tmp / 'updates.json'
        self.env = {'UMBRA_UPDATES': self.srv.url('/releases/latest'), 'UMBRA_UPDATES_STATE': str(self.state)}

    def tearDown(self):
        base.umbra('stop', profile=self.profile, binary=str(self.app / 'Contents/MacOS/umbra'))

    def umbra(self, *args, env=None, **kwargs):
        return base.umbra(*args, profile=self.profile, binary=str(self.app / 'Contents/MacOS/umbra'),
                          env={**self.env, **(env or {})}, **kwargs)

    def test_to_an_older_release_installs_it_and_to_the_newer_one_goes_back(self):
        r = self.umbra('update', '--to', OLD, timeout=120)
        self.assertEqual((r.code, r.out.decode()), (0, f'Installed Umbra {OLD} in place of {self.this}\n'), r.err)
        self.assertEqual(version(self.app), OLD)
        self.assertEqual(subprocess.run(['codesign', '--verify', '--strict', str(self.app)]).returncode, 0)
        self.assertEqual(sorted(p.name for p in self.app.parent.iterdir()), ['Umbra.app'])
        self.assertIsNone(json.loads(self.state.read_text() if self.state.exists() else '{}').get('latest'))  # it keeps the latest, not a chosen one
        r = self.umbra('update', '--to', self.this, timeout=120)
        self.assertEqual((r.code, r.out.decode()), (0, f'Installed Umbra {self.this} in place of {OLD}\n'), r.err)
        self.assertEqual(version(self.app), self.this)
        r = self.umbra('update', '--to', self.this)
        self.assertEqual((r.code, r.out.decode()), (0, f'Umbra {self.this} is already this one\n'), r.err)

    def test_a_plain_update_never_goes_back(self):
        r = self.umbra('update')
        self.assertEqual((r.code, r.out.decode()), (0, f'Umbra {self.this} is up to date\n'), r.err)
        self.assertEqual(version(self.app), self.this)

    def test_a_release_that_does_not_exist_is_refused_and_changes_nothing(self):
        r = self.umbra('update', '--to', '0.0.2')
        self.assertEqual(r.code, 4, r.err)
        self.assertIn('there is no Umbra release v0.0.2', r.err)
        self.assertIn('nothing was changed', r.err)
        for bad in ('latest', '0.7', 'v0.0.1'):
            r = self.umbra('update', '--to', bad)
            self.assertEqual(r.code, 64, (bad, r.err))
            self.assertIn('needs a release version such as 0.7.0', r.err)
        self.assertEqual(self.umbra('update', '--check', '--to', OLD).code, 64)
        self.assertEqual(version(self.app), self.this)

    def test_a_source_build_never_replaces_itself(self):
        env = {k: v for k, v in base.environment(self.profile, None).items() if k != 'UMBRA_UPDATES'}
        env['UMBRA_UPDATES_STATE'] = str(self.state)
        proc = subprocess.run([str(self.app / 'Contents/MacOS/umbra'), 'update', '--to', OLD], env=env, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 1)
        self.assertIn('git pull && make install', proc.stderr.decode())
        self.assertEqual(version(self.app), self.this)


if __name__ == '__main__':
    unittest.main()
