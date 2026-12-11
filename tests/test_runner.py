"""tests/run.sh itself: a suite that fails is reported FAILED and fails the run, in every mode.
Runs a copy of run.sh in a scratch repo layout, so no real suite or build is involved.

    python3 tests/test_runner.py [-v]
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
OK = 'import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\nunittest.main()\n'
BAD = 'import unittest\nclass T(unittest.TestCase):\n    def test_bad(self): self.fail("expected")\nunittest.main()\n'


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / 'tests').mkdir()
        shutil.copy(HERE / 'run.sh', self.repo / 'tests' / 'run.sh')
        (self.repo / 'tests' / 'test_good.py').write_text(OK)
        (self.repo / 'tests' / 'test_bad.py').write_text(BAD)

    def run_sh(self, *args):
        # UMBRA names an existing file, so run.sh builds nothing.
        env = dict(os.environ, UMBRA=shutil.which('true'), UMBRA_SHARD='0/1')
        return subprocess.run(['zsh', str(self.repo / 'tests' / 'run.sh'), *args], env=env,
                              capture_output=True, text=True, timeout=120)

    def test_a_failing_suite_is_reported_failed_and_fails_the_run(self):
        r = self.run_sh('--only', 'test_good', 'test_bad')
        summary = r.stdout.split('== summary', 1)[-1]
        self.assertRegex(summary, r'test_bad\.py\s+FAILED')
        self.assertRegex(summary, r'test_good\.py\s+passed')
        self.assertNotEqual(r.returncode, 0, r.stdout[-2000:])

    def test_passing_suites_pass_the_run(self):
        r = self.run_sh('--only', 'test_good')
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])


if __name__ == '__main__':
    unittest.main()
