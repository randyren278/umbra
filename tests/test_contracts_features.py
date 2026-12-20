#!/usr/bin/env python3
"""Direct tests for scripts/contracts.py's changed_features() and the feature class's use of it."""
import importlib.util
import json
import unittest
from pathlib import Path

import offline
offline.engage()
spec = importlib.util.spec_from_file_location('contracts', Path(__file__).resolve().parent.parent / 'scripts/contracts.py')
contracts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contracts)

FEATURES = contracts.FEATURES


class ChangedFeaturesTests(unittest.TestCase):
    def test_new_entry_listed_unchanged_one_is_not(self):
        before = json.dumps({'keep': {'command': 'same'}, 'old': {'command': 'gone'}})
        after = json.dumps({'keep': {'command': 'same'}, 'new': {'command': 'added'}})
        self.assertEqual(['new'], contracts.changed_features(before, after))

    def test_changed_entry_listed(self):
        before = json.dumps({'cmd': {'command': 'run a'}, 'same': {'command': 'x'}})
        after = json.dumps({'cmd': {'command': 'run b'}, 'same': {'command': 'x'}})
        self.assertEqual(['cmd'], contracts.changed_features(before, after))
        before = json.dumps({'deep': {'command': 'x', 'opts': {'retries': 1}}})
        after = json.dumps({'deep': {'command': 'x', 'opts': {'retries': 2}}})
        self.assertEqual(['deep'], contracts.changed_features(before, after))

    def test_tests_entry_never_counts(self):
        before = json.dumps({'tests': ['suite-a'], 'f': {'command': 'run'}})
        after = json.dumps({'tests': ['suite-a', 'suite-b'], 'f': {'command': 'run'}})
        self.assertEqual([], contracts.changed_features(before, after))
        after = json.dumps({'tests': ['suite-a', 'suite-b'], 'f': {'command': 'run now'}})
        self.assertEqual(['f'], contracts.changed_features(before, after))

    def test_removed_entry_not_listed(self):
        before = json.dumps({'gone': {'command': 'run'}, 'stay': {'command': 'same'}})
        after = json.dumps({'stay': {'command': 'same'}})
        self.assertEqual([], contracts.changed_features(before, after))
        after = json.dumps({})
        self.assertEqual([], contracts.changed_features(before, after))

    def test_missing_base_or_head(self):
        head = json.dumps({'tests': ['suite-a'], 'beta': {'command': 'b'}, 'alpha': {'command': 'a'}})
        self.assertEqual(['alpha', 'beta'], contracts.changed_features(None, head))
        self.assertEqual(['alpha', 'beta'], contracts.changed_features('', head))
        before = json.dumps({'tests': ['suite-a'], 'alpha': {'command': 'a'}})
        self.assertEqual([], contracts.changed_features(before, None))
        self.assertEqual([], contracts.changed_features(before, ''))

    def test_result_is_sorted(self):
        before = json.dumps({})
        after = json.dumps({'zeta': {'command': 'z'}, 'alpha': {'command': 'a'}})
        self.assertEqual(['alpha', 'zeta'], contracts.changed_features(before, after))

    def test_feature_class_message_and_green(self):
        before = json.dumps({'tests': ['suite-a'], 'f': {'command': 'run'}})
        tests_only_after = json.dumps({'tests': ['suite-a', 'suite-b'], 'f': {'command': 'run'}})
        change = {'base': {FEATURES: before}, 'head': {FEATURES: tests_only_after},
                  'jobs': {'contract': 'success'}, 'files': [], 'comments': []}
        self.assertEqual(f'class:feature adds or changes no {contracts.FEATURES} entry', contracts.feature(change))
        feature_after = json.dumps({'tests': ['suite-a', 'suite-b'], 'f': {'command': 'run now'}})
        change['head'][FEATURES] = feature_after
        self.assertIsNone(contracts.feature(change))


if __name__ == '__main__':
    unittest.main()