"""Compiled writes: `compile start` records a tab, `compile stop NAME` turns what
it saw into a program of the site's own requests, and `run SITE NAME` repeats them without the page.
Against the fixture shop of bench/compile/site.py, whose server refuses any write whose protection
(CSRF token, double-submit cookie, persisted query, signature, nonce, wizard chain) is not satisfied.

    python3 tests/test_compile.py [-v] [CaptureTests.test_name ...]
"""
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

import test_umbra as base
from server import CANARY, Server

BENCH = Path(__file__).resolve().parents[1] / 'bench/compile'
sys.path.insert(0, str(BENCH))
from errands import ERRANDS, RERUN

# For each errand: field -> binding kind the compiler must find, by the field paths `compile stop`
# reports (body.KEY.KEY, header.NAME, query.NAME). Every errand's writes must compile.
KINDS = {
    'p1': {'body.authenticity_token': 'from', 'body.display_name': 'param'},
    'p2': {'header.X-CSRF': 'cookie', 'body.theme': 'param'},
    'p3': {'body.extensions.persistedQuery.sha256Hash': 'const', 'body.variables.sku': 'param', 'body.variables.qty': 'param'},
    'p4': {'header.X-Sig': 'sign', 'header.X-Ts': 'now', 'body.to': 'param', 'body.amount': 'param'},
    'p5': {'body.nonce': 'from', 'body.choice': 'param'},
    'p6': {'body.wizard': 'from', 'body.email': 'param', 'body.plan': 'param'},
    'e1': {'body.order_id': 'from', 'body.authenticity_token': 'from', 'body.wizard': 'from', 'body.competitor_url': 'param',
           'body.competitor_price': 'param', 'query.number': 'param', 'query.email': 'param'},
}
PARAMS = {name: sorted(values) for name, (values, _) in RERUN.items()}


class Shop:
    def __init__(self):
        self.proc = subprocess.Popen([sys.executable, str(BENCH / 'site.py')], stdout=subprocess.PIPE, text=True,
                                     env={**os.environ, 'COMPILE_DELAY_MS': '5'})
        self.base = self.proc.stdout.readline().strip()

    def get(self, path, method='GET'):
        return json.loads(urllib.request.urlopen(urllib.request.Request(self.base + path, method=method)).read())

    def close(self):
        self.proc.kill()
        self.proc.wait()


class CompileCase(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.shop = Shop()

    @classmethod
    def tearDownClass(cls):
        cls.shop.close()

    def tearDown(self):
        self.umbra('stop')

    def ok(self, *args):
        r = self.umbra(*args)
        self.assertExit(r, 0)
        return r

    def data(self, *args, code=0):
        r = self.umbra(*args, '--json')
        self.assertExit(r, code)
        self.assertNoSecrets(r.text + r.err)
        return json.loads(r.text) if code == 0 else r

    def assertNoSecrets(self, text):
        self.assertNotIn(CANARY, text, 'a cookie value')
        for secret in self.shop.get('/__secrets'):
            self.assertNotIn(secret, text, 'a token, nonce or key the site issued')

    def record(self, name):
        """Signs in, then records the errand once in tab w and compiles it as NAME."""
        self.ok('open', self.shop.base + '/login', '--tab', 'w')
        self.data('compile', 'start', 'shop', '--tab', 'w')
        ERRANDS[name](lambda *a: self.ok(*a, '--tab', 'w'), self.shop.base)
        deadline = time.monotonic() + 10
        while not self.shop.get('/__ledger') and time.monotonic() < deadline:
            time.sleep(0.05)
        return self.data('compile', 'stop', name, '--tab', 'w')

    def programs_file(self):
        return Path(base.LOCKS) / f'programs-{self.profile}.json'

    def quick_replay(self):
        """The daemon this test starts runs a replayed step's 10 s look for its target at a fifth (UMBRA_TIME_SCALE)."""
        os.environ['UMBRA_TIME_SCALE'] = '0.2'
        self.addCleanup(os.environ.pop, 'UMBRA_TIME_SCALE')


class CaptureTests(CompileCase):
    def setUp(self):
        super().setUp()
        self.shop.get('/__reset', 'POST')

    def check(self, name):
        got = self.record(name)
        self.assertTrue(got['ok'], got)
        self.assertEqual((got['site'], got['name']), ('shop', name))
        self.assertEqual(sorted(p['name'] for p in got['params']), PARAMS[name])
        fields = {}
        lower = lambda f: f.lower() if f.startswith('header.') else f  # fetch's Headers lowercases names
        for step in got['steps']:
            self.assertIn(step['kind'], ('source', 'write'))
            fields.update({lower(f): kind for f, kind in step['fields'].items()})
        for field, kind in KINDS[name].items():
            self.assertEqual(fields.get(lower(field)), kind, f'{field} in {json.dumps(got["steps"], indent=1)}')
        self.assertTrue(any(s['kind'] == 'write' for s in got['steps']))
        stored = self.programs_file().read_text()
        self.assertNoSecrets(stored)
        self.assertEqual(oct(self.programs_file().stat().st_mode & 0o777), '0o600')
        listed = self.data('programs', 'shop')
        self.assertIn(name, [p['name'] for p in listed['programs']])

    def test_p1_csrf_hidden_input(self):
        self.check('p1')

    def test_script_outline_does_not_add_a_second_read_to_the_replay(self):
        self.ok('open', self.shop.base + '/login', '--tab', 'w')
        self.data('compile', 'start', 'shop', '--tab', 'w')
        ERRANDS['p1'](lambda *a: self.ok(*a, '--tab', 'w'), self.shop.base)
        result = self.ok('script', 'await umbra.observe()', '--tab', 'w')
        self.assertIn('Saved', result.text)
        self.data('compile', 'stop', 'p1', '--tab', 'w')
        replay = json.loads(self.programs_file().read_text())['shop']['p1']['replay']
        self.assertEqual([step['command'] for step in replay], ['open', 'fill', 'click', 'wait', 'observe'])

    def test_p2_double_submit_cookie(self):
        self.check('p2')

    def test_p3_persisted_query(self):
        self.check('p3')

    def test_p4_signature(self):
        self.check('p4')

    def test_p5_nonce(self):
        self.check('p5')

    def test_p6_wizard(self):
        self.check('p6')

    def test_e1_errand(self):
        got = self.record('e1')
        self.assertTrue(got['ok'], got)
        self.assertEqual([s['path'] for s in got['steps']],
                         ['/api/orders', '/claim', '/api/claim/start', '/api/claim/details', '/api/claim/submit'])

    def test_stop_without_start(self):
        self.ok('open', self.shop.base + '/login', '--tab', 'w')
        r = self.data('compile', 'stop', 'nothing', '--tab', 'w', code=64)
        self.assertSays(r, 'compile start')

    def test_nothing_written(self):
        self.ok('open', self.shop.base + '/login', '--tab', 'w')
        self.data('compile', 'start', 'shop', '--tab', 'w')
        self.ok('open', self.shop.base + '/policy', '--tab', 'w')
        r = self.data('compile', 'stop', 'idle', '--tab', 'w', code=4)
        self.assertSays(r, 'no write')

    def test_forget(self):
        self.record('p5')
        self.data('programs', 'shop', '--forget')
        self.assertEqual(self.data('programs')['programs'], [])


SOURCE_ONLY = {'e1': {'number', 'email'}}  # params only the order lookup (a GET) takes


class RunTests(CompileCase):
    def run_program(self, name, rotate=False):
        self.shop.get('/__reset', 'POST')
        self.record(name)
        values, expected = RERUN[name]
        self.shop.get('/__reset', 'POST')
        dry = self.data('run', 'shop', name, '--params', json.dumps(values))
        self.assertFalse(dry['sent'])
        self.assertEqual(self.shop.get('/__ledger'), [], 'a dry run wrote')
        self.assertEqual([e for e in self.shop.get('/__log') if e['method'] != 'GET'], [], 'a dry run sent a write')
        writes = [s for s in dry['steps'] if s['kind'] == 'write']
        self.assertTrue(writes)
        for key in set(values) - SOURCE_ONLY.get(name, set()):  # every param a write takes shows, with its value
            if any(f'param {key} ' in str(v) for s in writes for v in s['fields'].values()):
                continue
            self.fail(f'the dry run does not show param {key}: {json.dumps(writes)}')
        self.umbra('stop')  # a new daemon, a new tab: nothing from the recording is left but the program
        if rotate:
            self.shop.get('/__rotate', 'POST')
        self.shop.get('/__reset', 'POST')
        t = time.monotonic()
        done = self.data('run', 'shop', name, '--params', json.dumps(values), '--commit')
        elapsed = time.monotonic() - t
        self.assertTrue(done['sent'])
        self.assertEqual(self.shop.get('/__ledger'), [expected])
        pages = [e['path'] for e in self.shop.get('/__log') if e['nav'] and e['path'] != '/robots.txt']
        self.assertEqual(pages, [], 'the run loaded an app page')
        return done, elapsed

    def test_p1(self):
        self.run_program('p1')

    def test_p2(self):
        self.run_program('p2')

    def test_p3(self):
        self.run_program('p3')

    def test_p4_after_key_rotation(self):
        self.run_program('p4', rotate=True)

    def test_p5(self):
        self.run_program('p5')

    def test_p6(self):
        self.run_program('p6')

    def test_e1(self):
        done, _ = self.run_program('e1')
        self.assertIn('claim_id', json.dumps(done['result']))

    def test_replay_prefers_order_json_to_a_later_page_substring(self):
        srv = Server()
        self.addCleanup(srv.close)
        srv.page('/robots.txt', 'User-agent: *', ctype='text/plain')
        order = {'id': 7311, 'sku': 'AW-01'}

        @srv.route('/api/order')
        def lookup(h):
            h.reply(200, json.dumps(order), 'application/json', [('Cache-Control', 'no-store')])

        srv.page('/lookup', """<a hidden>Claim</a><script>
            fetch('/api/order').then(r => r.json()).then(order => {
                const link = document.querySelector('a');
                link.href = '/claim?' + new URLSearchParams(order);
                link.hidden = false;
            });
        </script>""")
        # The trace happens to contain the recorded order id. Only the lookup has the SKU.
        srv.page('/claim', """<button data-trace="x7311y">Submit</button><script>
            document.querySelector('button').onclick = async () => {
                const q = new URLSearchParams(location.search);
                const body = JSON.stringify({order_id: Number(q.get('id')), sku: q.get('sku')});
                await fetch('/api/claim', {method: 'POST', headers: {'Content-Type': 'application/json'}, body});
                document.body.textContent = 'Submitted';
            };
        </script>""", headers=[('Cache-Control', 'no-store')])
        srv.page('/api/claim', '{"ok":true}', ctype='application/json')

        self.ok('open', srv.url('/robots.txt'), '--tab', 'w')
        self.data('compile', 'start', 'shop', '--tab', 'w')
        self.ok('open', srv.url('/lookup'), '--tab', 'w')
        self.ok('click', 'text=Claim', '--tab', 'w')
        self.ok('click', 'text=Submit', '--tab', 'w')
        self.ok('wait', '--text', 'Submitted', '--tab', 'w')
        self.data('compile', 'stop', 'claim', '--tab', 'w')
        self.assertEqual([json.loads(r.body) for r in srv.requests('/api/claim')], [{'order_id': 7311, 'sku': 'AW-01'}])

        order.update(id=8242, sku='AW-02')
        srv.log.clear()
        self.data('run', 'shop', 'claim', '--commit')
        self.assertEqual([(r.method, r.path, json.loads(r.body) if r.body else None)
                          for r in srv.requests() if r.path != '/robots.txt'],
                         [('GET', '/api/order', None), ('POST', '/api/claim', {'order_id': 8242, 'sku': 'AW-02'})])

        # A click that never pressed must not deny the order the same script sent.
        srv.page('/off', '<button disabled>Later</button>')
        self.ok('open', srv.url('/off'), '--tab', 'w')
        srv.log.clear()
        body = """await umbra.run('shop', 'claim', {commit: true});
await umbra.click('text=Later', {tab: 'w', timeout: .5})"""
        error = json.loads(self.data('script', body, code=2).err)['error']
        self.assertEqual(len(srv.requests('/api/claim')), 1)
        self.assertNotIn('No click sent', error['hint'] + error['message'])
        self.assertIn('This step sent no click', error['hint'])
        self.assertIn('check the page before repeating', error['hint'])

    def test_a_plain_text_body_is_sent_as_the_page_sent_it(self):
        srv = Server()
        self.addCleanup(srv.close)
        srv.page('/robots.txt', 'User-agent: *', ctype='text/plain')
        srv.page('/lamp', """<button>Like</button><script>
            document.querySelector('button').onclick = async () => {
                await fetch('/like', {method: 'POST', headers: {'Content-Type': 'application/x-www-form-urlencoded'},
                                      body: 'item=lamp&qty=red'});
                document.body.textContent = 'Liked';
            };
        </script>""")
        srv.page('/like', '{"ok":true}', ctype='application/json')
        self.ok('open', srv.url('/robots.txt'), '--tab', 'w')
        self.data('compile', 'start', 'shop', '--tab', 'w')
        self.ok('open', srv.url('/lamp'), '--tab', 'w')
        self.ok('click', 'text=Like', '--tab', 'w')
        self.ok('wait', '--text', 'Liked', '--tab', 'w')
        self.data('compile', 'stop', 'like', '--tab', 'w')
        self.data('run', 'shop', 'like', '--commit')
        recorded, replayed = srv.requests('/like')
        self.assertEqual(replayed.body, recorded.body)

    def test_missing_param(self):
        self.record('p5')
        r = self.data('run', 'shop', 'p5', '--params', '{}', code=64)
        self.assertSays(r, 'choice')

    def test_unknown_param(self):
        """A param the program does not take was a constant when recorded: naming it must not pass silently."""
        self.record('p5')
        r = self.data('run', 'shop', 'p5', '--params', json.dumps({'choice': 'x', 'quantity': 3}), '--commit', code=64)
        self.assertSays(r, 'quantity')

    def test_guard_stops_the_run(self):
        """A step answered differently than at capture (the order lookup now 404s) stops the run there:
        no write after it is sent."""
        self.quick_replay()
        self.shop.get('/__reset', 'POST')
        self.record('e1')
        self.shop.get('/__reset', 'POST')
        values, _ = RERUN['e1']
        r = self.data('run', 'shop', 'e1', '--params', json.dumps({**values, 'email': 'someone@else.com'}), '--commit', code=4)
        self.assertSays(r, '404')
        self.assertEqual(self.shop.get('/__ledger'), [])
        self.assertEqual([e for e in self.shop.get('/__log') if e['method'] == 'POST'], [])

    def test_a_run_that_wrote_is_never_sent_again(self):
        """A step fails after an earlier write was accepted: the run stops with exit 4, and neither a
        retry nor a heal sends that write a second time."""
        self.shop.get('/__reset', 'POST')
        self.record('e1')
        self.shop.get('/__reset', 'POST')
        self.shop.get('/__break?path=/api/claim/details', 'POST')
        values, _ = RERUN['e1']
        r = self.data('run', 'shop', 'e1', '--params', json.dumps(values), '--commit', code=4)
        self.assertSays(r, 'details')
        starts = [e for e in self.shop.get('/__log') if e['method'] == 'POST' and e['path'] == '/api/claim/start']
        self.assertEqual(len(starts), 1, 'the accepted write was sent again')
        self.assertEqual(self.shop.get('/__ledger'), [])

    def test_unknown(self):
        self.assertSays(self.data('run', 'shop', 'nope', code=64), 'nope')


class HealTests(CompileCase):
    """Deopt: the site redeploys and P1's hidden token is renamed while its
    page looks the same. A --commit run that fails before any write is sent replays the browser commands
    it was recorded from, with the new params, in a tab of its own; that replay is recorded and compiled
    again, so the next run is compiled and fast."""

    def setUp(self):
        super().setUp()
        self.shop.get('/__evolve?to=0', 'POST')
        self.shop.get('/__reset', 'POST')

    def tearDown(self):
        self.shop.get('/__evolve?to=0', 'POST')
        super().tearDown()

    def writes(self):
        return [e for e in self.shop.get('/__log') if e['method'] != 'GET']

    def recorded_then_redeployed(self, name):
        self.record(name)
        self.umbra('stop')
        self.shop.get('/__evolve?to=1', 'POST')
        self.shop.get('/__reset', 'POST')
        return RERUN[name]

    def test_only_the_owner_can_interrupt_a_repair_step(self):
        values, _ = self.recorded_then_redeployed('p1')
        # Pause after open. The replay must leave the caller's selected tab alone.
        programs = json.loads(self.programs_file().read_text())
        programs['shop']['p1']['replay'].insert(1, {'command': 'wait', 'args': {'ms': 15000}})
        self.programs_file().write_text(json.dumps(programs))
        self.ok('tab', 'new', 'draft')
        self.ok('tab', 'new', 'other')
        self.ok('tab', 'select', 'draft')

        def current():
            return [t['tab'] for t in self.data('tabs')['tabs'] if t['current']]

        owner = ('--agent', 'reader', '--task', 'repair')
        run = base.spawn('run', 'shop', 'p1', '--params', json.dumps(values), '--commit',
                         '--request', 'repair-order', *owner, '--timeout', '18', profile=self.profile)
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                steps = [j for j in self.data('tasks')['pending']
                         if j['command'] == 'wait' and (j['tab'] or '').startswith('heal-')]
                if steps:
                    break
                time.sleep(0.05)
            step, = steps
            during = current()
            listen = self.umbra('events', step['tab'])
            cancel = self.umbra('cancel', step['request'])
        finally:
            stop = self.umbra('cancel', 'repair-order', *owner)
            run.communicate(timeout=21)
        self.assertEqual((step['agent'], step['task']), ('reader', 'repair'))
        self.assertEqual(during, ['draft'])
        self.assertEqual(current(), ['draft'])
        self.assertExit(listen, 1)
        self.assertSays(listen, 'temporary')
        self.assertExit(cancel, 64)
        self.assertExit(stop, 0)
        self.assertEqual(run.returncode, 2)
        self.assertNotIn(step['request'], [job['request'] for job in self.data('tasks')['pending']])
        self.assertFalse(any(t['tab'].startswith(('run-', 'heal-')) for t in self.data('tabs')['tabs']))
        self.assertFalse(self.writes())

    def test_a_repair_can_run_with_one_active_slot(self):
        values, expected = self.recorded_then_redeployed('p1')
        with patch.dict(os.environ, {'UMBRA_ACTIVE': '1'}):
            healed = self.data('run', 'shop', 'p1', '--params', json.dumps(values), '--commit', '--timeout', '12')
        self.assertTrue(healed['healed'])
        self.assertEqual(self.shop.get('/__ledger'), [expected])
        self.assertFalse(any(t['tab'].startswith(('run-', 'heal-')) for t in self.data('tabs')['tabs']))

    def repair_wait(self, cancel):
        from threading import Event

        values, _ = self.recorded_then_redeployed('p1')
        server = Server()
        self.addCleanup(server.close)
        release = Event()
        server.page('/basket', '<title>Basket</title>')
        server.page('/done', '{"saved":true}', ctype='application/json')

        @server.route('/hold')
        def hold(h):
            release.wait(10)
            h.reply(200, '{"done":true}', 'application/json')

        script = """
        await (await fetch('/done', {method:'POST', body:'first'})).json();
        fetch('/hold', {method:'POST', body:'second'}).catch(() => {});
        return true;
        """
        programs = json.loads(self.programs_file().read_text())
        programs['shop']['p1']['replay'] = [
            {'command': 'open', 'args': {'url': server.url('/basket')}},
            {'command': 'eval', 'args': {'script': script}},
        ]
        self.programs_file().write_text(json.dumps(programs))
        before = self.programs_file().read_bytes()
        owner = ('--agent', 'reader', '--task', 'repair')
        run = base.spawn('run', 'shop', 'p1', '--params', json.dumps(values), '--commit',
                         '--request', 'repair-order', *owner, '--timeout', '28', profile=self.profile)
        try:
            server.wait_for('/hold', timeout=8)
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                tasks = self.data('tasks')
                if any(j['command'] == 'eval' and (j['tab'] or '').startswith('heal-')
                       and j['state'] == 'completed' and 'errorCode' not in j for j in tasks['history']):
                    break
                time.sleep(.05)
            else:
                self.fail('repair did not start waiting for the response')
            self.assertTrue(any(j['request'] == 'repair-order' for j in tasks['pending']))
            if cancel:
                self.ok('cancel', 'repair-order', *owner)
        finally:
            release.set()
            run.communicate(timeout=31)
        self.assertEqual(run.returncode, 2 if cancel else 0)
        if cancel:
            # Wait through the 15 second window for compiling an unanswered write.
            until = time.monotonic() + 16
            while time.monotonic() < until and self.programs_file().read_bytes() == before:
                time.sleep(.1)
        changed = self.programs_file().read_bytes() != before
        self.assertEqual(len(server.requests('/done')), 1)
        self.assertEqual(len(server.requests('/hold')), 1)
        self.assertEqual(changed, not cancel)

    def test_a_cancelled_repair_cannot_replace_the_saved_program(self):
        self.repair_wait(True)

    def test_a_completed_repair_saves_the_updated_program(self):
        self.repair_wait(False)

    def test_a_repair_cannot_parametrize_a_tab_command(self):
        self.recorded_then_redeployed('p1')
        # A recorded field value of "select" can also stand for the tab action.
        programs = json.loads(self.programs_file().read_text())
        programs['shop']['p1']['replay'].insert(1, {
            'command': 'tab', 'args': {'action': {'param': 'display_name'}, 'name': 'draft'}})
        self.programs_file().write_text(json.dumps(programs))
        self.ok('tab', 'new', 'draft')
        self.ok('eval', 'window.saved = 42')
        values = {'display_name': 'close'}
        result = self.data('run', 'shop', 'p1', '--params', json.dumps(values), '--commit')
        self.assertTrue(result['healed'])
        self.assertEqual(self.shop.get('/__ledger'), [{'kind': 'p1', **values}])
        self.assertEqual(self.data('eval', 'return window.saved', '--tab', 'draft')['value'], 42)

    def test_a_repair_cleans_up_its_receipt_popup(self):
        values, expected = self.recorded_then_redeployed('p1')
        receipts = Server()
        self.addCleanup(receipts.close)
        receipts.page('/preview', '<title>Preview</title>')
        programs = json.loads(self.programs_file().read_text())
        script = f"""
        const preview = document.createElement('button');
        preview.id = 'preview';
        preview.onclick = () => window.open('{receipts.url("/preview")}');
        document.body.prepend(preview);
        """
        programs['shop']['p1']['replay'][1:1] = [
            {'command': 'eval', 'args': {'script': script}},
            {'command': 'click', 'args': {'target': '#preview'}}]
        self.programs_file().write_text(json.dumps(programs))
        self.ok('tab', 'new', 'draft')
        result = self.data('run', 'shop', 'p1', '--params', json.dumps(values), '--commit')
        self.assertTrue(result['healed'])
        self.assertEqual(self.shop.get('/__ledger'), [expected])
        self.assertEqual(len(receipts.requests('/preview')), 1)
        self.assertEqual([t['tab'] for t in self.data('tabs')['tabs']], ['draft'])

    def test_a_repair_does_not_need_the_tab_that_recorded_it(self):
        values, expected = self.recorded_then_redeployed('p1')
        # Older recordings can contain a tab selection by name.
        programs = json.loads(self.programs_file().read_text())
        programs['shop']['p1']['replay'].insert(0, {'command': 'tab', 'args': {'action': 'select', 'name': 'w'}})
        self.programs_file().write_text(json.dumps(programs))
        self.assertNotIn('w', [t['tab'] for t in self.data('tabs')['tabs']])
        result = self.data('run', 'shop', 'p1', '--params', json.dumps(values), '--commit')
        self.assertTrue(result['healed'])
        self.assertEqual(self.shop.get('/__ledger'), [expected])

    def test_heals_after_a_redeploy(self):
        values, expected = self.recorded_then_redeployed('p1')
        tabs = len(self.data('tabs')['tabs'])
        healed = self.data('run', 'shop', 'p1', '--params', json.dumps(values), '--commit')
        self.assertTrue(healed['sent'])
        self.assertTrue(healed['healed'])
        self.assertIn('authenticity_token', healed['reason'], 'the reason is the compiled run\'s own failure')
        self.assertEqual(self.shop.get('/__ledger'), [expected], 'written once: the failed run sent no write')
        self.assertEqual(len(self.data('tabs')['tabs']), tabs, 'the replay tab was closed')
        stored = self.programs_file().read_text()
        self.assertIn('csrf_token', stored, 'the program was compiled again from the replay')
        self.assertNotIn('authenticity_token', stored)
        self.assertNoSecrets(stored)

        self.shop.get('/__reset', 'POST')
        again = self.data('run', 'shop', 'p1', '--params', json.dumps(values), '--commit')
        self.assertFalse(again.get('healed', False))
        self.assertEqual(self.shop.get('/__ledger'), [expected])
        pages = [e['path'] for e in self.shop.get('/__log') if e['nav'] and e['path'] != '/robots.txt']
        self.assertEqual(pages, [], 'the healed program runs without loading app pages')

    def test_heals_with_the_new_choice(self):
        """P5's nonce endpoint moved. The recorded click names the old choice inside a selector
        (input[value="b"]): the replay must check the caller's choice, not the recorded one."""
        values, expected = self.recorded_then_redeployed('p5')
        self.assertNotEqual(values['choice'], 'b')
        healed = self.data('run', 'shop', 'p5', '--params', json.dumps(values), '--commit')
        self.assertTrue(healed['healed'])
        self.assertEqual(self.shop.get('/__ledger'), [expected])

    def test_the_replay_keeps_params_not_typed_values(self):
        self.record('p1')
        stored = self.programs_file().read_text()
        self.assertNotIn('Jordan Lee', stored, 'a typed value is stored as its param, never as itself')
        self.assertIn('display_name', stored)

    def test_a_dry_run_never_replays(self):
        values, _ = self.recorded_then_redeployed('p1')
        r = self.data('run', 'shop', 'p1', '--params', json.dumps(values), code=4)
        self.assertSays(r, 'authenticity_token', '--commit')
        self.assertEqual(self.shop.get('/__ledger'), [])
        self.assertEqual(self.writes(), [])

    def test_never_replays_after_a_write_was_sent(self):
        """The site refused the first write: replaying could submit twice, so the run stops."""
        self.record('p6')
        self.umbra('stop')
        self.shop.get('/__reset', 'POST')
        values, _ = RERUN['p6']
        r = self.data('run', 'shop', 'p6', '--params', json.dumps({**values, 'plan': 'gold'}), '--commit', code=4)
        self.assertEqual(self.shop.get('/__ledger'), [])
        self.assertEqual(len(self.writes()), 1, 'only the refused write was sent; nothing was replayed')
        self.assertNotIn('healed', r.err)

    def test_a_failed_replay_reports_both_failures(self):
        """Wrong params, not a redeploy: the lookup 404s, and the replay fails too. No write is sent."""
        self.quick_replay()
        self.record('e1')
        self.umbra('stop')
        self.shop.get('/__reset', 'POST')
        values, _ = RERUN['e1']
        r = self.data('run', 'shop', 'e1', '--params', json.dumps({**values, 'email': 'someone@else.com'}), '--commit', code=4)
        self.assertSays(r, '404', 'replay')
        self.assertEqual(self.shop.get('/__ledger'), [])
        self.assertEqual(self.writes(), [])


class McpProgramTests(CompileCase):
    """Every compiled program is an MCP tool: named
    SITE_NAME, typed params plus commit, and a tools/call of it is `run` with those arguments."""

    def session(self):
        """Starts `umbra mcp` on this profile, initializes it, and returns a request sender."""
        mcp = base.spawn('mcp', profile=self.profile, stdin=subprocess.PIPE)

        def request(id, method, params):
            mcp.stdin.write((json.dumps({'jsonrpc': '2.0', 'id': id, 'method': method, 'params': params}) + '\n').encode())
            mcp.stdin.flush()
            reply = json.loads(mcp.stdout.readline())
            self.assertNoSecrets(json.dumps(reply))
            return reply['result']

        request(0, 'initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}})
        self.addCleanup(lambda: (mcp.stdin.close(), mcp.wait(10)))
        return request

    def test_tools_list_offers_a_tool_per_program(self):
        self.record('p5')
        tools = {t['name']: t for t in self.session()(1, 'tools/list', {})['tools']}
        tool = tools['shop_p5']
        schema = tool['inputSchema']
        self.assertEqual(schema['properties']['choice']['type'], 'string')
        self.assertEqual(schema['properties']['commit']['type'], 'boolean')
        self.assertEqual(schema['required'], ['choice'])
        self.assertFalse(schema['additionalProperties'])
        self.assertEqual(tool['annotations'], {'readOnlyHint': False, 'destructiveHint': True, 'openWorldHint': True})

    def test_call_without_commit_is_a_dry_run(self):
        self.record('p5')
        self.shop.get('/__reset', 'POST')
        result = self.session()(1, 'tools/call', {'name': 'shop_p5', 'arguments': {'choice': 'c'}})
        self.assertNotIn('isError', result)
        self.assertIn('dry run', result['content'][0]['text'], 'nothing was sent')
        self.assertEqual(self.shop.get('/__ledger'), [])
        self.assertEqual([e for e in self.shop.get('/__log') if e['method'] != 'GET'], [], 'a dry run sent a write')

    def test_call_with_commit_writes(self):
        self.record('p5')
        self.shop.get('/__reset', 'POST')
        result = self.session()(1, 'tools/call', {'name': 'shop_p5', 'arguments': {'choice': 'c', 'commit': True}})
        self.assertNotIn('isError', result)
        self.assertEqual(self.shop.get('/__ledger'), [{'kind': 'p5', 'choice': 'c'}])


class LearnTests(CompileCase):
    """An agent's own session, as the agent arm recorded one:
    a detour and a refused first try, then the errand, with the price typed as 459.00. The program must
    take the price as a param and leave the refused try out."""

    def test_an_agents_messy_session_compiles_into_a_working_program(self):
        self.shop.get('/__reset', 'POST')
        w = lambda *a: self.ok(*a, '--tab', 'w')
        self.ok('open', self.shop.base + '/login', '--tab', 'w')
        self.data('compile', 'start', 'shop', '--tab', 'w')
        w('open', self.shop.base + '/claim')
        w('click', '#start')  # no order yet: the site refuses it
        w('wait', '--js', 'document.body.innerText.length > 0')
        ERRANDS['e1'](w, self.shop.base, {'number': 'DY-1042', 'email': 'randy@example.com',
                                         'url': 'https://other.example/aw', 'price': '459.00'})
        deadline = time.monotonic() + 10
        while not self.shop.get('/__ledger') and time.monotonic() < deadline:
            time.sleep(0.05)
        got = self.data('compile', 'stop', 'learned', '--tab', 'w')
        self.assertEqual(sorted(p['name'] for p in got['params']), ['email', 'number', 'price', 'url'])
        self.assertEqual([s['path'] for s in got['steps']], ['/api/orders', '/claim', '/api/claim/start', '/api/claim/details', '/api/claim/submit'])
        self.umbra('stop')
        self.shop.get('/__reset', 'POST')
        values = {'number': 'DY-1042', 'email': 'randy@example.com', 'url': 'https://elsewhere.example/aw', 'price': 449}
        self.data('run', 'shop', 'learned', '--params', json.dumps(values), '--commit')
        self.assertEqual(self.shop.get('/__ledger'), [{'kind': 'e1', 'order_id': 7311,
                                                       'competitor_url': 'https://elsewhere.example/aw', 'competitor_price': 449.0}])
        self.assertEqual(len([e for e in self.shop.get('/__log') if e['method'] == 'POST']), 3, 'the refused try was not replayed')


if __name__ == '__main__':
    unittest.main()
