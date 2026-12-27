"""Fewer turns for the agent: `script` runs many commands in one call, `--look` returns the next read with the
reply, `act here` fills a form of the page that is open, and `open` names what is saved for the site.

    python3 tests/test_ahead.py [-v] [AheadTests.test_name ...]
"""
import json
import subprocess
import time
import unittest

import test_umbra as base
from server import Server

HOME = """<!doctype html><title>Shop</title><h1>Shop</h1><p>Free delivery today</p>
<form action="/search" aria-label="Search"><label>Search <input name="q" required></label><button>Go</button></form>
<form method="post" action="/login"><input name="user"><input type="password" name="pass"><button>Sign in</button></form>
<form method="post" action="/order" aria-label="Order"><input type="hidden" name="csrf" value="hidden-token-9"><label>Size <select name="size"><option value="">Pick</option><option value="s">Small</option><option value="l">Large</option></select></label>
<button>Order</button></form><a href="/item">Item</a> <a href="/item" target="_blank">New tab</a>"""
ROWS = '<!doctype html><title>Cart</title>' + ''.join(f'<form method=post action=/qty><input type=hidden name=item value={i}><input name=qty aria-label=Qty><button>Update</button></form>' for i in (1, 2))


class AheadTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server()
        cls.server.page('/', HOME)
        cls.server.page('/rows', ROWS)
        cls.server.page('/item', '<!doctype html><title>Item</title><h1>Item</h1><p id=stock>In stock: 4</p><button onclick="document.getElementById(\'stock\').textContent=\'Reserved\'">Reserve</button>')
        cls.server.route('/search')(lambda h: h.reply(200, f'<!doctype html><title>Results</title><h1>Results for {h.req.query.get("q")}</h1><a href="/item">Item</a>'))
        cls.server.route('/order')(lambda h: h.reply(200, '<!doctype html><title>Done</title><p role=status>Order O-7</p><p>Packed by hand</p>'))

    @classmethod
    def tearDownClass(cls):
        cls.server.close()

    def setUp(self):
        super().setUp()
        self.server.log.clear()

    def tearDown(self):
        self.umbra('stop')

    def ok(self, *args, **kwargs):
        done = self.umbra(*args, **kwargs)
        self.assertExit(done, 0)
        return done.text

    def json(self, *args, **kwargs):
        return json.loads(self.ok(*args, '--json', **kwargs))

    def script(self, body, *args):
        return self.json('script', body, *args)

    def posts(self):
        return [r.path for r in self.server.log if r.method == 'POST']

    # script

    def test_script_act_here_submits_the_named_tab_while_another_tab_is_current(self):
        for tab in ['reading', 'other']:
            self.server.page('/form-' + tab, f'<form method=post aria-label=Order action=/send-{tab}>'
                             '<label>Size <select name=size><option value="">Pick</option><option value=l>Large</option></select></label>'
                             '<button>Order</button></form>')
            self.server.page('/send-' + tab, f'<title>Order in {tab}</title>')
            self.ok('open', self.server.url('/form-' + tab), '--tab', tab)
        self.assertEqual([t['tab'] for t in self.json('tabs')['tabs'] if t['current']], ['other'])

        got = self.script('return await umbra.act("here", "order", {values: {size: "l"}, submit: true})',
                          '--tab', 'reading')
        self.assertTrue(got['value']['submitted'])
        self.assertEqual(self.posts(), ['/send-reading'])
        self.assertEqual(self.json('eval', 'return document.title', '--tab', 'reading')['value'], 'Order in reading')
        self.assertEqual(self.json('eval', 'return document.querySelector("select").value', '--tab', 'other')['value'], '')

    def test_script_act_here_respects_an_explicit_tab_override(self):
        self.server.page('/order-override', '<form aria-label=Order><label>Size '
                         '<select name=size><option value="">Pick</option><option value=l>Large</option></select></label>'
                         '<button>Order</button></form>')
        for tab in ['east', 'west', 'current']:
            self.ok('open', self.server.url('/order-override'), '--tab', tab)
        self.script('await umbra.act("here", "order", {tab: "west", values: {size: "l"}}); return true',
                    '--tab', 'east')
        self.assertEqual(self.posts(), [])
        values = [self.json('eval', 'return document.querySelector("[name=size]").value', '--tab', tab)['value']
                  for tab in ['east', 'west', 'current']]
        self.assertEqual(values, ['', 'l', ''])

    def test_script_close_does_not_wait_for_an_unrelated_page_summary(self):
        self.close_while_waiting('desk')

    def test_script_close_can_finish_when_the_only_runtime_slot_is_busy(self):
        self.close_while_waiting('warehouse')

    def close_while_waiting(self, busy):
        from concurrent.futures import ThreadPoolExecutor

        self.server.page('/receiving', '<h1>Receiving desk</h1>')
        if busy != 'desk':
            self.ok('open', self.server.url('/'), '--tab', busy, env={'UMBRA_ACTIVE': '1'})
        self.ok('open', self.server.url('/receiving'), '--tab', 'desk')
        self.ok('open', self.server.url('/item'), '--new', '--tab', 'shop')
        with ThreadPoolExecutor(max_workers=1) as pool:
            waiting = pool.submit(self.ok, 'wait', '--tab', busy, '--ms', '4500', '--agent', 'first')
            stop = time.monotonic() + 3
            while not any(job['command'] == 'wait' and job['state'] == 'running' and job['tab'] == busy
                          for job in self.json('tasks')['pending']):
                self.assertLess(time.monotonic(), stop)
                time.sleep(0.05)
            result = self.umbra('script', 'await umbra.tab("close");', '--agent', 'second', '--timeout', '2')
            self.assertFalse(waiting.done())
            self.assertEqual({t['tab'] for t in self.json('tabs')['tabs']}, {'desk', busy})
            self.assertExit(result, 0)
            if busy == 'desk':
                self.assertNotIn('Receiving desk', result.text + result.err)
            waiting.result(timeout=6)
        self.assertIn('Receiving desk', self.ok('text', '--tab', 'desk'))

    def test_script_close_never_includes_the_newly_current_owners_page(self):
        self.server.page('/private-order', '<h1>Evening order</h1>')
        self.ok('open', self.server.url('/private-order'), '--tab', 'orders', '--agent', 'first')
        self.ok('lease', '--tab', 'orders', '--agent', 'first')
        for ending in ['', 'throw new Error("stopped");']:
            with self.subTest(ending=ending):
                self.ok('open', self.server.url('/item'), '--new', '--tab', 'shop', '--agent', 'second')
                result = self.umbra('script', 'await umbra.tab("close");' + ending, '--agent', 'second')
                if ending:
                    self.assertNotEqual(result.code, 0)
                    self.assertSays(result, 'stopped')
                else:
                    self.assertExit(result, 0)
                self.assertNotIn('Evening order', result.text + result.err)
                self.assertEqual([t['tab'] for t in self.json('tabs')['tabs']], ['orders'])
                self.assertIn('Evening order', self.ok('text', '--tab', 'orders', '--agent', 'first'))

    def test_a_script_closing_the_named_current_tab_continues_on_the_other_page(self):
        self.ok('open', self.server.url('/item'), '--tab', 'reading')
        self.ok('open', self.server.url('/'), '--tab', 'shop')
        got = self.script('''
            const {closed} = await umbra.tab("close", "shop");
            return [closed, await umbra.text("#stock")];''')
        self.assertEqual(got['value'], ['shop', 'In stock: 4'])
        self.assertEqual([(t['tab'], t['title'], t['current']) for t in self.json('tabs')['tabs']],
                         [('reading', 'Item', True)])

    def test_a_script_closes_its_named_tab_by_default_even_when_another_is_current(self):
        self.ok('open', self.server.url('/item'), '--tab', 'reading')
        self.ok('open', self.server.url('/'), '--tab', 'shop')
        got = self.script('return (await umbra.tab("close")).closed;', '--tab', 'reading')
        self.assertEqual(got['value'], 'reading')
        self.assertEqual([(t['tab'], t['title'], t['current']) for t in self.json('tabs')['tabs']],
                         [('shop', 'Shop', True)])

    def test_a_script_respects_an_explicit_close_name_and_leaves_new_tabs_fresh(self):
        self.ok('open', self.server.url('/item'), '--tab', 'reading')
        self.ok('open', self.server.url('/'), '--tab', 'shop')
        got = self.script('''
            const fresh = await umbra.tab("new");
            const {closed} = await umbra.tab("close", "shop");
            return [fresh.tab, closed, await umbra.text("#stock")];''', '--tab', 'reading')
        fresh, closed, stock = got['value']
        self.assertRegex(fresh, r'^tab-[0-9]+$')
        self.assertEqual((closed, stock), ('shop', 'In stock: 4'))
        self.assertEqual([(t['tab'], t['title'], t['current']) for t in self.json('tabs')['tabs']],
                         [('reading', 'Item', False), (fresh, '', True)])

    def test_script_select_inherits_its_tab_only_when_the_name_is_omitted(self):
        self.ok('open', self.server.url('/item'), '--tab', 'reading')
        self.ok('open', self.server.url('/'), '--tab', 'shop')
        result = self.script('''
            const selected = await umbra.tab("select");
            const explicit = await umbra.tab("select", "shop");
            return [selected.tab, explicit.tab];
        ''', '--tab', 'reading')
        self.assertEqual(result['value'], ['reading', 'shop'])
        self.assertEqual([t['tab'] for t in self.json('tabs')['tabs'] if t['current']], ['shop'])

    def test_script_never_closes_the_current_draft_for_a_missing_tab(self):
        self.server.page('/memo', '<title>Draft</title><textarea id=note></textarea>')
        self.ok('open', self.server.url('/memo'), '--tab', 'reading')
        self.ok('fill', '#note', 'Unsent')
        done = self.script("""
            try { return await umbra.tab("close"); }
            catch (error) { return [error.code, error.message]; }
        """, '--tab', 'gone')
        self.assertIsInstance(done['value'], list)
        self.assertEqual(done['value'][0], 64)
        self.assertIn('no tab named gone', done['value'][1])
        self.assertEqual(self.json('eval', 'return document.querySelector("#note").value',
                                   '--tab', 'reading')['value'], 'Unsent')
        self.assertEqual([(t['tab'], t['title'], t['current']) for t in self.json('tabs')['tabs']],
                         [('reading', 'Draft', True)])

    def test_a_script_branches_on_what_it_read_and_returns_it(self):
        got = self.script(f'''
            await umbra.open("{self.server.url('/')}");
            await umbra.act("here", "search", {{values: {{q: "lamp"}}, submit: true}});
            const found = await umbra.text();
            if (!found.includes("Results for lamp")) return "no results";
            await umbra.click("text=Item");
            const left = Number((await umbra.text("#stock")).match(/\\d+/)[0]);
            for (let i = 0; i < 1 && left > 3; i++) await umbra.click("text=Reserve");
            return {{left, now: await umbra.eval("return document.getElementById('stock').textContent")}};''')
        self.assertEqual(got['value'], {'left': 4, 'now': 'Reserved'})
        self.assertEqual(got['ran'], ['open', 'act', 'text', 'click', 'text', 'click', 'eval'])

    def test_a_script_reads_stdin_logs_and_shows_the_page_when_it_returns_nothing(self):
        text = self.ok('script', '-', input=f'await umbra.open("{self.server.url("/item")}")')
        self.assertIn('In stock: 4', text)
        self.assertEqual(self.ok('script', 'console.log("a", {b: 1}); return 2').splitlines(), ['a {"b":1}', '2'])

    def test_a_failed_step_can_be_caught_and_an_uncaught_one_reports_the_page(self):
        self.ok('open', self.server.url('/item'))
        caught = self.script('try { await umbra.click("#nope", {timeout: 0.3}); } catch (e) { return [e.code, e.message.startsWith("click: ")]; }')
        self.assertEqual(caught['value'][1], True)
        self.assertGreater(caught['value'][0], 0)
        failed = self.umbra('script', 'await umbra.click("text=Reserve"); await umbra.click("#nope", {timeout: 0.3});')
        self.assertNotEqual(failed.code, 0)
        self.assertIn('after: click, click', failed.err)
        self.assertIn('Reserved', failed.err)

    def test_a_script_refuses_what_a_step_may_not_be(self):
        for body, why in (('await umbra.stop()', 'not a command a script can run'), ('await umbra.keepSignedIn()', 'not a command'),
                          ('await umbra.script("return 1")', 'not a command'), ('await umbra.open()', 'needs url'),
                          ('await umbra.open("about:blank", {nope: 1})', 'no option nope'), ('return 1 +', 'SyntaxError'), ('', 'script needs JavaScript')):
            with self.subTest(body=body):
                failed = self.umbra('script', body)
                self.assertNotEqual(failed.code, 0)
                self.assertIn(why, failed.err)
        self.assertExit(self.umbra('status'), 0)

    def test_an_endless_script_ends_at_its_deadline_and_the_daemon_answers_on(self):
        self.ok('open', self.server.url('/item'))
        for body in ('while (true) {}', 'while (true) await umbra.tabs()'):
            with self.subTest(body=body):
                self.assertNotEqual(self.umbra('script', body, '--timeout', '2').code, 0)
                self.assertIn('In stock', self.ok('text'))
                self.assertEqual([t['tab'] for t in self.json('tabs')['tabs']], ['main'])

    def test_an_endless_script_leaves_no_process_spinning(self):
        self.ok('open', self.server.url('/item'))
        pids = lambda: {row['pid'] for row in self.json('processes')['tabs']}
        page = pids()
        running = base.spawn('script', 'while (true) {}', '--timeout', '4', profile=self.profile)
        deadline = time.monotonic() + 3.5
        while not (spinning := pids() - page - {None}) and time.monotonic() < deadline:
            time.sleep(0.2)
        self.assertEqual(len(spinning), 1)
        running.communicate(timeout=20)
        deadline = time.monotonic() + 5
        while (alive := [p for p in spinning if subprocess.run(['ps', '-p', str(p)], capture_output=True).returncode == 0]) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(alive, [])

    def test_eval_answers_a_bare_expression_and_runs_it_once(self):
        self.ok('open', self.server.url('/item'))
        for script, value in (('document.title', 'Item'), ('window.n = (window.n || 0) + 1', 1), ('return window.n', 1), ('const a = 2; return a', 2),
                              ('await Promise.resolve(3)', 3), ('window.n; window.n', None), ('document.title // note', 'Item'), ('({a: [1]})', {'a': [1]}),
                              ('window', None), ('document.body', None), ('document.querySelectorAll("p")', None), ('(() => 1)', None), ('null', None)):
            with self.subTest(script=script):
                self.assertEqual(self.json('eval', script)['value'], value)
        failed = self.umbra('eval', '0); window.n = 9; (0')
        self.assertNotEqual(failed.code, 0)
        self.assertIn('SyntaxError', failed.err)
        self.assertEqual(self.json('eval', 'window.n')['value'], 1)

    def test_eval_never_runs_its_script_in_the_daemon(self):
        self.ok('open', self.server.url('/item'))
        self.assertNotEqual(self.umbra('eval', '0)},(()=>{for(;;);})(),function(){return(0', '--timeout', '3').code, 0)
        self.assertIn('In stock', self.ok('text', '--timeout', '5'))

    # --look and act here

    def test_look_returns_the_page_and_its_forms_with_the_reply(self):
        text = self.ok('open', self.server.url('/'), '--look')
        for part in ('Free delivery today', '  search  q*', '  order  size[s|l]'):
            self.assertIn(part, text)
        self.assertNotIn('pass', text.split('forms, each')[1])
        self.assertNotIn('hidden-token-9', text)
        self.assertNotIn('Free delivery', self.ok('open', self.server.url('/')))
        self.assertIn('In stock: 4', self.ok('click', 'text=Item', '--look'))

    def test_look_on_press_shows_the_page_the_key_led_to(self):
        self.ok('open', self.server.url('/'))
        self.ok('fill', '[name=q]', 'lamp')
        self.assertIn('- heading "Results for lamp" [level=1]', self.ok('press', 'Enter', '--target', '[name=q]', '--look'))

    def test_look_after_a_new_tab_shows_the_new_tab(self):
        self.ok('open', self.server.url('/'))
        self.assertIn('In stock: 4', self.ok('click', 'text=New tab', '--look'))

    def test_act_here_previews_the_popup_opened_by_submit(self):
        self.server.page('/checkout', """<title>Checkout</title>
<form id=order method=post action=/receipt target=_blank onsubmit="document.querySelector('p').textContent='Payment pending'">
<label>Item <input name=item required></label><button>Order</button></form><p role=status></p>""")
        self.server.page('/receipt', '<title>Receipt</title><form aria-label=Order method=post action=/print>'
                         '<label>Item <input name=item required></label><button>Print receipt</button></form>')
        self.server.page('/print', '<title>Printed</title><form aria-label=Order method=post action=/save>'
                         '<label>Item <input name=item required></label><button>Save</button></form>')
        self.ok('open', self.server.url('/checkout'))
        result = self.json('act', 'here', 'order', '--values', '{"item":"lamp"}', '--submit', '--look')
        self.assertEqual([(r.path, r.body) for r in self.server.log if r.method == 'POST'],
                         [('/receipt', b'item=lamp')])
        popup, = [t['tab'] for t in self.json('tabs')['tabs'] if t['tab'] != 'main']
        self.assertEqual(result.get('newTab'), popup)
        self.assertEqual(result['page']['title'], 'Receipt')
        self.assertIn('button "Print receipt"', result['page']['text'])
        self.assertNotIn('button "Order"', result['page']['text'])
        self.assertIn('Payment pending', result['messages'])
        self.assertEqual(result['forms'], ['order'])
        self.assertNotIn('Check the page before submitting again', ' '.join(result.get('warnings', [])))
        printed = self.ok('act', 'here', 'order', '--tab', popup, '--values', '{"item":"lamp"}', '--submit', '--look')
        self.assertEqual(self.posts(), ['/receipt', '/print'])
        self.assertIn(f'umbra act here NAME --tab {popup} --values', printed)
        self.assertIn('button "Save"', printed)

    def test_a_popup_form_hint_keeps_the_order_status_and_points_at_the_receipt(self):
        self.server.page('/ticket', """<form method=post action=/ticket-result target=_blank
onsubmit="document.querySelector('p').textContent='Payment pending'">
<input name=item><button>Order</button></form><p role=status></p>""")
        self.server.page('/ticket-result', '<form aria-label=Order action=/ticket-print>'
                         '<input name=item><button>Print</button></form>')
        self.ok('open', self.server.url('/ticket'))
        text = self.ok('act', 'here', 'order', '--values', '{"item":"lamp"}', '--submit', '--look')
        self.assertEqual(self.posts(), ['/ticket-result'])
        popup, = [t['tab'] for t in self.json('tabs')['tabs'] if t['tab'] != 'main']
        self.assertIn('Payment pending', text)
        self.assertIn(f'umbra act here NAME --tab {popup} --values', text)
        self.assertIn('button "Print"', text)

    def test_act_here_reports_a_popup_and_form_status_even_without_look(self):
        self.server.page('/pay', """<form method=post action=/pending target=_blank
onsubmit="document.querySelector('p').textContent='Payment pending'">
<input name=item><button>Order</button></form><p role=status></p>""")
        self.server.page('/pending', '<title>Processing</title>')
        self.ok('open', self.server.url('/pay'))
        result = self.json('act', 'here', 'order', '--values', '{"item":"lamp"}', '--submit')
        self.assertEqual(self.posts(), ['/pending'])
        self.assertTrue(result['submitted'])
        self.assertEqual(result['title'], 'Processing')
        self.assertIn('Payment pending', result['messages'])
        self.assertNotIn('page', result)
        self.assertNotIn('forms', result)
        self.assertIn(result['newTab'], [t['tab'] for t in self.json('tabs')['tabs'] if t['tab'] != 'main'])

    def order_in_blank_popup(self, *, busy=None):
        self.server.page('/placed', 'placed')
        self.server.page('/order-once', '''<form aria-label=Order method=post action=/placed>
<label>Item <input name=item required></label><button>Order</button></form>
<script>
document.forms[0].addEventListener('submit', event => {
  event.preventDefault();
  const ticket = window.open('', '_blank');
  fetch('/placed', {method: 'POST', body: new URLSearchParams(new FormData(event.target))});
  ticket.document.title = 'Pickup';
  ticket.document.body.textContent = 'Collect Friday';
  if (BUSY === "submit") {
    const end = performance.now() + 4000;
    while (performance.now() < end) {}
  } else if (BUSY) {
    (BUSY === "popup" ? ticket : window).setTimeout(
      "const end = performance.now() + 3200; while (performance.now() < end) {}", 1300);
  }
});
</script>'''.replace('BUSY', json.dumps(busy)))
        self.ok('open', self.server.url('/order-once'))

    def test_an_order_does_not_preview_another_commands_replacement_page(self):
        from concurrent.futures import ThreadPoolExecutor

        self.order_in_blank_popup()
        with ThreadPoolExecutor(max_workers=1) as pool:
            order = pool.submit(self.json, 'act', 'here', 'order', '--values', '{"item":"map"}',
                                '--submit', '--look', '--timeout', '8', timeout=12)
            self.server.wait_for('/placed', timeout=5)
            popup, = [t['tab'] for t in self.json('tabs')['tabs'] if t['tab'] != 'main']
            self.ok('eval', 'document.title = document.body.textContent = "Different order"', '--tab', popup)
            self.assertFalse(order.done())
            result = order.result(timeout=10)
        self.assertEqual(self.posts(), ['/placed'])
        self.assertTrue(result['submitted'])
        self.assertEqual(result['newTab'], popup)
        self.assertNotIn('Different order', json.dumps(result))
        self.assertNotIn('url', result)
        self.assertNotIn('page', result)
        self.assertIn('Check the page before submitting again', ' '.join(result.get('warnings', [])))
        self.assertIn('Different order', self.ok('text', '--tab', popup))

    def test_a_slow_receipt_preserves_the_submitted_order_before_timeout(self):
        from threading import Event

        release = Event()

        @self.server.route('/print-later')
        def receipt(h):
            release.wait(8)
            h.reply(body='<title>Receipt</title><p>Collect next week</p>')

        self.server.page('/book-now', '<form method=post action=/print-later target=_blank>'
                                     '<input name=item><button>Book</button></form>')
        self.ok('open', self.server.url('/book-now'))
        try:
            result = self.json('act', 'here', 'book', '--values', '{"item":"map"}',
                               '--submit', '--look', '--timeout', '3', timeout=6)
        finally:
            release.set()
        self.assertEqual(self.posts(), ['/print-later'])
        self.assertTrue(result['submitted'])
        self.assertNotIn('page', result)
        self.assertIn('Collect next week', self.ok('text', '--tab', result['newTab']))

    def test_a_busy_order_form_warns_instead_of_losing_a_completed_submission(self):
        self.check_busy_submission('opener')

    def test_a_submit_handler_busy_after_opening_a_receipt_keeps_its_tab_name(self):
        self.check_busy_submission('submit')

    def test_a_busy_order_form_is_reported_with_time_to_spare(self):
        # Three tries, so a slow machine can miss one. Umbra used to answer 0.1 s before its limit on every try.
        for _ in range(3):
            self.order_in_blank_popup(busy='opener')
            start = time.monotonic()
            done = self.umbra('act', 'here', 'order', '--values', '{"item":"map"}',
                              '--submit', '--look', '--timeout', '3', '--json', timeout=6)
            taken = time.monotonic() - start
            if done.code == 0 and taken < 2.85:
                return
            self.ok('stop')
        self.fail(f'exit {done.code} after {taken:.2f} s of 3')

    def check_busy_submission(self, when):
        self.order_in_blank_popup(busy=when)
        result = self.json('act', 'here', 'order', '--values', '{"item":"map"}',
                           '--submit', '--look', '--timeout', '3', timeout=6)
        self.server.wait_for('/placed', timeout=4)
        self.assertEqual(self.posts(), ['/placed'])
        self.assertTrue(result['submitted'])
        self.assertIn('Check the page before submitting again', ' '.join(result['warnings']))
        self.assertIn('Collect Friday', self.ok('text', '--tab', result['newTab']))

    def test_an_interrupted_popup_read_cannot_lose_an_order(self):
        from concurrent.futures import ThreadPoolExecutor

        self.order_in_blank_popup(busy='popup')
        with ThreadPoolExecutor(max_workers=2) as pool:
            order = pool.submit(self.json, 'act', 'here', 'order', '--values', '{"item":"map"}',
                                '--submit', '--look', '--timeout', '8', timeout=12)
            self.server.wait_for('/placed', timeout=5)
            popup, = [t['tab'] for t in self.json('tabs')['tabs'] if t['tab'] != 'main']
            # The opener checks the blank popup after 2 s. Take it while its script is still busy.
            time.sleep(2.15)
            other = pool.submit(self.ok, 'wait', '--tab', popup, '--ms', '3000')
            stop = time.monotonic() + 3
            while not any(job['command'] == 'wait' and job['tab'] == popup and job['state'] == 'running'
                          for job in self.json('tasks')['pending']):
                self.assertLess(time.monotonic(), stop)
                time.sleep(0.05)
            result = order.result(timeout=12)
            other.result(timeout=6)
        self.assertEqual([(r.path, r.body) for r in self.server.log if r.method == 'POST'],
                         [('/placed', b'item=map')])
        self.assertTrue(result['submitted'])
        self.assertEqual(result['newTab'], popup)
        self.assertIn('Collect Friday', self.ok('text', '--tab', popup))

    def checkout_with_busy_popup(self, *, leased):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        loading, release = Event(), Event()

        @self.server.route('/booking')
        def booking(h):
            loading.set()
            if not release.wait(9):
                return h.reply(status=503)
            h.reply(body='<title>Booking</title><button>Print ticket</button>')

        self.server.page('/schedule', '<title>Schedule</title><form id=book method=post action=/booking target=_blank>'
                                      '<label>Day <input name=day required></label><button onclick="alert(&quot;Card hold placed&quot;)">Book</button></form>')
        opener = ('--agent', 'first', '--task', 'schedule')
        owner = ('--agent', 'second', '--task', 'schedule')
        self.ok('open', self.server.url('/schedule'), *opener)
        with ThreadPoolExecutor(max_workers=2) as pool:
            # The nested reply retains its human-readable text as well as the structured fields.
            submitted = pool.submit(self.json, 'script',
                                    'return await umbra.act("here","book",{values:{day:"Monday"},submit:true,look:true})',
                                    '--timeout', '12', *opener, timeout=15)
            try:
                self.assertTrue(loading.wait(3), 'popup did not start')
                tabs = self.json('tabs', *opener)['tabs']
                popup, = [t['tab'] for t in tabs if t['tab'].startswith('tab-')]
                if leased:
                    lease = self.json('lease', '--tab', popup, '--seconds', '60', *owner)
                    self.assertEqual(lease['lease']['agent'], 'second')
                else:
                    reading = pool.submit(self.ok, 'wait', '--tab', popup, '--ms', '2500', *opener)
                    stop = time.monotonic() + 3
                    while not any(job['command'] == 'wait' and job['state'] == 'running' and job['tab'] == popup
                                  for job in self.json('tasks')['pending']):
                        self.assertLess(time.monotonic(), stop)
                        time.sleep(0.05)
                self.assertFalse(submitted.done(), 'act returned while the popup was still loading')
            finally:
                release.set()
            result = submitted.result(timeout=15)['value']
            if not leased:
                self.assertFalse(reading.done(), 'the acknowledgment waited for another command')
                reading.result(timeout=5)
        self.assertEqual([(r.path, r.body) for r in self.server.log if r.method == 'POST'],
                         [('/booking', b'day=Monday')])
        self.assertEqual(result.get('newTab'), popup)
        self.assertTrue(result['submitted'])
        self.assertNotIn('url', result)
        self.assertNotIn('title', result)
        self.assertNotIn('forms', result)
        self.assertIn('submitted here book', result['text'])
        self.assertIn('preview unavailable', result['text'])
        self.assertIn('Check the page before submitting again', ' '.join(result.get('warnings', [])))
        self.assertEqual(result['text'].count('Check the page before submitting again'), 1)
        self.assertNotIn('page', result)
        self.assertNotIn('Print ticket', json.dumps(result))
        self.assertIn('alert "Card hold placed" → accepted', result['text'])
        self.assertIn('button "Print ticket"', self.json('snapshot', '--tab', popup, *(owner if leased else opener))['snapshot'])

    def test_act_here_skips_the_preview_when_another_agent_leases_the_popup(self):
        self.checkout_with_busy_popup(leased=True)

    def test_a_receipt_in_use_keeps_the_submit_dialog(self):
        self.checkout_with_busy_popup(leased=False)

    def test_act_here_previews_then_submits_the_open_page_without_loading_it_again(self):
        self.ok('open', self.server.url('/'))
        self.assertIn('not submitted', self.ok('act', 'here', 'order', '--values', '{"size": "l"}'))
        self.assertEqual(self.posts(), [])
        text = self.ok('act', 'here', 'order', '--values', '{"size": "l"}', '--submit', '--look')
        self.assertIn('Order O-7', text)
        self.assertIn('- paragraph: Packed by hand', text)
        self.assertEqual(self.posts(), ['/order'])
        self.assertEqual([r.path for r in self.server.log].count('/'), 1)
        self.assertEqual(self.json('forms')['sites'], [])

    def test_act_here_never_guesses_or_fills_a_credential_form(self):
        self.ok('open', self.server.url('/rows'))
        failed = self.umbra('act', 'here', 'update', '--values', '{"qty": "2"}', '--submit')
        self.assertNotEqual(failed.code, 0)
        self.assertIn('no forms it can fill', failed.err)
        self.ok('open', self.server.url('/'))
        self.assertIn('it has order, search', self.umbra('act', 'here', 'sign_in', '--submit').err)
        self.assertNotEqual(self.umbra('learn-forms', 'here').code, 0)
        self.assertEqual(self.posts(), [])

    # saved for this site

    def test_open_names_what_is_saved_for_the_site_and_only_there(self):
        self.assertNotIn('saved for this site', self.ok('open', self.server.url('/')))
        self.ok('learn-forms', 'shop')
        self.assertIn('umbra act shop order  size[s|l]', self.ok('open', self.server.url('/item')))
        other = self.server.url('/item').replace('127.0.0.1', 'localhost')
        self.assertNotIn('saved for this site', self.ok('open', other))

    # still-loading preview (aria-busy)

    def quote_fixture(self, name, *, delay=None, gate=None, busy=True, sidebar=False, hidden_busy=False):
        route = f'/api-quote-{name}'
        page = f'/quote-{name}'

        @self.server.route(route)
        def answer(h):
            if gate is not None:
                gate.wait(10)
            elif delay:
                time.sleep(delay)
            h.reply(200, 'Price: $125', 'text/plain')

        aside = '<aside aria-label="Live ticker" aria-busy="true"><p>Ticker loading</p></aside>' if sidebar else ''
        hidden = ('<section id="hidden-quote" aria-label="Hidden quote" hidden><p>Hidden</p></section>'
                  '<section id="aria-hidden-quote" aria-label="Aria hidden" aria-hidden="true"><p>Off</p></section>'
                  '<section id="opacity-quote" aria-label="Transparent" style="opacity:0"><p>Fade</p></section>') if hidden_busy else ''
        if hidden_busy:
            toggle_on = ('document.getElementById("hidden-quote").setAttribute("aria-busy", "true");'
                         'document.getElementById("aria-hidden-quote").setAttribute("aria-busy", "true");'
                         'document.getElementById("opacity-quote").setAttribute("aria-busy", "true");') if busy else ''
            toggle_off = ('document.getElementById("hidden-quote").setAttribute("aria-busy", "false");'
                          'document.getElementById("aria-hidden-quote").setAttribute("aria-busy", "false");'
                          'document.getElementById("opacity-quote").setAttribute("aria-busy", "false");') if busy else ''
        else:
            toggle_on = 'document.getElementById("quote").setAttribute("aria-busy", "true");' if busy else ''
            toggle_off = 'document.getElementById("quote").setAttribute("aria-busy", "false");' if busy else ''
        self.server.page(page, f'''<!doctype html><title>Quote</title>
{aside}{hidden}
<section id="quote" aria-label="Quote"><p id="price">Price: $100</p></section>
<button id="refresh" type="button">Refresh quote</button>
<form aria-label="Quote" method="post" action="/quote-noop">
  <label>Qty <input name="qty" value="1" required></label>
  <button>Update quote</button>
</form>
<script>
function loadQuote() {{
  {toggle_on}
  fetch({json.dumps(route)}).then(r => r.text()).then(text => {{
    document.getElementById('price').textContent = text;
    {toggle_off}
  }});
}}
document.getElementById('refresh').addEventListener('click', loadQuote);
document.forms[0].addEventListener('submit', event => {{ event.preventDefault(); loadQuote(); }});
</script>''')
        return page, route

    def test_look_names_what_is_still_loading_without_delay(self):
        from threading import Event

        expected_line = 'still updating: complementary "Live ticker", region "Quote"; read again before acting on it, without repeating the action'
        for kind in ('click-text', 'click-json', 'press-json', 'act-text', 'act-json'):
            with self.subTest(kind=kind):
                release = Event()
                page, route = self.quote_fixture(f'pending-{kind}', gate=release, busy=True, sidebar=True)
                self.server.log.clear()
                self.ok('open', self.server.url(page))
                try:
                    if kind == 'click-text':
                        text = self.ok('click', '#refresh', '--look')
                        self.assertIn(expected_line, text.splitlines())
                        self.assertIn('Price: $100', text)
                    elif kind == 'click-json':
                        result = self.json('click', '#refresh', '--look')
                        self.assertEqual(result['busy'], ['complementary "Live ticker"', 'region "Quote"'])
                        self.assertIn('Price: $100', result['page']['text'])
                    elif kind == 'press-json':
                        self.ok('focus', '#refresh')
                        result = self.json('press', 'Enter', '--look')
                        self.assertEqual(result['busy'], ['complementary "Live ticker"', 'region "Quote"'])
                        self.assertIn('Price: $100', result['page']['text'])
                    elif kind == 'act-text':
                        text = self.ok('act', 'here', 'quote', '--values', '{"qty":"2"}', '--submit', '--look')
                        self.assertIn(expected_line, text.splitlines())
                        self.assertIn('Price: $100', text)
                    else:
                        result = self.json('act', 'here', 'quote', '--values', '{"qty":"2"}', '--submit', '--look')
                        self.assertTrue(result['submitted'])
                        self.assertEqual(result['busy'], ['complementary "Live ticker"', 'region "Quote"'])
                        self.assertIn('Price: $100', result['page']['text'])
                    self.assertEqual([r.path for r in self.server.log if r.path == route], [route])
                finally:
                    release.set()
                self.ok('wait', '--text', 'Price: $125')
                self.assertEqual(self.ok('text', '--target', '#price').strip(), 'Price: $125')
                self.assertEqual([r.path for r in self.server.log if r.path == route], [route])

        # Outermost only, at most 3, id/tag fallback, and reply is not delayed waiting for busy to clear.
        self.server.page('/busy-many', '''<!doctype html><title>Many</title>
<section id="outer" aria-label="Outer"><div id="inner"><p>Inner</p></div></section>
<div id="box"><p>Box</p></div>
<article><p>Plain</p></article>
<div id="fourth"><p>Fourth</p></div>
<button id="go" type="button">Go</button>
<script>
document.getElementById('go').addEventListener('click', () => {
  for (const el of document.querySelectorAll('#outer, #inner, #box, article, #fourth')) el.setAttribute('aria-busy', 'true');
});
</script>''')
        self.ok('open', self.server.url('/busy-many'))
        started = time.monotonic()
        result = self.json('click', '#go', '--look')
        elapsed = time.monotonic() - started
        self.assertEqual(result['busy'], ['region "Outer"', 'div#box', 'article'])
        self.assertLess(elapsed, 1.5)

    def test_look_leaves_out_hidden_and_finished_parts(self):
        from threading import Event

        # 1. Page without aria-busy.
        held = Event()
        self.addCleanup(held.set)
        silent_page, silent_route = self.quote_fixture('silent', gate=held, busy=False, sidebar=False)
        self.ok('open', self.server.url(silent_page))
        result = self.json('click', '#refresh', '--look')
        self.assertNotIn('busy', result)
        self.assertIn('Price: $100', result['page']['text'])
        self.assertEqual([r.path for r in self.server.log if r.path == silent_route], [silent_route])
        self.server.log.clear()
        self.ok('open', self.server.url(silent_page))
        text = self.ok('click', '#refresh', '--look')
        self.assertNotIn('still updating:', text)
        self.assertEqual([r.path for r in self.server.log if r.path == silent_route], [silent_route])

        held.set()

        # 2. A part that was loading before the action still is.
        prior_page, prior_route = self.quote_fixture('prior-only', delay=0, busy=False, sidebar=True)
        self.server.log.clear()
        self.ok('open', self.server.url(prior_page))
        result = self.json('click', '#refresh', '--look')
        self.assertIn('Price: $125', result['page']['text'])
        self.assertEqual(result['busy'], ['complementary "Live ticker"'])
        self.assertEqual([r.path for r in self.server.log if r.path == prior_route], [prior_route])

        # 3. Hidden regions marked aria-busy="true" while pending.
        release = Event()
        hidden_page, hidden_route = self.quote_fixture('hidden-busy', gate=release, busy=True, hidden_busy=True)
        self.server.log.clear()
        self.ok('open', self.server.url(hidden_page))
        try:
            result = self.json('click', '#refresh', '--look')
            self.assertNotIn('busy', result)
            self.assertIn('Price: $100', result['page']['text'])
            self.assertEqual([r.path for r in self.server.log if r.path == hidden_route], [hidden_route])
        finally:
            release.set()

        # 4. Region already finished before the page is read.
        fast_page, fast_route = self.quote_fixture('cleared-early', delay=0.05, busy=True)
        self.server.log.clear()
        self.ok('open', self.server.url(fast_page))
        result = self.json('click', '#refresh', '--look')
        self.assertIn('Price: $125', result['page']['text'])
        self.assertNotIn('busy', result)
        self.assertEqual([r.path for r in self.server.log if r.path == fast_route], [fast_route])

        # open --look and a click onto a page with aria-busy="true".
        self.server.page('/pre-busy', '<!doctype html><title>Busy</title><section aria-label="Quote" aria-busy="true"><p>Price: $100</p></section>')
        self.server.page('/go-busy', '<!doctype html><title>Go</title><a id="next" href="/pre-busy">Next</a>')
        opened = self.json('open', self.server.url('/pre-busy'), '--look')
        self.assertEqual(opened['busy'], ['region "Quote"'])
        self.assertIn('Price: $100', opened['page']['text'])
        self.ok('open', self.server.url('/go-busy'))
        navigated = self.json('click', '#next', '--look')
        self.assertEqual(navigated['busy'], ['region "Quote"'])
        self.assertIn('Price: $100', navigated['page']['text'])

    def test_look_never_names_a_loading_part_after_a_draft(self):
        self.server.page('/draft', '''<!doctype html><title>Draft</title>
<div id="note" contenteditable="true">private words</div><h2 id="total">Total</h2>
<section aria-labelledby="note" id="saving"><p>Saving</p></section><section aria-labelledby="total"><p>$100</p></section>
<div aria-hidden="true" id="host"></div><button id="save" onclick="save()">Save</button>
<script>
host.attachShadow({mode: 'open'}).innerHTML = '<p aria-busy="true" aria-label="Off">Off</p>';
function save() { note.hidden = true; for (const el of document.querySelectorAll('section')) el.setAttribute('aria-busy', 'true'); }
</script>''')
        self.ok('open', self.server.url('/draft'))
        result = self.json('click', '#save', '--look')
        self.assertEqual(result['busy'], ['region#saving', 'region "Total"'])
        self.assertNotIn('private words', json.dumps(result['busy']))

    def test_look_warns_when_filling_the_form_started_the_loading(self):
        self.server.page('/reprice', '''<!doctype html><title>Reprice</title><section id="q" aria-label="Quote"><p>$100</p></section>
<form aria-label="Quote" onsubmit="return false"><label>Qty <input name="qty" value="1"></label><button>Update</button></form>
<script>document.querySelector('input').addEventListener('input', () => q.setAttribute('aria-busy', 'true'))</script>''')
        self.ok('open', self.server.url('/reprice'))
        result = self.json('act', 'here', 'quote', '--values', '{"qty":"2"}', '--submit', '--look')
        self.assertEqual(result['busy'], ['region "Quote"'])

    # menu hints

    def hint(self, options, required=''):
        """What --look prints after the name of a form's only field, a menu labelled Counter."""
        self.server.page('/menu', '<!doctype html><title>Menu</title><form method=post action=/order aria-label=Order>'
                         f'<label>Counter <select name=counter {required}>{options}</select></label><button>Order</button></form>')
        [line] = [x for x in self.ok('open', self.server.url('/menu'), '--look').splitlines() if x.startswith('  order  counter')]
        return line.removeprefix('  order  counter')

    def test_look_pairs_labels_with_values_that_could_mislead(self):
        for why, options, expected in (
                ('codes', '<option value="">Choose</option><option value=24>Market</option><option value=25>Depot</option>', '["Market"→"24"|"Depot"→"25"]'),
                ('the same codes swapped', '<option value="">Choose</option><option value=25>Market</option><option value=24>Depot</option>', '["Market"→"25"|"Depot"→"24"]'),
                ('letters', '<option value=a>Market</option><option value=b>Depot</option>', '["Market"→"a"|"Depot"→"b"]'),
                ("another option's label", '<option value=market>Depot</option><option value=kiosk>Market</option>', '["Depot"→"market"|"Market"→"kiosk"]'),
                ("a short form that is another option's label", '<option value=east>East Hall</option><option value=eas>East</option>', '["East Hall"→"east"|"East"→"eas"]'),
                ('a number the label contradicts', '<option value=1>10 pieces</option><option value=10>1 piece</option>', '["10 pieces"→"1"|"1 piece"→"10"]'),
                ('a separator', '<option value="a|b">A|B</option><option value=c>C</option>', '["A|B"→"a|b"|"C"→"c"]'),
                ('a bracket', '<option value="a]">A]</option>', '["A]"→"a]"]'),
                ('a line break', '<option value="a&#10;b">A B</option>', r'["A B"→"a\nb"]'),
                ('quotes and a backslash', '<option value=24>The "Old" \\ Market</option>', r'["The \"Old\" \\ Market"→"24"]'),
                ('an empty real choice', '<option value="">Market</option><option value=depot>Depot</option>', '["Market"→""|"Depot"→"depot"]'),
                ('an empty real choice that starts like a prompt', '<option value="">Pick up in store</option><option value=depot>Depot</option>', '["Pick up in store"→""|"Depot"→"depot"]'),
                ('an empty real choice, last', '<option value=depot>Depot</option><option value="">Market</option>', '["Depot"→"depot"|"Market"→""]'),
                ('an option without a label', '<option value=24>Market</option><option value=25></option>', '["Market"→"24"|"25"]')):
            with self.subTest(why):
                self.assertEqual(self.hint(options), expected)
        self.assertEqual(self.hint('<option value=24>Market</option>', 'required'), '*["Market"→"24"]')

    def test_look_keeps_ordinary_choices_as_plain_values(self):
        for options, expected in (
                ('<option value=market>Market</option><option value=depot>Depot</option>', '[market|depot]'),
                ('<option>Market</option><option>New Depot</option>', '[Market|New Depot]'),
                ('<option value=s>Small</option><option value=l>Large</option><option value=xl>Extra large</option>', '[s|l|xl]'),
                ('<option value=1>1</option><option value=2>2 items</option><option value=10>10</option>', '[1|2|10]'),
                ('<option value=sao_paulo>São Paulo</option><option value=UK>United Kingdom</option>', '[sao_paulo|UK]'),
                ('<option value="">-- Select a counter --</option><option value=market>Market</option>', '[market]'),
                ('<option value="">Counter</option><option value=market>Market</option><option value="">────</option>', '[market]'),
                ('<option value="">Choose</option>', ''),
                ('<option value=24></option><option value=25></option>', '[24|25]'),
                ('<option value=market>Market</option><option value=market>Depot</option>', '[market|market]'),
                ('<option value=market>Market</option><option value=0 disabled>Closed</option><option value=9 hidden>Depot</option>', '[market|0|9]'),
                (''.join(f'<option>c{i}</option>' for i in range(9)), '[c0|c1|c2|c3|c4|c5|c6|c7|…]')):
            with self.subTest(expected):
                self.assertEqual(self.hint(options), expected)
        # A required menu's empty first option can't be submitted, whatever it says.
        self.assertEqual(self.hint('<option value="">Any</option><option value=market>Market</option>', 'required'), '*[market]')

    def test_look_never_pairs_a_label_with_a_value_that_does_not_choose_it(self):
        for why, options, expected in (
                ('a value chooses its first option', '<option value=24>Market</option><option value=24>Depot</option><option value=25>Kiosk</option>', '["Market"→"24"|"Kiosk"→"25"|…]'),
                ('even a disabled one', '<option value=24 disabled>Closed</option><option value=24>Market</option><option value=25>Depot</option>', '["Depot"→"25"|…]'),
                ('disabled and hidden options', '<option value=24>Market</option><option value=25 disabled>Depot</option><option value=26 hidden>Kiosk</option>'
                 '<option value=27 style="display:none">Annex</option><optgroup label=Closed disabled><option value=28>Hall</option></optgroup>', '["Market"→"24"]')):
            with self.subTest(why):
                self.assertEqual(self.hint(options), expected)

    def test_look_caps_long_labels_and_long_lists_of_pairs(self):
        self.assertEqual(self.hint(f'<option value=24>{"M" * 48}</option><option value=25>{"D" * 49}</option>'),
                         f'["{"M" * 48}"→"24"|"{"D" * 47}…"→"25"]')
        self.assertEqual(self.hint(''.join(f'<option value={i}>Hall {chr(65 + i)}</option>' for i in range(9))),
                         '[' + '|'.join(f'"Hall {chr(65 + i)}"→"{i}"' for i in range(8)) + '|…]')

    def test_a_paired_value_orders_what_its_label_says(self):
        self.assertEqual(self.hint('<option value=market>Depot</option><option value=kiosk>Market</option>'), '["Depot"→"market"|"Market"→"kiosk"]')
        self.ok('act', 'here', 'order', '--values', '{"counter": "kiosk"}', '--submit')
        self.assertEqual([r.body for r in self.server.log if r.method == 'POST'], [b'counter=kiosk'])

    def test_saved_forms_pair_labels_and_list_plain_values_without_them(self):
        self.hint('<option value=24>Market</option><option value=25 disabled>Depot</option>')
        self.ok('learn-forms', 'shop')
        self.assertIn('  umbra act shop order  counter["Market"→"24"]', self.ok('open', self.server.url('/item')).splitlines())
        saved = base.LOCKS / f'forms-{self.profile}.json'
        forms = json.loads(saved.read_text())
        options = forms['shop']['order']['fields'][0]['options']
        self.assertEqual(options, [{'value': '24', 'label': 'Market'}, {'value': '25', 'label': 'Depot', 'unavailable': True}])
        for option in options:
            option['label'] = ''
        saved.write_text(json.dumps(forms))
        self.assertIn('  umbra act shop order  counter[24|25]', self.ok('open', self.server.url('/item')).splitlines())


if __name__ == '__main__':
    unittest.main()
