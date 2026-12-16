"""scripts/land.py: which agent pull requests land without Randy, the deadline on every wait, and never --admin."""
import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

import offline

SCRIPT = Path(__file__).resolve().parent.parent / 'scripts/land.py'
offline.engage()
spec = importlib.util.spec_from_file_location('land', SCRIPT)
land = importlib.util.module_from_spec(spec)
spec.loader.exec_module(land)
MAIN_RED = land.main_red


def setUpModule():
    land.main_red = lambda: None  # main is green unless a test says otherwise; offline.engage() forbids the real read


def tearDownModule():
    land.main_red = MAIN_RED


ON = {c: '2026-12-15T07:00:00Z' for c in ('tests', 'lint', 'bugfix', 'feature', 'ci')}


def table(**failures):
    """Each class's row; a class named here failed at that time."""
    return {c: {'streak': 0, 'reset': None, 'failures': [(failures[c], f'#20 sent back {failures[c][:10]}')] if c in failures else []}
            for c in land.trust.CLASSES}


def change(*files, **parts):
    return {'files': {f: 'modified' for f in files}, 'patches': {}, 'jobs': {}, 'base': {}, 'head': {}, 'comments': [], **parts}


TESTS = {'agent', 'class:tests'}


class DecideTests(unittest.TestCase):
    def test_a_pull_request_without_agent_and_one_class_is_refused(self):
        for labels in (set(), {'class:tests'}, {'agent'}, {'agent', 'class:tests', 'class:ci'}, {'agent', 'class:docs'}):
            self.assertIn('exactly one class', land.decide(labels, change('tests/test_x.py'), table(), ON), labels)

    def test_a_pull_request_that_meets_its_contract_lands_while_its_class_is_on(self):
        self.assertIsNone(land.decide(TESTS, change('tests/test_a.py', 'tests/unit/main.swift'), table(), ON))

    def test_the_label_must_match_the_diff(self):
        self.assertIn('outside tests/', land.decide(TESTS, change('tests/a.py', 'scripts/x.py'), table(), ON))
        for files in (('tests/a.py', 'Sources/Gate.swift'), ('.github/workflows/ci.yml',), ('tests/a.py', 'scripts/land.py')):
            self.assertIn('Randy reviews that', land.decide(TESTS, change(*files), table(), ON), files)

    def test_a_failure_since_randy_turned_the_class_on_turns_it_off(self):
        off = land.decide(TESTS, change('tests/a.py'), table(tests='2026-12-15T09:00:00Z'), ON)
        self.assertIn('auto-merge is off since #20 sent back 2026-12-15', off)
        self.assertIsNone(land.decide(TESTS, change('tests/a.py'), table(tests='2026-12-14T09:00:00Z'), ON))
        self.assertIn('Randy has not turned it on', land.decide(TESTS, change('tests/a.py'), table(), {}))

    def test_constitution_never_lands_in_any_class(self):
        for cls in ('tests', 'lint', 'bugfix', 'feature', 'ci'):
            why = land.decide({'agent', f'class:{cls}'}, change('tests/a.py', constitution=['makes the tests less strict: removes test_a']), table(), ON)
            self.assertEqual(why, 'constitution, which Randy merges: makes the tests less strict: removes test_a', cls)

    def test_plumbing_lands_with_a_coach_audit_of_its_head_and_green_ci_while_ci_is_on(self):
        CI, green = {'agent', 'class:ci'}, {'check': 'success', 'test (0/4)': 'success', 'contract': 'skipped'}
        audited = ['[coach audit] approved at abc1234']
        self.assertIsNone(land.decide(CI, change('.github/workflows/ci.yml', sha='abc1234def', jobs=green, comments=audited), table(), ON))
        self.assertIn('needs a "[coach audit] approved at abc1234" comment',
                      land.decide(CI, change('.github/workflows/ci.yml', sha='abc1234def', jobs=green), table(), ON))
        stale = ['[coach audit] approved at 9999999']  # an audit of an earlier head
        self.assertIn('needs a', land.decide(CI, change('scripts/x.py', sha='abc1234def', jobs=green, comments=stale), table(), ON))
        red = {**green, 'test (0/4)': 'failure'}
        self.assertEqual(land.decide(CI, change('scripts/x.py', sha='abc1234def', jobs=red, comments=audited), table(), ON),
                         'class:ci needs every CI job green; test (0/4): failure')
        self.assertIn('Randy has not turned it on', land.decide(CI, change('scripts/x.py', sha='abc1234def', jobs=green, comments=audited), table(), {}))

    def test_a_revert_turns_plumbing_off_until_randy_turns_it_back_on(self):
        CI, green = {'agent', 'class:ci'}, {'check': 'success'}
        reverted = land.trust.judge([{'number': 9, 'cls': 'ci', 'merged_at': '2026-12-15T08:00:00Z', 'sent_back_at': None, 'shas': {'9m'},
                                      'commits': []}], [('2026-12-15T09:00:00Z', '9m')])[0]
        ready = change('scripts/x.py', sha='abc1234', jobs=green, comments=['[coach audit] approved at abc1234'])
        self.assertIn('class:ci auto-merge is off since #9 reverted', land.decide(CI, ready, reverted, ON))
        self.assertIsNone(land.decide(CI, ready, reverted, {**ON, 'ci': '2026-12-15T10:00:00Z'}))


class LandTests(unittest.TestCase):
    def test_it_judges_the_head_it_merges_and_merges_only_that_head(self):
        calls, judged, pr = [], [], {'labels': [{'name': n} for n in TESTS], 'state': 'OPEN', 'isDraft': False,
                                     'headRefOid': 'abc123', 'baseRefName': 'main', 'comments': []}

        def fake_gh(*args, check=True):
            calls.append(args)
            return land.subprocess.CompletedProcess(args, 0, json.dumps(pr) if args[:2] == ('pr', 'view') else '', '')

        def late(*a, **k):
            raise land.Deadline('planted')
        saved = land.gh, land.wait, land.contracts.gather, land.trust.classed_prs, land.trust.judge, land.trust.main_reverts, land.trust.turned_on, land.verdict
        land.gh, land.wait = fake_gh, late
        land.verdict = lambda number, base, head: []
        land.contracts.gather = lambda base, head: judged.append((base, head)) or change('tests/test_x.py')
        land.trust.classed_prs, land.trust.judge, land.trust.main_reverts = lambda: ([], None), lambda *a: (table(), None), lambda: []
        land.trust.turned_on = lambda: ON
        try:
            self.assertEqual(land.land(18, 1), 2)
        finally:
            land.gh, land.wait, land.contracts.gather, land.trust.classed_prs, land.trust.judge, land.trust.main_reverts, land.trust.turned_on, land.verdict = saved
        self.assertEqual(judged, [('main', 'abc123')])
        said = [i for i, c in enumerate(calls) if c[:2] == ('pr', 'comment') and 'landed by scripts/land.py at abc123' in c]
        first_merge = min(i for i, c in enumerate(calls) if c[:2] == ('pr', 'merge'))
        self.assertTrue(said and said[0] < first_merge, 'land.py marks its merge before it merges')
        merges = [c for c in calls if c[:2] == ('pr', 'merge') and '--disable-auto' not in c]
        self.assertTrue(merges, calls)
        self.assertTrue(all(c[c.index('--match-head-commit') + 1] == 'abc123' for c in merges if '--match-head-commit' in c), merges)
        self.assertTrue(all('--match-head-commit' in c for c in merges), merges)


    def run_ci(self, comments):
        """land.land on a green class:ci PR whose audit line is only in these pull request comments: its gh calls."""
        calls, pr = [], {'labels': [{'name': n} for n in ('agent', 'class:ci')], 'state': 'OPEN', 'isDraft': False,
                         'headRefOid': 'abc1234def', 'baseRefName': 'main', 'comments': comments}

        def fake_gh(*args, check=True):
            calls.append(args)
            return land.subprocess.CompletedProcess(args, 0, json.dumps(pr) if args[:2] == ('pr', 'view') else '', '')

        waits = []

        def wait(*a, **k):  # CI is done at once; then the wait for the merge itself ends the run
            waits.append(a)
            if len(waits) > 1:
                raise land.Deadline('planted')
        green = {'check': 'success', 'test (0/4)': 'success'}
        saved = land.gh, land.wait, land.contracts.gather, land.contracts.jobs, land.trust.classed_prs, land.trust.judge, land.trust.main_reverts, land.trust.turned_on, land.verdict
        land.gh, land.wait, land.contracts.jobs = fake_gh, wait, lambda head: green
        land.verdict = lambda number, base, head: []
        land.contracts.gather = lambda base, head: change('scripts/x.py', sha=head, jobs=green)
        land.trust.classed_prs, land.trust.judge, land.trust.main_reverts = lambda: ([], None), lambda *a: (table(), None), lambda: []
        land.trust.turned_on = lambda: ON
        try:
            land.land(58, 1)
        finally:
            land.gh, land.wait, land.contracts.gather, land.contracts.jobs, land.trust.classed_prs, land.trust.judge, land.trust.main_reverts, land.trust.turned_on, land.verdict = saved
        return [c for c in calls if c[:2] == ('pr', 'merge') and '--disable-auto' not in c]

    def test_a_strangers_audit_at_the_head_merges_nothing(self):
        # A public repo: anyone may post the coach's line on an agent's pull request, at its head, before any review.
        self.assertEqual(self.run_ci([{'author': {'login': 'stranger'}, 'body': '[coach audit] approved at abc1234'}]), [])

    def test_the_owners_audit_at_the_head_lands(self):
        self.assertTrue(self.run_ci([{'author': {'login': land.contracts.OWNER}, 'body': '[coach audit] approved at abc1234'}]))


class RetryTests(unittest.TestCase):
    """#62: a dropped connection mid-land is tried again; a 4xx, and every write, is not."""
    def gh_answers(self, *answers):
        """land.gh with gh answering (code, stderr) in turn; the argvs it ran, and the waits between."""
        calls, waits, left = [], [], list(answers)

        def run(argv, **k):
            calls.append(argv)
            code, err = left.pop(0)
            return land.subprocess.CompletedProcess(argv, code, '{}' if code == 0 else '', err)
        saved = land.ghread.subprocess.run, land.subprocess.run, land.ghread.time.sleep
        land.ghread.subprocess.run = land.subprocess.run = run
        land.ghread.time.sleep = waits.append
        self.addCleanup(setattr, land.ghread.time, 'sleep', saved[2])
        self.addCleanup(setattr, land.subprocess, 'run', saved[1])
        self.addCleanup(setattr, land.ghread.subprocess, 'run', saved[0])
        return calls, waits

    RESET = (1, 'Post "https://api.github.com/graphql": read tcp: connection reset by peer')

    def test_a_read_that_drops_is_tried_again_and_goes_on(self):
        calls, waits = self.gh_answers(self.RESET, self.RESET, (0, ''))
        self.assertEqual(land.gh('pr', 'view', '61', '--json', 'state').returncode, 0)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(waits), 2)

    def test_an_api_read_that_drops_is_tried_again_in_trust_and_contracts_too(self):
        self.gh_answers(self.RESET, (0, '[]'), self.RESET, (0, 'x'))
        land.trust.api('repos/x/pulls')
        self.assertEqual(land.contracts.gh('api', 'repos/x'), '{}')

    def test_a_404_is_not_tried_again_so_a_missing_file_reads_as_missing(self):
        calls, _ = self.gh_answers((1, 'gh: Not Found (HTTP 404)'))
        self.assertIsNone(land.contracts.content('scripts/gone.py', 'main'))
        self.assertEqual(len(calls), 1)

    def test_a_rate_limit_is_tried_again(self):
        calls, _ = self.gh_answers((1, 'gh: API rate limit exceeded (HTTP 429)'), (0, ''))
        self.assertEqual(land.gh('api', 'repos/x').returncode, 0)
        self.assertEqual(len(calls), 2)

    def test_a_read_that_never_answers_still_fails_after_four_tries(self):
        calls, _ = self.gh_answers(*[self.RESET] * 4)
        with self.assertRaises(land.subprocess.CalledProcessError):
            land.gh('pr', 'view', '61')
        self.assertEqual(len(calls), 4)

    def test_a_write_is_run_once(self):
        # A retried merge, comment, rerun or issue could happen twice.
        for write in (('pr', 'merge', '61', '--auto'), ('pr', 'comment', '61', '--body', 'x'), ('run', 'rerun', '1'), ('issue', 'create')):
            calls, _ = self.gh_answers(self.RESET)
            self.assertEqual(land.gh(*write, check=False).returncode, 1)
            self.assertEqual(len(calls), 1, write)

    def test_the_waits_between_four_failed_tries_are_two_four_and_eight_seconds(self):
        calls, waits = self.gh_answers(*[self.RESET] * 4)
        self.assertEqual(land.ghread.read('pr', 'view', '61').returncode, 1)
        self.assertEqual(waits, [2, 4, 8])
        self.assertEqual(len(calls), 4)

    def test_a_read_that_answers_on_the_second_try_waits_two_seconds(self):
        calls, waits = self.gh_answers(self.RESET, (0, ''))
        self.assertEqual(land.gh('pr', 'view', '61').returncode, 0)
        self.assertEqual(waits, [2])
        self.assertEqual(len(calls), 2)

    def test_a_forbidden_or_invalid_read_is_not_tried_again(self):
        for stderr in ('gh: Forbidden (HTTP 403)', 'gh: Validation Failed (HTTP 422)'):
            calls, waits = self.gh_answers((1, stderr), (1, stderr))
            with self.assertRaises(land.subprocess.CalledProcessError):
                land.gh('pr', 'view', '61')
            self.assertEqual(len(calls), 1, stderr)
            self.assertEqual(waits, [], stderr)

    def test_a_server_error_is_tried_again(self):
        for stderr in ('gh: HTTP 502: Bad Gateway (HTTP 502)', 'gh: HTTP 500: Internal Server Error (HTTP 500)'):
            calls, waits = self.gh_answers((1, stderr), (0, ''))
            self.assertEqual(land.gh('api', 'repos/x').returncode, 0, stderr)
            self.assertEqual(len(calls), 2, stderr)
            self.assertEqual(waits, [2], stderr)

    def test_client_error_matches_a_parenthesized_4xx_except_429(self):
        for stderr in ('gh: Not Found (HTTP 404)', 'gh: Unavailable For Legal Reasons (HTTP 451)'):
            self.assertIsNotNone(land.ghread.CLIENT_ERROR.search(stderr), stderr)
        for stderr in ('gh: API rate limit exceeded (HTTP 429)', 'gh: HTTP 502: Bad Gateway (HTTP 502)',
                       'gh: Not Found HTTP 404', 'HTTP 404'):
            self.assertIsNone(land.ghread.CLIENT_ERROR.search(stderr), stderr)

    def test_read_returns_the_fourth_failure_with_its_stderr(self):
        calls, _ = self.gh_answers((1, 'drop one'), (1, 'drop two'), (1, 'drop three'), (1, 'drop four'))
        r = land.ghread.read('pr', 'view', '61')
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr, 'drop four')
        self.assertEqual(len(calls), 4)


class MergedTests(unittest.TestCase):
    def test_run_again_on_a_merged_pull_request_it_only_says_so(self):
        # Run a second time, say after a deadline: the pull request merged meanwhile. Nothing to arm, rerun or file.
        calls, pr = [], {'labels': [{'name': n} for n in TESTS], 'state': 'MERGED', 'isDraft': False,
                         'headRefOid': 'abc123', 'baseRefName': 'main', 'mergeCommit': {'oid': 'def456'}}

        def fake_gh(*args, check=True):
            calls.append(args)
            out = json.dumps(pr) if args[:2] == ('pr', 'view') else '[]' if args[0] == 'api' else ''
            return land.subprocess.CompletedProcess(args, 0, out, '')

        def late(*a, **k):
            raise land.Deadline('planted')
        saved = land.gh, land.wait, land.trust.classed_prs, land.trust.judge, land.trust.main_reverts
        land.gh, land.wait = fake_gh, late
        land.trust.classed_prs, land.trust.judge, land.trust.main_reverts = lambda: ([], None), lambda *a: (table(tests=3), None), lambda: []
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                self.assertEqual(land.land(18, 1), 1)
        finally:
            land.gh, land.wait, land.trust.classed_prs, land.trust.judge, land.trust.main_reverts = saved
        self.assertEqual(out.getvalue(), '#18 is merged\n')
        acted = [c for c in calls if c[:2] in (('pr', 'merge'), ('pr', 'ready'), ('run', 'rerun'), ('issue', 'create'))]
        self.assertEqual(acted, [])


class FlakeTests(unittest.TestCase):
    def test_the_flake_issue_names_each_failing_test_from_the_job_logs(self):
        # Like the real gh, this one prints no job log holding terminal escapes unless asked to.
        log = '2026-12-15T03:12:00.0Z == test_low_memory.py\n2026-12-15T03:12:30.0Z \x1b[31mwarning\x1b[0m\n2026-12-15T03:13:00.0Z FAIL: test_popup (__main__.LowMemoryTests.test_popup)\n'
        created = []

        def fake_gh(*args, check=True):
            if args[0] == 'api' and args[-1].endswith('/logs'):
                if '--allow-escape-sequences' not in args:
                    if check:
                        raise land.subprocess.CalledProcessError(1, args)
                    return land.subprocess.CompletedProcess(args, 1, 'the response contains terminal escape sequences', '')
                return land.subprocess.CompletedProcess(args, 0, log, '')
            if args[0] == 'api':
                return land.subprocess.CompletedProcess(args, 0, json.dumps([{'jobs': [{'id': 7, 'name': 'test (2/4)', 'conclusion': 'failure'}]}]), '')
            created.append(args)
            return land.subprocess.CompletedProcess(args, 0, 'https://github.com/x/y/issues/1\n', '')
        saved, land.gh = land.gh, fake_gh
        try:
            land.file_flake(18, {'id': 1, 'html_url': 'https://github.com/x/y/actions/runs/1'})
        finally:
            land.gh = saved
        issue = ' '.join(created[0])
        self.assertIn('test_low_memory LowMemoryTests.test_popup', issue)


class WaitTests(unittest.TestCase):
    def test_every_wait_has_a_deadline_that_is_reported(self):
        clock = [0.0]

        def sleep(seconds):
            self.assertLess(clock[0], 3600, 'the wait went on past its deadline')
            clock[0] += seconds
        with self.assertRaises(land.Deadline) as late:
            land.wait(lambda: None, '#20 merging', 2, now=lambda: clock[0], sleep=sleep)
        self.assertEqual(str(late.exception), '#20 merging: not done after 2 min')
        self.assertLessEqual(clock[0], 2 * 60 + 30)

    def test_a_wait_that_finishes_returns_its_value(self):
        answers = iter([None, None, 'abc'])
        self.assertEqual(land.wait(lambda: next(answers), 'x', 1, now=lambda: 0, sleep=lambda s: None), 'abc')


class GuardTests(unittest.TestCase):
    def test_gh_refuses_admin_before_running_anything(self):
        ran = []
        real, land.subprocess.run = land.subprocess.run, lambda *a, **k: ran.append(a)  # never the real gh
        try:
            for args in (('pr', 'merge', '0', '--admin'), ('pr', 'merge', '0', '--admin=true')):
                with self.assertRaises(ValueError):
                    land.gh(*args)
        finally:
            land.subprocess.run = real
        self.assertEqual(ran, [])

    def test_the_script_never_passes_admin(self):
        uses = [line for line in SCRIPT.read_text().splitlines() if '--admin' in line]
        self.assertEqual(len(uses), 3, uses)  # the docstring, the guard and its message
        self.assertTrue(all(re.search(r"Never --admin|startswith\('--admin'\)|with --admin'", line) for line in uses), uses)

    def test_its_log_is_written_line_by_line(self):
        self.assertIn('sys.stdout.reconfigure(line_buffering=True)', SCRIPT.read_text().split('def main():')[1].split('\n')[1])

    def test_a_red_runs_failing_tests_are_named_with_their_suite(self):
        log = ('2026-12-14T12:20:01.1Z == test_daemon.py\n2026-12-14T12:20:02.1Z ...\n'
               '2026-12-14T12:21:00.5Z == test_resource_cleanup.py\n'
               '2026-12-14T12:21:30.5Z ERROR: test_repeated_stop (__main__.ResourceCleanupTests.test_repeated_stop)\n'
               '2026-12-14T12:21:31.5Z FAIL: test_b (__main__.ResourceCleanupTests.test_b)\n')
        self.assertEqual(land.failing_tests(log), ['test_resource_cleanup ResourceCleanupTests.test_b',
                                                   'test_resource_cleanup ResourceCleanupTests.test_repeated_stop'])


class LogAndRunTests(unittest.TestCase):
    """failing_tests() names the tests a job log failed; label_class() picks a pull request's class; ci_run() finds a commit's run."""

    def test_a_failure_under_a_suite_heading_is_named_with_its_class(self):
        log = ('2026-12-16T08:29:36.9686250Z == test_daemon.py\n'
               '2026-12-16T08:29:40.1234560Z FAIL: test_x (__main__.SignInTests.test_x)\n')
        self.assertEqual(land.failing_tests(log), ['test_daemon SignInTests.test_x'])

    def test_an_errored_test_is_named_like_a_failed_one(self):
        log = ('== test_daemon.py\n'
               'ERROR: test_y (__main__.SignInTests.test_y)\n'
               'FAIL: test_x (__main__.SignInTests.test_x)\n')
        self.assertEqual(land.failing_tests(log), ['test_daemon SignInTests.test_x', 'test_daemon SignInTests.test_y'])

    def test_githubs_timestamp_prefix_on_every_line_is_ignored(self):
        stamped = ('2026-12-16T08:29:36.9686250Z == test_daemon.py\n'
                   '2026-12-16T08:29:40.1234560Z FAIL: test_x (__main__.SignInTests.test_x)\n'
                   '2026-12-16T08:29:41Z ERROR: test_y (__main__.SignInTests.test_y)\n')
        plain = ('== test_daemon.py\nFAIL: test_x (__main__.SignInTests.test_x)\nERROR: test_y (__main__.SignInTests.test_y)\n')
        self.assertEqual(land.failing_tests(stamped), land.failing_tests(plain))
        self.assertEqual(land.failing_tests(stamped), ['test_daemon SignInTests.test_x', 'test_daemon SignInTests.test_y'])

    def test_a_shell_suite_heading_names_its_suite_without_the_extension(self):
        log = ('== run.sh\nFAIL: test_c (__main__.ShellTests.test_c)\n')
        self.assertEqual(land.failing_tests(log), ['run ShellTests.test_c'])

    def test_a_failure_before_any_heading_belongs_to_no_suite(self):
        log = 'FAIL: test_x (__main__.SignInTests.test_x)\n'
        self.assertEqual(land.failing_tests(log), ['? SignInTests.test_x'])

    def test_a_test_named_twice_is_listed_once_and_the_list_is_sorted(self):
        log = ('== test_z.py\nFAIL: test_z (__main__.ZTests.test_z)\n'
               '== test_z.py\nFAIL: test_z (__main__.ZTests.test_z)\n'
               '== test_a.py\nFAIL: test_a (__main__.ATests.test_a)\n')
        self.assertEqual(land.failing_tests(log), ['test_a ATests.test_a', 'test_z ZTests.test_z'])

    def test_agent_with_exactly_one_class_label_names_that_class(self):
        for cls in ('tests', 'lint', 'bugfix', 'feature', 'ci'):
            self.assertEqual(land.label_class({'agent', f'class:{cls}'}), cls)

    def test_without_a_class_label_there_is_no_class(self):
        self.assertIsNone(land.label_class(set()))
        self.assertIsNone(land.label_class({'agent'}))
        self.assertIsNone(land.label_class({'class:tests'}))  # a class: label without agent is not enough
        self.assertIsNone(land.label_class({'agent', 'class:docs'}))

    def test_two_class_labels_leave_the_pull_request_without_a_class(self):
        self.assertIsNone(land.label_class({'agent', 'class:tests', 'class:ci'}))
        self.assertIsNone(land.label_class({'class:tests', 'class:ci'}))

    def ci_runs(self, runs):
        """land.api answering with these workflow runs; the path ci_run asked for."""
        asked = []

        def fake_api(path):
            asked.append(path)
            return [{'workflow_runs': runs}]

        with mock.patch.object(land, 'api', side_effect=fake_api):
            run = land.ci_run('abc1234def')
        return run, asked

    def test_a_commit_s_ci_run_is_the_one_created_last(self):
        older = {'id': 1, 'created_at': '2026-12-16T08:20:00Z', 'conclusion': 'failure'}
        newer = {'id': 2, 'created_at': '2026-12-16T08:30:00Z', 'status': 'in_progress'}
        newest = {'id': 3, 'created_at': '2026-12-16T08:40:00Z', 'conclusion': 'success'}
        run, asked = self.ci_runs([older, newest, newer])
        self.assertEqual(run, newest)
        self.assertEqual(asked, [f'repos/{land.REPO}/actions/workflows/ci.yml/runs?head_sha=abc1234def&per_page=20'])

    def test_a_commit_with_no_ci_run_has_none_to_wait_on(self):
        run, asked = self.ci_runs([])
        self.assertIsNone(run)
        self.assertIn('ci.yml', asked[0])
        self.assertIn('head_sha=abc1234def', asked[0])


class FileFlakeTests(unittest.TestCase):
    """file_flake() files a red run as a flake issue: whose logs it fetches, what the issue says, and how it is created."""

    RUN = {'id': 42, 'html_url': 'https://github.com/x/y/actions/runs/42'}
    JOBS = [
        {'id': 7, 'name': 'test (2/4)', 'conclusion': 'failure'},
        {'id': 10, 'name': 'test (3/4)', 'conclusion': 'failure'},
    ]
    LOGS = {
        7: '== test_a.py\nFAIL: test_a (__main__.ATests.test_a)\nFAIL: test_b (__main__.BTests.test_b)\n',
        10: '== test_a.py\nFAIL: test_b (__main__.BTests.test_b)\nERROR: test_c (__main__.CTests.test_c)\n',
    }
    TITLE = 'Red, then run again: test_a ATests.test_a, test_a BTests.test_b, test_a CTests.test_c (#18)'
    BODY = ('Pull request #18, run https://github.com/x/y/actions/runs/42: test (2/4), test (3/4) failed. '
            'land.py runs it once more; whether it passes then or not, this needs a follow-up: '
            'a test that fails 1 run in 15 can be a real bug (test_resource_cleanup, a9ac3d9).\n\n'
            '- test_a ATests.test_a\n- test_a BTests.test_b\n- test_a CTests.test_c')

    def flake(self, jobs, logs, run=RUN):
        """land.file_flake(18, run) with a fake gh; returns (url, issue args, log paths fetched)."""
        created, fetched = [], []

        def fake_gh(*args, check=True):
            if args[0] == 'api' and args[-1].endswith('/logs'):
                if '--allow-escape-sequences' not in args:  # like the real gh, a log is unreadable without the flag
                    raise land.subprocess.CalledProcessError(1, args)
                log = logs[int(args[-1].split('/')[-2])]
                fetched.append(args[-1])
                return land.subprocess.CompletedProcess(args, 0, log, '')
            if args[0] == 'api':
                return land.subprocess.CompletedProcess(args, 0, json.dumps([{'jobs': jobs}]), '')
            created.append(args)
            return land.subprocess.CompletedProcess(args, 0, 'https://github.com/x/y/issues/99\n', '')

        saved, land.gh = land.gh, fake_gh
        try:
            return land.file_flake(18, run), created, fetched
        finally:
            land.gh = saved

    def test_only_failed_jobs_have_their_logs_fetched(self):
        jobs = [
            {'id': 7, 'name': 'test (2/4)', 'conclusion': 'failure'},
            {'id': 8, 'name': 'test (1/4)', 'conclusion': 'success'},
            {'id': 9, 'name': 'lint', 'conclusion': 'cancelled'},
        ]
        logs = {7: self.LOGS[7], 8: self.LOGS[7], 9: self.LOGS[7]}  # every job names the same tests, so fetching any other log shows up
        _, created, fetched = self.flake(jobs, logs)
        self.assertEqual(fetched, [f'repos/{land.REPO}/actions/jobs/7/logs'])
        self.assertEqual(len(created), 1)

    def test_the_title_names_the_tests_sorted_and_each_listed_once(self):
        _, created, _ = self.flake(self.JOBS, self.LOGS)
        self.assertEqual(created[0][created[0].index('--title') + 1], self.TITLE)

    def test_a_title_without_a_named_test_names_the_failed_jobs(self):
        jobs = [
            {'id': 7, 'name': 'test (2/4)', 'conclusion': 'failure'},
            {'id': 10, 'name': 'test (3/4)', 'conclusion': 'failure'},
        ]
        logs = {7: '2026-12-15T03:12:00.0Z building wheels...\n', 10: '2026-12-15T03:12:00.0Z collecting coverage...\n'}
        _, created, _ = self.flake(jobs, logs)
        self.assertEqual(created[0][created[0].index('--title') + 1],
                         'Red, then run again: no failing test named in test (2/4), test (3/4) (#18)')

    def test_the_body_names_the_run_and_the_failed_jobs_and_lists_each_test(self):
        _, created, _ = self.flake(self.JOBS, self.LOGS)
        self.assertEqual(created[0][created[0].index('--body') + 1], self.BODY)

    def test_the_issue_is_created_with_the_right_arguments_and_the_url_is_returned_stripped(self):
        url, created, _ = self.flake(self.JOBS, self.LOGS)
        self.assertEqual(created, [('issue', 'create', '-R', land.REPO, '--label', 'flake',
                                    '--title', self.TITLE, '--body', self.BODY)])
        self.assertEqual(url, 'https://github.com/x/y/issues/99')


class LandFlowTests(unittest.TestCase):
    """land() once auto-merge is armed: the code it returns, the gh calls it makes and what it prints,
    with wait calling its ready function in a loop without sleeping."""

    HEAD = 'abc123def456'
    MERGED_SHA = 'def456789abc'
    ISSUE = 'https://github.com/x/y/issues/99'
    VIEW = ('pr', 'view', '18', '-R', land.REPO, '--json', 'labels,state,isDraft,headRefOid,baseRefName,comments')
    POLL = ('pr', 'view', '18', '-R', land.REPO, '--json', 'state,mergeCommit')
    ARM = ('pr', 'merge', '18', '-R', land.REPO, '--auto', '--merge', '--match-head-commit', HEAD)
    OFF = ('pr', 'merge', '18', '-R', land.REPO, '--disable-auto')

    def test_wait_at_its_end_does_not_raise_and_one_past_it_raises(self):
        slept = []
        answers = iter([None, 'done'])
        clock = iter([0.0, 60.0])  # end is 0 + 1 min; now() returns exactly end, which is not past it
        self.assertEqual(land.wait(lambda: next(answers), '#9 merging', 1, now=lambda: next(clock), sleep=slept.append), 'done')
        self.assertEqual(slept, [30], 'the wait slept and went on instead of raising')
        late_clock = iter([0.0, 60.5])  # one past end
        with self.assertRaises(land.Deadline) as late:
            land.wait(lambda: None, '#9 merging', 1, now=lambda: next(late_clock), sleep=slept.append)
        self.assertEqual(str(late.exception), '#9 merging: not done after 1 min')
        self.assertEqual(len(slept), 1, 'the deadline ended the wait without sleeping')

    def flow(self, polls, head_run=None, main_run=None, state='OPEN', red=None, undone=False):
        """land.land(18, 1) with gh, wait, ci_run and file_flake stubbed. polls: merged()'s pull request views,
        the last answer repeating. head_run: ci_run(head); main_run: ci_run of the merge commit.
        Returns (code, calls, printed, filed)."""
        calls, filed = [], []

        def fake_gh(*args, check=True):
            calls.append(args)
            if args[:2] != ('pr', 'view'):
                return land.subprocess.CompletedProcess(args, 0, '', '')
            if args[args.index('--json') + 1] != 'state,mergeCommit':
                return land.subprocess.CompletedProcess(args, 0, json.dumps(
                    {'labels': [{'name': n} for n in TESTS], 'state': state, 'isDraft': False,
                     'headRefOid': self.HEAD, 'baseRefName': 'main', 'comments': []}), '')
            poll = polls.pop(0) if len(polls) > 1 else polls[0]
            return land.subprocess.CompletedProcess(args, 0, json.dumps(
                {'state': poll, 'mergeCommit': {'oid': self.MERGED_SHA}}), '')

        def fast_wait(ready, what, minutes):
            for _ in range(20):  # ready is called directly in a loop, without sleeping; giving up is the deadline
                if (value := ready()) is not None:
                    return value
            raise land.Deadline(f'{what}: not done after {minutes:g} min')

        def fake_flake(number, run):
            filed.append((number, run))
            return self.ISSUE

        saved = (land.gh, land.wait, land.ci_run, land.file_flake, land.contracts.gather, land.verdict,
                 land.trust.classed_prs, land.trust.judge, land.trust.main_reverts, land.trust.turned_on)
        land.gh, land.wait, land.ci_run, land.file_flake = fake_gh, fast_wait, lambda sha: head_run if sha == self.HEAD else main_run, fake_flake
        land.verdict = lambda number, base, head: []
        land.contracts.gather = lambda base, head: change('tests/test_x.py')
        land.trust.classed_prs, land.trust.judge, land.trust.main_reverts = lambda: ([], None), lambda *a: (table(), None), lambda: []
        land.trust.turned_on = lambda: ON
        land.main_red = lambda: red
        self.addCleanup(setattr, land, 'main_red', lambda: None)
        checked = []
        saved_undoes, land.undoes = land.undoes, lambda r, h: checked.append((r, h)) or undone
        self.addCleanup(setattr, land, 'undoes', saved_undoes)
        self.undone_checks = checked
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                code = land.land(18, 1)
        finally:
            (land.gh, land.wait, land.ci_run, land.file_flake, land.contracts.gather, land.verdict,
             land.trust.classed_prs, land.trust.judge, land.trust.main_reverts, land.trust.turned_on) = saved
        return code, calls, out.getvalue(), filed

    def test_merged_first_try_with_a_green_main_run_lands(self):
        code, calls, said, filed = self.flow(polls=['MERGED'], main_run={'id': 500, 'status': 'completed', 'conclusion': 'success'})
        self.assertEqual(code, 0)
        self.assertEqual(calls, [self.VIEW,
                                 ('pr', 'comment', '18', '-R', land.REPO, '--body', f'{land.LANDED} {self.HEAD}'),
                                 self.ARM, self.POLL])
        self.assertEqual(said, f'#18: auto-merge on\n#18 merged as {self.MERGED_SHA[:7]}\nmain run 500: success\n')
        self.assertEqual(filed, [])

    def test_merged_with_a_red_main_run_returns_1(self):
        code, calls, said, filed = self.flow(polls=['MERGED'], main_run={'id': 500, 'status': 'completed', 'conclusion': 'failure'})
        self.assertEqual(code, 1)
        self.assertEqual(calls, [self.VIEW,
                                 ('pr', 'comment', '18', '-R', land.REPO, '--body', f'{land.LANDED} {self.HEAD}'),
                                 self.ARM, self.POLL])
        self.assertEqual(said, f'#18: auto-merge on\n#18 merged as {self.MERGED_SHA[:7]}\nmain run 500: failure\n')
        self.assertEqual(filed, [])

    def test_red_once_is_filed_rerun_and_then_merges(self):
        run = {'id': 42, 'status': 'completed', 'conclusion': 'failure', 'created_at': '2026-12-16T08:00:00Z'}
        code, calls, said, filed = self.flow(polls=['OPEN', 'MERGED'], head_run=run,
                                             main_run={'id': 500, 'status': 'completed', 'conclusion': 'success'})
        self.assertEqual(code, 0)
        self.assertEqual(filed, [(18, run)], 'the red run was filed once')
        self.assertEqual([c for c in calls if c[:2] == ('run', 'rerun')],
                         [('run', 'rerun', '42', '-R', land.REPO, '--failed')], 'the failed jobs were re-run once')
        self.assertEqual(said, f'#18: auto-merge on\n#18: red, filed {self.ISSUE}; running the failed jobs again\n'
                               f'#18 merged as {self.MERGED_SHA[:7]}\nmain run 500: success\n')

    def test_red_twice_turns_auto_merge_off_and_returns_1(self):
        run = {'id': 42, 'status': 'completed', 'conclusion': 'failure', 'created_at': '2026-12-16T08:00:00Z'}
        code, calls, said, filed = self.flow(polls=['OPEN', 'OPEN'], head_run=run)
        self.assertEqual(code, 1)
        self.assertEqual(filed, [(18, run)], 'the red run was filed once')
        self.assertEqual([c for c in calls if c[:2] == ('run', 'rerun')],
                         [('run', 'rerun', '42', '-R', land.REPO, '--failed')], 'the failed jobs were re-run once')
        self.assertEqual([c for c in calls if '--disable-auto' in c], [self.OFF], 'auto-merge was turned off once')
        self.assertEqual(said, f'#18: auto-merge on\n#18: red, filed {self.ISSUE}; running the failed jobs again\n'
                               '#18: red twice; auto-merge off, not landed\n')

    def test_a_deadline_while_merging_turns_auto_merge_off_and_returns_2(self):
        code, calls, said, filed = self.flow(polls=['OPEN'])  # the head's CI never settles, so merged() never answers
        self.assertEqual(code, 2)
        self.assertEqual(filed, [])
        self.assertEqual([c for c in calls if c[:2] == ('run', 'rerun')], [])
        self.assertEqual([c for c in calls if '--disable-auto' in c], [self.OFF], 'auto-merge was turned off once')
        self.assertEqual(said, f'#18: auto-merge on\nDEADLINE #18 merging: not done after 1 min; auto-merge off\n')

    def test_a_red_main_lands_nothing_but_its_exact_revert_and_otherwise_returns_2(self):
        code, calls, said, filed = self.flow(polls=['MERGED'], red='9f8e7d6c5b4a')
        self.assertEqual(code, 2)
        self.assertEqual(said, '#18: main is red at 9f8e7d6; nothing but its exact revert lands until a later main run is green\n')
        self.assertEqual(calls, [self.VIEW], 'no comment, no merge armed')
        self.assertEqual(filed, [])
        self.assertEqual(self.undone_checks, [('9f8e7d6c5b4a', self.HEAD)])
        code, calls, said, _ = self.flow(polls=['MERGED'], red='9f8e7d6c5b4a', undone=True,
                                         main_run={'id': 500, 'status': 'completed', 'conclusion': 'success'})
        self.assertEqual(code, 0)
        self.assertIn(self.ARM, calls)
        code, calls, said, _ = self.flow(polls=['MERGED'], main_run={'id': 500, 'status': 'completed', 'conclusion': 'success'})
        self.assertEqual((code, self.undone_checks), (0, []), 'a green main asks nothing about reverts')


    def test_main_red_reads_the_newest_finished_push_run_and_skips_cancelled_ones(self):
        cases = (([], None),
                 ([{'conclusion': 'success', 'head_sha': 'a1'}, {'conclusion': 'failure', 'head_sha': 'b2'}], None),
                 ([{'conclusion': 'failure', 'head_sha': 'a1'}, {'conclusion': 'success', 'head_sha': 'b2'}], 'a1'),
                 ([{'conclusion': 'cancelled', 'head_sha': 'a1'}, {'conclusion': 'failure', 'head_sha': 'b2'}], 'b2'),
                 ([{'conclusion': 'cancelled', 'head_sha': 'a1'}, {'conclusion': 'success', 'head_sha': 'b2'}], None))
        for runs, red in cases:
            read = []
            with self.subTest(runs=runs), mock.patch.object(land, 'api', lambda path: read.append(path) or [{'workflow_runs': runs}]):
                self.assertEqual(MAIN_RED(), red)
                self.assertEqual(read, [f'repos/{land.REPO}/actions/workflows/ci.yml/runs?branch=main&event=push&status=completed&per_page=10'])

    def test_a_pull_request_that_is_not_open_says_so_and_does_nothing_else(self):
        for state, word in (('MERGED', 'merged'), ('CLOSED', 'closed')):
            code, calls, said, filed = self.flow(polls=['OPEN'], state=state)
            self.assertEqual(code, 1, state)
            self.assertEqual(said, f'#18 is {word}\n', state)
            self.assertEqual(calls, [self.VIEW], f'nothing but the first view ran: {state}')
            self.assertEqual(filed, [], state)


class UndoesTests(unittest.TestCase):
    """land.undoes on a real repository with a local origin: only the exact inverse of main's red merge counts."""

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.work, capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, name, text, message):
        (Path(self.work) / name).write_text(text)
        self.git('add', name)
        self.git('commit', '-qm', message)
        return self.git('rev-parse', 'HEAD')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        origin, self.work = Path(tmp.name) / 'origin.git', Path(tmp.name) / 'work'
        subprocess.run(['git', 'init', '-q', '--bare', '-b', 'main', str(origin)], check=True)
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(self.work)], check=True)
        for key, value in (('user.name', 't'), ('user.email', 't@t'), ('commit.gpgsign', 'false')):
            self.git('config', key, value)
        self.git('remote', 'add', 'origin', str(origin))
        self.commit('a.txt', 'one\ntwo\nthree\n', 'base')
        self.git('checkout', '-qb', 'feature')
        self.commit('a.txt', 'one\nTWO\nthree\n', 'the change that turns main red')
        self.git('checkout', '-q', 'main')
        self.git('merge', '-q', '--no-ff', '-m', 'Merge the change', 'feature')
        self.red = self.git('rev-parse', 'HEAD')
        self.git('push', '-q', 'origin', 'main')
        cwd = Path.cwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, cwd)

    def branch(self, name):
        self.git('checkout', '-qb', name, self.red)

    def test_the_exact_revert_of_the_red_merge_undoes_it(self):
        self.branch('revert')
        self.git('revert', '--no-edit', '-m', '1', self.red)
        self.assertTrue(land.undoes(self.red, self.git('rev-parse', 'HEAD')))

    def test_a_revert_with_anything_more_does_not(self):
        self.branch('more')
        self.git('revert', '--no-edit', '-m', '1', self.red)
        self.commit('b.txt', 'extra\n', 'and one more thing')
        self.assertFalse(land.undoes(self.red, self.git('rev-parse', 'HEAD')))

    def test_a_different_fix_or_no_change_does_not(self):
        self.branch('fix')
        fix = self.commit('a.txt', 'one\nTwo\nthree\n', 'Revert "the change that turns main red"')  # a revert by title only
        self.assertFalse(land.undoes(self.red, fix))
        self.assertFalse(land.undoes(self.red, self.red))  # nothing changed since main

    def test_an_empty_red_commit_has_no_revert(self):
        self.git('commit', '-q', '--allow-empty', '-m', 'an empty commit main went red on')
        empty = self.git('rev-parse', 'HEAD')
        self.git('push', '-q', 'origin', 'main')
        self.assertFalse(land.undoes(empty, empty))  # neither changes anything: no patch, so no inverse to match


if __name__ == '__main__':
    unittest.main()
