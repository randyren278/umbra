#!/usr/bin/env python3
"""The merge gate's scripts: what merge_gate.py holds, when it pauses and what follows a red main; which suites
affected.py selects; and outcomes.py, verifier.py and real_use.py, what the owner and the gate read."""
import importlib.util
import json
import re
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

    def test_loosening_rules_hold(self):
        removed = {'tests/test_x.py': ('def test_a(self):\n    self.assertTrue(1)\n', '')}
        self.assertIn('makes the tests less strict: removes test_a', gate.hold(removed))
        raised = {'tests/test_x.py': ('r = run(timeout=10)\n', 'r = run(timeout=30)\n')}
        self.assertTrue(any(w.startswith('raises a limit') for w in gate.hold(raised)), gate.hold(raised))

    def test_an_ordinary_script_change_is_not_held(self):
        self.assertEqual(gate.hold({'scripts/lint.py': ('x = 1\n', 'x = 2\n')}), [])

    def test_a_golden_expected_output_is_held(self):
        self.assertEqual(gate.hold({'tests/golden/page.txt': ('a\n', 'b\n')}), ['changes an expected output: touches tests/golden/page.txt'])

    def test_only_a_feature_or_bugfix_leaves_its_expected_output_to_the_verifier(self):
        golden = {'tests/golden/help.txt': ('a\n', 'a\nb\n')}
        self.assertEqual({c: bool(gate.hold(golden, c)) for c in ('tests', 'lint', 'bugfix', 'feature', 'ci', '?', None)},
                         {'tests': True, 'lint': True, 'bugfix': False, 'feature': False, 'ci': True, '?': True, None: True})
        # What loosens a check, or changes the gate, is held beside it in every class.
        loose = {**golden, 'tests/test_x.py': ('def test_a(self):\n    self.assertTrue(1)\n', ''), 'AGENTS.md': ('a\n', 'b\n')}
        for cls in ('bugfix', 'feature'):
            why = gate.hold(loose, cls)
            self.assertTrue(any('test_a' in line for line in why), why)
            self.assertIn('changes what agents may do: touches AGENTS.md', why)

    def test_every_script_a_gate_script_loads_is_a_gate_file(self):
        # What a gate script loads or runs decides what it sees (ghread.py: whether a dropped read is "no file";
        # tested.py: whether tests ran), so a change to it could loosen the gate unheld. Followed through, by
        # import ('import x', 'x.py', module('x')) or as a subprocess ('scripts/x.py').
        scripts = ROOT / 'scripts'
        loads = re.compile(r"""['"](?:scripts/)?([a-z_]+)\.py['"]|\bmodule\(['"]([a-z_]+)['"]\)|^import ([a-z_]+)$""", re.M)
        todo = [p.removeprefix('scripts/') for p in gate.GATE if p.startswith('scripts/') and p.endswith('.py')]
        loaded = set(todo)
        while todo:
            for a, b, c in loads.findall((scripts / todo.pop()).read_text()):
                found = f'{a or b or c}.py'
                if (scripts / found).exists() and found not in loaded:
                    loaded.add(found)
                    todo.append(found)
        self.assertTrue({'ghread.py', 'loosened.py', 'contracts.py', 'fails_without_fix.py'} <= loaded, loaded)
        self.assertEqual(sorted(n for n in loaded if f'scripts/{n}' not in gate.GATE), [])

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
        with self.assertRaises(gate.loosened.Unreadable):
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
    PR = {'headRefOid': 'h', 'baseRefOid': 'b', 'body': 'Adds a thing', 'labels': [{'name': 'agent'}, {'name': 'class:feature'}],
          'closingIssuesReferences': [{'number': 4, 'title': 'Read PDFs'}]}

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
        self.assertIn('one class:feature pull request', session[2])
        self.assertIn('--no-session-persistence', session)
        self.assertEqual(session[session.index('--model') + 1], 'sonnet')

    def test_a_clearance_re_runs_every_gate_run_on_the_commit(self):
        calls = []
        with mock.patch.object(verifier.merge_gate, 'gh_json', return_value=[{'databaseId': 7}, {'databaseId': 9}]) as listed, \
                mock.patch.object(verifier.subprocess, 'run', lambda cmd, **kw: calls.append(cmd)):
            self.assertEqual(verifier.rerun_gate('h'), 2)
        self.assertIn('--commit', listed.call_args.args)
        self.assertEqual([c[:4] for c in calls], [['gh', 'run', 'rerun', '7'], ['gh', 'run', 'rerun', '9']])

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
        self.assertEqual(gate.decide(['raises a limit'], ['revert #5'], 'tests', False, False), 'hold')
        self.assertEqual(gate.decide([], ['revert #5'], 'tests', False, False), 'pause')
        self.assertEqual(gate.decide([], [], 'tests', False, False), self.MERGE)

    def test_a_feature_waits_for_the_verifier_to_clear_its_commit(self):
        self.assertEqual(gate.decide([], [], 'feature', False, False), 'wait for the verifier')
        self.assertEqual(gate.decide([], [], 'feature', True, False), self.MERGE)

    def test_a_bugfix_waits_for_the_verifier_only_when_it_changes_an_expected_output(self):
        self.assertEqual(gate.decide([], [], 'bugfix', False, False), self.MERGE)
        self.assertEqual(gate.decide([], [], 'bugfix', False, False, golden=True), 'wait for the verifier')
        self.assertEqual(gate.decide([], [], 'bugfix', True, False, golden=True), self.MERGE)
        self.assertEqual(gate.decide(['removes test_a'], [], 'bugfix', True, False, golden=True), 'hold')

    def judged(self, cls, status, change):
        """The verdict command's exit code and decision on a pull request of class cls whose verifier status is status."""
        def gh(*args):
            if args[0] == 'pr':
                return {'labels': [{'name': 'agent'}, {'name': f'class:{cls}'}], 'headRefName': 'lane/x', 'headRefOid': 'h'}
            return {'statuses': [{'context': 'verifier', 'state': status}] if status else []}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'v.json'
            with mock.patch.object(gate, 'gh_json', gh), mock.patch.object(gate.loosened, 'gather', return_value=change), \
                    mock.patch.object(gate, 'recent', return_value=([], [])), mock.patch.object(gate, 'run_git', return_value='s'), \
                    mock.patch.object(gate, 'contract_jobs', return_value={}), mock.patch.object(gate, 'contract_change'), \
                    mock.patch.object(gate.contracts, 'check', return_value=None), mock.patch('builtins.print'), \
                    mock.patch.object(sys, 'argv', ['g', 'verdict', '--base', 'b', '--head', 'h', '--pr', '1', '--enforce', '--json', str(out)]):
                code = gate.main()
            return code, json.loads(out.read_text())['decision']

    def test_the_verdict_on_an_expected_output_follows_the_class_and_the_verifier(self):
        golden = {'tests/golden/help.txt': ('a\n', 'a\nb\n')}
        for cls in ('feature', 'bugfix'):
            self.assertEqual(self.judged(cls, None, golden), (1, 'wait for the verifier'))
            self.assertEqual(self.judged(cls, 'failure', golden), (1, 'wait for the verifier'))
            self.assertEqual(self.judged(cls, 'success', golden), (0, self.MERGE))
        for cls in ('tests', 'lint', 'ci'):
            self.assertEqual(self.judged(cls, 'success', golden), (1, 'hold'))

    def test_an_enforced_verdict_is_red_on_a_change_it_cannot_read(self):
        for change in ({'tests/pic.png': (None, False)}, {'tests/test_x.py': (None, 'def test_a(:\n')}):
            with self.subTest(change=change), mock.patch.object(gate.loosened, 'gather', return_value=change), \
                    mock.patch.object(gate, 'recent', return_value=([], [])), mock.patch('builtins.print') as said, \
                    mock.patch.object(sys, 'argv', ['g', 'verdict', '--base', 'b', '--head', 'h', '--pr', '1', '--enforce']):
                self.assertEqual(gate.main(), 1)
                self.assertIn("held\n- can't decide, so held", said.call_args[0][0])

    def test_a_change_meets_its_class_contract_and_has_one_class(self):
        self.assertEqual(gate.decide([], [], 'tests', False, False, 'class:tests changes Sources/A.swift, outside tests/'),
                         'unmet: class:tests changes Sources/A.swift, outside tests/')
        self.assertEqual(gate.decide([], [], '?', False, False), 'unmet: needs exactly one class: label')
        self.assertEqual(gate.decide(['removes test_a'], [], '?', False, False), 'hold')
        self.assertEqual(gate.decide([], [], 'ci', False, False), self.MERGE)

    def test_a_bugfix_or_feature_waits_for_ci_s_contract_job_and_others_do_not(self):
        clock, reads = iter(range(0, 10_000, 30)), []
        def jobs(answers):
            return lambda sha: reads.append(sha) or answers.pop(0)
        with mock.patch.object(gate.contracts, 'jobs', jobs([{'check': None}, {'contract': None}, {'contract': 'success'}])):
            found = gate.contract_jobs('bugfix', 'h', now=lambda: next(clock), sleep=lambda _s: None)
        self.assertEqual((found, len(reads)), ({'contract': 'success'}, 3))
        with mock.patch.object(gate.contracts, 'jobs', jobs([{}])):
            self.assertEqual(gate.contract_jobs('tests', 'h', sleep=self.fail), {})
        with mock.patch.object(gate.contracts, 'jobs', lambda sha: {}):
            self.assertEqual(gate.contract_jobs('feature', 'h', wait=60, now=lambda: next(clock), sleep=lambda _s: None), {})

    def test_the_contract_reads_the_local_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = lambda *a: gate.subprocess.run(['git', '-C', tmp, *a], capture_output=True, text=True, check=True).stdout.strip()
            g('init', '-q', '-b', 'main'); g('config', 'user.email', 'a@b'); g('config', 'user.name', 'a')
            (Path(tmp) / 'tests').mkdir()
            (Path(tmp) / 'tests/features.json').write_text('{}\n')
            g('add', '.'); g('commit', '-qm', 'base')
            (Path(tmp) / 'tests/features.json').write_text('{"f": {"tests": ["test_f"]}}\n')
            (Path(tmp) / 'A.swift').write_text('x\n')
            g('add', '.'); g('commit', '-qm', 'feature')
            with mock.patch.object(gate, 'run_git', lambda *a: g(*a)), \
                    mock.patch.object(gate.loosened, 'show', lambda sha, path: None):
                change = {'tests/features.json': ('{}\n', '{"f": {"tests": ["test_f"]}}\n'), 'A.swift': (None, 'x\n')}
                got = gate.contract_change('HEAD~1', 'HEAD', change, {'contract': 'success'})
        self.assertEqual(gate.contracts.check('feature', got), None)
        self.assertEqual(gate.contracts.check('tests', got), 'class:tests changes A.swift, outside tests/')
        self.assertIn('+x', got['patches']['A.swift'])

    def test_a_clean_revert_clears_a_hold_and_a_pause(self):
        self.assertEqual(gate.decide(['removes test_a'], ['revert #5'], 'bugfix', False, True), 'merge: a clean revert')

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
    def test_a_disagreement_is_a_merge_that_broke_main_or_a_hold_that_merged(self):
        merge = 'merge once the selected suites pass'
        self.assertEqual(gate.disagreement('tests', merge, 'failure after its re-run'), 'the gate would have merged what broke main')
        self.assertEqual(gate.disagreement('tests', merge, 'failure, not re-run'), '')  # a flake its re-run never got to clear
        self.assertEqual(gate.disagreement('tests', merge, 'success'), '')
        self.assertEqual(gate.disagreement('bugfix', 'hold', 'success'), 'the gate would have held what merged')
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
        self.assertEqual(self.pick({'tests/test_lint.py': {1}}), ['test_lint'])

    def test_a_support_file_selects_the_suites_that_name_it(self):
        self.assertIn('test_contracts', affected.naming('scripts/contracts.py'))
        self.assertIn('test_merge_gate', affected.naming('scripts/merge_gate.py'))
        self.assertEqual(affected.naming('scripts/' + 'unnamed-by-' + 'any-suite.txt'), set())
        self.assertIsNone(affected.naming('elsewhere/' + 'un' + 'named.cfg'))


if __name__ == '__main__':
    unittest.main()
