"""No test reaches GitHub (tests/offline.py): the gh on PATH refuses, the real one has no login, and every
suite that loads a script calling gh says so first."""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import offline

offline.engage()
TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / 'scripts'


class OfflineTests(unittest.TestCase):
    def test_the_gh_a_test_finds_refuses(self):
        r = subprocess.run(['gh', 'api', 'user'], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (97, ''))
        self.assertIn('tests never do', r.stderr)

    def test_the_real_gh_by_its_full_path_has_no_login(self):
        path = ':'.join(p for p in offline.os.environ['PATH'].split(':') if Path(p) != offline.FAKE)
        real = shutil.which('gh', path=path)
        if not real:
            self.skipTest('no real gh here')
        # Its words differ by place (on a CI runner it asks for GH_TOKEN); its exit code says whether it has a login.
        status = subprocess.run([real, 'auth', 'status'], capture_output=True, text=True, timeout=30)
        self.assertNotEqual(status.returncode, 0, status.stdout + status.stderr)
        r = subprocess.run([real, 'api', 'user'], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode != 0, r.stdout), (True, ''))

    def test_every_suite_that_loads_a_script_calling_gh_engages_offline_first(self):
        # Calls gh itself, or through scripts/ghread.py, which land.py, trust.py and contracts.py read with.
        calls_gh = {p.name for p in SCRIPTS.glob('*.py') if re.search(r"""\[?['"]gh['"],|'ghread\.py'""", p.read_text())}
        self.assertTrue({'land.py', 'trust.py', 'contracts.py', 'tested.py', 'ci_time.py'} <= calls_gh, calls_gh)
        for suite in TESTS.glob('*.py'):
            text = suite.read_text()
            # Loads: runs the script in this process (exec_module). A suite that only names it, as
            # test_merge_guard's hook cases do, runs no gh.
            if 'exec_module(' in text and (loads := sorted(n for n in calls_gh if f'scripts/{n}' in text or f"'{n}'" in text)):
                engaged, load = text.find('offline.engage()'), text.find('exec_module(')
                self.assertTrue(0 <= engaged < load, f'{suite.name} loads {", ".join(loads)} without offline.engage() first')


if __name__ == '__main__':
    unittest.main()
