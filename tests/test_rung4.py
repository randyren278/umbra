#!/usr/bin/env python3
"""scripts/rung4.py: each row holds on good facts and fails on planted ones."""
import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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


if __name__ == '__main__':
    unittest.main()
