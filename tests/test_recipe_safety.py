"""Learned tasks that never repeat or misdirect an action: side effects held on every failure path,
do matching literals as parameters, passwords never learned, values learned and checked, recipes and
monitors in their own tabs, learning per agent, and fail-fast that still waits for a target the page
renders a moment later. Each task is taught the way Umbra learns it: done twice by an agent, in a
tab closed afterwards. Local fixture pages on two 127.0.0.1 ports; launch agents to a temp folder."""
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'bench'))
sys.path.insert(0, str(REPO / 'tests'))
import muscle_memory as mm  # noqa: E402
from bench import SUPPORT, Failed  # noqa: E402
from server import Server  # noqa: E402

BINARY = os.environ.get('UMBRA') or str(REPO / 'build/Umbra.app/Contents/MacOS/umbra')
SECRET = 'S3cret-fixture'


def fixture():
    s = Server()
    s.events = []
    s.reword = False
    page = lambda body: f'<!doctype html><html><head><title>Fixture</title></head><body>{body}</body></html>'  # noqa: E731

    def form(h):
        return dict(urllib.parse.parse_qsl(h.req.body.decode()))

    s.page('/login', page('<h1>Sign in</h1><form method="post" action="/signed"><label>Username <input name="user"></label>'
                          '<label>Password <input type="password" name="pw"></label><button type="submit">Sign in</button></form>'))

    @s.route('/signed')
    def signed(h):
        f = form(h)
        s.events.append({'event': 'signin', 'user': f.get('user'), 'secret': f.get('pw') == SECRET, 'given': bool(f.get('pw'))})
        h.reply(200, page('<h1>Welcome</h1>'))

    @s.route('/order')
    def order(h):
        n = h.req.query.get('n', '0')
        h.reply(200, page(f'<h1>Order {n}</h1><form method="post" action="/refund"><input type="hidden" name="n" value="{n}">'
                          '<button type="submit">Refund order</button></form>'))

    @s.route('/refund')
    def refund(h):
        n = form(h).get('n')
        s.events.append({'event': 'refund', 'n': n})
        word = 'processed' if s.reword else 'issued'
        h.reply(200, page(f'<h1>Refund {word} for {n}</h1><form method="post" action="/email"><input type="hidden" name="n" value="{n}">'
                          '<button type="submit">Email receipt</button></form>'))

    @s.route('/email')
    def email(h):
        s.events.append({'event': 'email', 'n': form(h).get('n')})
        h.reply(200, page('<h1>Receipt sent</h1>'))

    @s.route('/slow')
    def slow(h):
        n = h.req.query.get('n', '0')
        h.reply(200, page(f'<h1>Order {n}</h1><form method="post" action="/slowrefund"><input type="hidden" name="n" value="{n}">'
                          '<button type="submit">Refund order</button></form>'))

    @s.route('/slowrefund')
    def slowrefund(h):
        s.events.append({'event': 'refund', 'n': form(h).get('n'), 'slow': True})
        time.sleep(s.delay)
        h.reply(200, page('<h1>Refund issued</h1>'))

    s.delay = 0
    s.page('/form', _form(''))
    s.page('/async', page('<button onclick="setTimeout(()=>{const b=document.createElement(\'button\');b.textContent=\'Later\';'
                          'b.onclick=()=>{document.title=\'later clicked\'};document.body.append(b)},700)">Show</button>'))
    s.page('/late', page('<p>Loading</p><script>setTimeout(()=>{const b=document.createElement(\'button\');b.textContent=\'Continue\';'
                         'b.onclick=()=>{document.body.append(\'continued\')};document.body.append(b)},500)</script>'))
    s.page('/controls', page('<label><input type="checkbox" name="news"> Newsletter</label>'
                             '<form action="/search"><label>Search <input name="q"></label></form><a href="/search?q=x">Results</a>'
                             '<button class="x" onclick="document.body.append(\'closed\')"></button>'
                             '<button onclick="document.body.append(\'hi\')">Say "hi"</button>'))
    s.page('/search', page('<h1>Results</h1>'))
    s.page('/v1/item', page('<h1>Item</h1>'))
    return s


class RecipeSafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agents = tempfile.mkdtemp()
        os.environ['UMBRA_AGENTS'] = cls.agents
        cls.a, cls.b = fixture(), fixture()
        cls.umbra = mm.Umbra(BINARY, cls.a.base)
        cls.umbra.cli('open', url=cls.a.base + '/login')

    @classmethod
    def tearDownClass(cls):
        for plist in Path(cls.agents).glob('*.plist'):  # a failed run must not leave a monitor loaded
            subprocess.run(['launchctl', 'bootout', f'gui/{os.getuid()}/{plist.stem}'], capture_output=True)
        cls.umbra.cleanup()
        for s in (cls.a, cls.b):
            s.close()
        shutil.rmtree(cls.agents, ignore_errors=True)
        os.environ.pop('UMBRA_AGENTS', None)

    def call(self, command, **args):
        return mm.Run(self.umbra).call(command, **args)

    def fails(self, command, **args):
        with self.assertRaises(Failed) as caught:
            self.call(command, **args)
        return caught.exception

    def once(self, task, steps, tab='t', agent='tester'):
        """One run of a task as an agent does it: in its own tab, closed afterwards, so it's over."""
        for command, args in steps:
            self.call(command, **{'tab': tab, **args}, agent=agent, task=task)
        self.call('tab', action='close', name=tab, agent=agent, task=task)

    def learn(self, task, steps, again=None):
        """Teaches a task the way Umbra learns it: two successful runs (the second may differ in its values)."""
        self.once(task, steps)
        self.once(again[0] if again else task, again[1] if again else steps)
        learned = [r for r in self.call('recipe', action='list')['recipes'] if r['intent'] == (again[0] if again else task)]
        self.assertEqual(len(learned), 1, self.call('recipe', action='list')['text'])
        return learned[0]['name']

    def recipe(self, name):
        return json.loads((SUPPORT / f'recipes-{self.umbra.profile}.json').read_text())[name]

    def events(self, site, kind):
        return [e for e in site.events if e['event'] == kind]

    def test_01_a_side_effect_cut_off_mid_request_is_held_not_repeated(self):
        a = self.a
        a.delay = 0
        name = self.learn('slow refund', [('open', {'url': a.base + '/slow?n=7'}), ('click', {'target': 'text=Refund order'}), ('wait', {'text': 'issued'})])
        a.events.clear()
        a.delay = 5
        error = self.fails('do', intent='slow refund', timeout=2)
        time.sleep(5.5)
        self.assertEqual(len(self.events(a, 'refund')), 1, error)
        held = self.fails('do', intent='slow refund')
        self.assertIn('uncertain', str(held))
        with self.assertRaises(Failed):
            self.call('recipe', action='check', name=name)
        self.assertEqual(len(self.events(a, 'refund')), 1)
        a.delay = 0
        self.call('recipe', action='forget', name=name)

    def test_02_do_treats_a_different_number_as_a_parameter_or_no_match(self):
        a = self.a
        refund = lambda n: [('open', {'url': f'{a.base}/order?n={n}'}), ('click', {'target': 'text=Refund order'}), ('wait', {'text': 'issued'})]  # noqa: E731
        name = self.learn('refund order 1017', refund(1017))
        a.events.clear()
        other = self.call('do', intent='refund order 1018')
        self.assertFalse(other['learned'])  # learned only for 1017 (the same order twice): nothing ran
        self.assertEqual(self.events(a, 'refund'), [])
        self.once('refund order 1018', refund(1018))  # done by hand once more: the order becomes a variable
        self.assertEqual(self.recipe(name)['vars'], ['order'])
        self.assertIn('/order?n=${order}', json.dumps(self.recipe(name)['steps']))
        a.events.clear()
        done = self.call('do', intent='refund order 2002')
        self.assertEqual((done['recipe'], done['vars']), (name, {'order': '2002'}))
        self.assertEqual([e['n'] for e in self.events(a, 'refund')], ['2002'])
        self.fails('do', intent='refund order 2003', vars=json.dumps({'order': '2004'}))  # the request and --vars disagree
        self.assertEqual([e['n'] for e in self.events(a, 'refund')], ['2002'])
        self.call('recipe', action='forget', name=name)

    def test_03_a_password_is_never_learned_or_filled(self):
        a = self.a
        snap = lambda: self.call('snapshot', interactive=True, tab='t', agent='tester', task='sign in')['text']  # noqa: E731
        for _ in range(2):
            self.call('open', url=a.base + '/login', tab='t', agent='tester', task='sign in')
            text = snap()
            ref = lambda name: re.search(rf'"{name}" \[ref=(e\d+)\]', text).group(1)  # noqa: E731
            self.call('fill', target=ref('Username'), value='u', tab='t', agent='tester', task='sign in')
            self.call('fill', target=ref('Password'), value=SECRET, tab='t', agent='tester', task='sign in')
            self.call('click', target=ref('Sign in'), tab='t', agent='tester', task='sign in')
            self.call('wait', text='Welcome', tab='t', agent='tester', task='sign in')
            self.call('tab', action='close', name='t', agent='tester', task='sign in')
        for name in ('recipes', 'learning'):
            self.assertNotIn(SECRET, (SUPPORT / f'{name}-{self.umbra.profile}.json').read_text(), name)
        recipe = self.recipe('sign-in')
        self.assertIn('signin', [s['command'] for s in recipe['steps']])
        a.events.clear()
        error = self.fails('do', intent='sign in')  # the login form is there: the agent signs in itself
        self.assertTrue(error.details.get('details', {}).get('signin') or 'signs in here' in str(error), error)
        self.assertEqual([e for e in self.events(a, 'signin') if e['given']], [])
        self.call('recipe', action='forget', name='sign-in')

    def test_04_values_are_learned_and_same_page_steps_checked(self):
        a = self.a
        name = self.learn('save the form', [('open', {'url': a.base + '/form'}), ('select', {'target': 'select', 'values': ['Blue']}),
                                             ('type', {'target': 'input[name=note]', 'text': 'hello'}), ('click', {'target': 'text=Save'})])
        self.call('do', intent='save the form', tab='check-form')
        self.assertIn('Saved Blue hello', self.call('text', tab='check-form')['text'])
        a.page('/form', _form('2'))  # the note field now keeps two characters: the check must notice
        error = self.fails('do', intent='save the form', tab='check-form')
        self.assertIn('he', str(error))
        a.page('/form', _form(''))
        self.call('tab', action='close', name='check-form')
        self.call('recipe', action='forget', name=name)

    def test_05_check_and_do_use_their_own_tab(self):
        a = self.a
        name = self.learn('view the form', [('open', {'url': a.base + '/form'})])
        self.call('open', url=a.base + '/async', tab='work')
        self.call('recipe', action='check', name=name)
        self.call('do', intent='view the form')
        work = next(l for l in self.call('tabs')['text'].splitlines() if l[2:].startswith('work\t'))
        self.assertTrue(work.endswith('/async'), work)
        self.call('tab', action='close', name='work')
        self.call('recipe', action='forget', name=name)

    def test_06_no_password_feature_and_no_hand_recording(self):
        schema = json.loads(subprocess.run([BINARY, 'schema'], env=self.umbra.env, capture_output=True, text=True, check=True).stdout)
        params = {c['name']: [p['name'] for p in c.get('params', [])] for c in schema['commands']}
        self.assertNotIn('credential', params)
        self.assertNotIn('password', params['do'])
        self.assertNotIn('password', params['recipe'])
        for gone in ('record', 'replay', 'stop'):
            self.assertIn('must be list', str(self.fails('recipe', action=gone, name='x')))

    def test_07_fail_fast_waits_for_a_target_rendered_after_a_click(self):
        a = self.a
        steps = [{'command': 'open', 'args': {'url': a.base + '/async'}}, {'command': 'click', 'args': {'target': 'text=Show'}},
                 {'command': 'click', 'args': {'target': 'text=Later'}}]
        self.call('batch', steps=json.dumps(steps))
        self.assertEqual(self.call('eval', script='return document.title')['value'], 'later clicked')

    def test_07b_fail_fast_still_fails_fast_for_a_missing_target(self):
        a = self.a
        t = time.monotonic()
        error = self.fails('batch', steps=json.dumps([{'command': 'open', 'args': {'url': a.base + '/async'}},
                                                      {'command': 'click', 'args': {'target': 'text=Nowhere'}}]))
        self.assertLess(time.monotonic() - t, 3.5, error)
        self.assertIn('snapshot', getattr(error, 'details', {}) or {}, error)

    def test_08_the_spare_tab_follows_block_all(self):
        self.call('open', url=self.a.base + '/login', tab='before')
        time.sleep(1.5)  # a spare is made half a second after a tab opens: it exists before the block
        self.call('block', types=['images'], all=True)
        try:
            self.call('open', url=self.a.base + '/login', tab='fresh')
            self.assertIn('blocking images', self.call('block', tab='fresh')['text'])
        finally:
            self.call('block', none=True, all=True)
            for tab in ('fresh', 'before'):
                self.call('tab', action='close', name=tab)

    def test_09_forget_removes_the_monitor(self):
        name = self.learn('watch the form', [('open', {'url': self.a.base + '/form'})])
        label = self.call('recipe', action='monitor', name=name, every=5)['label']
        plist = Path(self.agents) / f'{label}.plist'
        self.assertTrue(plist.exists())
        self.call('recipe', action='forget', name=name)
        self.assertFalse(plist.exists())
        loaded = subprocess.run(['launchctl', 'print', f'gui/{os.getuid()}/{label}'], capture_output=True)
        self.assertNotEqual(loaded.returncode, 0)

    def test_10_learning_is_per_agent_and_keeps_late_targets(self):
        a = self.a
        for _ in range(2):  # alpha's task, with beta working in between in its own tab
            self.call('open', url=a.base + '/late', tab='alpha-tab', agent='alpha', task='continue')
            self.call('open', url=a.base + '/order?n=5', tab='beta-tab', agent='beta', task='other')
            self.call('click', target='text=Continue', tab='alpha-tab', agent='alpha', task='continue')
            for tab, agent, task in (('alpha-tab', 'alpha', 'continue'), ('beta-tab', 'beta', 'other')):
                self.call('tab', action='close', name=tab, agent=agent, task=task)
        shown = self.call('recipe', action='show', name='continue')['text']
        self.assertEqual(len(self.recipe('continue')['steps']), 2, shown)
        self.assertIn('/late', shown)
        self.assertIn('Continue', shown)
        self.assertNotIn('/order', shown)
        self.assertEqual([s['command'] + ' ' + s.get('path', '') for s in self.recipe('other')['steps']], ['open /order?n=5'])  # beta's own run
        for name in ('continue', 'other'):
            self.call('recipe', action='forget', name=name)

    def test_11_state_changing_steps_count_as_side_effects(self):
        a = self.a
        name = self.learn('controls', [('open', {'url': a.base + '/controls'}), ('check', {'target': 'text=Newsletter'}),
                                       ('fill', {'target': 'input[name=q]', 'value': 'x'}), ('press', {'target': 'input[name=q]', 'keys': ['Enter']}),
                                       ('open', {'url': a.base + '/controls'}), ('click', {'target': 'text=Results'})])
        steps = self.recipe(name)['steps']
        effects = {s['command'] + ':' + (s.get('names') or [''])[0]: s.get('effect') for s in steps if s['command'] != 'open'}
        self.assertEqual(effects, {'check:Newsletter': True, 'fill:Search': False, 'press:Search': True, 'click:Results': True})
        self.call('recipe', action='forget', name=name)

    def test_12_resolved_continues_after_the_uncertain_step(self):
        a = self.a
        a.reword = False
        name = self.learn('refund and email', [('open', {'url': a.base + '/order?n=9'}), ('click', {'target': 'text=Refund order'}),
                                               ('wait', {'text': 'issued'}), ('click', {'target': 'text=Email receipt'}), ('wait', {'text': 'sent'})])
        a.events.clear()
        a.reword = True
        self.fails('do', intent='refund and email')
        self.assertEqual(len(self.events(a, 'refund')), 1)
        a.reword = False
        self.call('do', intent='refund and email', resolved='done')
        self.assertEqual((len(self.events(a, 'refund')), len(self.events(a, 'email'))), (1, 1))
        self.call('recipe', action='forget', name=name)

    def test_interrupted_resolution_keeps_later_confirmed_effects(self):
        a = self.a
        other = None

        @a.route('/followup')
        def followup(h):
            if other:
                h.redirect(other)
            else:
                h.reply(200, '<h1>Done</h1>')

        name = self.learn('refund then email then review', [
            ('open', {'url': a.base + '/order?n=9'}), ('click', {'target': 'text=Refund order'}), ('wait', {'text': 'issued'}),
            ('click', {'target': 'text=Email receipt'}), ('wait', {'text': 'sent'}), ('open', {'url': a.base + '/followup'}),
        ])
        try:
            a.events.clear()
            a.reword = True
            self.fails('do', intent='refund then email then review')
            a.reword = False
            other = self.b.base + '/v1/item'
            self.fails('do', intent='refund then email then review', resolved='done')
            self.assertEqual((len(self.events(a, 'refund')), len(self.events(a, 'email'))), (1, 1))
            other = None
            self.call('do', intent='refund then email then review', resolved='done')
            self.assertEqual((len(self.events(a, 'refund')), len(self.events(a, 'email'))), (1, 1))
        finally:
            a.reword = False
            self.call('recipe', action='forget', name=name)

    def test_13_unnamed_and_quoted_elements_and_whole_values(self):
        a = self.a
        name = self.learn('odd buttons', [('open', {'url': a.base + '/controls'}), ('click', {'target': 'button.x'}),
                                          ('click', {'target': 'text=Say "hi"'})])
        done = self.call('do', intent='odd buttons')
        self.assertNotIn('handback', done)
        item = self.learn('open item 1', [('open', {'url': a.base + '/v1/item?n=1'})], again=('open item 2', [('open', {'url': a.base + '/v1/item?n=2'})]))
        self.assertEqual(self.recipe(item)['steps'][0]['path'], '/v1/item?n=${item}')
        for n in (name, item):
            self.call('recipe', action='forget', name=n)


def _form(maxlength):
    page = ('<!doctype html><html><head><title>Fixture</title></head><body><label>Color <select name="c"><option>Red</option><option>Blue</option></select></label>'
            f'<label>Note <input name="note"{" maxlength=" + maxlength if maxlength else ""}></label>'
            '<button onclick="document.getElementById(\'out\').textContent=\'Saved \'+document.querySelector(\'select\').value+\' \'+document.querySelector(\'input\').value">Save</button>'
            '<p id="out"></p></body></html>')
    return page


if __name__ == '__main__':
    os.environ['UMBRA_EXPERIMENTAL_LEARNING'] = '1'
    unittest.main(verbosity=2)
