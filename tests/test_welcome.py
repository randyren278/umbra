"""The welcome: shown once per version when a person opens Umbra's window (first-launch copy with no
marker, update copy after an older one), never for agents, the CLI, sign-in requests or a throwaway
profile, and remembered in an owner-only marker once it fades. Under UMBRA_UNSEEN a test opts in with
UMBRA_WELCOME=1; the welcome is then invisible and ends by itself after its reveal."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'bench'))
from bench import DOWNLOADS, SUPPORT, store_dir  # noqa: E402

BINARY = os.environ.get('UMBRA') or str(REPO / 'build/Umbra.app/Contents/MacOS/umbra')


class WelcomeTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix='umbra-welcome-'))
        (self.dir / 'sites.json').write_text('[]')
        self.marker = self.dir / 'welcomed'
        self.profile = 'welcome-' + uuid.uuid4().hex[:8]
        self.env = {**os.environ, 'UMBRA_PROFILE': self.profile, 'UMBRA_IDLE': '60', 'UMBRA_UNSEEN': '1', 'UMBRA_WELCOME': '1',
                    'UMBRA_AGENTS': str(self.dir / 'agents'), 'UMBRA_SITES': str(self.dir / 'sites.json'), 'UMBRA_UPDATES': 'off',
                    'UMBRA_WELCOME_FILE': str(self.marker)}
        self.version = subprocess.check_output([BINARY, '--version'], env=self.env, text=True).split()[-1]

    def tearDown(self):
        subprocess.run([BINARY, 'stop'], env=self.env, capture_output=True)
        for _ in range(3):
            shutil.rmtree(store_dir(self.profile), ignore_errors=True)
            for file in SUPPORT.glob(f'*-{self.profile}.*'):
                file.unlink(missing_ok=True)
            shutil.rmtree(DOWNLOADS / self.profile, ignore_errors=True)
            time.sleep(0.3)
        shutil.rmtree(self.dir, ignore_errors=True)

    def umbra(self, *args, env=None):
        done = subprocess.run([BINARY, *args, '--json'], env={**self.env, **(env or {})}, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def opened(self, env=None):
        """The person's window, as `umbra` with no command opens it; the welcome it brought, if any."""
        result = self.umbra(env=env)
        return result.get('result', result).get('welcome')

    def settled(self, seconds=5):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not self.marker.exists():
            time.sleep(0.2)

    def test_first_launch_then_never_again(self):
        self.assertEqual(self.opened(), 'first')
        self.assertFalse(self.marker.exists())
        self.assertIsNone(self.opened())  # a second open leaves the welcome on screen
        self.settled()
        self.assertEqual(self.marker.read_text().strip(), self.version)
        self.assertEqual(oct(self.marker.stat().st_mode & 0o777), '0o600')
        subprocess.run([BINARY, 'stop'], env=self.env, capture_output=True)
        self.assertIsNone(self.opened())

    def test_update_after_an_older_version(self):
        self.marker.write_text('0.0.1\n')
        self.assertEqual(self.opened(), 'update')
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and self.marker.read_text().strip() != self.version:
            time.sleep(0.2)
        self.assertEqual(self.marker.read_text().strip(), self.version)
        self.assertEqual(self.marker.stat().st_mode & 0o777, 0o600)

    def test_nothing_on_this_or_a_newer_version(self):
        for seen in (self.version, '999.0'):
            self.marker.write_text(seen + '\n')
            self.assertIsNone(self.opened())
            subprocess.run([BINARY, 'stop'], env=self.env, capture_output=True)

    def test_never_for_agents_the_cli_or_sign_in_requests(self):
        self.umbra('open', 'about:blank', '--tab', 'agent')  # a daemon an agent or the CLI started
        self.umbra('tabs')
        site = [{'name': 'Local', 'domain': '127.0.0.1', 'login': 'http://127.0.0.1:9/login'}]
        (self.dir / 'sites.json').write_text(json.dumps(site))
        subprocess.run([BINARY, 'sign-in', 'Local', '--timeout', '2'], env=self.env, capture_output=True, timeout=60)
        self.assertIsNone(self.umbra('sign-in').get('welcome'))
        time.sleep(3.5)
        self.assertFalse(self.marker.exists())

    def test_never_unless_asked_on_a_throwaway_profile_or_unseen(self):
        for opt in ('', '0'):  # the daemon reads it when it starts
            self.assertIsNone(self.opened(env={'UMBRA_WELCOME': opt}))
            subprocess.run([BINARY, 'stop'], env=self.env, capture_output=True)
        time.sleep(3.5)
        self.assertFalse(self.marker.exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
