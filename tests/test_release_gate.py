"""scripts/release_gate.py: each check fails on its own problem, the version comes from the classes, notes group by class."""
import copy
import importlib.util
import unittest
from pathlib import Path

import offline

offline.engage()
spec = importlib.util.spec_from_file_location('release_gate', Path(__file__).resolve().parent.parent / 'scripts/release_gate.py')
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

CLEAN = {
    'head': '8278251d359bb01e00bef84c5a1eb6d9516b65b3', 'tag': 'v0.7.1',
    'prs': [{'number': 3, 'title': 'Doctor replaces the plugin', 'labels': ['agent', 'class:feature'], 'merged_at': '2026-12-20T10:00:00Z',
             'comments': ['[coach audit] approved']},
            {'number': 21, 'title': 'A refused pop-up is reported', 'labels': ['agent', 'class:bugfix'], 'merged_at': '2026-12-20T11:00:00Z', 'comments': []},
            {'number': 44, 'title': 'MCP: no force unwrap', 'labels': ['agent', 'class:lint'], 'merged_at': '2026-12-20T12:00:00Z', 'comments': []}],
    'feature_on': '2026-12-19T00:00:00Z',
    'main_run': {'id': 1, 'conclusion': 'success', 'jobs': {'check': 'success', 'test (0/2)': 'success', 'test (1/2)': 'success', 'package': 'skipped'}},
    'mutation': {'id': 2, 'event': 'schedule', 'created_at': '2026-12-15T01:37:59Z', 'head_sha': '7904b13', 'conclusion': 'success'},
    'features': {'count': 21, 'problems': [], 'tree': 't'},
}


def failing(facts):
    return [name for passed, name, _ in gate.judge(facts) if not passed]


class ReleaseGateTests(unittest.TestCase):
    def test_clean_facts_pass_every_check(self):
        self.assertEqual(failing(CLEAN), [])

    def test_each_problem_fails_its_own_check(self):
        plants = {
            'features': lambda f: f['features']['problems'].append('planted: test_x is not a suite'),
            'mutation': lambda f: f['mutation'].update(conclusion='failure'),
            'audits': lambda f: f['prs'][0]['comments'].clear(),
            'main': lambda f: f['main_run'].update(conclusion='failure'),
            'notes': lambda f: f['prs'][2]['labels'].remove('class:lint'),
        }
        for check, plant in plants.items():
            facts = copy.deepcopy(CLEAN)
            plant(facts)
            self.assertEqual(failing(facts), [check], check)

    def test_a_run_that_skipped_its_tests_counts_the_run_that_tested_the_same_tree(self):
        # A push of files CI already tested green skips the tests (#12, scripts/tested.py), as main 760ad22's run did.
        skipped = copy.deepcopy(CLEAN)
        skipped['main_run'].update(jobs={'check': 'success', 'test (${{ matrix.share }}/4)': 'skipped', 'package': 'skipped'},
                                   tree='4b825dc', tested_by=7)
        found = {name: (passed, why) for passed, name, why in gate.judge(skipped)}
        self.assertEqual(failing(skipped), [])
        self.assertIn('tested green by run 7', found['features'][1])
        skipped['main_run']['tested_by'] = None  # no green run has tested these files
        self.assertEqual(failing(skipped), ['features'])

    def test_a_red_test_share_fails_features_and_main(self):
        facts = copy.deepcopy(CLEAN)
        facts['main_run'].update(conclusion='failure')
        facts['main_run']['jobs']['test (1/2)'] = 'failure'
        self.assertEqual(failing(facts), ['features', 'main'])

    def test_no_mutation_run_on_main_and_no_ci_run_fail(self):
        facts = copy.deepcopy(CLEAN)
        facts.update(mutation=None, main_run=None)
        self.assertEqual(failing(facts), ['features', 'mutation', 'main'])

    def test_a_feature_the_coach_sent_back_fails_even_once_approved(self):
        facts = copy.deepcopy(CLEAN)
        facts['prs'][0]['comments'].append('[coach audit] sent back: the golden diff renames a field')
        self.assertEqual(failing(facts), ['audits'])

    def test_only_features_merged_since_feature_auto_merge_went_on_owe_a_verdict(self):
        # Before then (or while it is off) Randy's click merged them.
        for on in (None, '2026-12-21T00:00:00Z'):
            facts = copy.deepcopy(CLEAN)
            facts['prs'][0]['comments'].clear()
            facts['feature_on'] = on
            self.assertEqual(failing(facts), [], on)
        facts['feature_on'] = '2026-12-20T10:00:00Z'  # merged the second it went on
        self.assertEqual(failing(facts), ['audits'])

    def test_a_feature_makes_a_minor_version_and_anything_else_a_patch(self):
        self.assertEqual(gate.next_version('v0.7.1', CLEAN['prs'])[0], '0.8.0')
        self.assertEqual(gate.next_version('v0.7.1', CLEAN['prs'][1:])[0], '0.7.2')
        facts = copy.deepcopy(CLEAN)
        facts['prs'] = []
        self.assertEqual(failing(facts), ['version'])

    def test_notes_list_each_pull_request_under_its_class_features_first(self):
        text = gate.notes(list(reversed(CLEAN['prs'])))
        self.assertLess(text.index('### Features'), text.index('### Fixes'))
        self.assertLess(text.index('### Fixes'), text.index('### Lint'))
        self.assertIn('- A refused pop-up is reported (#21)', text)


if __name__ == '__main__':
    unittest.main()
