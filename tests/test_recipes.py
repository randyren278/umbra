"""Muscle memory on Northwind Ops: an agent does the task twice, Umbra learns it, and `do` replays it
through simulated redesigns (bench/drift.py), graded from the fixture's own state. The muscle-memory
experiment, as a test. Signed in beforehand (mm.ready): Umbra never keeps passwords."""
import json
import os
import statistics
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'bench'))
import muscle_memory as mm  # noqa: E402
from bench import SUPPORT  # noqa: E402

BINARY = os.environ.get('UMBRA') or str(REPO / 'build/Umbra.app/Contents/MacOS/umbra')
RUNS = 10


class LearnedTaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = mm.Site()
        cls.umbra = mm.Umbra(BINARY, cls.site.base)
        cls.umbra.cli('open', url=cls.site.base + '/login')
        mm.ready(cls.umbra, cls.site)
        mm.teach(cls.umbra, cls.site, tab='task', agent='bench', task=mm.INTENT)
        cls.after_one = cls.umbra.call('recipe', action='list')['recipes']
        mm.learn(cls.umbra, cls.site)  # two more runs: learned after the first of them at the latest

    @classmethod
    def tearDownClass(cls):
        cls.umbra.cleanup()
        cls.site.close()

    def replay(self, level):
        mm.ready(self.umbra, self.site, level)
        run, ms = mm.replay(self.umbra, self.site, 'do', intent=mm.INTENT)
        ok, collateral = self.site.grade()
        return run, ms, ok, collateral

    def test_1_learned_after_two_runs_naming_elements(self):
        self.assertEqual(self.after_one, [])  # one run teaches nothing
        recipes = self.umbra.call('recipe', action='list')['recipes']
        self.assertEqual([(r['name'], r['state'], r['steps']) for r in recipes],
                         [('rename-to-jordan-lee-teal-theme-refund-order', 'learning', 7)])
        shown = self.umbra.call('recipe', action='show', name=recipes[0]['name'])['text']
        self.assertIn('open /app/orders/1017', shown)  # the same order both times: a literal, not a variable
        self.assertIn('button "Refund order"', shown)
        self.assertIn('then its confirmation', shown)  # kept as a salted hash: no page text on disk
        self.assertNotIn('issued for', (SUPPORT / f'recipes-{self.umbra.profile}.json').read_text())
        stored = (SUPPORT / f'recipes-{self.umbra.profile}.json').read_text()
        self.assertNotIn('umbra-pass', stored)  # the sign-in before the task was never part of it

    def test_2_the_first_clean_replay_makes_it_trusted(self):
        run, _, ok, collateral = self.replay(0)
        self.assertTrue(ok, run.escalations)
        self.assertEqual(collateral, [])
        self.assertEqual(run.decisions, 1)
        self.assertEqual(self.umbra.call('recipe', action='list')['recipes'][0]['state'], 'trusted')

    def test_3_replays_through_redesigns_without_the_caller(self):
        for level in range(4):
            runs = [self.replay(level) for _ in range(RUNS)]
            self.assertEqual(sum(r[2] for r in runs), RUNS, f'level {level}: {[r[0].escalations for r in runs if not r[2]]}')
            self.assertEqual([c for r in runs for c in r[3]], [], f'level {level}: collateral')
            handbacks = sum(len(r[0].escalations) for r in runs)
            self.assertLessEqual(handbacks, 1 if level == 3 else 0, f'level {level}')
            self.assertLess(statistics.median(r[1] for r in runs), 150, f'level {level}: replay p50')

    def test_4_files_are_owner_only_and_hold_no_password(self):
        for name in ('recipes', 'learning'):
            path = SUPPORT / f'{name}-{self.umbra.profile}.json'
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600, name)
            self.assertNotIn('umbra-pass', path.read_text(), name)
        seen = json.loads((SUPPORT / f'learning-{self.umbra.profile}.json').read_text())['seen']
        tasks = [k for k in seen if k.startswith('task\x01')]
        self.assertEqual(len(tasks), 1)  # one labelled task, its last runs kept
        self.assertTrue(all(len(runs) <= 3 for runs in seen.values()))


if __name__ == '__main__':
    os.environ['UMBRA_EXPERIMENTAL_LEARNING'] = '1'
    unittest.main(verbosity=2)
