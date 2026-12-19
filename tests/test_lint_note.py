import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('lint', ROOT / 'scripts/lint.py')
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)


class LintNoteTests(unittest.TestCase):
    """note matches one finding against the keep list: a hit spends one up, a miss is keyed."""

    def test_keep_hit_uses_one_up(self):
        keep = {('stale-comment', 'Sources/A.swift', 'later'): 1}
        keyed = []
        lint.note(keep, keyed, 'Sources/A.swift', 'stale-comment', 'fix later', 3)
        self.assertEqual(keyed, [])
        self.assertEqual(keep[('stale-comment', 'Sources/A.swift', 'later')], 0)

    def test_second_identical_call_misses_and_records(self):
        keep = {('stale-comment', 'Sources/A.swift', 'later'): 1}
        keyed = []
        lint.note(keep, keyed, 'Sources/A.swift', 'stale-comment', 'fix later', 3)
        lint.note(keep, keyed, 'Sources/A.swift', 'stale-comment', 'fix later', 3)
        self.assertEqual(keep[('stale-comment', 'Sources/A.swift', 'later')], 0)
        self.assertEqual(keyed, [('Sources/A.swift\tstale-comment\tfix later',
                                  'Sources/A.swift', 3, 'stale-comment', 'fix later')])

    def test_zero_count_never_matches(self):
        keep = {('stale-comment', 'Sources/A.swift', 'later'): 0}
        keyed = []
        lint.note(keep, keyed, 'Sources/A.swift', 'stale-comment', 'fix later', 1)
        self.assertEqual(keep[('stale-comment', 'Sources/A.swift', 'later')], 0)
        self.assertEqual(keyed, [('Sources/A.swift\tstale-comment\tfix later',
                                  'Sources/A.swift', 1, 'stale-comment', 'fix later')])

    def test_keep_file_matches_basename_and_path_but_not_longer_names(self):
        keep = {('stale-comment', 'A.swift', 'later'): 2}
        keyed = []
        lint.note(keep, keyed, 'Sources/A.swift', 'stale-comment', 'fix later', 1)
        self.assertEqual(keyed, [])
        self.assertEqual(keep[('stale-comment', 'A.swift', 'later')], 1)
        lint.note(keep, keyed, 'A.swift', 'stale-comment', 'fix later', 2)
        self.assertEqual(keyed, [])
        self.assertEqual(keep[('stale-comment', 'A.swift', 'later')], 0)
        other = {('stale-comment', 'A.swift', 'later'): 1}
        keyed_b = []
        lint.note(other, keyed_b, 'Sources/BA.swift', 'stale-comment', 'fix later', 3)
        self.assertEqual(other[('stale-comment', 'A.swift', 'later')], 1)
        self.assertEqual(keyed_b, [('Sources/BA.swift\tstale-comment\tfix later',
                                    'Sources/BA.swift', 3, 'stale-comment', 'fix later')])

    def test_different_rule_misses(self):
        keep = {('stale-comment', 'Sources/A.swift', 'later'): 1}
        keyed = []
        lint.note(keep, keyed, 'Sources/A.swift', 'silent-default', 'fix later', 1)
        self.assertEqual(keep[('stale-comment', 'Sources/A.swift', 'later')], 1)
        self.assertEqual(keyed, [('Sources/A.swift\tsilent-default\tfix later',
                                  'Sources/A.swift', 1, 'silent-default', 'fix later')])

    def test_fragment_not_in_text_misses(self):
        keep = {('stale-comment', 'Sources/A.swift', 'never'): 1}
        keyed = []
        lint.note(keep, keyed, 'Sources/A.swift', 'stale-comment', 'fix later', 1)
        self.assertEqual(keep[('stale-comment', 'Sources/A.swift', 'never')], 1)
        self.assertEqual(keyed, [('Sources/A.swift\tstale-comment\tfix later',
                                  'Sources/A.swift', 1, 'stale-comment', 'fix later')])

    def test_miss_record_is_exact(self):
        keep = {}
        keyed = []
        lint.note(keep, keyed, 'Sources/A.swift', 'stale-comment', 'fix  \t later', 7)
        self.assertEqual(keyed, [('Sources/A.swift\tstale-comment\tfix later',
                                  'Sources/A.swift', 7, 'stale-comment', 'fix  \t later')])

    def test_each_keep_entry_is_used_only_by_its_own_fragment(self):
        keep = {('stale-comment', 'Sources/A.swift', 'urgent'): 1,
                ('stale-comment', 'Sources/A.swift', 'later'): 1}
        keyed = []
        lint.note(keep, keyed, 'Sources/A.swift', 'stale-comment', 'fix later', 1)
        self.assertEqual(keep[('stale-comment', 'Sources/A.swift', 'urgent')], 1)
        self.assertEqual(keep[('stale-comment', 'Sources/A.swift', 'later')], 0)
        lint.note(keep, keyed, 'Sources/A.swift', 'stale-comment', 'urgent work', 2)
        self.assertEqual(keep[('stale-comment', 'Sources/A.swift', 'urgent')], 0)
        self.assertEqual(keep[('stale-comment', 'Sources/A.swift', 'later')], 0)
        self.assertEqual(keyed, [])


if __name__ == '__main__':
    unittest.main()