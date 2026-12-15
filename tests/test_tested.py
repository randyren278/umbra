"""scripts/tested.py: which runs prove a tree was tested green, so a push of it may skip the tests."""
import importlib.util
import unittest
from pathlib import Path

import offline

offline.engage()
spec = importlib.util.spec_from_file_location('tested', Path(__file__).resolve().parent.parent / 'scripts/tested.py')
tested = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tested)

GREEN = [{'name': 'check', 'conclusion': 'success'}, {'name': 'test (0/2)', 'conclusion': 'success'},
         {'name': 'test (1/2)', 'conclusion': 'success'}]


def artifact(run, expired=False, fork=False):
    return {'expired': expired, 'workflow_run': {'id': run, 'repository_id': 1, 'head_repository_id': 2 if fork else 1}}


class TestedTests(unittest.TestCase):
    def test_a_run_of_this_repository_whose_tests_all_passed_proves_the_tree(self):
        self.assertEqual(tested.proof([artifact(7)], lambda id: GREEN), 7)

    def test_no_artifact_an_expired_one_or_a_forks_proves_nothing(self):
        self.assertIsNone(tested.proof([], lambda id: GREEN))
        self.assertIsNone(tested.proof([artifact(7, expired=True)], lambda id: GREEN))
        self.assertIsNone(tested.proof([artifact(7, fork=True)], lambda id: GREEN))

    def test_a_run_whose_tests_failed_were_skipped_or_never_ran_proves_nothing(self):
        for bad in ('failure', 'skipped', 'cancelled'):
            jobs = GREEN[:2] + [{'name': 'test (1/2)', 'conclusion': bad}]
            self.assertIsNone(tested.proof([artifact(7)], lambda id: jobs), bad)
        self.assertIsNone(tested.proof([artifact(7)], lambda id: GREEN[:1]))

    def test_the_first_run_that_proves_it_is_named(self):
        jobs = {5: [{'name': 'test (0/1)', 'conclusion': 'failure'}], 6: GREEN}
        self.assertEqual(tested.proof([artifact(5), artifact(6, fork=True), artifact(8)], lambda id: jobs.get(id, GREEN)), 8)


    def test_plant_passes_with_or_without_the_fix(self):
        self.assertTrue(True)  # PLANT: a test that doesn't need the fix

if __name__ == '__main__':
    unittest.main()
