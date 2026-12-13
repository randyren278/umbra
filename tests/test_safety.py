"""The safety rules that can be checks: a build inside a checkout never opens the owner's default
profile, an agent's shell can't run make install, and no code drives AppleScript or the installed
umbra (scripts/lint.py --safety). `umbra schema` touches no store, so these run safely even against a
build without the refusal.

    python3 tests/test_safety.py [-v]
"""
import os
import shutil
import subprocess
import sys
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

    def test_the_ad_hoc_build_carries_no_entitlements(self):
        # The browser credential entitlement is restricted: only a build signed by Apple's browser program may hold it.
        run = subprocess.run(['codesign', '-d', '--entitlements', '-', '--xml', str(Path(UMBRA).parents[2])],
                             capture_output=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout, b'')

    def test_the_bundle_carries_no_fonts(self):
        # Text is SF Pro and data SF Mono, the system's own; a bundled font would drift from them.
        fonts = [p.name for p in Path(UMBRA).parents[2].rglob('*') if p.suffix.lower() in ('.ttf', '.otf', '.ttc', '.woff', '.woff2')]
        self.assertEqual(fonts, [])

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


class LintTests(unittest.TestCase):
    def lint(self, files):
        root = Path(tempfile.mkdtemp(prefix='umbra-safety-lint-'))
        self.addCleanup(shutil.rmtree, root)
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text)
        subprocess.run(['git', 'init', '-q', str(root)], check=True)
        subprocess.run(['git', '-C', str(root), 'add', '-A'], check=True)
        run = subprocess.run([sys.executable, str(REPO / 'scripts/lint.py'), '--safety', '--root', str(root)],
                             capture_output=True, text=True)
        return run.returncode, {tuple(l.split(': ')[:2]) for l in run.stdout.split('\n') if ': ' in l}

    def test_applescript_and_safari_automation_fail_anywhere_in_code(self):
        code, found = self.lint({
            'Sources/A.swift': 'let s = NSAppleScript(source: "x")\n',
            'scripts/b.sh': 'osascript -e "tell application \\"Finder\\""\n',
            'tests/c.py': "subprocess.run(['open', '-a', 'Safari', url])\n",
            'bench/d.mjs': "execFile('/usr/bin/osascript', [])\n",
        })
        self.assertEqual(code, 1)
        self.assertEqual(found, {('Sources/A.swift:1', 'apple-script'), ('scripts/b.sh:1', 'apple-script'),
                                 ('tests/c.py:1', 'apple-script'), ('bench/d.mjs:1', 'apple-script')})

    def test_tests_and_benchmarks_never_run_the_installed_umbra(self):
        code, found = self.lint({
            'tests/a.py': "UMBRA = str(Path.home() / '.local/bin/umbra')\n",
            'bench/b.py': "APP = '/Users/x/Applications/Umbra.app/Contents/MacOS/umbra'\n",
            'tests/ok.py': "UMBRA = str(REPO / 'build/Umbra.app/Contents/MacOS/umbra')\n",
        })
        self.assertEqual(code, 1)
        self.assertEqual(found, {('tests/a.py:1', 'installed-umbra'), ('bench/b.py:1', 'installed-umbra')})

    def test_prose_and_comments_may_name_them(self):
        code, found = self.lint({
            'README.md': 'Never use osascript or ~/.local/bin/umbra in tests.\n',
            'tests/a.py': '# never osascript\nx = 1\n',
        })
        self.assertEqual((code, found), (0, set()))

    def test_the_tree_passes(self):
        run = subprocess.run([sys.executable, str(REPO / 'scripts/lint.py'), '--safety'], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout)


if __name__ == '__main__':
    unittest.main()
