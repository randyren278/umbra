"""scripts/trust.py: per class, which merges were first-try clean, the fail rate, and the streak."""
import importlib.util
import io
import random
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import offline

offline.engage()
spec = importlib.util.spec_from_file_location('trust', Path(__file__).resolve().parent.parent / 'scripts/trust.py')
trust = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trust)

AGENT, HUMAN, OLD = 'fix\n\nAgent: claude-code', 'fix', 'fix'


def at(day):
    return day and f'2026-12-{day:02d}T12:00:00Z'


def pr(number, cls, merged=None, sent_back=None, commits=((AGENT, 20),)):
    shas = [f'{number}c{i}' for i in range(len(commits))]
    return {'number': number, 'cls': cls, 'merged_at': at(merged), 'sent_back_at': at(sent_back), 'shas': {f'{number}m', *shas},
            'commits': [{'sha': sha, 'message': message, 'at': at(day)} for sha, (message, day) in zip(shas, commits)]}


def raw_pr(number, labels, merged=None, ref='fix1', merge_sha=None):
    return {'number': number, 'labels': [{'name': name} for name in labels], 'merged_at': merged,
            'head': {'ref': ref}, 'merge_commit_sha': merge_sha or f'{number}m'}


def raw_commit(sha, at, message):
    return {'sha': sha, 'commit': {'committer': {'date': at}, 'message': message}}


def label_event(created_at, label='sent-back'):
    return {'event': 'labeled', 'label': {'name': label}, 'created_at': created_at}


def workflow_run(sha, conclusion, created_at):
    return {'head_sha': sha, 'conclusion': conclusion, 'created_at': created_at}


def api_stub(pages, seen=None):
    def api(path):
        if seen is not None:
            seen.append(path)
        if path not in pages:
            raise AssertionError(f'test did not stub {path}')
        return pages[path]
    return api


def git_stub(log='', show_rc=0, show_out=''):
    def run(args, **kwargs):
        if args[1] == 'fetch':
            return subprocess.CompletedProcess(args, 0, '', '')
        if args[1] == 'log':
            return subprocess.CompletedProcess(args, 0, log, '')
        if args[1] == 'show':
            return subprocess.CompletedProcess(args, show_rc, show_out, '')
        raise AssertionError(f'test ran an unexpected command: {args}')
    return run


class TrustTests(unittest.TestCase):
    def test_agent_merges_count_per_class(self):
        table, verdicts = trust.judge([pr(1, 'tests', 20), pr(2, 'tests', 21), pr(3, 'ci', 22), pr(4, 'tests')], [])
        self.assertEqual([table[c]['streak'] for c in ('tests', 'ci', 'lint')], [2, 1, 0])
        self.assertEqual((table['tests']['merged'], table['tests']['clean'], table['tests']['fail rate']), (2, 2, 0))
        self.assertIsNone(table['lint']['fail rate'])
        self.assertNotIn(4, verdicts)

    def test_a_send_back_resets_its_class_when_labeled_and_its_merge_is_not_clean(self):
        table, verdicts = trust.judge([pr(1, 'tests', 20), pr(2, 'tests', 23, sent_back=21), pr(3, 'ci', 22), pr(4, 'tests', 24)], [])
        self.assertEqual(verdicts[2], (['sent back'], False))
        self.assertEqual(table['tests'], {'merged': 3, 'clean': 2, 'fail rate': 1 / 3, 'streak': 1, 'reset': '#2 sent back 2026-12-23',
                                          'failures': [(at(21), '#2 sent back 2026-12-21'), (at(23), '#2 sent back 2026-12-23')], 'shadow': 0})
        self.assertEqual(table['ci']['streak'], 1)

    def test_a_pull_request_sent_back_and_closed_resets_without_a_merge(self):
        table, _ = trust.judge([pr(1, 'lint', 20), pr(2, 'lint', None, sent_back=21)], [])
        self.assertEqual((table['lint']['merged'], table['lint']['streak'], table['lint']['reset']), (1, 0, '#2 sent back 2026-12-21'))

    def test_a_revert_of_its_merge_or_any_commit_fails_it_and_resets_when_it_lands(self):
        prs = [pr(1, 'bugfix', 20, commits=((AGENT, 20), (AGENT, 20))), pr(2, 'bugfix', 21), pr(3, 'bugfix', 23)]
        table, verdicts = trust.judge(prs, [(at(22), '1c1')])
        self.assertEqual(verdicts[1], (['reverted'], False))
        self.assertEqual((table['bugfix']['clean'], table['bugfix']['streak'], table['bugfix']['reset']), (2, 1, '#1 reverted 2026-12-22'))
        self.assertEqual(trust.judge(prs, [(at(22), 'elsewhere')])[0]['bugfix']['streak'], 3)

    def test_a_commit_without_the_agent_trailer_is_a_humans_and_one_before_trailers_is_unknown(self):
        table, verdicts = trust.judge([pr(1, 'tests', 20, commits=((AGENT, 20), (HUMAN, 20))), pr(2, 'tests', 21, commits=((OLD, 1), (AGENT, 20)))], [])
        self.assertEqual(verdicts[1], (['human commit 1c1'], False))
        self.assertEqual(verdicts[2], ([], True))
        self.assertEqual((table['tests']['clean'], table['tests']['streak']), (1, 1))

    def test_randys_word_settles_the_unknown_human_check(self):
        _, verdicts = trust.judge([pr(11, 'tests', 20, commits=((OLD, 1),)), pr(12, 'tests', 21, commits=((OLD, 1),))], [])
        self.assertEqual((verdicts[11], verdicts[12]), (([], False), ([], True)))

    def test_an_early_commit_with_the_trailer_is_known_to_be_an_agents(self):
        _, verdicts = trust.judge([pr(17, 'tests', 20, commits=((AGENT, 1),))], [])
        self.assertEqual(verdicts[17], ([], False))

    def test_the_first_finished_run_on_the_branchs_commits_decides_first_run_green(self):
        def run(sha, conclusion, day):
            return {'head_sha': sha, 'conclusion': conclusion, 'created_at': at(day)}
        runs = [run('b', 'success', 3), run('a', 'cancelled', 1), run('a', 'failure', 2), run('other', 'success', 1)]
        self.assertIs(trust.first_run_green(runs, {'a', 'b'}), False)
        self.assertIs(trust.first_run_green(runs[:2], {'a', 'b'}), True)
        self.assertIsNone(trust.first_run_green([run('a', None, 1), run('a', 'cancelled', 2)], {'a'}))

    def test_auto_merge_is_on_from_randys_time_until_the_classs_first_failure_since(self):
        on = {'tests': at(22), 'lint': at(22)}
        table, _ = trust.judge([pr(1, 'tests', 20, sent_back=21), pr(2, 'tests', 23), pr(3, 'lint', 23), pr(4, 'lint', None, sent_back=24),
                                pr(5, 'ci', 23)], [])
        self.assertEqual(trust.auto_merge('tests', table['tests'], on), ('on', None))  # its send-back came before Randy's time
        self.assertEqual(trust.auto_merge('lint', table['lint'], on),
                         ('off', 'class:lint auto-merge is off since #4 sent back 2026-12-24 (Randy turns it back on in .github/auto-merge.json)'))
        self.assertEqual(trust.auto_merge('lint', table['lint'], {'lint': at(25)}), ('on', None))  # Randy moved its time past it
        self.assertEqual(trust.auto_merge('bugfix', table['bugfix'], on)[0], 'off')  # never turned on (null in the file)
        self.assertEqual(trust.auto_merge('ci', table['ci'], {'ci': at(1)}), ('on', None))  # plumbing, by the same rule
        self.assertEqual(trust.auto_merge('ci', table['ci'], on)[0], 'off')  # until Randy turns it on
        table, _ = trust.judge([pr(6, 'tests', 23)], [(at(24), '6m')])
        self.assertEqual(trust.auto_merge('tests', table['tests'], on)[0], 'off')  # a revert
        table, _ = trust.judge([pr(7, 'tests', 23, commits=((HUMAN, 23),))], [])
        self.assertEqual(trust.auto_merge('tests', table['tests'], on)[0], 'off')  # a human commit

    def test_randys_ruling_that_75_was_no_send_back_keeps_its_merge_clean(self):
        table, verdicts = trust.judge([pr(75, 'lint', 20, sent_back=21), pr(76, 'lint', 20, sent_back=21)], [])
        self.assertEqual(verdicts[75], ([], False))
        self.assertEqual(verdicts[76], (['sent back'], False))
        self.assertEqual(table['lint']['failures'], [(at(20), '#76 sent back 2026-12-20'), (at(21), '#76 sent back 2026-12-21')])  # #75 adds none

    def shadow(self, number, merged, sent_back=None):
        return {**pr(number, 'lint', merged, sent_back=sent_back), 'shadow': True}

    def test_five_clean_shadow_merges_in_a_row_since_the_last_failure_turn_lint_back_on(self):
        on = {'lint': at(1)}
        failed = [pr(2, 'lint', 2, sent_back=3)]
        four = failed + [self.shadow(n, 3 + n) for n in range(10, 14)]
        table, _ = trust.judge(four, [])
        self.assertEqual(table['lint']['shadow'], 4)
        self.assertEqual(trust.auto_merge('lint', table['lint'], on)[0], 'off')
        table, _ = trust.judge(four + [self.shadow(14, 20)], [])
        self.assertEqual(table['lint']['shadow'], 5)
        self.assertEqual(trust.auto_merge('lint', table['lint'], on), ('on', None))
        # a merge Randy made without a shadow verdict, a send-back, or another class's shadow does not count
        table, _ = trust.judge(four + [pr(14, 'lint', 20)], [])
        self.assertEqual(trust.auto_merge('lint', table['lint'], on)[0], 'off')
        table, _ = trust.judge(four + [self.shadow(14, 20, sent_back=21)], [])
        self.assertEqual((table['lint']['shadow'], trust.auto_merge('lint', table['lint'], on)[0]), (0, 'off'))
        table, _ = trust.judge([pr(2, 'tests', 2, sent_back=3)] + [{**pr(n, 'tests', 3 + n), 'shadow': True} for n in range(10, 16)], [])
        self.assertEqual(trust.auto_merge('tests', table['tests'], {'tests': at(1)})[0], 'off')

    def test_mains_record_turns_classes_on_not_a_branchs(self):
        self.assertIn("'git', 'show', f'origin/main:{ON}'", Path(trust.__file__).read_text())

    def test_the_streak_is_the_clean_merges_since_the_class_last_failed(self):
        for seed in range(300):
            rand = random.Random(seed)
            prs = [pr(n, 'tests', rand.choice([None, rand.randint(16, 28)]), rand.choice([None, None, rand.randint(16, 28)]),
                      [(rand.choice([AGENT, AGENT, HUMAN]), 20)]) for n in range(rand.randint(0, 12))]
            reverts = [(at(rand.randint(16, 28)), f'{rand.randrange(12)}m') for _ in range(rand.randint(0, 2))]
            table, verdicts = trust.judge(prs, reverts)
            fails = [p['sent_back_at'] for p in prs if p['sent_back_at']]
            fails += [a for a, sha in reverts if any(sha in p['shas'] for p in prs)]
            fails += [p['merged_at'] for p in prs if p['merged_at'] and verdicts[p['number']][0]]
            last = max(fails, default='')
            want = sum(1 for p in prs if p['merged_at'] and not verdicts[p['number']][0] and p['merged_at'] > last)
            self.assertEqual(table['tests']['streak'], want, seed)
            merged = [p for p in prs if p['merged_at']]
            self.assertEqual(table['tests']['clean'], sum(1 for p in merged if not verdicts[p['number']][0]), seed)


    def patch_attr(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_merged_pull_request_with_one_class_is_returned_with_its_shas_and_commits(self):
        repo = trust.REPO
        pages = {f'repos/{repo}/pulls?state=all&per_page=100': [[raw_pr(1, ['agent', 'class:tests'], merged='2026-12-20T12:00:00Z')]],
                 f'repos/{repo}/issues/1/events?per_page=100': [[]],
                 f'repos/{repo}/pulls/1/commits?per_page=100': [[raw_commit('1c0', '2026-12-20T10:00:00Z', 'fix\n\nAgent: claude')]],
                 f'repos/{repo}/actions/workflows/ci.yml/runs?event=pull_request&branch=fix1&per_page=100': [{'workflow_runs': [workflow_run('1c0', 'success', '2026-12-20T11:00:00Z')]}]}
        self.patch_attr(trust, 'api', api_stub(pages))
        prs, bad = trust.classed_prs()
        self.assertEqual(bad, [])
        self.assertEqual(prs, [{'number': 1, 'cls': 'tests', 'merged_at': '2026-12-20T12:00:00Z', 'sent_back_at': None, 'shadow': False,
                                'shas': {'1m', '1c0'}, 'first_run_green': True,
                                'commits': [{'sha': '1c0', 'at': '2026-12-20T10:00:00Z', 'message': 'fix\n\nAgent: claude'}]}])


    def test_pull_requests_without_exactly_one_known_class_lands_in_bad(self):
        repo = trust.REPO
        pulls = [raw_pr(10, ['agent']),
                 raw_pr(11, ['agent', 'class:tests', 'class:lint']),
                 raw_pr(12, ['agent', 'class:docs']),
                 raw_pr(13, ['class:docs'])]
        self.patch_attr(trust, 'api', api_stub({f'repos/{repo}/pulls?state=all&per_page=100': [pulls]}))
        prs, bad = trust.classed_prs()
        self.assertEqual(prs, [])
        self.assertEqual(bad, [10, 11, 12, 13])


    def test_a_pull_request_with_neither_label_is_ignored(self):
        repo = trust.REPO
        self.patch_attr(trust, 'api', api_stub({f'repos/{repo}/pulls?state=all&per_page=100': [[raw_pr(14, ['bug'])]]}))
        prs, bad = trust.classed_prs()
        self.assertEqual((prs, bad), ([], []))

    def test_a_pull_request_never_merged_and_never_sent_back_is_skipped(self):
        repo = trust.REPO
        pages = {f'repos/{repo}/pulls?state=all&per_page=100': [[raw_pr(15, ['agent', 'class:tests'])]],
                 f'repos/{repo}/issues/15/events?per_page=100': [[]]}
        self.patch_attr(trust, 'api', api_stub(pages))
        prs, bad = trust.classed_prs()
        self.assertEqual((prs, bad), ([], []))


    def test_a_pull_request_labeled_sent_back_twice_gets_the_earlier_time(self):
        repo = trust.REPO
        events = [label_event('2026-12-20T12:00:00Z', 'class:tests'),  # an earlier label that is not sent-back
                  label_event('2026-12-22T12:00:00Z'), label_event('2026-12-21T12:00:00Z')]
        pages = {f'repos/{repo}/pulls?state=all&per_page=100': [[raw_pr(16, ['agent', 'class:tests'])]],
                 f'repos/{repo}/issues/16/events?per_page=100': [events],
                 f'repos/{repo}/pulls/16/commits?per_page=100': [[]],
                 f'repos/{repo}/actions/workflows/ci.yml/runs?event=pull_request&branch=fix1&per_page=100': [{'workflow_runs': []}]}
        self.patch_attr(trust, 'api', api_stub(pages))
        prs, bad = trust.classed_prs()
        self.assertEqual(bad, [])
        self.assertEqual([(p['number'], p['sent_back_at'], p['merged_at']) for p in prs], [(16, '2026-12-21T12:00:00Z', None)])

    def test_the_runs_path_quotes_the_branch_name(self):
        repo = trust.REPO
        seen = []
        pages = {f'repos/{repo}/pulls?state=all&per_page=100': [[raw_pr(17, ['agent', 'class:tests'], merged='2026-12-20T12:00:00Z', ref='agent/fix #2')]],
                 f'repos/{repo}/issues/17/events?per_page=100': [[]],
                 f'repos/{repo}/pulls/17/commits?per_page=100': [[]],
                 f'repos/{repo}/actions/workflows/ci.yml/runs?event=pull_request&branch=agent/fix%20%232&per_page=100': [{'workflow_runs': []}]}
        self.patch_attr(trust, 'api', api_stub(pages, seen))
        trust.classed_prs()
        runs = [path for path in seen if 'ci.yml/runs' in path]
        self.assertEqual(runs, [f'repos/{repo}/actions/workflows/ci.yml/runs?event=pull_request&branch=agent/fix%20%232&per_page=100'])

    def test_main_reverts_reports_each_reverts_time_and_every_sha_it_names(self):
        sha_a, sha_b, sha_c = 'a' * 40, 'b' * 40, 'c' * 40
        log = (f'1797292800\x00Revert tests\n\nThis reverts commit {sha_a}\n\nThis reverts commit {sha_b}\x1e'
               f'1797379200\x00Revert lint\n\nThis reverts commit {sha_c}\x1e'
               f'1797379200\x00Revert ci\n\nThis reverts commit deadbee\x1e')  # an abbreviated sha names nothing
        self.patch_attr(trust.subprocess, 'run', git_stub(log=log))
        self.assertEqual(trust.main_reverts(), [('2026-12-15T00:00:00Z', sha_a), ('2026-12-15T00:00:00Z', sha_b),
                                                ('2026-12-16T00:00:00Z', sha_c)])

    def test_turned_on_keeps_only_known_classes_with_a_time_from_mains_record(self):
        self.patch_attr(trust.subprocess, 'run',
                        git_stub(show_out='{"tests": "2026-12-15T00:00:00Z", "lint": null, "unknown": "2026-12-15T00:00:00Z"}'))
        self.assertEqual(trust.turned_on(), {'tests': '2026-12-15T00:00:00Z'})  # lint is null, unknown is not a class
        self.patch_attr(trust.subprocess, 'run', git_stub(show_rc=128))  # no main record at all
        self.assertEqual(trust.turned_on(), {})

    def test_main_prints_a_line_per_pull_request_and_per_class_and_fails_on_bad_pull_requests(self):
        clean, sent = pr(1, 'tests', merged=20), pr(2, 'lint', sent_back=21)
        clean['first_run_green'], sent['first_run_green'] = True, None  # main reads it; the pr helper does not set it
        state = {'bad': []}
        self.patch_attr(trust, 'classed_prs', lambda: ([clean, sent], state['bad']))
        self.patch_attr(trust, 'main_reverts', lambda: [])
        self.patch_attr(trust, 'turned_on', lambda: {})
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(trust.main(), 0)
        self.assertEqual(err.getvalue(), '')
        self.assertIn('sent back, not merged', out.getvalue())  # the never-merged PR has no verdict of its own
        table_lines = [line for line in out.getvalue().splitlines() if line.startswith('class:')]
        self.assertEqual([line.split()[0] for line in table_lines], [f'class:{c}' for c in trust.CLASSES])
        state['bad'] = [99]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(trust.main(), 1)
        self.assertIn('#99', err.getvalue())


class VerdictTests(unittest.TestCase):
    """verdict(): why a merge was not first-try clean, and whether the human check is unknown."""

    AFTER = '2026-12-15T03:00:00Z'   # after trust.TRAILERS
    BEFORE = '2026-12-15T01:00:00Z'  # before trust.TRAILERS

    def pr(self, number, sent_back_at=None, commits=()):
        return {'number': number, 'sent_back_at': sent_back_at,
                'commits': [{'sha': sha, 'at': when, 'message': message} for sha, when, message in commits]}

    def test_a_clean_merge_has_no_reason_and_no_unknown(self):
        pr = self.pr(3, commits=[('abc1234abc1234', self.AFTER, AGENT), ('def1234def1234', self.AFTER, AGENT)])
        self.assertEqual(trust.verdict(pr, set()), ([], False))

    def test_sent_back_and_reverted_are_listed_in_order(self):
        sent = self.pr(4, sent_back_at='2026-12-20T00:00:00Z', commits=[('a1a1a1a', self.AFTER, AGENT)])
        self.assertEqual(trust.verdict(sent, set()), (['sent back'], False))
        self.assertEqual(trust.verdict(self.pr(4, commits=[('a1a1a1a', self.AFTER, AGENT)]), {4}), (['reverted'], False))
        self.assertEqual(trust.verdict(sent, {4}), (['sent back', 'reverted'], False))

    def test_a_human_commit_after_trailers_is_listed_by_sha(self):
        pr = self.pr(5, commits=[('abcdef1234567', self.AFTER, HUMAN), ('9876543210987', self.AFTER, HUMAN)])
        self.assertEqual(trust.verdict(pr, set()), (['human commit abcdef1, 9876543'], False))

    def test_a_commit_exactly_at_trailers_counts_as_after_it(self):
        pr = self.pr(6, commits=[('beef123beef123', trust.TRAILERS, HUMAN)])
        self.assertEqual(trust.verdict(pr, set()), (['human commit beef123'], False))

    def test_a_commit_before_trailers_is_not_a_human_commit_but_leaves_the_check_unknown(self):
        pr = self.pr(7, commits=[('cafe123cafe123', self.BEFORE, HUMAN)])
        self.assertEqual(trust.verdict(pr, set()), ([], True))
        self.assertEqual(trust.verdict(self.pr(15, commits=[('cafe123cafe123', self.BEFORE, HUMAN)]), set()), ([], False))

    def test_a_commit_before_trailers_with_an_agent_trailer_keeps_the_check_known(self):
        pr = self.pr(9, commits=[('dead123dead123', self.BEFORE, AGENT)])
        self.assertEqual(trust.verdict(pr, set()), ([], False))


class TrustHelperTests(unittest.TestCase):
    """The helpers' own edges: auto_merge()'s on-time comparison, turned_on()'s record, first_run_green()'s
    unfinished runs, and main_reverts()'s split of the git log."""

    AT = '2026-12-15T12:00:00Z'  # the exact second auto-merge was turned on
    SHA_1, SHA_2, SHA_3 = 'aa' * 20, 'bb' * 20, 'cc' * 20
    EPOCH, NEXT_EPOCH = 1797336000, 1797422400  # %ct of 2026-12-15T12:00:00Z and of the next day

    def git(self, argv, log='', show_rc=0, show_out=''):
        """Replace trust.subprocess.run with a fake that appends each argv to argv; returns the real run, to restore."""
        real = trust.subprocess.run

        def run(args, **kwargs):
            argv.append(list(args))
            if args[1] == 'fetch':
                return subprocess.CompletedProcess(args, 0, '', '')
            if args[1] == 'show':
                return subprocess.CompletedProcess(args, show_rc, show_out, '')
            if args[1] == 'log':
                return subprocess.CompletedProcess(args, 0, log, '')
            raise AssertionError(f'test ran an unexpected command: {args}')

        trust.subprocess.run = run
        return real

    def test_a_failure_at_the_on_time_exactly_turns_auto_merge_off_and_names_it(self):
        row = {'failures': [(self.AT, 'ci is red')]}
        self.assertEqual(trust.auto_merge('lint', row, {'lint': self.AT}),
                         ('off', f'class:lint auto-merge is off since ci is red (Randy turns it back on in {trust.ON})'))

    def test_a_failure_one_second_before_the_on_time_does_not_turn_auto_merge_off(self):
        row = {'failures': [('2026-12-15T11:59:59Z', 'ci is red')]}
        self.assertEqual(trust.auto_merge('lint', row, {'lint': self.AT}), ('on', None))

    def test_a_class_missing_from_on_is_off_because_randy_has_not_turned_it_on(self):
        row = {'failures': [(self.AT, 'ci is red')]}
        self.assertEqual(trust.auto_merge('lint', row, {'tests': self.AT}),
                         ('off', f'class:lint is off: Randy has not turned it on in {trust.ON}'))

    def test_turned_on_drops_unknown_classes_and_empty_times(self):
        shown = '{"lint": "2026-12-15T23:40:00Z", "bogus": "2026-12-15T23:40:00Z", "tests": ""}'
        real = self.git([], show_out=shown)
        try:
            self.assertEqual(trust.turned_on(), {'lint': '2026-12-15T23:40:00Z'})
        finally:
            trust.subprocess.run = real

    def test_turned_on_is_empty_when_main_has_no_record(self):
        real = self.git([], show_rc=1)
        try:
            self.assertEqual(trust.turned_on(), {})
        finally:
            trust.subprocess.run = real

    def test_turned_on_fetches_main_before_showing_the_record(self):
        argv = []
        real = self.git(argv, show_out='{"lint": "2026-12-15T23:40:00Z"}')
        try:
            self.assertEqual(trust.turned_on(), {'lint': '2026-12-15T23:40:00Z'})
        finally:
            trust.subprocess.run = real
        self.assertEqual(argv, [['git', 'fetch', '-q', 'origin', 'main'], ['git', 'show', f'origin/main:{trust.ON}']])

    def test_first_run_green_ignores_runs_that_never_concluded(self):
        runs = [workflow_run('1c0', None, '2026-12-15T10:00:00Z'), workflow_run('1c0', 'cancelled', '2026-12-15T11:00:00Z'),
                workflow_run('1c0', 'success', '2026-12-15T12:00:00Z')]
        self.assertIs(trust.first_run_green(runs, {'1c0'}), True)

    def test_first_run_green_is_the_earliest_finished_run_on_one_of_the_shas(self):
        green, red = workflow_run('1c0', 'success', '2026-12-15T12:00:00Z'), workflow_run('1c1', 'failure', '2026-12-15T11:00:00Z')
        self.assertIs(trust.first_run_green([green, red], {'1c0', '1c1'}), False)
        self.assertIs(trust.first_run_green([green, workflow_run('1c1', 'failure', '2026-12-15T13:00:00Z')], {'1c0', '1c1'}), True)

    def test_first_run_green_ignores_a_run_on_another_commit(self):
        runs = [workflow_run('9c9', 'failure', '2026-12-15T10:00:00Z'), workflow_run('1c0', 'success', '2026-12-15T12:00:00Z')]
        self.assertIs(trust.first_run_green(runs, {'1c0'}), True)

    def test_first_run_green_is_none_when_no_run_finished(self):
        runs = [workflow_run('1c0', None, '2026-12-15T10:00:00Z'), workflow_run('1c0', 'cancelled', '2026-12-15T11:00:00Z')]
        self.assertIsNone(trust.first_run_green(runs, {'1c0'}))

    def test_main_reverts_pairs_every_reverted_sha_with_the_time_of_its_revert(self):
        log = (f'{self.EPOCH}\x00Revert "lint"\n\nThis reverts commit {self.SHA_1}\nThis reverts commit {self.SHA_2}\n\x1e'
               f'{self.NEXT_EPOCH}\x00Revert "tests"\n\nThis reverts commit {self.SHA_3}\n\x1e')
        real = self.git([], log=log)
        try:
            reverts = trust.main_reverts()
        finally:
            trust.subprocess.run = real
        self.assertEqual(reverts, [(self.AT, self.SHA_1), (self.AT, self.SHA_2), ('2026-12-16T12:00:00Z', self.SHA_3)])


if __name__ == '__main__':
    unittest.main()
