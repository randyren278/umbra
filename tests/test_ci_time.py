"""scripts/ci_time.py: what counts as a run's time to green, and how the ceiling moves."""
import importlib.util
import io
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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

    def run_check(self, run_jobs, recent, cap, summary=None):
        """ci_time.check() with jobs, api and recent_main stubbed and LIMITS a time-to-green.json in a tempfile directory
        holding {"cap": cap}. Returns (code, stdout, stderr); the step summary is unset unless summary names one."""
        with tempfile.TemporaryDirectory() as root:
            limits = Path(root, 'time-to-green.json')
            limits.write_text(json.dumps({'cap': cap}))
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(ci_time, 'LIMITS', limits), \
                 mock.patch.object(ci_time, 'jobs', return_value=run_jobs), \
                 mock.patch.object(ci_time, 'api'), \
                 mock.patch.object(ci_time, 'recent_main', return_value=recent), \
                 mock.patch.object(sys, 'stdout', out), \
                 mock.patch.object(sys, 'stderr', err), \
                 mock.patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': summary or ''}):
                code = ci_time.check('49579750223')
            return code, out.getvalue(), err.getvalue()

    def test_check_fails_when_the_run_has_no_passing_test_jobs(self):
        code, out, err = self.run_check([job('test (0/2)', '2026-12-14T10:12:00Z', 'failure')], [], 1243)
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        self.assertEqual(err, 'ci_time: this run has no passing test jobs to time\n')

    def test_check_passes_under_the_ceiling_and_reports(self):
        run_jobs = [job('check', '2026-12-14T10:01:00Z'), job('test (0/2)', '2026-12-14T10:12:00Z', start='2026-12-14T10:01:10Z')]
        code, out, err = self.run_check(run_jobs, [700, 900], 2000)
        self.assertEqual(code, 0)
        self.assertEqual(err, '')
        self.assertEqual(out, 'time to green 11.8 min; ceiling 18.2 min (slowest of the last 2 green main runs 15.0 + 3.2, cap 33.3)\n')

    def test_check_fails_over_the_ceiling(self):
        run_jobs = [job('check', '2026-12-14T10:01:00Z'), job('test (0/2)', '2026-12-14T10:12:00Z', start='2026-12-14T10:01:10Z')]
        code, out, err = self.run_check(run_jobs, [300, 310], 2000)
        self.assertEqual(code, 1)
        self.assertEqual(out, 'time to green 11.8 min; ceiling 8.4 min (slowest of the last 2 green main runs 5.2 + 3.2, cap 33.3)\n')
        self.assertEqual(err, 'ci_time: 11.8 min is over the ceiling of 8.4: find what got slower\n')

    def test_check_appends_its_report_to_the_step_summary(self):
        run_jobs = [job('check', '2026-12-14T10:01:00Z'), job('test (0/2)', '2026-12-14T10:12:00Z', start='2026-12-14T10:01:10Z')]
        with tempfile.TemporaryDirectory() as root:
            summary = Path(root, 'summary.md')
            summary.write_text('before\n')
            code, out, err = self.run_check(run_jobs, [700, 900], 2000, summary=str(summary))
            self.assertEqual(code, 0)
            self.assertEqual(summary.read_text(), 'before\n' + out)

    def recent_main_with(self, pages, bad=()):
        """recent_main() with api and jobs stubbed: pages[i] lists the run ids on page i+1, and a run in bad
        has failing test jobs, so its to_green is None. Returns (found, the api paths read)."""
        paths = []

        def api(path):
            paths.append(path)
            return {'workflow_runs': [{'id': r} for r in pages[int(re.search(r'[&?]page=(\d+)', path).group(1)) - 1]]}

        def jobs(run_id):
            return [job('test (0/1)', '2026-12-14T10:10:00Z', 'failure' if run_id in bad else 'success')]

        with mock.patch.object(ci_time, 'api', side_effect=api), mock.patch.object(ci_time, 'jobs', side_effect=jobs):
            return ci_time.recent_main(), paths

    def test_recent_main_stops_at_the_window_even_when_the_page_holds_more_green_runs(self):
        found, paths = self.recent_main_with([list(range(1, 51))])  # 50 green runs, the window needs 20
        self.assertEqual(found, [600] * ci_time.WINDOW)
        self.assertEqual(len(paths), 1)

    def test_recent_main_skips_runs_with_no_time(self):
        found, paths = self.recent_main_with([[1, 2, 3, 4, 5]], bad={2, 4})
        self.assertEqual(found, [600, 600, 600])
        self.assertEqual(len(paths), 1)

    def test_recent_main_stops_when_a_page_holds_fewer_than_fifty_runs(self):
        found, paths = self.recent_main_with([list(range(1, 11))])  # the window stays unfilled, but there is no page 2
        self.assertEqual(found, [600] * 10)
        self.assertEqual(len(paths), 1)

    def test_recent_main_reads_at_most_five_pages(self):
        pages = [list(range(p * 50 + 1, p * 50 + 51)) for p in range(5)]
        greens = {p * 50 + i for p in range(5) for i in (1, 2, 3)}  # three green runs on every full page
        found, paths = self.recent_main_with(pages, bad=set(range(1, 251)) - greens)
        self.assertEqual(found, [600] * 15)
        self.assertEqual([int(re.search(r'[&?]page=(\d+)', p).group(1)) for p in paths], [1, 2, 3, 4, 5])

    def cap_with(self, cap, main_cap):
        """ci_time.cap() with ROOT and LIMITS inside a tempfile directory and subprocess.run stubbed: main_cap
        is what `git show origin/main:…` answers, None when it fails. Returns (code, stderr, argv, root)."""
        with tempfile.TemporaryDirectory() as root:
            limits = Path(root, '.github', 'time-to-green.json')
            limits.parent.mkdir(parents=True)
            limits.write_text(json.dumps({'cap': cap}))
            argv = []

            def run(args, **kwargs):
                argv.append(args)
                if main_cap is None:
                    return subprocess.CompletedProcess(args, 1, stdout='', stderr='fatal: bad object')
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps({'cap': main_cap}), stderr='')

            err = io.StringIO()
            with mock.patch.object(ci_time, 'ROOT', Path(root)), \
                 mock.patch.object(ci_time, 'LIMITS', limits), \
                 mock.patch.object(ci_time.subprocess, 'run', side_effect=run), \
                 mock.patch.object(sys, 'stderr', err):
                code = ci_time.cap()
            return code, err.getvalue(), argv[0], root

    def test_cap_fails_when_the_cap_rose(self):
        code, err, argv, root = self.cap_with(1300, 1243)
        self.assertEqual(code, 1)
        self.assertEqual(err, '.github/time-to-green.json: the cap rose from 1243 to 1300 s; it only drops\n')
        self.assertEqual(argv, ['git', '-C', root, 'show', 'origin/main:.github/time-to-green.json'])

    def test_cap_passes_when_the_cap_stayed_or_dropped(self):
        for was in (1243, 1500):  # main's cap equal to ours, or above it (ours dropped)
            code, err, argv, root = self.cap_with(1243, was)
            self.assertEqual(code, 0)
            self.assertEqual(err, '')

    def test_cap_passes_when_there_is_no_main_to_compare_with(self):
        code, err, argv, root = self.cap_with(1243, None)
        self.assertEqual(code, 0)
        self.assertEqual(err, '')
        self.assertEqual(argv, ['git', '-C', root, 'show', 'origin/main:.github/time-to-green.json'])

    def test_the_command_line_prints_usage_and_exits_64(self):
        script = Path(__file__).resolve().parent.parent / 'scripts/ci_time.py'
        for args in ([], ['check']):
            done = subprocess.run(['python3', str(script), *args], capture_output=True, text=True)
            self.assertEqual(done.returncode, 64, args)
            self.assertEqual(done.stdout, '')
            self.assertEqual(done.stderr, ci_time.__doc__ + '\n')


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
    """ci_time.py reads GitHub through ghread, as the gate does: a failed read without a 4xx answer is tried again (#82)."""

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


class EdgeTests(unittest.TestCase):
    def test_seconds_reads_both_spellings_of_a_stamp_and_measures_the_gap(self):
        zulu = ci_time.seconds('2026-12-14T10:00:00Z')
        offset = ci_time.seconds('2026-12-14T10:00:00+00:00')
        self.assertEqual(zulu, offset)
        self.assertEqual(ci_time.seconds('2026-12-14T10:01:30Z') - zulu, 90)

    def test_jobs_asks_for_the_run_s_jobs_and_hands_back_the_jobs_list(self):
        answer = {'total_count': 2, 'jobs': [job('check', '2026-12-14T10:01:00Z'),
                                             job('test (0/2)', '2026-12-14T10:12:00Z', start='2026-12-14T10:01:10Z')]}
        with mock.patch.object(ci_time, 'api') as api:
            api.return_value = answer
            got = ci_time.jobs(49485704877)
        api.assert_called_once_with(f'repos/{ci_time.REPO}/actions/runs/49485704877/jobs?per_page=100')
        self.assertEqual(got, answer['jobs'])
        self.assertIs(got, answer['jobs'])

    def test_jobs_named_tests_or_testing_are_not_test_jobs(self):
        self.assertIsNone(ci_time.to_green([job('tests', '2026-12-14T10:12:00Z')]))
        self.assertIsNone(ci_time.to_green([job('testing', '2026-12-14T10:12:00Z')]))

    def test_a_test_job_with_no_completed_at_has_no_time(self):
        self.assertIsNone(ci_time.to_green([job('test', None)]))
        self.assertIsNone(ci_time.to_green([job('check', '2026-12-14T10:00:30Z'), job('test (1/2)', None)]))

    def test_a_check_that_ends_after_the_tests_started_is_not_counted_before_them(self):
        jobs = [job('check', '2026-12-14T10:02:00Z', start='2026-12-14T10:00:00Z'),  # ends as the tests start: counts
                job('late', '2026-12-14T10:05:00Z', start='2026-12-14T10:01:00Z'),   # ends after they started: not work on the way
                job('test (0/2)', '2026-12-14T10:12:00Z', start='2026-12-14T10:02:00Z')]
        self.assertEqual(ci_time.to_green(jobs), 120 + 600)

    def test_a_failed_check_and_a_check_with_no_started_at_are_not_counted(self):
        # The lone test job runs 10:01:00 to 10:06:00: 300 s, and neither check adds to it.
        test = job('test (0/2)', '2026-12-14T10:06:00Z', start='2026-12-14T10:01:00Z')
        failed = job('check', '2026-12-14T10:02:00Z', 'failure', start='2026-12-14T10:00:00Z')
        self.assertEqual(ci_time.to_green([failed, test]), 300)
        self.assertEqual(ci_time.to_green([job('check', '2026-12-14T10:00:30Z', start=None), test]), 300)  # ends before the tests start

    def test_with_nothing_qualifying_before_the_tests_the_time_is_the_slowest_test_alone(self):
        jobs = [job('check', '2026-12-14T10:00:30Z', 'skipped', start='2026-12-14T10:00:00Z'),
                job('test (1/2)', '2026-12-14T10:09:00Z', start='2026-12-14T10:02:00Z'),  # 420 s, the slower shard
                job('test (2/2)', '2026-12-14T10:07:00Z', start='2026-12-14T10:03:00Z')]  # 240 s
        self.assertEqual(ci_time.to_green(jobs), 420)

    def test_of_two_qualifying_jobs_before_the_tests_only_the_slower_one_counts(self):
        jobs = [job('check', '2026-12-14T10:01:00Z', start='2026-12-14T10:00:00Z'),  # 60 s, the slower of the two
                job('lint', '2026-12-14T10:00:40Z', start='2026-12-14T10:00:00Z'),   # 40 s, not counted twice
                job('test (0/2)', '2026-12-14T10:12:00Z', start='2026-12-14T10:01:00Z')]  # 660 s
        self.assertEqual(ci_time.to_green(jobs), 60 + 660)


class CiTimeLimitTests(unittest.TestCase):

    def run_check(self, run_jobs, recent, cap):
        """ci_time.check() with jobs, api and recent_main stubbed and LIMITS a time-to-green.json holding
        {"cap": cap}, stubbed as TimeToGreenTests.run_check does. Returns (code, stdout, stderr)."""
        with tempfile.TemporaryDirectory() as root:
            limits = Path(root, 'time-to-green.json')
            limits.write_text(json.dumps({'cap': cap}))
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(ci_time, 'LIMITS', limits), \
                 mock.patch.object(ci_time, 'jobs', return_value=run_jobs), \
                 mock.patch.object(ci_time, 'api'), \
                 mock.patch.object(ci_time, 'recent_main', return_value=recent), \
                 mock.patch.object(sys, 'stdout', out), \
                 mock.patch.object(sys, 'stderr', err), \
                 mock.patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': ''}):
                code = ci_time.check('49579750223')
            return code, out.getvalue(), err.getvalue()

    def test_check_passes_when_the_run_took_exactly_the_ceiling(self):
        recent, cap = [800, 850], 2000
        limit = ci_time.ceiling(cap, recent)  # the slowest recent run plus SLACK, under the cap: 1043 s
        run_jobs = [job('test (0/2)', '2026-12-14T10:17:23Z', start='2026-12-14T10:00:00Z')]
        self.assertEqual(ci_time.to_green(run_jobs), limit)  # 1043 s, the ceiling to the second
        code, out, err = self.run_check(run_jobs, recent, cap)
        self.assertEqual(code, 0)
        self.assertEqual(out, 'time to green 17.4 min; ceiling 17.4 min (slowest of the last 2 green main runs 14.2 + 3.2, cap 33.3)\n')
        self.assertEqual(err, '')

    def test_check_fails_one_second_over_the_ceiling(self):
        recent, cap = [800, 850], 2000
        limit = ci_time.ceiling(cap, recent)  # 1043 s, the slowest recent run plus SLACK, under the cap
        run_jobs = [job('test (0/2)', '2026-12-14T10:17:24Z', start='2026-12-14T10:00:00Z')]
        self.assertEqual(ci_time.to_green(run_jobs), limit + 1)  # 1044 s, the ceiling and one second
        code, out, err = self.run_check(run_jobs, recent, cap)
        self.assertEqual(code, 1)
        self.assertEqual(out, 'time to green 17.4 min; ceiling 17.4 min (slowest of the last 2 green main runs 14.2 + 3.2, cap 33.3)\n')
        self.assertEqual(err, 'ci_time: 17.4 min is over the ceiling of 17.4: find what got slower\n')

    def cap_with(self, cap, main_cap):
        """ci_time.cap() with ROOT and LIMITS inside a tempfile directory and subprocess.run stubbed, stubbed
        as TimeToGreenTests.cap_with does: main_cap is what git show of main's limits file answers, None when
        that fails. Returns (code, stderr)."""
        with tempfile.TemporaryDirectory() as root:
            limits = Path(root, '.github', 'time-to-green.json')
            limits.parent.mkdir(parents=True)
            limits.write_text(json.dumps({'cap': cap}))

            def run(args, **kwargs):
                if main_cap is None:
                    return subprocess.CompletedProcess(args, 1, stdout='', stderr='fatal: bad object')
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps({'cap': main_cap}), stderr='')

            err = io.StringIO()
            with mock.patch.object(ci_time, 'ROOT', Path(root)), \
                 mock.patch.object(ci_time, 'LIMITS', limits), \
                 mock.patch.object(ci_time.subprocess, 'run', side_effect=run), \
                 mock.patch.object(sys, 'stderr', err):
                code = ci_time.cap()
            return code, err.getvalue()

    def test_cap_passes_when_the_cap_equals_main(self):
        code, err = self.cap_with(1243, 1243)
        self.assertEqual(code, 0)
        self.assertEqual(err, '')

    def test_cap_fails_when_the_cap_is_one_second_above_main(self):
        code, err = self.cap_with(1244, 1243)
        self.assertEqual(code, 1)
        self.assertEqual(err, '.github/time-to-green.json: the cap rose from 1243 to 1244 s; it only drops\n')

    def test_cap_passes_when_the_cap_is_one_second_below_main(self):
        code, err = self.cap_with(1242, 1243)
        self.assertEqual(code, 0)
        self.assertEqual(err, '')

    def test_cap_passes_when_git_show_of_main_fails(self):
        code, err = self.cap_with(1243, None)
        self.assertEqual(code, 0)
        self.assertEqual(err, '')

    def test_check_without_a_run_id_prints_usage_and_never_reaches_check(self):
        script = Path(__file__).resolve().parent.parent / 'scripts/ci_time.py'
        done = subprocess.run(['python3', str(script), 'check'], capture_output=True, text=True)
        self.assertEqual(done.returncode, 64, done.stderr)
        self.assertEqual(done.stdout, '')
        self.assertEqual(done.stderr, ci_time.__doc__ + '\n')


if __name__ == '__main__':
    unittest.main()
