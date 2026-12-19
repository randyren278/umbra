"""Direct tests for scripts/fails_without_fix.py's changed_tests() and run()."""
import importlib.util
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import offline

offline.engage()

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location('fails_without_fix', ROOT / 'scripts/fails_without_fix.py')
fwf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fwf)


class FwfParseTests(unittest.TestCase):
    def changed(self, name_list, files, hunk, base='BASE'):
        """changed_tests(base) against a fake repo and fake git; returns (found, calls)."""
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            for path, text in files.items():
                target = repo / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
            calls = []

            def fake_git(*args):
                calls.append(args)
                if '--name-only' in args:
                    return name_list
                return hunk

            old_repo, old_git = fwf.REPO, fwf.git
            fwf.REPO, fwf.git = repo, fake_git
            try:
                return fwf.changed_tests(base), calls
            finally:
                fwf.REPO, fwf.git = old_repo, old_git

    def test_hunk_in_test_body_finds_the_method(self):
        text = 'class T(unittest.TestCase):\n    def test_a(self):\n        pass\n'
        found, _ = self.changed(
            'tests/test_x.py', {'tests/test_x.py': text},
            '@@ -2,0 +3 @@\n+        self.assertEqual(1, 1)\n')
        self.assertEqual([('test_x', 'test_a')], found)

    def test_three_line_hunk_covers_two_methods_in_file_order(self):
        text = ('class T(unittest.TestCase):\n    def test_a(self):\n        pass\n'
                '    def test_b(self):\n        pass\n')
        found, _ = self.changed(
            'tests/test_x.py', {'tests/test_x.py': text},
            '@@ -2,0 +3,3 @@\n+        pass\n')
        self.assertEqual([('test_x', 'test_a'), ('test_x', 'test_b')], found)

    def test_two_hunks_in_one_method_count_once(self):
        text = ('class T(unittest.TestCase):\n    def test_a(self):\n        pass\n'
                '        pass\n')
        found, _ = self.changed(
            'tests/test_x.py', {'tests/test_x.py': text},
            '@@ -2,0 +3 @@\n+        pass\n@@ -3,0 +4 @@\n+        pass\n')
        self.assertEqual([('test_x', 'test_a')], found)

    def test_hunk_in_helper_finds_nothing(self):
        text = 'class T(unittest.TestCase):\n    def helper(self):\n        pass\n'
        found, _ = self.changed(
            'tests/test_x.py', {'tests/test_x.py': text},
            '@@ -2,0 +3 @@\n+        pass\n')
        self.assertEqual([], found)

    def test_hunk_on_top_level_line_finds_nothing(self):
        text = ('class T(unittest.TestCase):\n    def test_a(self):\n        pass\n'
                'X = 1\n')
        found, _ = self.changed(
            'tests/test_x.py', {'tests/test_x.py': text},
            '@@ -3,0 +4 @@\n+X = 1\n')
        self.assertEqual([], found)

    def test_name_only_call_uses_diff_filter_am(self):
        _, calls = self.changed(
            'tests/test_x.py', {'tests/test_x.py': 'class T:\n    pass\n'}, '')
        self.assertEqual(
            ('diff', '--name-only', '--diff-filter=AM', 'BASE', '--', 'tests/test_*.py'),
            calls[0])

    def run_result(self, stdout='', stderr='', returncode=0, test='test_a'):
        result = types.SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)
        with mock.patch.object(fwf.subprocess, 'run', lambda *a, **k: result):
            return fwf.run('test_x', test)

    def test_exit_zero_with_one_test_passes(self):
        status, _ = self.run_result(stdout='Ran 1 test\n\nOK\n')
        self.assertEqual('pass', status)

    def test_zero_tests_ran_is_unclean(self):
        status, _ = self.run_result(stdout='Ran 0 tests\n')
        self.assertEqual('unclean', status)

    def test_skipped_run_is_unclean(self):
        status, _ = self.run_result(stdout='Ran 1 test\n\nOK (skipped=1)\n')
        self.assertEqual('unclean', status)

    def test_named_fail_is_fail_for_that_test_only(self):
        out = 'FAIL: test_a (test_x.T.test_a)\n\nRan 1 test\n\nFAILED (failures=1)\n'
        status, _ = self.run_result(stdout=out, returncode=1, test='test_a')
        self.assertEqual('fail', status)
        status, _ = self.run_result(stdout=out, returncode=1, test='test_b')
        self.assertEqual('unclean', status)

    def test_named_error_is_fail(self):
        out = 'ERROR: test_a (test_x.T.test_a)\n\nRan 1 test\n'
        status, _ = self.run_result(stdout=out, returncode=1)
        self.assertEqual('fail', status)

    def test_unnamed_failure_is_unclean(self):
        out = 'Traceback (most recent call last):\nAssertionError: boom\nRan 1 test\n'
        status, _ = self.run_result(stdout=out, returncode=1)
        self.assertEqual('unclean', status)


if __name__ == '__main__':
    unittest.main()