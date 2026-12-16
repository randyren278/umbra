"""scripts/ci_time.py: what counts as a run's time to green, and how the ceiling moves."""
import importlib.util
import random
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import offline

offline.engage()
spec = importlib.util.spec_from_file_location('ci_time', Path(__file__).resolve().parent.parent / 'scripts/ci_time.py')
ci_time = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci_time)

def job(name, end, conclusion='success', start='2026-12-14T10:00:00Z'):
    return {'name': name, 'conclusion': conclusion, 'started_at': start, 'completed_at': end}


class TimeToGreenTests(unittest.TestCase):
    def test_a_run_is_timed_as_check_then_its_slowest_test_job(self):
        jobs = [job('check', '2026-12-14T10:01:00Z'), job('test (0/2)', '2026-12-14T10:12:00Z', start='2026-12-14T10:01:10Z'),
                job('test (1/2)', '2026-12-14T10:15:30Z', start='2026-12-14T10:01:10Z'), job('time', '2026-12-14T10:16:00Z', start='2026-12-14T10:15:40Z'),
                job('package', '2026-12-14T10:15:40Z', 'skipped', start='2026-12-14T09:59:00Z')]
        self.assertEqual(ci_time.to_green(jobs), 60 + 860)  # check's minute, then the slower shard's 14:20

    def test_a_shard_that_waited_for_a_runner_is_timed_by_its_own_run(self):
        # #22's run 49485704877: shards started up to 12 minutes after check, behind another pull request's.
        jobs = [job('check', '2026-12-15T07:12:33Z', start='2026-12-15T07:11:33Z'),
                job('test (2/4)', '2026-12-15T07:26:33Z', start='2026-12-15T07:12:37Z'),
                job('test (0/4)', '2026-12-15T07:34:35Z', start='2026-12-15T07:21:27Z'),
                job('test (1/4)', '2026-12-15T07:35:08Z', start='2026-12-15T07:23:07Z'),
                job('test (3/4)', '2026-12-15T07:37:19Z', start='2026-12-15T07:24:48Z')]
        self.assertEqual(ci_time.to_green(jobs), 60 + 836)  # not the 1546 s of wall time it took

    def test_a_run_whose_tests_failed_or_were_skipped_has_no_time(self):
        for bad in ('failure', 'skipped', 'cancelled'):
            jobs = [job('test (0/2)', '2026-12-14T10:12:00Z'), job('test (1/2)', '2026-12-14T10:13:00Z', bad)]
            self.assertIsNone(ci_time.to_green(jobs), bad)
        self.assertIsNone(ci_time.to_green([job('check', '2026-12-14T10:01:00Z')]))

    def test_the_ceiling_is_the_slowest_recent_run_plus_slack_under_the_cap(self):
        self.assertEqual(ci_time.ceiling(2000, [900, 950]), 950 + ci_time.SLACK)
        self.assertEqual(ci_time.ceiling(1056, [900, 1040]), 1056)
        self.assertEqual(ci_time.ceiling(1056, []), 1056)

    def test_the_ceiling_never_rises_by_more_than_its_slack_and_never_past_the_cap(self):
        # Only a run under the ceiling is green and joins the window, so the ceiling can't run away.
        rng = random.Random(7)
        window = [rng.uniform(800, 1000) for _ in range(ci_time.WINDOW)]
        for _ in range(2000):
            limit = ci_time.ceiling(1056, window)
            took = rng.uniform(700, 1100)
            if took <= limit:
                window = [took] + window[:-1]
                self.assertLessEqual(ci_time.ceiling(1056, window), min(1056, limit + ci_time.SLACK))
            self.assertLessEqual(ci_time.ceiling(1056, window), 1056)


class TimeJobFetchTests(unittest.TestCase):
    def test_the_time_job_fetches_main_after_main_moved_on(self):
        # Run 49579750223: three merges landed within 45 s, and the time job's fetch of main into the
        # shallow checkout's origin/main was refused as not a fast-forward, failing main with no message.
        ci = (Path(__file__).resolve().parent.parent / '.github/workflows/ci.yml').read_text()
        fetch = re.search(r'run: (git fetch [^&\n]*origin/main) &&', ci).group(1)
        with tempfile.TemporaryDirectory() as root:
            git = lambda *args, cwd=f'{root}/origin': subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True)
            git('init', '-q', '-b', 'main', f'{root}/origin', cwd=root)
            for n in (1, 2):
                git('-c', 'user.name=t', '-c', 'user.email=t@127.0.0.1', 'commit', '-q', '--allow-empty', '-m', str(n))
                if n == 1:
                    first = git('rev-parse', 'HEAD').stdout.strip()
            git('init', '-q', f'{root}/run', cwd=root)
            git('remote', 'add', 'origin', f'file://{root}/origin', cwd=f'{root}/run')
            git('fetch', '-q', '--depth=1', 'origin', f'+{first}:refs/remotes/origin/main', cwd=f'{root}/run')  # as actions/checkout does
            done = subprocess.run(fetch, shell=True, cwd=f'{root}/run', capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(git('rev-parse', 'origin/main', cwd=f'{root}/run').stdout, git('rev-parse', 'main').stdout)


class ReadRetryTests(unittest.TestCase):
    """ci_time.py reads GitHub through ghread, as land.py does: a failed read without a 4xx answer is tried again (#82)."""

    def answers(self, *results):
        calls, waits = [], []

        def run(args, **kwargs):
            calls.append(args)
            code, out, err = results[len(calls) - 1]
            return subprocess.CompletedProcess(args, code, out, err)
        self.addCleanup(setattr, ci_time.ghread.subprocess, 'run', ci_time.ghread.subprocess.run)
        self.addCleanup(setattr, ci_time.ghread.time, 'sleep', ci_time.ghread.time.sleep)
        ci_time.ghread.subprocess.run, ci_time.ghread.time.sleep = run, waits.append
        return calls, waits

    def test_a_read_that_fails_once_is_tried_again_and_its_answer_used(self):
        calls, waits = self.answers((1, '', 'gh: HTTP 502: Bad Gateway'), (0, '{"jobs": [{"name": "test"}]}', ''))
        self.assertEqual(ci_time.jobs(7), [{'name': 'test'}])
        self.assertEqual(calls, [['gh', 'api', f'repos/{ci_time.REPO}/actions/runs/7/jobs?per_page=100']] * 2)
        self.assertEqual(waits, [2])

    def test_a_not_found_fails_at_once(self):
        calls, waits = self.answers((1, '', 'gh: Not Found (HTTP 404)'))
        with self.assertRaises(subprocess.CalledProcessError):
            ci_time.api('repos/x/y/actions/runs/7/jobs')
        self.assertEqual((len(calls), waits), (1, []))


if __name__ == '__main__':
    unittest.main()
