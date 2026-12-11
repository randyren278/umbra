"""What Umbra must never learn or replay wrongly, from an independent review's probes: a password
typed into the focused field, a row whose value the steps don't name, a different value replayed
with the recorded one, loose wording, two callers in one tab, a side effect cut off by a stop or a
kill, steps Umbra doesn't watch, a task across two sites, page text on disk, a step nothing checks,
a run split by a pause, runs without bounds, and agent actions slowed by learning. Local fixture
pages on two 127.0.0.1 ports; launch agents to a temp folder."""
import json
import os
import re
import shutil
import signal
import statistics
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
SECRET = 'Zq9-hunter-SECRET'
KEY = 'sk_live_51HxQfixtureTOKEN9876'


def page(body):
    return f'<!doctype html><html><head><title>F</title></head><body>{body}</body></html>'


def site():
    s = Server()
    s.events, s.delay, s.redirect_refund = [], 0, None
    form = lambda h: dict(urllib.parse.parse_qsl(h.req.body.decode(errors='replace')))  # noqa: E731
    s.page('/login', page('<form method="post" action="/signed"><label>Username <input name="user"></label>'
                          '<label>Password <input type="password" name="pw"></label><button type="submit">Sign in</button></form>'))

    @s.route('/signed')
    def signed(h):
        s.events.append({'event': 'signin', 'secret': form(h).get('pw') == SECRET})
        h.reply(200, page('<h1>Welcome</h1>'))

    @s.route('/orders')
    def orders(h):
        rows = ''.join(f'<li>Order {n} <form method="post" action="/refund" style="display:inline"><input type="hidden" name="n" value="{n}">'
                       '<button>Refund</button></form></li>' for n in (1001, 1002, 1003))
        h.reply(200, page('<h1>Orders</h1><ul>' + rows + '</ul>'))

    @s.route('/order')
    def order(h):
        n = h.req.query.get('n', '0')
        h.reply(200, page(f'<h1>Order {n}</h1><form method="post" action="/refund"><input type="hidden" name="n" value="{n}">'
                          '<button type="submit">Refund order</button></form>'))

    @s.route('/refund')
    def refund(h):
        if h.req.method == 'GET':
            return h.reply(200, page('<h1>Refund issued</h1>'))
        n = form(h).get('n')
        s.events.append({'event': 'refund', 'n': n, 'port': s.port})
        time.sleep(s.delay)
        if s.redirect_refund:
            return h.redirect(s.redirect_refund + '/refund')
        h.reply(200, page(f'<h1>Refund issued for order {n}</h1>'))

    s.page('/up', page('<form method="post" action="/send" enctype="multipart/form-data"><input type="file" name="f"><button>Send</button></form>'))

    @s.route('/send')
    def send(h):
        s.events.append({'event': 'send', 'file': b'filename="x.txt"' in h.req.body})
        h.reply(200, page('<h1>Sent ok</h1>'))

    s.page('/keys', page('<h1>API keys</h1><button onclick="const p=document.createElement(\'p\');p.textContent=\'' + KEY
                         + '\';document.body.append(p)">Reveal secret key</button>'))
    s.page('/silent', page('<h1>Silent</h1><button onclick="fetch(\'/ping\',{method:\'POST\'})">Archive</button>'))

    @s.route('/ping')
    def ping(h):
        s.events.append({'event': 'ping'})
        h.reply(200, 'ok')

    s.page('/note', page('<label>Note <input name="note"></label><p id="out"></p>'))
    s.page('/code', page('<label>Verification code <input name="verification_code"></label>'))
    s.page('/many', page(''.join(f'<button onclick="document.title=\'s{i}\'">Step {i}</button>' for i in range(90))))
    return s


class Base(unittest.TestCase):
    quiet = None

    @classmethod
    def setUpClass(cls):
        cls.agents = tempfile.mkdtemp()
        os.environ['UMBRA_AGENTS'] = cls.agents
        if cls.quiet:
            os.environ['UMBRA_LEARN_QUIET'] = str(cls.quiet)
        cls.a, cls.b = site(), site()
        cls.umbra = mm.Umbra(BINARY, cls.a.base)
        os.environ.pop('UMBRA_LEARN_QUIET', None)
        cls.umbra.cli('open', url=cls.a.base + '/order?n=1')

    @classmethod
    def tearDownClass(cls):
        for plist in Path(cls.agents).glob('*.plist'):
            subprocess.run(['launchctl', 'bootout', f'gui/{os.getuid()}/{plist.stem}'], capture_output=True)
        cls.umbra.cleanup()
        for s in (cls.a, cls.b):
            s.close()
        shutil.rmtree(cls.agents, ignore_errors=True)
        os.environ.pop('UMBRA_AGENTS', None)

    def tearDown(self):
        for s in (self.a, self.b):
            s.delay = 0
            s.redirect_refund = None
        try:
            for r in self.call('recipe', action='list')['recipes']:
                self.call('recipe', action='forget', name=r['name'])
        except Failed:
            pass

    def call(self, command, **args):
        return mm.Run(self.umbra).call(command, **args)

    def client(self):
        u = mm.Umbra.__new__(mm.Umbra)
        u.__dict__.update(self.umbra.__dict__)
        u.conn, u.ids = None, 0
        return u

    def fails(self, command, **args):
        with self.assertRaises(Failed) as caught:
            self.call(command, **args)
        return caught.exception

    def once(self, task, steps, tab='t', agent='teacher'):
        owner = {'agent': agent, 'task': task}
        for command, args in steps:
            self.call(command, **{'tab': tab, **args}, **owner)
        self.call('tab', action='close', name=tab, **owner)

    def names(self):
        return [r['name'] for r in self.call('recipe', action='list')['recipes']]

    def files(self):
        out = ''
        for name in ('recipes', 'learning'):
            path = SUPPORT / f'{name}-{self.umbra.profile}.json'
            out += path.read_text() if path.exists() else ''
        return out

    def refunds(self, s=None):
        return [e['n'] for e in (s or self.a).events if e['event'] == 'refund']

    def teach_refund(self, base, numbers=(2001, 2002), agent='teacher'):
        for n in numbers:
            self.once(f'refund order {n}', [('open', {'url': f'{base}/order?n={n}'}), ('click', {'target': 'text=Refund order'}),
                                            ('wait', {'text': 'issued'})], agent=agent)
        return 'refund-order'


class LearningSafety(Base):
    def test_01_a_password_typed_into_the_focused_field_is_never_kept(self):
        a = self.a
        for _ in range(2):
            o = {'tab': 't', 'agent': 'pw', 'task': 'sign in'}
            self.call('open', url=a.base + '/login', **o)
            snap = self.call('snapshot', interactive=True, **o)['text']
            ref = lambda name: re.search(rf'"{name}" \[ref=(e\d+)\]', snap).group(1)  # noqa: E731
            self.call('fill', target=ref('Username'), value='me', **o)
            self.call('click', target=ref('Password'), **o)
            self.call('type', text=SECRET, **o)
            self.call('click', target=ref('Sign in'), **o)
            self.call('wait', text='Welcome', **o)
            self.call('tab', action='close', name='t', agent='pw', task='sign in')
        self.assertNotIn(SECRET, self.files())
        a.events.clear()
        try:
            self.call('do', intent='sign in', agent='other')
        except Failed:
            pass
        self.assertEqual([e for e in a.events if e['event'] == 'signin' and e['secret']], [])

    def test_02_a_new_value_never_replays_the_recorded_row(self):
        a = self.a
        for n in (1001, 1002):
            o = {'tab': 't', 'agent': 'rows', 'task': f'refund order {n}'}
            self.call('open', url=a.base + '/orders', **o)
            snap = self.call('snapshot', interactive=True, **o)['text']
            refs = re.findall(r'button "Refund" \[ref=(e\d+)\]', snap)
            self.call('click', target=refs[n - 1001], **o)
            self.call('wait', text='Refund issued', **o)
            self.call('tab', action='close', name='t', agent='rows', task=f'refund order {n}')
        a.events.clear()
        try:
            self.call('do', intent='refund order 1003', agent='rows2')
        except Failed:
            pass
        self.assertEqual(self.refunds(), ['1003'])  # the row that names 1003: never 1002 again
        a.events.clear()
        try:
            self.call('do', intent='refund order 1009', agent='rows2')  # not on the page: nothing to refund
        except Failed:
            pass
        self.assertEqual(self.refunds(), [])

    def test_03_a_recipe_by_name_without_its_values_doesnt_replay_old_ones(self):
        name = self.teach_refund(self.a.base)
        self.a.events.clear()
        for command, args in (('do', {'intent': name}), ('recipe', {'action': 'check', 'name': name})):
            try:
                self.call(command, **args)
            except Failed:
                pass
        self.assertEqual(self.refunds(), [])
        self.call('do', intent=name, vars=json.dumps({'order': '2010'}))
        self.assertEqual(self.refunds(), ['2010'])

    def test_04_two_callers_at_once_each_get_their_own_replay(self):
        self.teach_refund(self.a.base)
        before = {l.split('\t')[0].strip('* ') for l in self.call('tabs')['text'].splitlines()}
        self.a.events.clear()
        self.a.delay = 0.3
        out = {}

        def go(n, agent):
            try:
                out[n] = mm.Run(self.client()).call('do', intent=f'refund order {n}', agent=agent)
            except Failed as e:
                out[n] = e
        threads = [threading.Thread(target=go, args=(3001, 'A')), threading.Thread(target=go, args=(3002, 'B'))]
        [t.start() for t in threads]
        [t.join(60) for t in threads]
        self.assertEqual(sorted(self.refunds()), ['3001', '3002'], out)
        for n in (3001, 3002):
            self.assertIsInstance(out[n], dict, out[n])
            self.assertEqual(out[n].get('vars'), {'order': str(n)})
        after = {l.split('\t')[0].strip('* ') for l in self.call('tabs')['text'].splitlines()}
        # one ran in the recipe's own tab (kept for the next replay); the other, at the same time, in its own, closed afterwards
        self.assertEqual({t for t in after - before if t.startswith('do-')}, {'do-refund-order'} - before)

    def test_05_wording_that_isnt_the_task_never_runs_it(self):
        self.teach_refund(self.a.base)
        for ask in ('undo refund order 5003', 'do not refund order 5004', 'refund status order 5005'):
            self.a.events.clear()
            try:
                done = self.call('do', intent=ask, agent='y')
                self.assertFalse(done.get('learned', True), (ask, done))
            except Failed:
                pass
            self.assertEqual(self.refunds(), [], ask)

    def held_after(self, interrupt, before=lambda: None):
        name = self.teach_refund(self.a.base, (7001, 7002))
        before()
        self.a.events.clear()
        self.a.delay = 4

        def bg():
            try:
                mm.Run(self.client()).call('do', intent='refund order 7003', agent='q')
            except Exception:
                pass
        t = threading.Thread(target=bg)
        t.start()
        deadline = time.time() + 20
        while not self.refunds() and time.time() < deadline:
            time.sleep(0.05)
        interrupt()
        t.join(10)
        self.a.delay = 0
        time.sleep(1)
        self.umbra.disconnect()
        self.umbra.cli('open', url=self.a.base + '/order?n=1')
        error = self.fails('do', intent='refund order 7003', agent='q')
        self.assertIn('uncertain', str(error))
        self.assertEqual(self.refunds(), ['7003'])
        self.call('recipe', action='forget', name=name)

    def test_06_a_stop_mid_side_effect_holds_the_recipe(self):
        self.held_after(lambda: subprocess.run([BINARY, 'stop'], env=self.umbra.env, capture_output=True))

    def test_06b_a_kill_mid_side_effect_holds_the_recipe(self):
        pid = []
        self.held_after(lambda: os.kill(pid[0], signal.SIGKILL), before=lambda: pid.append(int(self.call('status')['pid'])))

    def test_journal_must_be_writable_before_dispatch(self):
        self.teach_refund(self.a.base)
        self.a.events.clear()
        pid = self.call('status')['pid']
        obstruction = SUPPORT / f'recipes-{self.umbra.profile}.json.{pid}.tmp'
        obstruction.mkdir()
        try:
            exc = self.fails('do', intent='refund order 7201', agent='write-test')
        finally:
            obstruction.rmdir()
        self.assertIn('journal', str(exc))
        self.assertEqual(self.refunds(), [])

    def test_a_successful_replay_cannot_clear_another_runs_hold(self):
        name = self.teach_refund(self.a.base)
        self.assertIn(name, self.names())
        self.a.events.clear()
        self.a.delay = 2
        results = {}

        def replay(order):
            client = self.client()
            try:
                results[order] = mm.Run(client).call('do', intent=f'refund order {order}', agent=f'ag{order}', request=f'r{order}')
            except Failed as error:
                results[order] = error
            finally:
                client.disconnect()

        running = [threading.Thread(target=replay, args=(order,)) for order in (7301, 7302)]
        for worker in running:
            worker.start()
        try:
            until = time.monotonic() + 10
            while len(self.refunds()) < 2 and time.monotonic() < until:
                time.sleep(0.02)
            self.assertCountEqual(self.refunds(), ['7301', '7302'], results)
            self.call('cancel', id='r7301', agent='ag7301')
        finally:
            for worker in running:
                worker.join(20)
        self.assertIsInstance(results[7302], dict)
        error = self.fails('do', intent='refund order 7301', agent='hold-test')
        self.assertIn('uncertain', str(error))
        self.assertCountEqual(self.refunds(), ['7301', '7302'])

    def test_restart_keeps_every_interrupted_effect(self):
        name = self.teach_refund(self.a.base)
        self.a.events.clear()
        self.a.delay = 3
        pid = int(self.call('status')['pid'])

        def replay(order):
            client = self.client()
            try:
                mm.Run(client).call('do', intent=f'refund order {order}', agent=f'ag{order}')
            except (Failed, OSError, ValueError):
                pass
            finally:
                client.disconnect()

        running = []
        try:
            for order in (7351, 7352):
                worker = threading.Thread(target=replay, args=(order,))
                worker.start()
                running.append(worker)
                until = time.monotonic() + 2
                while str(order) not in self.refunds() and time.monotonic() < until:
                    time.sleep(0.02)
                self.assertIn(str(order), self.refunds())
            os.kill(pid, signal.SIGKILL)
        finally:
            for worker in running:
                worker.join(20)
        self.umbra.disconnect()
        self.umbra.cli('open', url=self.a.base + '/order?n=1')
        self.assertIn('uncertain', str(self.fails('do', intent='refund order 7351')))
        self.call('do', intent='refund order 7351', resolved='done')
        self.assertIn('uncertain', str(self.fails('do', intent='refund order 7352')))
        self.assertEqual(self.call('recipe', action='show', name=name)['uncertain']['vars'], {'order': '7352'})
        self.assertCountEqual(self.refunds(), ['7351', '7352'])

    def test_two_replays_cannot_share_an_explicit_tab(self):
        self.teach_refund(self.a.base)
        self.a.events.clear()
        self.a.delay = 2
        results = []

        def replay():
            client = self.client()
            try:
                results.append(mm.Run(client).call('do', intent='refund order 7361', tab='shared', agent='ag7361'))
            except Failed as error:
                results.append(error)
            finally:
                client.disconnect()

        worker = threading.Thread(target=replay)
        worker.start()
        try:
            until = time.monotonic() + 10
            while not self.refunds() and time.monotonic() < until:
                time.sleep(0.02)
            self.assertEqual(self.refunds(), ['7361'], results)
            error = self.fails('do', intent='refund order 7362', tab='shared', agent='ag7362')
            self.assertIn('reserved', str(error))
        finally:
            worker.join(20)
        self.assertIsInstance(results[0], dict)
        self.assertEqual(self.refunds(), ['7361'])

    def test_matching_does_not_swap_numeric_and_quoted_values(self):
        for order, note in [(7401, 'alpha'), (7402, 'beta')]:
            self.once(f'move item {order} to "{note}"', [
                ('open', {'url': self.a.base + f'/note?item={order}'}),
                ('fill', {'target': 'input', 'value': note}),
            ])
        first = self.call('do', intent='move item 7403 to "gamma"')
        self.assertEqual(first.get('vars'), {'item': '7403', 'to': 'gamma'})
        second = self.call('do', intent='move item "delta" to 7404')
        self.assertEqual(second.get('vars'), {'item': 'delta', 'to': '7404'})

    def test_credential_query_and_verification_code_are_not_saved(self):
        self.once('open the login link', [('open', {'url': self.a.base + '/note?access_token=' + KEY})])
        self.once('enter the verification code', [('open', {'url': self.a.base + '/code'}),
                                                    ('fill', {'target': 'input', 'value': SECRET})])
        self.assertNotIn(KEY, self.files())
        self.assertNotIn(SECRET, self.files())

    def test_confirmation_on_another_origin_does_not_clear_the_hold(self):
        self.teach_refund(self.a.base)
        self.a.events.clear()
        self.a.redirect_refund = self.b.base
        error = self.fails('do', intent='refund order 7501')
        self.assertIn('uncertain', str(error))
        self.assertEqual(self.refunds(), ['7501'])

        self.a.redirect_refund = None
        self.call('open', url=self.a.base + '/order?n=7502', tab='other-order')
        error = self.fails('do', intent='refund order 7501', tab='other-order', resolved='again')
        self.assertIn('/order?n=7501', str(error))
        self.assertEqual(self.refunds(), ['7501'])

    def test_url_slots_keep_delimiters_inside_the_requested_value(self):
        for company in ('company1', 'company2'):
            self.once(f'open company "{company}"', [('open', {'url': self.a.base + f'/note?company={company}'})])
        result = self.call('do', intent='open company "A&B"')
        self.assertEqual(result.get('vars'), {'company': 'A&B'})
        self.assertEqual(self.a.requests('/note')[-1].query, {'company': 'A&B'})

    def test_hash_routes_survive_learning_and_binding(self):
        for order in (7391, 7392):
            self.once(f'open order {order}', [('open', {'url': self.a.base + f'/note#/order/{order}'})])
        error = self.fails('do', intent='open order 7393', vars=json.dumps({'unused': 'different'}))
        self.assertIn('no variables named unused', str(error))
        result = self.call('do', intent='open order 7393')
        self.assertTrue(result['url'].endswith('/note#/order/7393'), result)

    def test_default_tab_name_does_not_overwrite_a_callers_tab(self):
        name = self.teach_refund(self.a.base)
        tab = 'do-' + name
        if any(item['tab'] == tab for item in self.call('tabs')['tabs']):
            self.call('tab', action='close', name=tab)
        self.call('open', url=self.a.base + '/note', tab=tab)
        self.call('fill', target='input', value='untouched', tab=tab)
        result = self.call('do', intent='refund order 7601')
        self.assertNotEqual(result['tab'], tab)
        self.assertEqual(self.call('get', target='input', tab=tab)['value'], 'untouched')
        self.call('tab', action='close', name=tab)

    def test_07_a_run_with_a_step_umbra_doesnt_watch_isnt_learned(self):
        f = Path(self.agents) / 'x.txt'
        f.write_text('hello')
        for _ in range(2):
            self.once('send file', [('open', {'url': self.a.base + '/up'}), ('upload', {'target': 'input[type=file]', 'files': [str(f)]}),
                                    ('click', {'target': 'text=Send'}), ('wait', {'text': 'Sent'})])
        self.assertEqual(self.names(), [])

    def test_08_a_task_across_two_sites_replays_on_each(self):
        a, b = self.a, self.b
        for _ in range(2):
            self.once('two sites', [('open', {'url': f'{a.base}/order?n=5'}), ('open', {'url': f'{b.base}/order?n=6'}),
                                    ('click', {'target': 'text=Refund order'}), ('wait', {'text': 'issued'})])
        a.events.clear()
        b.events.clear()
        try:
            self.call('do', intent='two sites', agent='z')
        except Failed:
            pass
        self.assertEqual(self.refunds(a), [])
        self.assertEqual(self.refunds(b), ['6'])

    def test_09_no_page_text_is_written_to_disk(self):
        for _ in range(2):
            o = {'tab': 't', 'agent': 'k', 'task': 'copy the api key'}
            self.call('open', url=self.a.base + '/keys', **o)
            self.call('click', target='text=Reveal secret key', **o)
            self.call('wait', js='document.body.innerText.includes("sk_live")', **o)
            time.sleep(0.6)  # what the click showed is looked at a moment later
            self.call('tab', action='close', name='t', agent='k', task='copy the api key')
        self.assertNotIn(KEY, self.files())
        self.assertNotIn('Refund issued', self.files())

    def test_10_a_click_nothing_confirms_isnt_learned(self):
        for _ in range(2):
            self.once('archive', [('open', {'url': self.a.base + '/silent'}), ('click', {'target': 'text=Archive'})])
        self.assertEqual(self.names(), [])

    def test_11_a_typed_value_in_the_focused_field_is_checked(self):
        for _ in range(2):
            self.once('write a note', [('open', {'url': self.a.base + '/note'}), ('click', {'target': 'input[name=note]'}),
                                       ('type', {'text': 'hello'})])
        self.assertEqual(self.names(), ['write-a-note'])
        done = self.call('do', intent='write a note', tab='n')
        self.assertEqual(self.call('get', target='input[name=note]', tab='n')['value'], 'hello')
        self.assertNotIn('handback', done)
        self.call('tab', action='close', name='n')

    def test_12_runs_are_bounded(self):
        many = [('open', {'url': self.a.base + '/many'})] + [('click', {'target': f'text=Step {i}'}) for i in range(85)]
        for _ in range(2):
            self.once('many steps', many)
        long = 'x' * 1500
        for _ in range(2):
            self.once('long note', [('open', {'url': self.a.base + '/note'}), ('fill', {'target': 'input[name=note]', 'value': long})])
        self.assertEqual(self.names(), [])
        self.assertNotIn(long, self.files())

    def test_13_files_stay_owner_only(self):
        self.teach_refund(self.a.base)
        for name in ('recipes', 'learning'):
            self.assertEqual(os.stat(SUPPORT / f'{name}-{self.umbra.profile}.json').st_mode & 0o777, 0o600, name)


class PausedRuns(Base):
    quiet = 1

    def test_a_run_split_by_a_pause_isnt_learned(self):
        a = self.a
        for n in (8001, 8002):
            o = {'tab': 't', 'agent': 'slow', 'task': f'refund order {n}'}
            self.call('open', url=f'{a.base}/order?n={n}', **o)
            time.sleep(2.5)  # longer than the quiet bound: this run is over, and spoiled
            self.call('click', target='text=Refund order', **o)
            self.call('wait', text='issued', **o)
            self.call('tab', action='close', name='t', **{k: v for k, v in o.items() if k != 'tab'})
        self.assertEqual(self.names(), [])


class LearningSpeed(Base):
    def test_learning_doesnt_slow_agent_actions(self):
        rows = ''.join(f'<div><span>Row {i} lorem ipsum dolor</span> <button onclick="this.textContent=\'ok\'">Act {i}</button>'
                       f' <a href="#r{i}">link {i}</a></div>' for i in range(3000))
        self.a.page('/big', page(rows))

        def bench():
            self.call('open', url=self.a.base + '/big', tab='p', agent='perf')
            ts = []
            for i in range(30):
                t = time.perf_counter()
                self.call('click', target=f'text=Act {i}', tab='p', agent='perf')
                ts.append((time.perf_counter() - t) * 1000)
            self.call('tab', action='close', name='p', agent='perf')
            return statistics.median(ts[5:])
        # Rounds in ABBA order and medians across them: a CI runner drifts slower as a run goes on,
        # and its first round is often the fastest, so one round per arm compared by min was a coin flip.
        times = {'off': [], 'on': []}
        for arm in ['off', 'on', 'on', 'off', 'off', 'on']:
            self.call('recipe', action='learning', name=arm)
            times[arm].append(bench())
        off, on = times['off'], times['on']
        print(f'\nclick p50 learning off {off} ms, on {on} ms', file=sys.stderr)
        self.assertLessEqual(statistics.median(on), statistics.median(off) * 1.10 + 2, (off, on))


if __name__ == '__main__':
    os.environ['UMBRA_EXPERIMENTAL_LEARNING'] = '1'
    unittest.main(verbosity=2)
