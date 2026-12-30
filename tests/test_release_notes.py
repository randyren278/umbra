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
    def test_next_version_without_features_bumps_patch(self):
        tests_pr = {'number': 7, 'title': 'Cover the gate', 'labels': ['class:tests']}
        self.assertEqual(release_gate.next_version('v1.4.2', [tests_pr]), ('1.4.3', []))
        self.assertEqual(release_gate.next_version('1.4.2', [tests_pr]), ('1.4.3', []))

    def test_next_version_feature_with_bugfix_counts_as_no_feature(self):
        both_pr = {'number': 5, 'title': 'Polish the import', 'labels': ['class:feature', 'class:bugfix']}
        self.assertEqual(release_gate.next_version('v1.4.2', [both_pr]), ('1.4.3', []))

    def test_notes_lists_two_class_pr_under_neither_heading(self):
        prs = [{'number': 5, 'title': 'Polish the import', 'labels': ['class:feature', 'class:bugfix']}]
        self.assertEqual(release_gate.notes(prs), '### Features\n\n### Fixes\n')


if __name__ == '__main__':
    unittest.main()