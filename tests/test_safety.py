"""The safety rules that can be checks: a build inside a checkout never opens the owner's default
profile, and an agent's shell can't run make install. `umbra schema` touches no store, so these run
safely even against a build without the refusal.

    python3 tests/test_safety.py [-v]
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
UMBRA = os.environ.get('UMBRA') or str(REPO / 'build/Umbra.app/Contents/MacOS/umbra')
AGENT = ('QWEN_LANE_ROOT', 'CLAUDECODE', 'AI_AGENT')
OWNER = {k: v for k, v in os.environ.items() if k not in ('UMBRA_PROFILE', 'UMBRA_CHECK') + AGENT}


def schema(binary, **env):
    return subprocess.run([binary, 'schema'], env={**OWNER, **env}, capture_output=True, text=True, timeout=60)


class DefaultProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='umbra-safety-'))
        app = Path(UMBRA).parents[2]
        subprocess.run(['ditto', str(app), str(cls.tmp / 'Umbra.app')], check=True)
        cls.copy = str(cls.tmp / 'Umbra.app/Contents/MacOS/umbra')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_a_checkout_build_refuses_without_a_profile(self):
        run = schema(UMBRA)
        self.assertEqual(run.returncode, 1, run.stdout[:200])
        self.assertIn('UMBRA_PROFILE', run.stderr)
        self.assertEqual(run.stdout, '')

    def test_a_checkout_build_runs_with_a_profile(self):
        run = schema(UMBRA, UMBRA_PROFILE='test-safety-schema')
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_an_installed_copy_keeps_the_default_profile(self):
        run = schema(self.copy)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_check_mode_needs_a_profile_anywhere(self):
        run = schema(self.copy, UMBRA_CHECK='1')
        self.assertEqual(run.returncode, 1, run.stdout[:200])
        self.assertIn('UMBRA_PROFILE', run.stderr)


class InstallTests(unittest.TestCase):
    def install(self, **env):
        # -n prints the recipe without running it, so a Makefile without the refusal installs nothing.
        tmp = tempfile.mkdtemp(prefix='umbra-safety-install-')
        try:
            return subprocess.run(['make', '-n', 'install', f'APPDIR={tmp}/apps', f'BINDIR={tmp}/bin'], cwd=REPO,
                                  env={**OWNER, **env}, capture_output=True, text=True, timeout=60)
        finally:
            shutil.rmtree(tmp)

    def test_an_agent_shell_cannot_install(self):
        for var in AGENT:
            run = self.install(**{var: '1'})
            self.assertNotEqual(run.returncode, 0, var)
            self.assertIn('make build', run.stderr, var)

    def test_the_owner_can(self):
        run = self.install()
        self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == '__main__':
    unittest.main()
