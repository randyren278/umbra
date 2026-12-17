#!/usr/bin/env python3
"""The merge gate's scripts: what merge_gate.py holds, when it pauses and what follows a red main; which suites
affected.py selects; and outcomes.py, verifier.py and real_use.py, what the owner and the gate read."""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import offline

ROOT = Path(__file__).resolve().parent.parent
offline.engage()  # the gate reads GitHub: no suite reaches it (tests/offline.py)
sys.path.insert(0, str(ROOT / 'scripts'))


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f'scripts/{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = load('merge_gate')
affected = load('affected')
outcomes = load('outcomes')
verifier = load('verifier')
real_use = load('real_use')
BUGS = [{'id': 'I03', 'fix': 'a', 'tests': ['t'], 'note': ''}, {'id': 'I05', 'fix': 'b', 'tests': ['u'], 'note': ''}]


def pr(number, title='tests: x', when='2026-12-16T10:00:00Z'):
    return {'number': number, 'title': title, 'mergedAt': when}


def run(rid, conclusion='failure', attempt=2, when='2026-12-16T11:00:00Z'):
    return {'databaseId': rid, 'conclusion': conclusion, 'attempt': attempt, 'createdAt': when}


class HoldTests(unittest.TestCase):
    def test_a_change_that_tightens_or_adds_is_clear(self):
        change = {'Sources/Engine.swift': ('a\n', 'b\n'),
                  'tests/test_x.py': ('def test_a(self):\n    self.assertTrue(1)\n',
                                      'def test_a(self):\n    self.assertTrue(1)\n    self.assertTrue(2)\n')}
        self.assertEqual(gate.hold(change), [])

    def test_constitutions_loosening_rules_hold(self):
        removed = {'tests/test_x.py': ('def test_a(self):\n    self.assertTrue(1)\n', '')}
        self.assertIn('makes the tests less strict: removes test_a', gate.hold(removed))
        raised = {'tests/test_x.py': ('r = run(timeout=10)\n', 'r = run(timeout=30)\n')}
        self.assertTrue(any(w.startswith('raises a limit') for w in gate.hold(raised)), gate.hold(raised))

    def test_constitution_paths_alone_are_not_held(self):
        self.assertEqual(gate.hold({'scripts/land.py': ('x = 1\n', 'x = 2\n')}), [])

    def test_the_gates_own_files_are_held(self):
        for path in gate.GATE:
            with self.subTest(path):
                self.assertTrue(gate.hold({path: ('x = 1\n', 'x = 2\n')}))

    def test_a_bug_taken_out_of_the_corpus_or_newly_masked_is_held(self):
        out = json.dumps(BUGS[:1])
        self.assertEqual(gate.hold({gate.CORPUS: (json.dumps(BUGS), out)}), ['takes bug I05 out of the corpus'])
        masked = json.dumps([BUGS[0], {**BUGS[1], 'masked': 'why'}])
        self.assertEqual(gate.hold({gate.CORPUS: (json.dumps(BUGS), masked)}), ['marks bug I05 masked, so no tier has to catch it'])
        added = json.dumps(BUGS + [{'id': 'I22', 'fix': 'c', 'tests': ['v'], 'note': ''}])
        self.assertEqual(gate.hold({gate.CORPUS: (json.dumps(BUGS), added)}), [])

    def test_an_unreadable_corpus_is_unreadable(self):
        with self.assertRaises(gate.constitution.Unreadable):
            gate.hold({gate.CORPUS: (json.dumps(BUGS), '{not json')})


class PauseTests(unittest.TestCase):
    def test_the_threshold_is_what_the_docstring_says(self):
        self.assertAlmostEqual(gate.chance_of_at_least(1, gate.WINDOW, gate.TARGET), 0.222, places=3)
        self.assertAlmostEqual(gate.chance_of_at_least(2, gate.WINDOW, gate.TARGET), 0.026, places=3)

    def test_one_event_does_not_pause_two_do(self):
        merged = [pr(n, when=f'2026-12-16T{n:02d}:00:00Z') for n in range(20, 0, -1)]
        self.assertEqual(gate.pause(merged, [run(1)], []), [])
        self.assertEqual(gate.pause(merged + [pr(30, 'Revert "x"')], [run(1)], []),
                         ['revert #30', 'main run 1 failed after its re-run'])

    def test_a_failure_its_re_run_cleared_or_one_still_in_its_first_try_is_no_event(self):
        merged = [pr(1)]
        self.assertEqual(gate.events(merged, [run(1, attempt=1), run(2, 'success', 2)], set()), [])

    def test_events_before_the_window_do_not_count(self):
        merged = [pr(n, when=f'2026-12-{n % 28 + 1:02d}T00:00:00Z') for n in range(60)]
        merged.sort(key=lambda p: p['mergedAt'], reverse=True)
        old = run(1, when='2026-11-01T00:00:00Z')
        self.assertEqual(gate.events(merged, [old], set()), [])

    def test_an_event_in_the_corpus_stops_counting(self):
        merged = [pr(1), pr(30, 'Revert "x"')]
        corpus = [{'id': 'I22', 'event': 30}, {'id': 'I23', 'event': 1}]
        self.assertEqual(gate.pause(merged, [run(1)], corpus), [])


class AfterTests(unittest.TestCase):
    def test_a_failed_run_on_main_runs_once_more_then_reverts(self):
        self.assertEqual(gate.after_action({'conclusion': 'success', 'attempt': 1}), 'nothing')
        self.assertEqual(gate.after_action({'conclusion': 'cancelled', 'attempt': 1}), 'nothing')
        self.assertEqual(gate.after_action({'conclusion': 'failure', 'attempt': 1}), 'rerun')
        self.assertEqual(gate.after_action({'conclusion': 'failure', 'attempt': 2}), 'revert')

    def test_the_revert_counts_as_an_event_once_merged_and_the_issue_asks_for_the_corpus_entry(self):
        title, body, (issue_title, issue_body) = gate.revert_texts({'number': 7, 'title': 'Add a thing'}, 'RUN-URL')
        self.assertEqual(gate.events([{'number': 9, 'title': title, 'mergedAt': '2026-12-17'}], [], set()), ['revert #9'])
        self.assertIn('#7', body)
        self.assertIn('RUN-URL', body)
        self.assertIn('#7', issue_title)
        self.assertIn('bugs.json', issue_body)
        self.assertIn('`event`', issue_body)

    def test_a_revert_opened_live_gets_its_runs_and_auto_merge(self):
        replies = {'run': {'conclusion': 'failure', 'attempt': 2, 'headSha': 's', 'event': 'push', 'headBranch': 'main', 'url': 'U'},
                   'api': [{'number': 7, 'title': 'Add a thing', 'merged_at': '2026-12-17'}]}
        calls = []

        def fake(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout='https://github.com/o/r/pull/12\n' if cmd[1:3] == ['pr', 'create'] else '')
        with mock.patch.object(gate, 'gh_json', lambda *a: replies[a[0]]), mock.patch.object(gate, 'run_git', lambda *a: 's 1'), \
                mock.patch.object(gate.subprocess, 'run', fake), mock.patch('builtins.print'):
            gate.after(1, shadow=False)
        gh = [c[1:] for c in calls if c[0] == 'gh']
        self.assertIn(['workflow', 'run', 'gate.yml', '-R', gate.REPO, '--ref', 'revert-7', '-f', 'pr=12'], gh)
        self.assertIn(['workflow', 'run', 'CI', '-R', gate.REPO, '--ref', 'revert-7'], gh)
        self.assertIn(['pr', 'merge', '12', '-R', gate.REPO, '--auto', '--merge'], gh)


class OutcomesTests(unittest.TestCase):
    def pr(self, n, title, kind, at='2026-12-17T10:00:00Z'):
        return {'number': n, 'title': title, 'mergedAt': at, 'labels': [{'name': 'agent'}, {'name': f'class:{kind}'}]}

    def test_the_day_counts_every_merge_and_names_the_ones_that_change_umbra_or_its_checks(self):
        merged = [self.pr(1, 'a test', 'tests'), self.pr(2, 'Add a thing', 'feature'), self.pr(3, 'Revert "x"', 'bugfix'),
                  self.pr(4, 'yesterday', 'feature', at='2026-12-15T10:00:00Z')]
        lines = outcomes.report('2026-12-16T12:00:00Z', merged, [], [], [])
        self.assertEqual(lines[0], 'Merged 3 pull requests (1 tests, 1 feature, 1 bugfix), 1 of them revert.')
        self.assertEqual(lines[1:3], ['- #2 Add a thing', '- #3 Revert "x"'])
        self.assertNotIn('- #1 a test', lines)
        self.assertEqual(lines[3], 'Auto-merge is on.')

    def test_a_held_change_a_pause_and_each_idea_get_a_line(self):
        held = [{'number': 9, 'title': 'Raise a limit', 'labels': [{'name': 'held'}]}, {'number': 8, 'title': 'other', 'labels': []}]
        ideas = [{'number': 20, 'title': 'Read PDFs', 'state': 'OPEN', 'closedByPullRequestsReferences': []},
                 {'number': 21, 'title': 'Faster tabs', 'state': 'OPEN', 'closedByPullRequestsReferences': [{'number': 30}]},
                 {'number': 22, 'title': 'Done one', 'state': 'CLOSED', 'closedAt': '2026-12-17T01:00:00Z',
                  'closedByPullRequestsReferences': [{'number': 31}]},
                 {'number': 23, 'title': 'Old one', 'state': 'CLOSED', 'closedAt': '2026-12-01T01:00:00Z',
                  'closedByPullRequestsReferences': []}]
        lines = outcomes.report('2026-12-16T12:00:00Z', [], held, ideas, ['revert #5', 'revert #6'])
        self.assertEqual(lines, ['Merged 0 pull requests.', 'Auto-merge is paused: revert #5; revert #6.',
                                 'Held for you: #9 Raise a limit (it loosens a check; merge it or close it)',
                                 'Idea #20 Read PDFs: not started.', 'Idea #21 Faster tabs: in progress in #30.',
                                 'Idea #22 Done one: done in #31.'])


class VerifierTests(unittest.TestCase):
    PR = {'headRefOid': 'h', 'baseRefOid': 'b', 'body': 'Adds a thing', 'closingIssuesReferences': [{'number': 4, 'title': 'Read PDFs'}]}

    def run_session(self, returncode, stdout):
        calls = []

        def fake(cmd, **kw):
            calls.append(cmd)
            out = 'the diff' if cmd[0] == 'git' else stdout
            return mock.Mock(returncode=0 if cmd[0] == 'git' else returncode, stdout=out, stderr='boom')
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(verifier.subprocess, 'run', fake):
            return verifier.verdict(self.PR, tmp), calls

    def test_the_session_reads_only_and_its_structured_answer_is_the_verdict(self):
        answer, calls = self.run_session(0, json.dumps({'structured_output': {'cleared': False, 'reason': 'x.py: asserts nothing'}}))
        self.assertEqual(answer, {'cleared': False, 'reason': 'x.py: asserts nothing'})
        session = calls[-1]
        self.assertEqual(session[session.index('--allowedTools') + 1:], ['Read', 'Grep', 'Glob'])
        self.assertIn('#4 Read PDFs', session[2])
        self.assertIn('--no-session-persistence', session)

    def test_a_session_that_fails_or_gives_no_verdict_is_not_a_clearance(self):
        with self.assertRaises(RuntimeError):
            self.run_session(1, '')
        with self.assertRaises(RuntimeError):
            self.run_session(0, json.dumps({'result': '{"reason": "no verdict"}'}))


class RealUseTests(unittest.TestCase):
    def test_a_day_counts_umbras_own_failures_apart_from_the_pages(self):
        noon = 1797508800  # 2026-12-17 noon in Mountain time; the day is local, as the owner lives it
        log = [json.dumps({'t': noon, 'command': 'read', 'ms': 100}), json.dumps({'t': noon, 'command': 'read', 'ms': 300, 'exit': 1}),
               json.dumps({'t': noon, 'command': 'read', 'ms': 900, 'exit': 2, 'interrupted': True}),
               json.dumps({'t': noon, 'command': 'fetch', 'ms': 50, 'exit': 4}), '{"t": 1797508800, "comm']
        (day, s), = real_use.days(log).items()
        self.assertEqual((s['n'], s['failed'], s['timeout'], s['interrupted']), (4, 1, 1, 1))
        self.assertEqual((real_use.quantile(s['ms'], .5), real_use.quantile(s['ms'], .95)), (300, 900))


class DecideTests(unittest.TestCase):
    MERGE = 'merge once the selected suites pass'

    def test_a_hold_or_a_pause_stops_the_merge_and_a_hold_says_so_first(self):
        self.assertEqual(gate.decide(['raises a limit'], ['revert #5'], 'tests', False, False, False), 'hold')
        self.assertEqual(gate.decide([], ['revert #5'], 'tests', False, False, False), 'pause')
        self.assertEqual(gate.decide([], [], 'tests', False, False, False), self.MERGE)

    def test_a_feature_waits_for_the_verifier_to_clear_its_commit(self):
        self.assertEqual(gate.decide([], [], 'feature', False, False, False), 'wait for the verifier')
        self.assertEqual(gate.decide([], [], 'feature', True, False, False), self.MERGE)

    def test_the_owners_approval_or_a_clean_revert_clears_everything(self):
        self.assertEqual(gate.decide(['raises a limit'], ['revert #5'], 'feature', False, True, False), 'merge: the owner approved it')
        self.assertEqual(gate.decide(['removes test_a'], ['revert #5'], 'bugfix', False, False, True), 'merge: a clean revert')

    def test_only_the_owners_last_word_on_the_head_commit_approves(self):
        def review(login, state, oid='h', when='2026-12-17T10:00:00Z'):
            return {'author': {'login': login}, 'state': state, 'commit': {'oid': oid}, 'submittedAt': when}
        self.assertTrue(gate.approved([review(gate.OWNER, 'APPROVED')], 'h'))
        self.assertFalse(gate.approved([review('someone', 'APPROVED')], 'h'))
        self.assertFalse(gate.approved([review(gate.OWNER, 'APPROVED', oid='old')], 'h'))  # a later push needs a new look
        self.assertFalse(gate.approved([review(gate.OWNER, 'APPROVED'),
                                        review(gate.OWNER, 'CHANGES_REQUESTED', when='2026-12-17T11:00:00Z')], 'h'))
        self.assertTrue(gate.approved([review(gate.OWNER, 'APPROVED'),
                                       review(gate.OWNER, 'COMMENTED', when='2026-12-17T11:00:00Z')], 'h'))

    def test_a_clean_revert_is_exactly_the_merge_undone(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = lambda *a: gate.subprocess.run(['git', '-C', tmp, *a], capture_output=True, text=True, check=True).stdout.strip()
            g('init', '-q', '-b', 'main')
            g('config', 'user.email', 'a@b'); g('config', 'user.name', 'a')
            (Path(tmp) / 'a.py').write_text('def test_a():\n    pass\n')
            g('add', '.'); g('commit', '-qm', 'base')
            (Path(tmp) / 'b.py').write_text('def test_b():\n    pass\n')
            g('add', '.'); g('commit', '-qm', 'the change')
            merged = g('rev-parse', 'HEAD')
            g('revert', '--no-edit', 'HEAD')
            revert = g('rev-parse', 'HEAD')
            (Path(tmp) / 'a.py').write_text('')
            g('commit', '-qam', 'more than the revert')
            self.assertTrue(gate.clean_revert(merged, revert, merged, cwd=tmp))
            self.assertFalse(gate.clean_revert(merged, 'HEAD', merged, cwd=tmp))
            self.assertFalse(gate.clean_revert(merged, merged, merged, cwd=tmp))  # no change at all undoes nothing


class CompareTests(unittest.TestCase):
    def test_a_disagreement_is_a_merge_that_broke_main_or_a_hold_land_py_would_have_merged(self):
        merge = 'merge once the selected suites pass'
        self.assertEqual(gate.disagreement('tests', merge, 'failure after its re-run'), 'the gate would have merged what broke main')
        self.assertEqual(gate.disagreement('tests', merge, 'failure, not re-run'), '')  # a flake its re-run never got to clear
        self.assertEqual(gate.disagreement('tests', merge, 'success'), '')
        self.assertEqual(gate.disagreement('bugfix', 'hold', 'success'), 'the gate would have held what land.py merged')
        self.assertEqual(gate.disagreement('ci', 'hold', 'success'), '')  # class:ci is the owner's click either way


class SelectTests(unittest.TestCase):
    MAP = {'commit': 'c', 'functions': {'Sources/A.swift': [[1, 10], [3, 5]]},
           'suites': {'test_one': {'Sources/A.swift': [[3, 5]]}, 'test_two': {'Sources/A.swift': [[1, 10]]}}}

    def pick(self, diff, merge_base='c'):
        with tempfile.NamedTemporaryFile('w', suffix='.json') as f, \
                mock.patch.object(affected, 'changed', return_value=(merge_base, diff)):
            f.write(json.dumps(self.MAP))
            f.flush()
            return affected.select(f.name, 'base').split()

    def test_a_line_selects_the_suites_that_ran_its_innermost_function(self):
        self.assertEqual(self.pick({'Sources/A.swift': {4}}), sorted({'test_one', *affected.COMPILES_SOURCES}))
        self.assertEqual(self.pick({'Sources/A.swift': {8}}), sorted({'test_two', *affected.COMPILES_SOURCES}))

    def test_off_the_maps_commit_a_line_selects_every_suite_that_ran_the_file(self):
        self.assertEqual(self.pick({'Sources/A.swift': {8}}, merge_base='other'), sorted({'test_one', 'test_two', *affected.COMPILES_SOURCES}))

    def test_a_file_no_map_knows_or_how_every_suite_runs_is_all(self):
        # Some paths here are spelled in pieces: a suite whose source names a file is selected by it, this one too.
        self.assertEqual(self.pick({'Sources/New.swift': {1}}), ['ALL'])
        for path in ('Makefile', 'xcode.env', 'tests/run.sh', 'Pack' + 'age.swift'):
            with self.subTest(path):
                self.assertEqual(self.pick({path: {1}}), ['ALL'])

    def test_docs_are_quiet_and_a_suite_selects_itself(self):
        self.assertEqual(self.pick({'docs/x.md': {1}, 'README.md': {1}}), [])
        self.assertEqual(self.pick({'tests/test_land.py': {1}}), ['test_land'])

    def test_a_support_file_selects_the_suites_that_name_it(self):
        self.assertIn('test_land', affected.naming('scripts/land.py'))
        self.assertIn('test_merge_gate', affected.naming('scripts/merge_gate.py'))
        self.assertEqual(affected.naming('scripts/' + 'unnamed-by-' + 'any-suite.txt'), set())
        self.assertIsNone(affected.naming('elsewhere/' + 'un' + 'named.cfg'))


if __name__ == '__main__':
    unittest.main()
