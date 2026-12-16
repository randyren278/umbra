"""scripts/pick_suites.py: which suites a script-only pull request needs, and when the answer is ALL."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

import offline

offline.engage()

REAL = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('pick_suites', REAL / 'scripts/pick_suites.py')
select = importlib.util.module_from_spec(spec)
spec.loader.exec_module(select)


class SelectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.real_root = select.ROOT
        select.ROOT = self.root
        self.addCleanup(setattr, select, 'ROOT', self.real_root)

    def tree(self, files):
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def pick(self, *paths):
        return select.select(list(paths))

    def test_a_change_outside_scripts_and_tests_is_all(self):
        self.tree({'scripts/a.py': '', 'tests/test_a.py': 'import a\n'})
        for paths in (['Sources/A.swift'], ['scripts/a.py', 'Sources/A.swift'], ['.github/workflows/ci.yml'], ['tests/server.py'], []):
            self.assertEqual(select.select(paths), 'ALL', paths)

    def test_a_suite_naming_the_script_runs_and_the_others_do_not(self):
        self.tree({'scripts/a.py': '', 'tests/test_a.py': 'import a\n', 'tests/test_b.py': 'import b\n'})
        self.assertEqual(self.pick('scripts/a.py'), 'test_a')

    def test_a_suite_reaching_the_script_through_another_script_runs(self):
        self.tree({'scripts/a.py': '', 'scripts/b.py': 'import a\n', 'scripts/c.py': "run('b.py')\n",
                   'tests/test_c.py': "run('scripts/c.py')\n", 'tests/test_d.py': 'import d\n'})
        self.assertEqual(self.pick('scripts/a.py'), 'test_c')

    def test_a_script_calling_gh_adds_test_offline(self):
        self.tree({'scripts/a.py': "subprocess.run(['gh', 'api'])\n", 'tests/test_a.py': 'import a\n', 'tests/test_offline.py': ''})
        self.assertEqual(self.pick('scripts/a.py'), 'test_a\ntest_offline')

    def test_a_changed_suite_that_loads_a_script_adds_test_offline(self):
        self.tree({'tests/test_a.py': 'spec.loader.exec_module(a)\n', 'tests/test_offline.py': ''})
        self.assertEqual(self.pick('tests/test_a.py'), 'test_a\ntest_offline')

    def test_a_suite_that_drives_the_app_and_names_the_script_is_all(self):
        self.tree({'scripts/a.py': '', 'tests/test_a.py': 'import a\n', 'tests/test_app.py': "run('a.py')\nimport test_" "umbra\n"})
        self.assertEqual(self.pick('scripts/a.py'), 'ALL')

    def test_a_changed_suite_that_drives_the_app_is_all(self):
        # Written in pieces: this file is a suite too, and pick_suites.py would take it for one that drives the app.
        for text in ('import test_' 'umbra\n', "os.environ['UM" "BRA']\n", 'Path("bui' 'ld/Umbra.a' 'pp")\n', 'from ser' 'ver import Server\n'):
            self.tree({'tests/test_app.py': text})
            self.assertEqual(self.pick('tests/test_app.py'), 'ALL', text)

    def test_a_suite_that_only_names_the_app_in_a_string_is_not_one_that_drives_it(self):
        self.tree({'tests/test_runner.py': "for name in ('test_umbra', 'test_daemon'): pass\nenv = dict(UMBRA=true)\n"})
        self.assertEqual(self.pick('tests/test_runner.py'), 'test_runner')

    def test_the_feature_map_selects_the_suites_that_read_it(self):
        self.tree({'tests/features.json': '{}', 'scripts/verify.py': "Path('tests/features.json')\n", 'tests/test_verify.py': 'import verify\n'})
        self.assertEqual(self.pick('tests/features.json'), 'test_verify')

    def test_a_script_no_suite_names_selects_nothing(self):
        self.tree({'scripts/xcode.sh': '', 'tests/test_a.py': 'import a\n'})
        self.assertEqual(self.pick('scripts/xcode.sh'), '')

    def test_a_deleted_suite_is_all(self):
        self.tree({'tests/test_b.py': ''})
        self.assertEqual(self.pick('tests/test_a.py'), 'ALL')

    def test_this_repo_a_change_to_ghread_runs_the_suites_that_load_it_indirectly(self):
        select.ROOT = self.real_root
        picked = select.select(['scripts/ghread.py']).split('\n')
        for suite in ('test_land', 'test_trust', 'test_contracts', 'test_offline'):
            self.assertIn(suite, picked)

    def test_this_repo_a_change_to_the_linter_needs_the_build(self):
        select.ROOT = self.real_root
        self.assertEqual(select.select(['scripts/lint.py']), 'ALL')  # test_safety runs the built umbra


if __name__ == '__main__':
    unittest.main()
