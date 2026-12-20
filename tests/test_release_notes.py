"""Direct tests for scripts/release_gate.py's classes(), next_version() and notes()."""
import importlib.util
import unittest
from pathlib import Path

import offline
ROOT = Path(__file__).resolve().parent.parent
offline.engage()
spec = importlib.util.spec_from_file_location('release_gate', ROOT / 'scripts/release_gate.py')
release_gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_gate)


class ReleaseNotesTests(unittest.TestCase):
    def test_classes_strips_class_prefix_and_keeps_order(self):
        self.assertEqual(release_gate.classes(['agent', 'class:tests', 'class:ci']), ['tests', 'ci'])

    def test_next_version_without_features_bumps_patch(self):
        tests_pr = {'number': 7, 'title': 'Cover the gate', 'labels': ['class:tests']}
        self.assertEqual(release_gate.next_version('v1.4.2', [tests_pr]), ('1.4.3', []))
        self.assertEqual(release_gate.next_version('1.4.2', [tests_pr]), ('1.4.3', []))

    def test_next_version_with_feature_bumps_minor(self):
        feature_pr = {'number': 1, 'title': 'Add profile import', 'labels': ['class:feature']}
        self.assertEqual(release_gate.next_version('v1.4.2', [feature_pr]), ('1.5.0', [feature_pr]))

    def test_next_version_feature_with_bugfix_counts_as_no_feature(self):
        both_pr = {'number': 5, 'title': 'Polish the import', 'labels': ['class:feature', 'class:bugfix']}
        self.assertEqual(release_gate.next_version('v1.4.2', [both_pr]), ('1.4.3', []))

    def test_notes_orders_sections_by_class_order(self):
        prs = [{'number': 3, 'title': 'Chase CI flakes', 'labels': ['class:ci']},
               {'number': 2, 'title': 'Cover login retry', 'labels': ['class:tests']},
               {'number': 1, 'title': 'Add profile import', 'labels': ['class:feature']}]
        self.assertEqual(release_gate.notes(prs),
                         '### Features\n- Add profile import (#1)\n\n'
                         '### Tests\n- Cover login retry (#2)\n\n'
                         '### CI\n- Chase CI flakes (#3)\n')

    def test_notes_puts_unknown_class_after_ci(self):
        prs = [{'number': 4, 'title': 'Document the gate', 'labels': ['class:docs']},
               {'number': 3, 'title': 'Chase CI flakes', 'labels': ['class:ci']}]
        self.assertEqual(release_gate.notes(prs),
                         '### CI\n- Chase CI flakes (#3)\n\n'
                         '### docs\n- Document the gate (#4)\n')

    def test_notes_lists_two_class_pr_under_neither_heading(self):
        prs = [{'number': 5, 'title': 'Polish the import', 'labels': ['class:feature', 'class:bugfix']}]
        self.assertEqual(release_gate.notes(prs), '### Features\n\n### Fixes\n')


if __name__ == '__main__':
    unittest.main()