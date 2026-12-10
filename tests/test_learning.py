"""How Umbra learns: only from two successful runs of the same task on the same site (named by --task,
by an unlearned `do`, or by doing the same steps), never from a failed run, never while learning is
off, with paused recipes left alone and its files bounded. Local fixture pages on 127.0.0.1."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'bench'))
sys.path.insert(0, str(REPO / 'tests'))
import muscle_memory as mm  # noqa: E402
from bench import SUPPORT, Failed  # noqa: E402
from test_recipe_safety import BINARY, fixture  # noqa: E402


class LearningAvailability(unittest.TestCase):
    def test_regular_session_has_no_learning_or_replay(self):
        site = fixture()
        self.addCleanup(site.close)
        with patch.dict(os.environ):
            os.environ.pop('UMBRA_EXPERIMENTAL_LEARNING', None)
            profile = mm.Umbra(BINARY, site.base)
        self.addCleanup(profile.cleanup)
        self.assertTrue(profile.has('open', 'sign-in', 'habits', 'batch', 'workflow'))
        self.assertFalse(profile.has('do'))
        self.assertFalse(profile.has('recipe'))
        rpc = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}
        listing = subprocess.check_output([BINARY, 'mcp'], input=json.dumps(rpc) + '\n', text=True, env=profile.env, timeout=5)
        tools = {tool['name'] for tool in json.loads(listing)['result']['tools']}
        self.assertTrue({'open', 'batch', 'workflow'}.issubset(tools))
        self.assertTrue({'do', 'recipe'}.isdisjoint(tools))
        existing = SUPPORT / f'recipes-{profile.profile}.json'
        saved = b'{"old-experiment": {"name": "old-experiment"}}'
        existing.write_bytes(saved)
        os.chmod(existing, 0o600)
        profile.cli('open', url=site.base + '/login')
        run = mm.Run(profile)
        for _ in range(2):
            run.call('open', url=site.base + '/order?n=12', tab='fixture', agent='tester', task='read order 12')
            run.call('tab', action='close', name='fixture', agent='tester', task='read order 12')
        with self.assertRaisesRegex(Failed, 'unknown command: do'):
            run.call('do', intent='old-experiment')
        with self.assertRaisesRegex(Failed, 'unknown command: recipe'):
            run.call('recipe', action='check', name='old-experiment')
        self.assertFalse((SUPPORT / f'learning-{profile.profile}.json').exists())
        self.assertFalse((SUPPORT / f'learn-salt-{profile.profile}.key').exists())
        self.assertEqual(existing.read_bytes(), saved)
        self.assertIn(site.base, {item['site'] for item in run.call('habits')['sites']})


class Learning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = fixture()
        cls.umbra = mm.Umbra(BINARY, cls.a.base)
        cls.umbra.cli('open', url=cls.a.base + '/login')

    @classmethod
    def tearDownClass(cls):
        cls.umbra.cleanup()
        cls.a.close()

    def tearDown(self):
        self.call('recipe', action='learning', name='on')
        for r in self.call('recipe', action='list')['recipes']:
            self.call('recipe', action='forget', name=r['name'])

    def call(self, command, **args):
        return mm.Run(self.umbra).call(command, **args)

    def fails(self, command, **args):
        with self.assertRaises(Failed) as caught:
            self.call(command, **args)
        return caught.exception

    def names(self):
        return [r['name'] for r in self.call('recipe', action='list')['recipes']]

    def refund(self, n, task='refund order', tab='t', agent='tester', click='text=Refund order'):
        owner = {'tab': tab, 'agent': agent, **({'task': f'{task} {n}'} if task else {})}
        self.call('open', url=f'{self.a.base}/order?n={n}', **owner)
        try:
            self.call('click', target=click, **owner)
            self.call('wait', text='issued', **owner)
        finally:
            self.call('tab', action='close', name=tab, **{k: v for k, v in owner.items() if k != 'tab'})

    def file(self, name):
        return SUPPORT / f'{name}-{self.umbra.profile}.json'

    def test_1_learned_after_exactly_two_successful_runs(self):
        self.refund(3001)
        self.assertEqual(self.names(), [])  # one run: nothing yet
        with self.assertRaises(Failed):
            self.refund(3002, click='text=Nowhere')  # a failed run doesn't count
        self.assertEqual(self.names(), [])
        self.refund(3003)
        self.assertEqual(self.names(), ['refund-order'])
        recipe = self.call('recipe', action='show', name='refund-order')
        self.assertEqual((recipe['vars'], recipe['slots']), (['order'], [{'var': 'order'}]))
        self.assertNotIn('defaults', recipe)  # a recorded order is never filled in on its own
        self.assertIn('needs --vars', str(self.fails('do', intent='refund-order')))
        self.assertEqual(self.call('recipe', action='list')['recipes'][0]['state'], 'learning')
        self.a.events.clear()
        done = self.call('do', intent='refund order 3010')
        self.assertEqual([e['n'] for e in self.a.events if e['event'] == 'refund'], ['3010'])
        self.assertIn('learning: check the result', done['text'])  # the first replay shows where it ended
        self.assertEqual(self.call('recipe', action='list')['recipes'][0]['state'], 'trusted')
        self.assertTrue(self.call('do', intent='refund order 3011')['trusted'])

    def test_2_an_unlearned_do_names_the_next_run(self):
        for n in (4001, 4002):
            told = self.call('do', intent=f'send the refund for {n}', agent='helper')
            self.assertFalse(told['learned'])
            self.assertIn('Umbra is watching', told['text'])
            self.refund(n, task=None, agent='helper')  # no --task: the do request names the run
        self.assertEqual(self.names(), ['send-the-refund-for'])
        self.a.events.clear()
        self.call('do', intent='send the refund for 4003', agent='helper')
        self.assertEqual([e['n'] for e in self.a.events if e['event'] == 'refund'], ['4003'])

    def test_3_the_same_steps_without_a_name_are_learned_too(self):
        for _ in range(2):
            self.refund(5001, task=None, tab='refunds', agent='quiet')
        self.assertEqual(len(self.names()), 1, self.names())
        self.assertTrue(self.names()[0].startswith('refunds'), self.names())

    def test_4_nothing_is_learned_while_learning_is_off(self):
        self.assertFalse(self.call('recipe', action='learning', name='off')['learning'])
        for n in (6001, 6002):
            self.refund(n)
        self.assertEqual(self.names(), [])
        self.assertIn('learning is off', self.call('do', intent='refund order 6003')['text'])
        self.call('recipe', action='learning', name='on')
        for n in (6004, 6005):
            self.refund(n)
        self.assertEqual(self.names(), ['refund-order'])

    def test_5_a_paused_recipe_isnt_replayed(self):
        for n in (7001, 7002):
            self.refund(n)
        self.call('recipe', action='pause', name='refund-order')
        self.a.events.clear()
        self.assertFalse(self.call('do', intent='refund order 7003')['learned'])
        self.assertEqual([e for e in self.a.events if e['event'] == 'refund'], [])
        self.assertTrue(self.call('recipe', action='check', name='refund-order')['paused'])
        self.call('recipe', action='resume', name='refund-order')
        self.call('do', intent='refund order 7004')
        self.assertEqual([e['n'] for e in self.a.events if e['event'] == 'refund'], ['7004'])

    def test_6b_forget_means_two_new_runs(self):
        for n in (9001, 9002):
            self.refund(n)
        self.call('recipe', action='forget', name='refund-order')
        self.refund(9003)
        self.assertEqual(self.names(), [])  # the old runs went with it
        self.refund(9004)
        self.assertEqual(self.names(), ['refund-order'])

    def test_6_files_are_bounded_and_owner_only(self):
        seen = {f'shape\x01http://127.0.0.1:1\x01{i}': [{'label': '', 'origin': 'x', 'steps': [], 'at': i}] for i in range(120)}
        self.file('learning').write_text(json.dumps({'seen': seen}))
        recipes = {f'old-{i}': {'name': f'old-{i}', 'intent': f'old {i}', 'steps': [], 'created': i} for i in range(205)}
        self.file('recipes').write_text(json.dumps(recipes))
        for n in (8001, 8002):
            self.refund(n)
        stored = json.loads(self.file('learning').read_text())['seen']
        self.assertLessEqual(len(stored), 100)
        self.assertTrue(any(k.startswith('task\x01') for k in stored))  # the newest task stays
        kept = json.loads(self.file('recipes').read_text())
        self.assertLessEqual(len(kept), 200)
        self.assertIn('refund-order', kept)
        for name in ('learning', 'recipes'):
            self.assertEqual(os.stat(self.file(name)).st_mode & 0o777, 0o600, name)


if __name__ == '__main__':
    os.environ['UMBRA_EXPERIMENTAL_LEARNING'] = '1'
    unittest.main(verbosity=2)
