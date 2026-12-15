"""scripts/land.py: which agent pull requests land without Randy, the deadline on every wait, and never --admin."""
import contextlib
import importlib.util
import io
import json
import re
import unittest
from pathlib import Path

import offline

SCRIPT = Path(__file__).resolve().parent.parent / 'scripts/land.py'
offline.engage()
spec = importlib.util.spec_from_file_location('land', SCRIPT)
land = importlib.util.module_from_spec(spec)
spec.loader.exec_module(land)


def table(**streaks):
    rows = {c: {'streak': 0, 'reset': None} for c in land.trust.CLASSES}
    for cls, streak in streaks.items():
        rows[cls] = {'streak': streak, 'reset': None} if isinstance(streak, int) else {'streak': streak[0], 'reset': streak[1]}
    return rows


TESTS = {'agent', 'class:tests'}


class DecideTests(unittest.TestCase):
    def test_a_pull_request_without_agent_and_one_class_is_refused(self):
        for labels in (set(), {'class:tests'}, {'agent'}, {'agent', 'class:tests', 'class:ci'}, {'agent', 'class:docs'}):
            self.assertIn('exactly one class', land.decide(labels, ['tests/test_x.py'], table()), labels)

    def test_class_tests_touching_sources_or_github_needs_randy_at_any_streak(self):
        for files in (['tests/a.py', 'Sources/Gate.swift'], ['.github/workflows/ci.yml'], ['tests/a.py', 'Sources/Old.swift']):
            self.assertIn('Randy reviews that', land.decide(TESTS, files, table(tests=50)), files)

    def test_under_its_threshold_class_tests_lands_only_inside_tests(self):
        self.assertIsNone(land.decide(TESTS, ['tests/test_a.py', 'tests/unit/main.swift'], table(tests=3)))
        self.assertIn('only inside tests/; this changes scripts/x.py', land.decide(TESTS, ['tests/a.py', 'scripts/x.py'], table(tests=4)))
        self.assertIsNone(land.decide(TESTS, ['tests/a.py', 'scripts/x.py'], table(tests=5)))

    def test_a_failure_turns_auto_merge_off_until_the_threshold_is_earned_again(self):
        failed = table(tests=(2, '#20 sent back 2026-12-20'))
        self.assertIn('streak of 2, under its 5', land.decide(TESTS, ['tests/a.py'], failed))

    def test_other_classes_land_at_their_threshold_and_ci_never(self):
        for cls, need in (('lint', 5), ('bugfix', 10), ('feature', 20)):
            labels = {'agent', f'class:{cls}'}
            self.assertIn(f'under its {need}', land.decide(labels, ['Sources/a.swift'], table(**{cls: need - 1})))
            self.assertIsNone(land.decide(labels, ['Sources/a.swift'], table(**{cls: need})))
        self.assertEqual(land.decide({'agent', 'class:ci'}, ['scripts/a.py'], table(ci=1000)), 'class:ci never auto-merges')


class LandTests(unittest.TestCase):
    def test_it_judges_the_head_it_merges_and_merges_only_that_head(self):
        # GitHub's file list for a pull request lags a push: it still names the old Sources/ change here.
        calls, pr = [], {'labels': [{'name': n} for n in TESTS], 'state': 'OPEN', 'isDraft': False,
                         'headRefOid': 'abc123', 'baseRefName': 'main'}
        answers = {'repos/randyren278/umbra/pulls/18/files?per_page=100': [[{'filename': 'Sources/Logo.swift'}]],
                   'repos/randyren278/umbra/compare/main...abc123?per_page=100': [{'files': [{'filename': 'tests/test_x.py'}]}]}

        def fake_gh(*args, check=True):
            calls.append(args)
            out = json.dumps(pr) if args[:2] == ('pr', 'view') else json.dumps(answers.get(args[-1], [])) if args[0] == 'api' else ''
            return land.subprocess.CompletedProcess(args, 0, out, '')

        def late(*a, **k):
            raise land.Deadline('planted')
        saved = land.gh, land.wait, land.trust.classed_prs, land.trust.judge, land.trust.main_reverts
        land.gh, land.wait = fake_gh, late
        land.trust.classed_prs, land.trust.judge, land.trust.main_reverts = lambda: ([], None), lambda *a: (table(tests=3), None), lambda: []
        try:
            self.assertEqual(land.land(18, 1), 2)
        finally:
            land.gh, land.wait, land.trust.classed_prs, land.trust.judge, land.trust.main_reverts = saved
        merges = [c for c in calls if c[:2] == ('pr', 'merge') and '--disable-auto' not in c]
        self.assertTrue(merges, calls)
        self.assertTrue(all(c[c.index('--match-head-commit') + 1] == 'abc123' for c in merges if '--match-head-commit' in c), merges)
        self.assertTrue(all('--match-head-commit' in c for c in merges), merges)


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


if __name__ == '__main__':
    unittest.main()
