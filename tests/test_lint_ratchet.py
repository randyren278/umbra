#!/usr/bin/env python3
"""Direct tests for scripts/lint.py's ratchet(): the finding baseline that may only shrink."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location('lint', ROOT / 'scripts/lint.py')
lint = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lint)


class LintRatchetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.baseline = Path(tmp.name) / 'baseline.txt'

    def test_missing_baseline_marks_every_current_key_new_and_is_not_created(self):
        new, stale = lint.ratchet(['a', 'b'], self.baseline, False, '# baseline\n')
        self.assertEqual((new, stale), (['a', 'b'], []))
        self.assertFalse(self.baseline.exists())

    def test_equal_multisets_match_whatever_the_order(self):
        self.baseline.write_text('b\na\nb\n')
        new, stale = lint.ratchet(['a', 'b', 'b'], self.baseline, False, '# baseline\n')
        self.assertEqual((new, stale), ([], []))

    def test_a_key_needs_as_many_baseline_copies_as_current_occurrences(self):
        self.baseline.write_text('a\n')
        self.assertEqual(lint.ratchet(['a', 'a'], self.baseline, False, '# baseline\n'), (['a'], []))
        self.baseline.write_text('a\na\n')
        self.assertEqual(lint.ratchet(['a'], self.baseline, False, '# baseline\n'), ([], ['a']))

    def test_stale_is_sorted_regardless_of_baseline_order(self):
        self.baseline.write_text('c\na\nb\n')
        self.assertEqual(lint.ratchet([], self.baseline, False, '# baseline\n'), ([], ['a', 'b', 'c']))

    def test_comment_and_blank_baseline_lines_are_ignored(self):
        self.baseline.write_text('# a comment\n\na\n# another comment\nb\n\n')
        self.assertEqual(lint.ratchet(['a', 'b'], self.baseline, False, '# baseline\n'), ([], []))

    def test_update_rewrites_header_plus_sorted_keys_and_keeps_counts(self):
        self.baseline.write_text('old\n')
        header = '# kept findings\n'
        self.assertEqual(lint.ratchet(['b', 'a', 'a'], self.baseline, True, header), ([], []))
        self.assertEqual(self.baseline.read_text(), header + 'a\na\nb\n')
        self.assertEqual(lint.ratchet(['a', 'a', 'b'], self.baseline, False, header), ([], []))

    def test_update_with_empty_current_writes_the_header_only(self):
        header = '# kept findings\n'
        self.assertEqual(lint.ratchet([], self.baseline, True, header), ([], []))
        self.assertEqual(self.baseline.read_text(), header)

    def test_new_keeps_current_order_of_extra_keys_as_counter_elements_gives_them(self):
        self.baseline.write_text('z\n')
        new, stale = lint.ratchet(['c', 'a', 'c', 'b'], self.baseline, False, '# baseline\n')
        self.assertEqual(new, ['c', 'c', 'a', 'b'])
        self.assertEqual(stale, ['z'])


if __name__ == '__main__':
    unittest.main()