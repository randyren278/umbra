"""Direct tests for scripts/lint.py's added_lines() and default_base(): which Sources lines a pull request adds, and which origin base it compares against."""
import importlib.util
import os
import unittest
from pathlib import Path
from unittest import mock

import offline

offline.engage()
spec = importlib.util.spec_from_file_location('lint', Path(__file__).resolve().parent.parent / 'scripts/lint.py')
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)


class AddedLinesTests(unittest.TestCase):
    def added(self, revcode, diff, root='/repo'):
        """lint.added_lines(root, 'origin/main') with git faked: revcode is rev-parse's returncode, diff is the
        diff's stdout. Returns (result, [(args, kwargs), ...]) of every subprocess.run call."""
        calls = []

        def fake_run(args, **kwargs):
            calls.append((args, kwargs))
            if args[1] == 'rev-parse':
                return mock.Mock(returncode=revcode, stdout='', stderr='')
            return mock.Mock(returncode=0, stdout=diff, stderr='')

        with mock.patch.object(lint.subprocess, 'run', fake_run):
            result = lint.added_lines(root, 'origin/main')
        return result, calls

    def test_rev_parse_failure_returns_none_and_never_diffs(self):
        result, calls = self.added(1, '')
        self.assertIsNone(result)
        self.assertEqual([args[1] for args, _ in calls], ['rev-parse'])

    def test_hunks_map_to_new_side_line_numbers(self):
        result, _ = self.added(0, 'diff --git a/Sources/A.swift b/Sources/A.swift\n'
                                  '--- a/Sources/A.swift\n'
                                  '+++ b/Sources/A.swift\n'
                                  '@@ -3 +4 @@\n'
                                  '@@ -10,2 +12,3 @@\n')
        self.assertEqual(result, {'Sources/A.swift': {4, 12, 13, 14}})

    def test_zero_count_hunk_adds_nothing(self):
        result, _ = self.added(0, '--- a/Sources/A.swift\n'
                                  '+++ b/Sources/A.swift\n'
                                  '@@ -5,3 +5,0 @@\n')
        self.assertIn(result.get('Sources/A.swift'), (None, set()))
        for lines in result.values():
            self.assertNotIn(5, lines)

    def test_each_file_gets_its_own_hunks(self):
        result, _ = self.added(0, '--- a/Sources/A.swift\n'
                                  '+++ b/Sources/A.swift\n'
                                  '@@ -1 +2 @@\n'
                                  '--- a/Sources/B.swift\n'
                                  '+++ b/Sources/B.swift\n'
                                  '@@ -7,2 +8,1 @@\n')
        self.assertEqual(result, {'Sources/A.swift': {2}, 'Sources/B.swift': {8}})

    def test_deleted_file_hunks_count_under_no_name(self):
        result, _ = self.added(0, '--- a/Sources/Gone.swift\n'
                                  '+++ /dev/null\n'
                                  '@@ -1,3 +4,1 @@\n'
                                  '--- a/Sources/A.swift\n'
                                  '+++ b/Sources/A.swift\n'
                                  '@@ -1 +1 @@\n')
        self.assertNotIn('Sources/Gone.swift', result)
        self.assertNotIn('/dev/null', result)
        self.assertEqual(result, {'Sources/A.swift': {1}})

    def test_diff_is_called_with_exact_arguments_and_cwd(self):
        root = Path('/repo/umbra')
        _, calls = self.added(0, '', root)
        diffs = [(args, kwargs) for args, kwargs in calls if args[1] == 'diff']
        self.assertEqual(len(diffs), 1)
        args, kwargs = diffs[0]
        self.assertEqual(args, ['git', 'diff', '-U0', '--no-color', 'origin/main...HEAD', '--', 'Sources'])
        self.assertEqual(kwargs.get('cwd'), root)

    def test_default_base_follows_GITHUB_BASE_REF(self):
        with mock.patch.dict(os.environ, {'GITHUB_BASE_REF': 'release'}):
            self.assertEqual(lint.default_base(), 'origin/release')
        with mock.patch.dict(os.environ):
            os.environ.pop('GITHUB_BASE_REF', None)
            self.assertEqual(lint.default_base(), 'origin/main')
        with mock.patch.dict(os.environ, {'GITHUB_BASE_REF': ''}):
            self.assertEqual(lint.default_base(), 'origin/main')


if __name__ == '__main__':
    unittest.main()