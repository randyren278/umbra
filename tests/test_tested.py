"""scripts/tested.py: which runs prove a tree was tested green, so a push of it may skip the tests."""
import contextlib
import importlib.util
import io
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import offline

offline.engage()
spec = importlib.util.spec_from_file_location('tested', Path(__file__).resolve().parent.parent / 'scripts/tested.py')
tested = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tested)

GREEN = [{'name': 'check', 'conclusion': 'success'}, {'name': 'test (0/2)', 'conclusion': 'success'},
         {'name': 'test (1/2)', 'conclusion': 'success'}]
ROOT = Path(__file__).resolve().parent.parent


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

    def test_an_artifact_with_no_run_or_a_run_with_no_id_proves_nothing_without_asking_for_jobs(self):
        calls = []

        def jobs_of(run_id):
            calls.append(run_id)
            return GREEN

        self.assertIsNone(tested.proof([{'expired': False}], jobs_of))
        self.assertIsNone(tested.proof([{'expired': False, 'workflow_run': {'repository_id': 1, 'head_repository_id': 1}}], jobs_of))
        self.assertEqual(calls, [])

    def test_a_lone_job_named_exactly_test_that_succeeded_passes(self):
        self.assertTrue(tested.tests_passed([{'name': 'test', 'conclusion': 'success'}]))
        self.assertEqual(tested.proof([artifact(7)], lambda id: [{'name': 'test', 'conclusion': 'success'}]), 7)

    def test_jobs_whose_names_only_begin_with_test_are_not_test_jobs(self):
        for name in ('tests', 'testing'):
            self.assertFalse(tested.tests_passed([{'name': name, 'conclusion': 'success'}]), name)
        self.assertIsNone(tested.proof([artifact(7)], lambda id: [{'name': 'tests', 'conclusion': 'success'}]))

    def test_a_run_with_no_jobs_passes_nothing(self):
        self.assertFalse(tested.tests_passed([]))
        self.assertIsNone(tested.proof([artifact(7)], lambda id: []))

    def test_main_prints_green_true_and_the_run_id_when_a_run_tested_it(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(tested, 'green_run', lambda tree: 7):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = tested.main('v1.2.3')
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue(), 'green=true\n')
        self.assertEqual(err.getvalue(), 'tree v1.2.3: tested green by run 7\n')

    def test_main_prints_green_false_when_no_run_tested_it(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(tested, 'green_run', lambda tree: None):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = tested.main('v1.2.3')
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue(), 'green=false\n')
        self.assertEqual(err.getvalue(), 'tree v1.2.3: no green run has tested it\n')

    def test_no_arguments_prints_the_usage_and_exit_64(self):
        done = subprocess.run([sys.executable, 'scripts/tested.py'], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 64)
        self.assertIn('python3 scripts/tested.py TREE', done.stderr)
        self.assertEqual(done.stdout, '')


class TestedProofTests(unittest.TestCase):
    @staticmethod
    def recording_jobs_of(asked, jobs=GREEN):
        """A jobs_of stand-in that records each run id asked about, in order."""
        def jobs_of(run_id):
            asked.append(run_id)
            return jobs
        return jobs_of

    def test_tests_passed_on_no_jobs_is_false(self):
        self.assertFalse(tested.tests_passed([]))

    def test_tests_passed_on_only_non_test_jobs_is_false(self):
        jobs = [{'name': 'check', 'conclusion': 'success'}, {'name': 'record', 'conclusion': 'success'}]
        self.assertFalse(tested.tests_passed(jobs))

    def test_a_lone_test_job_that_succeeded_passes(self):
        self.assertTrue(tested.tests_passed([{'name': 'test', 'conclusion': 'success'}]))

    def test_matrix_shards_all_succeeding_pass_and_a_single_failure_fails(self):
        jobs = [{'name': f'test ({i}/4)', 'conclusion': 'success'} for i in range(4)]
        self.assertTrue(tested.tests_passed(jobs))
        for failing in range(4):
            broken = [{'name': f'test ({i}/4)', 'conclusion': 'success'} for i in range(4)]
            broken[failing]['conclusion'] = 'failure'
            self.assertFalse(tested.tests_passed(broken), failing)

    def test_a_matrix_shard_skipped_or_cancelled_fails(self):
        for conclusion in ('skipped', 'cancelled'):
            jobs = [{'name': f'test ({i}/4)', 'conclusion': conclusion} for i in range(4)]
            self.assertFalse(tested.tests_passed(jobs), conclusion)

    def test_jobs_named_tests_or_contest_are_not_test_jobs(self):
        jobs = [{'name': 'tests', 'conclusion': 'success'}, {'name': 'contest', 'conclusion': 'success'}]
        self.assertFalse(tested.tests_passed(jobs))

    def test_an_expired_artifact_is_skipped_without_asking_for_its_jobs(self):
        asked = []
        self.assertIsNone(tested.proof([artifact(7, expired=True)], self.recording_jobs_of(asked)))
        self.assertEqual(asked, [])

    def test_an_artifact_with_no_run_or_a_run_with_no_id_is_skipped(self):
        asked = []
        jobs_of = self.recording_jobs_of(asked)
        self.assertIsNone(tested.proof([{'expired': False}], jobs_of))
        self.assertIsNone(tested.proof([{'expired': False, 'workflow_run': {'repository_id': 1, 'head_repository_id': 1}}], jobs_of))
        self.assertEqual(asked, [])

    def test_a_forks_artifact_is_skipped_without_asking_about_it(self):
        asked = []
        self.assertIsNone(tested.proof([artifact(7, fork=True)], self.recording_jobs_of(asked)))
        self.assertEqual(asked, [])

    def test_the_first_green_run_wins(self):
        asked = []
        artifacts = [artifact(5), artifact(6), artifact(7)]
        self.assertEqual(tested.proof(artifacts, self.recording_jobs_of(asked)), 5)
        self.assertEqual(asked, [5])

    def test_a_run_whose_tests_failed_is_passed_over(self):
        asked = []
        jobs = {5: [{'name': 'check', 'conclusion': 'success'},
                    {'name': 'test (0/2)', 'conclusion': 'failure'},
                    {'name': 'test (1/2)', 'conclusion': 'success'}],
                6: GREEN}

        def jobs_of(run_id):
            asked.append(run_id)
            return jobs[run_id]

        self.assertEqual(tested.proof([artifact(5), artifact(6)], jobs_of), 6)
        self.assertEqual(asked, [5, 6])

    def test_every_eligible_run_failing_returns_none(self):
        asked = []
        jobs = {run: [{'name': 'test (0/2)', 'conclusion': 'failure'},
                      {'name': 'test (1/2)', 'conclusion': 'success'}] for run in (5, 6, 7)}

        def jobs_of(run_id):
            asked.append(run_id)
            return jobs[run_id]

        self.assertIsNone(tested.proof([artifact(5), artifact(6), artifact(7)], jobs_of))
        self.assertEqual(asked, [5, 6, 7])

    def test_green_run_asks_for_this_trees_artifacts_then_for_the_green_runs_jobs(self):
        artifacts_path = f'repos/{tested.REPO}/actions/artifacts?name=tested-abc&per_page=20'
        jobs_path = f'repos/{tested.REPO}/actions/runs/5/jobs?per_page=100'
        asked = []
        answers = {artifacts_path: {'artifacts': [artifact(5)]}, jobs_path: {'jobs': GREEN}}

        def api(path):
            asked.append(path)
            return answers[path]

        with mock.patch.object(tested, 'api', api):
            found = tested.green_run('abc')
        self.assertEqual(found, 5)
        self.assertEqual(asked[0], artifacts_path)
        self.assertEqual(asked[1], jobs_path)
        self.assertEqual(asked, [artifacts_path, jobs_path])

    def test_green_run_with_no_artifacts_returns_none_after_exactly_one_api_call(self):
        artifacts_path = f'repos/{tested.REPO}/actions/artifacts?name=tested-abc&per_page=20'
        asked = []
        answers = {artifacts_path: {'artifacts': []}}

        def api(path):
            asked.append(path)
            return answers[path]

        with mock.patch.object(tested, 'api', api):
            self.assertIsNone(tested.green_run('abc'))
        self.assertEqual(asked, [artifacts_path])

    def test_main_on_a_green_tree_prints_the_run_and_green_true(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(tested, 'green_run', lambda tree: 5):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = tested.main('abc')
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue(), 'green=true\n')
        self.assertEqual(err.getvalue(), 'tree abc: tested green by run 5\n')

    def test_main_on_an_untested_tree_prints_green_false(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(tested, 'green_run', lambda tree: None):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = tested.main('abc')
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue(), 'green=false\n')
        self.assertEqual(err.getvalue(), 'tree abc: no green run has tested it\n')


if __name__ == '__main__':
    unittest.main()
