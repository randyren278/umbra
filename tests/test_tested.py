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


class ReadRetryTests(unittest.TestCase):
    """tested.py reads GitHub through ghread, as land.py does: a failed read without a 4xx answer is tried again (#82)."""

    def answers(self, *results):
        calls, waits = [], []

        def run(args, **kwargs):
            calls.append(args)
            code, out, err = results[min(len(calls), len(results)) - 1]
            return subprocess.CompletedProcess(args, code, out, err)
        self.addCleanup(setattr, tested.ghread.subprocess, 'run', tested.ghread.subprocess.run)
        self.addCleanup(setattr, tested.ghread.time, 'sleep', tested.ghread.time.sleep)
        tested.ghread.subprocess.run, tested.ghread.time.sleep = run, waits.append
        return calls, waits

    def test_a_read_that_fails_once_is_tried_again_and_its_answer_used(self):
        calls, waits = self.answers((1, '', 'gh: HTTP 502: Bad Gateway'), (0, '{"artifacts": [{"id": 1}]}', ''))
        self.assertEqual(tested.api('repos/x/y/actions/artifacts'), {'artifacts': [{'id': 1}]})
        self.assertEqual(calls, [['gh', 'api', 'repos/x/y/actions/artifacts']] * 2)
        self.assertEqual(waits, [2])

    def test_a_read_that_keeps_failing_still_raises(self):
        calls, waits = self.answers((1, '', 'gh: HTTP 502: Bad Gateway'))
        with self.assertRaises(subprocess.CalledProcessError):
            tested.api('repos/x/y/actions/artifacts')
        self.assertGreater(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
