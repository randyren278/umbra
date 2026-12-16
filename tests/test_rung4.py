#!/usr/bin/env python3
"""scripts/rung4.py: each row holds on good facts and fails on planted ones."""
import contextlib
import copy
import datetime
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import offline

ROOT = Path(__file__).resolve().parent.parent
offline.engage()  # rung4.py asks gh about PRs and runs: no suite reaches GitHub (tests/offline.py)
spec = importlib.util.spec_from_file_location('rung4', ROOT / 'scripts/rung4.py')
rung4 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rung4)

ROW = {c: {'merged': 5, 'clean': 5, 'fail rate': 0, 'streak': 5, 'reset': None, 'failures': []} for c in rung4.CLASSES}
GOOD = {
    'on': {c: '2026-12-15T00:00:00Z' for c in rung4.CLASSES},
    'table': ROW,
    'prs': [{'number': n, 'cls': 'tests', 'merged_at': f'2026-12-16T00:{n:02d}:00Z'} for n in range(1, 21)],
    'verdicts': {str(n): [] for n in range(1, 21)},
    'merges': [{'number': 1, 'landed': True, 'constitution': False, 'changed': False},
               {'number': 2, 'landed': False, 'constitution': True, 'changed': False}],
    'red': [{'id': 11, 'branch': 'ci-x', 'cause': 'fixed by a later push'}, {'id': 12, 'branch': 'main', 'cause': 'reverted'}],
    'time': {'latest': 900, 'ceiling': 1200},
    'sent_back': [{'number': 26, 'check': 'check for #26: test_lint_refuses_a_grown_baseline'}],
}


def failing(facts, bar=20):
    return [name for name, holds, _ in rung4.rows(facts, bar) if not holds]


def plant(**changes):
    facts = copy.deepcopy(GOOD)
    for path, value in changes.items():
        *keys, last = path.split('__')
        target = facts
        for key in keys:
            target = target[key]
        target[last] = value
    return facts


class RowTests(unittest.TestCase):
    def test_good_facts_hold_every_row(self):
        self.assertEqual(failing(GOOD), [])

    def test_a_class_turned_off_or_never_on_fails_the_first_row(self):
        self.assertEqual(failing(plant(on__feature=None) | {'on': {c: t for c, t in GOOD['on'].items() if c != 'feature'}}), ['every class merges itself'])
        reverted = plant(table__ci={**ROW['ci'], 'failures': [('2026-12-16T00:00:00Z', '#9 reverted 2026-12-16')]})
        self.assertEqual(failing(reverted), ['every class merges itself'])

    def test_a_merge_that_was_not_clean_or_too_few_merges_fail_first_try(self):
        self.assertEqual(failing(plant(verdicts__7=['sent back'])), ['first try'])
        self.assertEqual(failing(GOOD, bar=21), ['first try'])

    def test_a_click_outside_the_constitution_fails_and_one_inside_does_not(self):
        self.assertEqual(failing(plant(merges=[{'number': 3, 'landed': False, 'constitution': False, 'changed': True}])), ["Randy's clicks"])
        _, _, detail = rung4.rows(plant(merges=[{'number': 3, 'landed': False, 'constitution': False, 'changed': True}]), 20)[2]
        self.assertIn('#3 other (changed first)', detail)

    def test_an_untraced_red_run_or_a_flake_fails(self):
        self.assertEqual(failing(plant(red=[{'id': 13, 'branch': 'main', 'cause': None}])), ['red means a real break'])
        self.assertEqual(failing(plant(red=[{'id': 14, 'branch': 'ci-y', 'cause': 'flake'}])), ['red means a real break'])

    def test_a_run_over_the_ceiling_or_none_to_time_fails(self):
        self.assertEqual(failing(plant(time={'latest': 1300, 'ceiling': 1200})), ['time to green'])
        self.assertEqual(failing(plant(time={'latest': None, 'ceiling': 1200})), ['time to green'])

    def test_a_send_back_without_a_check_fails(self):
        self.assertEqual(failing(plant(sent_back=[{'number': 26, 'check': None}])), ['coach interventions'])

    def test_first_try_with_fewer_merges_than_the_bar_fails(self):
        f = {'prs': [{'number': 1, 'merged_at': '2026-12-16T00:00:00Z'},
                     {'number': 2, 'merged_at': '2026-12-16T01:00:00Z'}],
             'verdicts': {'1': [], '2': []},
             'table': {'tests': {'streak': 1}, 'lint': {'streak': 2}, 'bugfix': {'streak': 3},
                       'feature': {'streak': 4}, 'ci': {'streak': 5}}}
        self.assertEqual(rung4.first_try(f, 3),
                         (False, 'only 2 agent merges, the bar is 3; streaks: tests 1, lint 2, bugfix 3, feature 4, ci 5'))

    def test_first_try_ignores_pull_requests_that_never_merged(self):
        f = {'prs': [{'number': 1, 'merged_at': '2026-12-16T00:00:00Z'},
                     {'number': 2, 'merged_at': None}],
             'verdicts': {'1': [], '2': []},
             'table': {'tests': {'streak': 1}, 'lint': {'streak': 2}, 'bugfix': {'streak': 3},
                       'feature': {'streak': 4}, 'ci': {'streak': 5}}}
        self.assertEqual(rung4.first_try(f, 2),
                         (False, 'only 1 agent merges, the bar is 2; streaks: tests 1, lint 2, bugfix 3, feature 4, ci 5'))

    def test_first_try_judges_only_the_last_bar_merges_so_an_old_bad_one_outside_the_window_passes(self):
        f = {'prs': [{'number': 1, 'merged_at': '2026-12-10T00:00:00Z'},  # old and bad, outside the window
                     {'number': 2, 'merged_at': '2026-12-15T00:00:00Z'},
                     {'number': 3, 'merged_at': '2026-12-16T00:00:00Z'}],
             'verdicts': {'1': ['sent back'], '2': [], '3': []},
             'table': {'tests': {'streak': 1}, 'lint': {'streak': 2}, 'bugfix': {'streak': 3},
                       'feature': {'streak': 4}, 'ci': {'streak': 5}}}
        self.assertEqual(rung4.first_try(f, 2),
                         (True, 'last 2: 2 clean; streaks: tests 1, lint 2, bugfix 3, feature 4, ci 5'))

    def test_first_try_fails_on_a_bad_merge_inside_the_window_naming_it_and_its_verdicts(self):
        f = {'prs': [{'number': 1, 'merged_at': '2026-12-10T00:00:00Z'},  # old and clean, outside the window
                     {'number': 2, 'merged_at': '2026-12-15T00:00:00Z'},
                     {'number': 3, 'merged_at': '2026-12-16T00:00:00Z'}],
             'verdicts': {'1': [], '2': ['sent back', 'reverted'], '3': []},
             'table': {'tests': {'streak': 1}, 'lint': {'streak': 2}, 'bugfix': {'streak': 3},
                       'feature': {'streak': 4}, 'ci': {'streak': 5}}}
        self.assertEqual(rung4.first_try(f, 2),
                         (False, 'last 2: 1 clean; not: #2 sent back; reverted; streaks: tests 1, lint 2, bugfix 3, feature 4, ci 5'))

    def test_clicks_ignores_merges_land_py_already_made(self):
        f = {'merges': [{'number': 1, 'landed': True, 'constitution': False, 'changed': False}]}
        self.assertEqual(rung4.clicks(f), (True, '0 click(s), 0 outside the constitution: none'))

    def test_a_click_on_a_constitution_pull_request_passes(self):
        f = {'merges': [{'number': 2, 'landed': False, 'constitution': True, 'changed': False}]}
        self.assertEqual(rung4.clicks(f), (True, '1 click(s), 0 outside the constitution: #2 constitution'))

    def test_a_click_outside_the_constitution_fails(self):
        f = {'merges': [{'number': 3, 'landed': False, 'constitution': False, 'changed': False}]}
        self.assertEqual(rung4.clicks(f), (False, '1 click(s), 1 outside the constitution: #3 other'))

    def test_a_click_that_changed_something_first_is_marked_changed_first(self):
        f = {'merges': [{'number': 4, 'landed': False, 'constitution': True, 'changed': True}]}
        self.assertEqual(rung4.clicks(f), (True, '1 click(s), 0 outside the constitution: #4 constitution (changed first)'))

    def test_no_clicks_at_all_read_zero_and_none(self):
        self.assertEqual(rung4.clicks({'merges': []}), (True, '0 click(s), 0 outside the constitution: none'))

    def test_no_red_runs_passes_and_reads_none(self):
        self.assertEqual(rung4.red({'red': []}), (True, '0 red, 0 untraced, 0 flake(s): none'))

    def test_a_red_run_with_a_cause_that_is_not_a_flake_passes(self):
        f = {'red': [{'id': 11, 'branch': 'main', 'cause': 'reverted'}]}
        self.assertEqual(rung4.red(f), (True, '1 red, 0 untraced, 0 flake(s): 11 main: reverted'))

    def test_an_untraced_red_run_fails_and_is_shown_as_untraced(self):
        f = {'red': [{'id': 12, 'branch': 'ci-x', 'cause': None}]}
        self.assertEqual(rung4.red(f), (False, '1 red, 1 untraced, 0 flake(s): 12 ci-x: untraced'))

    def test_a_flaked_red_run_fails(self):
        f = {'red': [{'id': 13, 'branch': 'main', 'cause': 'flake'}]}
        self.assertEqual(rung4.red(f), (False, '1 red, 0 untraced, 1 flake(s): 13 main: flake'))

    def test_time_to_green_without_a_latest_green_run_fails(self):
        self.assertEqual(rung4.time_to_green({'time': {'latest': None, 'ceiling': 1200}}),
                         (False, 'no green main run with its tests to time'))

    def test_time_to_green_passes_at_the_ceiling_and_fails_one_second_over(self):
        self.assertEqual(rung4.time_to_green({'time': {'latest': 1200, 'ceiling': 1200}}),
                         (True, 'latest 20.0 min, ceiling 20.0 min'))
        self.assertEqual(rung4.time_to_green({'time': {'latest': 1201, 'ceiling': 1200}}),
                         (False, 'latest 20.0 min, ceiling 20.0 min'))

    def test_time_to_green_prints_minutes_to_one_decimal(self):
        self.assertEqual(rung4.time_to_green({'time': {'latest': 100, 'ceiling': 120}}),
                         (True, 'latest 1.7 min, ceiling 2.0 min'))

    def test_each_send_back_with_a_check_passes(self):
        f = {'sent_back': [{'number': 26, 'check': 'check for #26: test_lint_refuses_a_grown_baseline'}]}
        self.assertEqual(rung4.interventions(f),
                         (True, '1 sent back: #26: check for #26: test_lint_refuses_a_grown_baseline'))

    def test_a_send_back_with_no_check_fails_and_shows_no_check_named(self):
        f = {'sent_back': [{'number': 27, 'check': None}]}
        self.assertEqual(rung4.interventions(f), (False, '1 sent back: #27: no check named'))

    def test_no_send_backs_at_all_read_zero_and_none(self):
        self.assertEqual(rung4.interventions({'sent_back': []}), (True, '0 sent back: none'))


class CauseTests(unittest.TestCase):
    RUN = {'id': 49000000001, 'head_branch': 'ci-x', 'head_sha': 'a', 'created_at': '2026-12-16T01:00:00Z', 'conclusion': 'failure'}

    def test_a_red_run_is_traced_by_a_flake_issue_a_mention_or_new_code_that_went_green(self):
        self.assertEqual(rung4.cause(self.RUN, [], '', {'49000000001'}), 'flake')
        self.assertEqual(rung4.cause(self.RUN, [], 'run 49000000001 failed its time job', set()), 'named')
        fixed = {**self.RUN, 'id': 2, 'head_sha': 'b', 'created_at': '2026-12-16T02:00:00Z', 'conclusion': 'success'}
        self.assertEqual(rung4.cause(self.RUN, [fixed], '', set()), 'fixed by a later push')

    def test_green_again_on_the_same_code_is_not_a_cause(self):
        again = {**self.RUN, 'id': 2, 'created_at': '2026-12-16T02:00:00Z', 'conclusion': 'success'}  # a rerun of the same sha
        self.assertIsNone(rung4.cause(self.RUN, [again], '', set()))


SINCE = '2026-12-09T00:00:00Z'  # 2026-12-16 minus the 7 days gather() counts back
CLOSED_PULLS = f'repos/{rung4.REPO}/pulls?state=closed&per_page=100'
ISSUES_PATH = f'repos/{rung4.REPO}/issues?state=all&since={SINCE}&per_page=100'
NOTES_PATH = f'repos/{rung4.REPO}/issues/comments?since={SINCE}&per_page=100'
ALL_PULLS_PATH = f'repos/{rung4.REPO}/pulls?state=all&per_page=100'
RUNS_PATH = f'repos/{rung4.REPO}/actions/workflows/ci.yml/runs?created=>={SINCE[:10]}&per_page=100'


def ci_run(id, branch, sha, conclusion='failure'):
    return {'id': id, 'head_branch': branch, 'head_sha': sha, 'created_at': '2026-12-16T01:00:00Z', 'conclusion': conclusion}


def events_path(n):
    return f'repos/{rung4.REPO}/issues/{n}/events?per_page=100'


def comments_path(n):
    return f'repos/{rung4.REPO}/issues/{n}/comments?per_page=100'


def commits_path(n):
    return f'repos/{rung4.REPO}/pulls/{n}/commits?per_page=100'


def pull(number, merged_at):
    return {'number': number, 'cls': 'tests', 'merged_at': merged_at, 'sent_back_at': None,
            'base': {'sha': f'base-{number}'}, 'head': {'sha': f'head-{number}'}}


def commit(date, message):
    return {'commit': {'message': message, 'committer': {'date': date}}}


class Unreadable(Exception):
    """Stand-in for constitution.Unreadable, which gather() catches."""


class GatherTests(unittest.TestCase):
    def gathered(self, pages, prs=(), judge=(), gather_returns=None, gather_raises=None, reverts=(), recent=()):
        trust = SimpleNamespace(
            classed_prs=lambda: (list(prs), []),
            judge=lambda _prs, _reverts: ({}, {}),
            main_reverts=lambda: list(reverts),
            turned_on=lambda: {},
            AGENT=re.compile(r'^Agent: ', re.M),
            TRAILERS='2026-12-01T00:00:00Z',
        )

        def gather(base, head):
            if gather_raises is not None:
                raise gather_raises
            return gather_returns

        constitution = SimpleNamespace(gather=gather, judge=lambda _x: list(judge), Unreadable=Unreadable)
        ci_time = SimpleNamespace(recent_main=lambda: list(recent), ceiling=lambda _cap, _recent: 0,
                                  LIMITS=SimpleNamespace(read_text=lambda: '{"cap": 1200}'))
        fakes = {'trust': trust, 'constitution': constitution, 'ci_time': ci_time}

        def fake_module(name):
            if name not in fakes:
                raise AssertionError(f'no fake for module {name!r}')
            return fakes[name]

        stubbed = {
            f'repos/{rung4.REPO}/issues?state=all&since={SINCE}&per_page=100': [[]],
            f'repos/{rung4.REPO}/issues/comments?since={SINCE}&per_page=100': [[]],
            f'repos/{rung4.REPO}/pulls?state=all&per_page=100': [[]],
            f'repos/{rung4.REPO}/actions/workflows/ci.yml/runs?created=>={SINCE[:10]}&per_page=100': [{'workflow_runs': []}],
            **pages,
        }

        def fake_api(path):
            if path not in stubbed:
                raise AssertionError(f'no stub for {path!r}')
            return stubbed[path]

        def fake_run(cmd, **kwargs):
            if len(cmd) != 5 or cmd[:4] != ['git', 'fetch', '-q', 'origin'] or not re.fullmatch(r'pull/[1-9][0-9]*/head', cmd[4]):
                raise AssertionError(f'unexpected command {cmd!r}')
            return subprocess.CompletedProcess(cmd, 0)

        clock = SimpleNamespace(datetime=SimpleNamespace(now=lambda tz: datetime.datetime(2026, 12, 16, tzinfo=tz)),
                                timedelta=datetime.timedelta, UTC=datetime.UTC)
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(rung4, 'module', fake_module))
            stack.enter_context(mock.patch.object(rung4, 'api', fake_api))
            stack.enter_context(mock.patch.object(rung4.subprocess, 'run', fake_run))
            stack.enter_context(mock.patch.object(rung4, 'datetime', clock))
            return rung4.gather(7)

    def test_prs_merged_before_since_or_never_merged_stay_out_of_merges(self):
        pages = {CLOSED_PULLS: [[pull(1, '2026-12-08T12:00:00Z'), pull(2, None), pull(3, '2026-12-15T00:00:00Z')],
                                [pull(4, SINCE)]]}
        for n in (3, 4):
            pages[events_path(n)] = [[]]
            pages[comments_path(n)] = [[]]
            pages[commits_path(n)] = [[]]
        facts = self.gathered(pages)
        self.assertEqual(facts['merges'], [{'number': 3, 'landed': False, 'constitution': False, 'changed': False},
                                           {'number': 4, 'landed': False, 'constitution': False, 'changed': False}])


    def test_landed_is_true_for_an_auto_merge_event_or_the_owners_landed_comment(self):
        mark = f'{rung4.LANDED} 2026-12-15T01:00:00Z'
        pages = {CLOSED_PULLS: [[pull(n, '2026-12-15T00:00:00Z') for n in (1, 2, 3, 4)]]}
        pages[events_path(1)] = [[{'event': 'labeled'}, {'event': 'auto_merge_enabled'}]]
        pages[comments_path(1)] = [[]]
        pages[comments_path(2)] = [[{'body': mark, 'user': {'login': rung4.OWNER}}]]
        pages[comments_path(3)] = [[{'body': mark, 'user': {'login': 'some-else'}}]]
        pages[comments_path(4)] = [[{'body': 'thanks for the review', 'user': {'login': rung4.OWNER}}]]
        for n in (2, 3, 4):
            pages[events_path(n)] = [[]]
        for n in (1, 2, 3, 4):
            pages[commits_path(n)] = [[]]
        facts = self.gathered(pages)
        self.assertEqual([m['landed'] for m in facts['merges']], [True, True, False, False])


    def test_changed_is_true_only_for_a_commit_after_the_trailers_without_an_agent_line(self):
        pages = {CLOSED_PULLS: [[pull(1, '2026-12-15T00:00:00Z'), pull(2, '2026-12-15T00:00:00Z')]]}
        pages[commits_path(1)] = [[commit('2026-12-10T00:00:00Z', 'tighten the lint baseline')]]
        pages[commits_path(2)] = [[commit('2026-12-10T00:00:00Z', 'Agent: tighten the lint baseline'),
                                   commit('2026-11-30T00:00:00Z', 'a human commit, before the trailers line')]]
        for n in (1, 2):
            pages[events_path(n)] = [[]]
            pages[comments_path(n)] = [[]]
        facts = self.gathered(pages)
        self.assertEqual([m['changed'] for m in facts['merges']], [True, False])


    def test_constitution_is_true_when_judge_gives_a_reason_or_gather_is_unreadable(self):
        pages = {CLOSED_PULLS: [[pull(1, '2026-12-15T00:00:00Z')]],
                 events_path(1): [[]], comments_path(1): [[]], commits_path(1): [[]]}
        plain = self.gathered(pages)
        self.assertFalse(plain['merges'][0]['constitution'])
        judged = self.gathered(pages, judge=('a click outside the constitution',))
        self.assertTrue(judged['merges'][0]['constitution'])
        unreadable = self.gathered(pages, gather_raises=Unreadable('the rules file is gone'))
        self.assertTrue(unreadable['merges'][0]['constitution'])

    def test_red_lists_only_failures_on_main_or_an_agent_pull_requests_branch(self):
        pages = {
            CLOSED_PULLS: [[]],
            ALL_PULLS_PATH: [[{'head': {'ref': 'ci-agent'}, 'labels': [{'name': 'agent'}]},
                              {'head': {'ref': 'docs-only'}, 'labels': [{'name': 'docs'}]}]],  # a PR, but not an agent's
            RUNS_PATH: [{'workflow_runs': [ci_run(49000000001, 'main', 'sha-1'),
                                           ci_run(49000000002, 'ci-agent', 'sha-2'),
                                           ci_run(49000000003, 'docs-only', 'sha-3'),
                                           ci_run(49000000004, 'main', 'sha-1', 'success')]}],
        }
        facts = self.gathered(pages)
        self.assertEqual([(r['id'], r['branch']) for r in facts['red']],
                         [(49000000001, 'main'), (49000000002, 'ci-agent')])

    def test_a_failure_whose_sha_main_reverts_names_is_reverted(self):
        pages = {CLOSED_PULLS: [[]],
                 RUNS_PATH: [{'workflow_runs': [ci_run(49000000005, 'main', 'dead-beef'),
                                               ci_run(49000000006, 'main', 'live-thing')]}]}
        facts = self.gathered(pages, reverts=[('2026-12-15T00:00:00Z', 'dead-beef')])
        self.assertEqual(facts['red'], [{'id': 49000000005, 'branch': 'main', 'cause': 'reverted'},
                                        {'id': 49000000006, 'branch': 'main', 'cause': None}])

    def test_a_failure_named_in_a_flake_issue_is_a_flake(self):
        pages = {CLOSED_PULLS: [[]],
                 ISSUES_PATH: [[{'body': 'run 49000000007 went red on its own and green again', 'labels': [{'name': 'flake'}]}]],
                 RUNS_PATH: [{'workflow_runs': [ci_run(49000000007, 'main', 'sha-7')]}]}
        facts = self.gathered(pages)
        self.assertEqual(facts['red'], [{'id': 49000000007, 'branch': 'main', 'cause': 'flake'}])

    def test_a_failure_named_in_another_issue_or_a_comment_body_is_named(self):
        pages = {CLOSED_PULLS: [[]],
                 ISSUES_PATH: [[{'body': 'run 49000000008 broke the build', 'labels': [{'name': 'bug'}]}]],
                 NOTES_PATH: [[{'body': 'rerunning 49000000009; it timed out'}]],
                 RUNS_PATH: [{'workflow_runs': [ci_run(49000000008, 'main', 'sha-8'),
                                               ci_run(49000000009, 'main', 'sha-9')]}]}
        facts = self.gathered(pages)
        self.assertEqual(facts['red'], [{'id': 49000000008, 'branch': 'main', 'cause': 'named'},
                                        {'id': 49000000009, 'branch': 'main', 'cause': 'named'}])

    def test_a_sent_back_before_since_stays_out_of_sent_back(self):
        stale = pull(26, '2026-12-15T00:00:00Z')
        stale['sent_back_at'] = '2026-12-08T12:00:00Z'  # the day before SINCE
        kept = pull(27, '2026-12-15T00:00:00Z')
        kept['sent_back_at'] = SINCE
        never = pull(28, '2026-12-15T00:00:00Z')  # sent_back_at is None, nothing was ever sent back
        facts = self.gathered({CLOSED_PULLS: [[]]}, prs=[stale, kept, never])
        self.assertEqual(facts['sent_back'], [{'number': 27, 'check': None}])

    def test_a_mention_counts_as_a_check_today(self):
        sent = pull(26, '2026-12-15T00:00:00Z')
        sent['sent_back_at'] = '2026-12-15T01:00:00Z'
        pages = {CLOSED_PULLS: [[]],
                 ISSUES_PATH: [[{'body': 'Check for #26: test_a_mention_counts_as_a_check_today', 'labels': []}]]}
        facts = self.gathered(pages, prs=[sent])
        # rung4 counts a mention, not a merged check; tightening is Randy's (morning list)
        self.assertEqual(facts['sent_back'], [{'number': 26, 'check': 'Check for #26: test_a_mention_counts_as_a_check_today'}])

    def test_a_no_check_line_with_why_counts_as_a_check(self):
        sent = pull(26, '2026-12-15T00:00:00Z')
        sent['sent_back_at'] = '2026-12-15T01:00:00Z'
        pages = {CLOSED_PULLS: [[]],
                 ISSUES_PATH: [[{'body': 'no check for #26, because it was a typo', 'labels': []}]]}
        facts = self.gathered(pages, prs=[sent])
        self.assertEqual(facts['sent_back'], [{'number': 26, 'check': 'no check for #26, because it was a typo'}])

    def test_a_mention_of_a_different_number_leaves_the_check_none(self):
        sent = pull(26, '2026-12-15T00:00:00Z')
        sent['sent_back_at'] = '2026-12-15T01:00:00Z'
        pages = {CLOSED_PULLS: [[]],
                 ISSUES_PATH: [[{'body': 'Check for #27: something else entirely', 'labels': []},
                               {'body': 'Check for #260: a number that starts with 26', 'labels': []}]]}
        facts = self.gathered(pages, prs=[sent])
        self.assertEqual(facts['sent_back'], [{'number': 26, 'check': None}])

    def test_time_latest_is_the_first_recent_main_run_or_none_when_there_are_none(self):
        empty = self.gathered({CLOSED_PULLS: [[]]})
        self.assertIsNone(empty['time']['latest'])
        timed = self.gathered({CLOSED_PULLS: [[]]}, recent=[300, 400])
        self.assertEqual(timed['time']['latest'], 300)


class CommandLineTests(unittest.TestCase):
    def test_it_exits_0_only_when_every_row_holds(self):
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as good:
            json.dump(GOOD, good)
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as bad:
            json.dump(plant(time={'latest': 1300, 'ceiling': 1200}), bad)
        run = lambda path: subprocess.run([sys.executable, str(ROOT / 'scripts/rung4.py'), '--facts', path], capture_output=True, text=True)
        ok, fail = run(good.name), run(bad.name)
        self.assertEqual((ok.returncode, ok.stdout.splitlines()[-1]), (0, 'rung 4: every row holds'))
        self.assertEqual((fail.returncode, fail.stdout.splitlines()[-1]), (1, 'rung 4: 1 of 6 rows fail'))


class CauseBoundaryTests(unittest.TestCase):
    RUN = CauseTests.RUN
    LATER = {**RUN, 'id': 2, 'head_sha': 'b', 'created_at': '2026-12-16T02:00:00Z', 'conclusion': 'success'}

    def test_a_later_green_push_on_the_same_branch_explains_the_red_run(self):
        self.assertEqual(rung4.cause(self.RUN, [self.LATER], '', set()), 'fixed by a later push')

    def test_a_green_push_at_the_same_created_at_does_not_explain_it(self):
        same = {**self.LATER, 'created_at': self.RUN['created_at']}
        self.assertIsNone(rung4.cause(self.RUN, [same], '', set()))

    def test_a_later_green_push_on_another_branch_does_not_explain_it(self):
        self.assertIsNone(rung4.cause(self.RUN, [{**self.LATER, 'head_branch': 'other'}], '', set()))

    def test_an_earlier_green_push_or_a_later_red_one_does_not_explain_it(self):
        self.assertIsNone(rung4.cause(self.RUN, [{**self.LATER, 'created_at': '2026-12-16T00:00:00Z'}], '', set()))
        self.assertIsNone(rung4.cause(self.RUN, [{**self.LATER, 'conclusion': 'failure'}], '', set()))

    def test_an_issue_or_comment_with_no_body_is_skipped_and_matches_nothing(self):
        pages = {CLOSED_PULLS: [[]],
                 ISSUES_PATH: [[{'body': None, 'labels': []}, {'body': 'run 49000000011 broke the build', 'labels': []}]],
                 NOTES_PATH: [[{'body': None}]],
                 RUNS_PATH: [{'workflow_runs': [ci_run(49000000010, 'main', 'sha-10'), ci_run(49000000011, 'main', 'sha-11')]}]}
        facts = GatherTests.gathered(self, pages)
        self.assertEqual(facts['red'], [{'id': 49000000010, 'branch': 'main', 'cause': None},
                                        {'id': 49000000011, 'branch': 'main', 'cause': 'named'}])

    def test_a_flake_issue_naming_the_run_counts_beside_a_flake_issue_with_no_body(self):
        pages = {CLOSED_PULLS: [[]],
                 ISSUES_PATH: [[{'body': None, 'labels': [{'name': 'flake'}]},
                                {'body': 'run 49000000012 flaked', 'labels': [{'name': 'flake'}]}]],
                 RUNS_PATH: [{'workflow_runs': [ci_run(49000000012, 'main', 'sha-12')]}]}
        facts = GatherTests.gathered(self, pages)
        self.assertEqual(facts['red'], [{'id': 49000000012, 'branch': 'main', 'cause': 'flake'}])


if __name__ == '__main__':
    unittest.main()
