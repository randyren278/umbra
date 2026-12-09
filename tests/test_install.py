#!/usr/bin/env python3
"""install.sh on the machines people actually have, against a release served on 127.0.0.1.

Each test gets its own HOME and its own stand-in for /Applications (UMBRA_APPLICATIONS), so the
real ones are never touched. The release is the build signed again as 9.9.9; an "old" install is
the same app marked 0.3.9."""
import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_umbra as base  # noqa: E402
from server import Server  # noqa: E402

BUILD = Path(base.UMBRA).resolve().parent.parent.parent
INSTALL = Path(os.environ.get('UMBRA_INSTALL_SCRIPT') or base.REPO / 'install.sh')  # another version, to compare
NEW, OLD = '9.9.9', '0.3.9'
HELDOUT = os.environ.get('UMBRA_INSTALL_HELDOUT') == '1'


def marked(app, version):
    """The app at this path, marked as another version and signed again."""
    info = app / 'Contents/Info.plist'
    plist = plistlib.loads(info.read_bytes())
    plist['CFBundleShortVersionString'] = version
    info.write_bytes(plistlib.dumps(plist))
    subprocess.run(['codesign', '--force', '--sign', '-', '--identifier', 'com.randyren.umbra', str(app)], check=True, capture_output=True)
    return app


def version(app):
    return plistlib.loads((app / 'Contents/Info.plist').read_bytes())['CFBundleShortVersionString']


def git(*args, cwd):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args], cwd=cwd, check=True, capture_output=True)


class InstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = Path(base.tempfile.mkdtemp(dir=base.TMP))
        shutil.copytree(BUILD, work / 'Umbra.app', symlinks=True)
        marked(work / 'Umbra.app', NEW)
        subprocess.run(['ditto', '-c', '-k', '--norsrc', '--noextattr', '--keepParent', 'Umbra.app', f'Umbra-{NEW}.zip'], cwd=work, check=True)
        cls.zip = (work / f'Umbra-{NEW}.zip').read_bytes()
        cls.old = marked(Path(shutil.copytree(work / 'Umbra.app', work / 'old/Umbra.app', symlinks=True)), OLD)
        cls.srv = srv = Server()
        srv.route('/latest')(lambda h: h.reply(200, json.dumps({'tag_name': f'v{NEW}', 'assets': [
            {'name': f'Umbra-{NEW}.zip', 'browser_download_url': srv.url(f'/Umbra-{NEW}.zip')},
            {'name': f'Umbra-{NEW}.zip.sha256', 'browser_download_url': srv.url(f'/Umbra-{NEW}.zip.sha256')}]}), 'application/json'))
        srv.route(f'/Umbra-{NEW}.zip')(lambda h: h.reply(200, cls.zip, 'application/zip'))
        srv.page(f'/Umbra-{NEW}.zip.sha256', f'{hashlib.sha256(cls.zip).hexdigest()}  Umbra-{NEW}.zip\n', ctype='text/plain')

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        self.profile = base.new_profile()
        self.root = Path(base.tempfile.mkdtemp(dir=base.TMP))
        self.home = self.root / 'home'
        self.system = self.root / 'Applications'  # stands in for /Applications
        for path in [self.home / '.claude', self.home / '.local/bin', self.system]:
            path.mkdir(parents=True)
        self.bin = self.home / '.local/bin'
        self.daemons = []

    def tearDown(self):
        for pid in self.daemons:
            try:
                os.kill(pid, 15)
            except ProcessLookupError:
                pass
        base.stop_daemons([self.profile])

    def put_old(self, where):
        app = where / 'Umbra.app'
        app.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self.old, app, symlinks=True)
        return app

    def link_bin(self, app):
        (self.bin / 'umbra').symlink_to(app / 'Contents/MacOS/umbra')

    def clone(self, changed=False):
        """A clone of an Umbra checkout, as the old instructions had people make; changed=True is a developer's."""
        origin = self.root / 'origin'
        (origin / 'skill').mkdir(parents=True)
        (origin / 'skill/SKILL.md').write_text('---\nname: umbra\n---\nold skill\n')
        shutil.copy(base.REPO / 'Info.plist', origin / 'Info.plist')
        git('init', '-q', '-b', 'main', cwd=origin)
        git('add', '.', cwd=origin)
        git('commit', '-qm', 'old', cwd=origin)
        checkout = self.home / 'Developer/umbra'
        checkout.parent.mkdir(parents=True)
        git('clone', '-q', str(origin), str(checkout), cwd=self.root)
        if changed:
            (checkout / 'skill/SKILL.md').write_text('---\nname: umbra\n---\nwork in progress\n')
        return checkout

    def start_daemon(self, app, profile):
        env = {**base.environment(profile, None), 'UMBRA_UPDATES': 'off'}
        subprocess.run([str(app / 'Contents/MacOS/umbra'), 'tabs'], env=env, capture_output=True, timeout=30)
        out = subprocess.run(['/bin/ps', '-axo', 'pid=,command='], capture_output=True, text=True).stdout
        pids = [int(line.split()[0]) for line in out.splitlines() if line.strip().endswith('Contents/MacOS/umbra serve')
                and str(app.resolve()) in str(Path(line.split(None, 1)[1].rsplit(' ', 1)[0]).resolve())]
        pids = [pid for pid in pids if pid not in self.daemons]
        self.daemons += pids
        return pids

    def install(self, **extra):
        env = {'HOME': str(self.home), 'PATH': f'{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin', 'UMBRA_PROFILE': self.profile,
               'UMBRA_UPDATES': self.srv.url('/latest'), 'UMBRA_APPLICATIONS': str(self.system),
               'UMBRA_SITES': str(base.NO_SITES), 'UMBRA_AGENTS': str(base.AGENTS), 'UMBRA_IDLE': '60', **extra}
        proc = subprocess.run(['/bin/sh', str(INSTALL)], env=env, capture_output=True, text=True, timeout=120)
        return proc

    def apps(self):
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob('Umbra.app') if p.is_dir() and 'Contents' not in p.parts[:-1])

    def assertInstalled(self, app, proc):
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(version(app), NEW)
        self.assertEqual(os.path.realpath(self.bin / 'umbra'), str((app / 'Contents/MacOS/umbra').resolve()))

    # Development scenarios

    def test_a_fresh_mac_gets_umbra_in_its_own_applications(self):
        proc = self.install()
        self.assertInstalled(self.home / 'Applications/Umbra.app', proc)
        self.assertEqual(os.path.realpath(self.home / '.claude/skills/umbra'), str((self.home / 'Applications/Umbra.app/Contents/Resources/skill').resolve()))

    def test_an_install_in_applications_is_updated_where_it_is(self):
        app = self.put_old(self.system)
        self.link_bin(app)
        proc = self.install()
        self.assertInstalled(app, proc)
        self.assertEqual(self.apps(), ['Applications/Umbra.app'])

    def test_an_install_in_applications_without_a_link_is_found(self):
        app = self.put_old(self.system)
        proc = self.install()
        self.assertInstalled(app, proc)
        self.assertEqual(self.apps(), ['Applications/Umbra.app'])

    def test_with_two_installs_the_one_in_use_is_updated_and_the_other_named(self):
        used = self.put_old(self.home / 'Applications')
        other = self.put_old(self.system)
        self.link_bin(used)
        proc = self.install()
        self.assertInstalled(used, proc)
        self.assertEqual(version(other), OLD)
        self.assertIn(str(other), proc.stdout + proc.stderr)

    def test_skill_links_into_an_untouched_clone_move_to_the_app(self):
        checkout = self.clone()
        (self.home / '.claude/skills').mkdir()
        (self.home / '.claude/skills/umbra').symlink_to(checkout / 'skill')
        proc = self.install()
        app = self.home / 'Applications/Umbra.app'
        self.assertInstalled(app, proc)
        self.assertEqual(os.path.realpath(self.home / '.claude/skills/umbra'), str((app / 'Contents/Resources/skill').resolve()))

    def test_skill_links_into_a_checkout_being_worked_on_stay(self):
        checkout = self.clone(changed=True)
        (self.home / '.claude/skills').mkdir()
        (self.home / '.claude/skills/umbra').symlink_to(checkout / 'skill')
        proc = self.install()
        self.assertInstalled(self.home / 'Applications/Umbra.app', proc)
        self.assertEqual(os.path.realpath(self.home / '.claude/skills/umbra'), str((checkout / 'skill').resolve()))
        self.assertIn('changes', proc.stdout)

    def test_someone_elses_umbra_in_bin_is_left_alone(self):
        (self.bin / 'umbra').write_text('#!/bin/sh\n')
        proc = self.install()
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual((self.bin / 'umbra').read_text(), '#!/bin/sh\n')

    def test_an_up_to_date_install_downloads_nothing(self):
        app = self.put_old(self.system)
        marked(app, NEW)
        self.link_bin(app)
        before = len(self.srv.requests(f'/Umbra-{NEW}.zip'))
        proc = self.install()
        self.assertInstalled(app, proc)
        self.assertEqual(len(self.srv.requests(f'/Umbra-{NEW}.zip')), before)
        self.assertIn('up to date', proc.stdout)

    def test_every_profile_daemon_of_the_old_app_stops(self):
        app = self.put_old(self.home / 'Applications')
        self.link_bin(app)
        other = base.new_profile()
        pids = self.start_daemon(app, self.profile) + self.start_daemon(app, other)
        self.assertEqual(len(pids), 2)
        proc = self.install()
        self.assertInstalled(app, proc)
        time.sleep(1)
        alive = [pid for pid in pids if subprocess.run(['kill', '-0', str(pid)], capture_output=True).returncode == 0]
        self.assertEqual(alive, [])
        base.stop_daemons([other])

    # Held out: run once at the end (UMBRA_INSTALL_HELDOUT=1)

    @unittest.skipUnless(HELDOUT, 'held out')
    def test_heldout_the_reported_friend(self):
        app = self.put_old(self.system)
        self.link_bin(app)
        checkout = self.clone()
        for agent in ['.claude', '.codex']:
            (self.home / agent / 'skills').mkdir(parents=True, exist_ok=True)
            (self.home / agent / 'skills/umbra').symlink_to(checkout / 'skill')
        proc = self.install()
        self.assertInstalled(app, proc)
        self.assertEqual(self.apps(), ['Applications/Umbra.app'])
        for agent in ['.claude', '.codex']:
            self.assertEqual(os.path.realpath(self.home / agent / 'skills/umbra'), str((app / 'Contents/Resources/skill').resolve()))

    @unittest.skipUnless(HELDOUT, 'held out')
    def test_heldout_an_app_found_only_through_its_running_daemon(self):
        app = self.put_old(self.home / 'Desktop')
        self.start_daemon(app, self.profile)
        proc = self.install()
        self.assertInstalled(app, proc)
        self.assertEqual(self.apps(), ['home/Desktop/Umbra.app'])

    @unittest.skipUnless(HELDOUT, 'held out')
    def test_heldout_a_copied_skill_folder_is_kept_aside_and_linked(self):
        folder = self.home / '.claude/skills/umbra'
        folder.mkdir(parents=True)
        (folder / 'SKILL.md').write_text('---\nname: umbra\n---\nold copy\n')
        proc = self.install()
        app = self.home / 'Applications/Umbra.app'
        self.assertInstalled(app, proc)
        self.assertEqual(os.path.realpath(folder), str((app / 'Contents/Resources/skill').resolve()))
        kept = [p for p in folder.parent.iterdir() if p.name.startswith('umbra.') and (p / 'SKILL.md').exists()]
        self.assertEqual(len(kept), 1, list(folder.parent.iterdir()))


if __name__ == '__main__':
    base.main()
