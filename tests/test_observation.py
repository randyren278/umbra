"""What the agent sees and what its actions did: names for icon controls, listener-only clickables,
the `changed` summary on action replies and snapshot --boxes. The fixtures have the shapes of the
MiniWoB email-inbox, click-menu and calendar failures, served from 127.0.0.1."""
import json
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_umbra as base
from server import Server

INBOX = '''<!doctype html><title>Inbox</title>
<style>
.row { display: flex; gap: 8px; padding: 6px; border-bottom: 1px solid #ccc }
.icon { width: 24px; height: 24px; display: inline-block }
.nav, .sub { list-style: none; margin: 0; padding: 0 }
.top { position: relative; display: inline-block; padding: 6px 12px; background: #eee }
.sub { display: none; position: absolute; left: 0; top: 100% ; background: #fff; width: 120px }
.top:hover .sub { display: block }
.js-menu .panel { display: none }
.js-menu.open .panel { display: block }
.cal td { width: 32px; height: 32px; text-align: center; border: 1px solid #aaa }
@font-face { font-family: Glyphs; src: local(Arial) }
.glyph { font-family: Glyphs }
</style>
<h1>Inbox</h1>
<div id=rows></div>
<ul class=nav><li class=top>File<ul class=sub><li><a href="#new">New</a></li><li><a href="#open">Open</a></li></ul></li></ul>
<div class=js-menu id=jsmenu><span id=jsopen>Tools</span><div class=panel><div class=tool>Hammer</div><div class=tool>Saw</div></div></div>
<div id=picked>Nothing picked</div>
<table class=cal id=cal></table>
<script>
const rows = document.getElementById('rows');
for (const who of ['Mady', 'Clemence', 'Ruby']) {
  const row = document.createElement('div');
  row.className = 'row';
  row.dataset.who = who;
  row.innerHTML = `<span class=from>${who}</span><span class=subject>Hello from ${who}</span>
    <span class="icon icon-btn trash-btn"><svg width=20 height=20 viewBox="0 0 20 20"><path d="M2 4h16v2H2zM5 8h10v10H5z"/></svg></span>
    <span class="icon star-icon"><i class="fa fa-star"></i></span>
    <span class="icon"><button class="delete-button"><i class="glyph">&#xe872;</i></button></span>
    <span class="icon"><svg width=20 height=20><title>Archive</title><rect width=20 height=20 /></svg></span>`;
  rows.append(row);
  row.querySelector('.trash-btn').addEventListener('click', () => row.remove());
  row.querySelector('.star-icon').addEventListener('click', () => { row.querySelector('.from').textContent = who + ' *'; });
  row.querySelector('.delete-button').addEventListener('click', () => { row.style.opacity = .5; });
  row.querySelector('.icon:last-child').addEventListener('click', () => { document.getElementById('picked').textContent = 'Archived ' + who; });
}
document.getElementById('jsopen').addEventListener('click', () => document.getElementById('jsmenu').classList.toggle('open'));
const cal = document.getElementById('cal');
for (let w = 0; w < 2; w++) {
  const tr = cal.insertRow();
  for (let d = 1; d <= 7; d++) {
    const td = tr.insertCell();
    td.textContent = w * 7 + d;
    td.addEventListener('click', () => { document.getElementById('picked').textContent = 'Picked day ' + td.textContent; });
  }
}
</script>'''

LATE = '''<!doctype html><title>Late</title><button id=go>Load</button><div id=out></div>
<script>go.addEventListener('click', () => setTimeout(() => { out.innerHTML = '<button>Later one</button>' }, 40))</script>'''

PLAIN = '''<!doctype html><title>Plain</title><button id=a>Plain button</button>
<div id=wrap style="height: 100vh"><div id=card>Card text</div></div>
<script>wrap.addEventListener('click', () => {})</script>'''


class ObservationTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        cls.srv.page('/inbox', INBOX)
        cls.srv.page('/late', LATE)
        cls.srv.page('/plain', PLAIN)

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        self.assertExit(self.umbra('open', self.srv.url('/inbox')), 0)

    def tearDown(self):
        self.umbra('stop')

    def call(self, *args):
        result = self.umbra(*args, '--json')
        self.assertExit(result, 0)
        return json.loads(result.text)

    def snapshot(self, *args):
        return self.call('snapshot', *args)['snapshot']

    def line(self, snapshot, needle, nth=0):
        found = [l for l in snapshot.split('\n') if needle in l]
        self.assertGreater(len(found), nth, f'no line with {needle!r} in:\n{snapshot}')
        return found[nth]

    def ref(self, line):
        return line.split('[ref=')[1].split(']')[0]

    # Names

    def test_icon_controls_are_named_in_order_of_trust(self):
        outline = self.snapshot()
        self.assertIn('"trash" (hint)', self.line(outline, 'trash'))
        self.assertIn('"star" (hint)', self.line(outline, 'star'))
        self.assertIn('button "delete button" (hint)', self.line(outline, 'delete button'))
        archive = self.line(outline, 'Archive')
        self.assertIn('clickable "Archive"', archive)
        self.assertNotIn('(hint)', archive)  # an SVG title is a real name

    def test_a_hint_never_beats_a_real_name(self):
        self.srv.page('/named', '<title>n</title><button class="trash-btn" aria-label="Remove mail">x</button>'
                      '<button class="trash-btn" title="Discard"></button>'
                      '<button class="fa-trash"><svg><title>Bin</title></svg></button>')
        self.assertExit(self.umbra('open', self.srv.url('/named')), 0)
        outline = self.snapshot()
        for name in ('"Remove mail"', '"Discard"', '"Bin"'):
            self.assertNotIn('(hint)', self.line(outline, name))
        self.assertNotIn('trash', outline)

    def test_icon_hints_are_not_text_targets(self):
        self.assertExit(self.umbra('click', 'text=trash', '--timeout', '1'), 2)

    def test_pick_trash_for_a_row_by_name_alone(self):
        outline = self.snapshot()
        rows = outline.split('\n')
        start = next(i for i, l in enumerate(rows) if 'Clemence' in l and 'Hello' not in l)
        after = rows[start:]
        trash = next(l for l in after if '"trash"' in l)
        click = self.call('click', self.ref(trash))
        self.assertIn('Clemence', json.dumps(click['changed']))
        self.assertNotIn('Clemence', self.snapshot())
        self.assertIn('Mady', self.snapshot())

    def test_timed_click_on_disabled_button_sends_no_press(self):
        self.srv.page("/disabled-click", """
            <button id="commit" disabled>Commit</button>
            <script>
            window.inputs = [];
            for (const type of ['pointerdown', 'mousedown', 'mouseup', 'click'])
                document.addEventListener(type, e => inputs.push(e.type), true);
            </script>
        """)
        self.srv.page("/disabled-settled", "ok")
        self.call("open", self.srv.url("/disabled-click"))
        result = self.umbra("click", "#commit", "--timeout", ".4", timeout=3)
        self.assertExit(result, 2)
        self.assertGreaterEqual(result.elapsed, .4 - .1)

        # Give a stray retry another full click budget after the reply.
        self.call("eval", "setTimeout(() => fetch('/disabled-settled'), 400); return true")
        self.srv.wait_for("/disabled-settled", timeout=3)
        self.assertEqual(self.call("eval", "return window.inputs")["value"], [])
        self.assertSays(result, "disabled", "No click sent")
        self.assertNotIn("may have taken effect", result.err)

    def test_timed_click_after_trusted_press_warns_before_one_late_effect(self):
        from threading import Event

        release = Event()

        @self.srv.route("/hold-press")
        def hold_press(h):
            h.reply(200, "go" if release.wait(5) else "expired")

        self.srv.page("/late-commit", "ok")
        self.srv.page("/held-click", """
            <button id="commit">Commit</button>
            <script>
            const button = document.getElementById('commit');
            window.presses = 0;
            window.commits = 0;
            button.onmousedown = e => {
                if (!e.isTrusted) return;
                window.presses++;
                const hold = new XMLHttpRequest();
                hold.open('GET', '/hold-press', false);
                hold.send();
                window.released = hold.responseText === 'go';
            };
            button.onclick = e => {
                if (!e.isTrusted) return;
                window.commits++;
                fetch('/late-commit');
            };
            </script>
        """)
        self.call("open", self.srv.url("/held-click"))
        try:
            result = self.umbra("click", "#commit", "--timeout", "1", timeout=4)
            self.assertExit(result, 2)
            self.assertGreaterEqual(result.elapsed, 1 - .1)
            self.assertEqual(len(self.srv.requests("/hold-press")), 1)
            self.assertEqual(len(self.srv.requests("/late-commit")), 0)
        finally:
            release.set()

        self.srv.wait_for("/late-commit", timeout=3)
        state = self.call("eval", "return [window.presses, window.released, window.commits]")
        self.assertEqual(state["value"], [1, True, 1])
        self.assertEqual(len(self.srv.requests("/late-commit")), 1)
        self.assertSays(result, "may have taken effect", "before retrying")
        self.assertNotIn("No click sent", result.err)

    def test_timed_click_keeps_the_scripts_page_and_recovery_advice(self):
        self.srv.page('/pending', '<h1>Review purchase</h1><button id="pay" disabled>Pay</button>')
        self.call('open', self.srv.url('/pending'))
        result = self.umbra('script', 'await umbra.click("#pay", {timeout: 0.6})', '--timeout', '4', '--json')
        self.assertExit(result, 2)
        error = json.loads(result.err)['error']
        self.assertIn('This step sent no click', error['hint'])
        self.assertIn('disabled', error['hint'])
        self.assertIn('Review purchase', error['message'])
        self.assertEqual(error['ran'], ['click'])

    def test_timed_click_outer_deadline_preserves_the_single_waiting_step(self):
        self.srv.page('/pending-commit', '<button id=pay disabled>Pay</button>')
        self.call('open', self.srv.url('/pending-commit'))
        result = self.umbra('script', 'await umbra.click("#pay", {timeout: 10})', '--timeout', '1', '--json')
        self.assertExit(result, 2)
        error = json.loads(result.err)['error']
        self.assertIn('This step sent no click', error['hint'])
        self.assertIn('disabled', error['hint'])

    def test_timed_click_on_one_tab_cannot_clear_a_pending_press_on_another(self):
        from threading import Event

        release = Event()

        @self.srv.route('/parallel-hold')
        def hold(h):
            release.wait(7)
            h.reply(body='go')

        self.srv.page('/parallel-done', 'ok')
        self.srv.page('/parallel-disabled', '<button disabled id=pay>Unavailable</button>')
        self.srv.page('/parallel-order', '''<button id=pay>Pay</button>
<script>
document.querySelector("button").onmousedown = () => {
    const hold = new XMLHttpRequest();
    hold.open("GET", "/parallel-hold", false);
    hold.send();
};
document.querySelector("button").onclick = e => { if (e.isTrusted) fetch("/parallel-done") };
</script>''')
        self.call('open', self.srv.url('/parallel-order'), '--tab', 'first')
        self.call('open', self.srv.url('/parallel-disabled'), '--tab', 'second')
        try:
            result = self.umbra('script', '''await Promise.all([
                umbra.click("#pay", {tab:"first", timeout:5}),
                umbra.click("#pay", {tab:"second", timeout:1})
            ])''', '--timeout', '4', '--json')
            self.assertExit(result, 2)
            self.assertEqual(len(self.srv.requests('/parallel-hold')), 1)
            self.assertEqual(len(self.srv.requests('/parallel-done')), 0)
        finally:
            release.set()
        self.srv.wait_for('/parallel-done', timeout=4)
        error = json.loads(result.err)['error']
        self.assertIn('may have taken effect', error['hint'])
        self.assertNotIn('No click sent', error['hint'])

    def test_timed_click_interrupted_after_first_of_two_presses(self):
        self.srv.page('/once', '''<button id="pay" onclick="window.receipts++; this.remove()">Pay</button>
<script>window.receipts = 0</script>''')
        self.call('open', self.srv.url('/once'))
        result = self.umbra('click', '#pay', '--count', '2', '--json')
        self.assertExit(result, 2)
        self.assertEqual(self.call('eval', 'return window.receipts')['value'], 1)
        error = json.loads(result.err)['error']
        self.assertIn('1 of 2 clicks sent', error['message'])
        self.assertIn('before retrying', error['hint'])

    def open_shop(self):
        """A Pay button, an Enter field and a menu that each reach the server, and a button that never enables."""
        self.srv.log.clear()  # shared by the class
        for path in ('/paid', '/entered', '/chosen'):
            self.srv.page(path, 'ok')
        self.srv.page('/shop', '''<h1>Shop</h1><button id=pay onclick="fetch('/paid')">Pay</button>
<input id=code onkeydown="if (event.key === 'Enter') fetch('/entered')">
<select id=size onchange="fetch('/chosen')"><option>S</option><option>L</option></select>
<button id=off disabled>Later</button>''')
        self.call('open', self.srv.url('/shop'))

    def failed_script(self, body, *args):
        result = self.umbra('script', body, *args, '--json')
        self.assertExit(result, 2)
        return json.loads(result.err)['error']

    def test_timed_click_rethrown_after_a_later_press_does_not_deny_it(self):
        self.open_shop()
        blocked = "let late; try { await umbra.click('#off', {timeout: .5}) } catch (error) { late = error }\n"
        for count, end in enumerate(['throw late', "throw new Error('gave up: ' + late.message)"], 1):
            with self.subTest(end):
                error = self.failed_script(blocked + "await umbra.click('#pay'); " + end)
                self.srv.wait_for('/paid', count=count)
                self.assertEqual(len(self.srv.requests('/paid')), count)
                self.assertNotIn('No click sent', error['hint'] + error['message'])
                self.assertIn('This step sent no click', error['hint'])
                self.assertIn('check the page before repeating', error['hint'])
                self.assertIn('disabled', error['hint'])
        self.assertIn('click', error['message'])
        done = self.call('script', blocked + "await umbra.click('#pay'); return late.message")
        self.assertNotIn('No click sent', done['value'])

    def test_timed_click_does_not_deny_input_from_other_commands(self):
        self.open_shop()
        steps = {'/entered': "umbra.press('Enter', {target: '#code'})", '/chosen': "umbra.select('#size', 'L')",
                 '/paid': """umbra.eval("document.querySelector('#pay').click()")"""}
        for path, step in steps.items():
            with self.subTest(path):
                error = self.failed_script(f"await {step}; await umbra.click('#off', {{timeout: .5}})")
                self.srv.wait_for(path)
                self.assertEqual(len(self.srv.requests(path)), 1)
                self.assertNotIn('No click sent', error['hint'] + error['message'])
                self.assertIn('check the page before repeating', error['hint'])

    def test_timed_click_does_not_deny_a_submitted_form(self):
        self.srv.log.clear()  # shared by the class
        self.srv.page('/order', 'ok')
        self.srv.page('/form', '''<form aria-label=Order onsubmit="fetch('/order', {method: 'POST'}); return false">
<label>Item <input name=item></label><button>Order</button></form><button id=off disabled>Later</button>''')
        self.call('open', self.srv.url('/form'))
        error = self.failed_script("""await umbra.act('here', 'order', {values: {item: 'map'}, submit: true});
await umbra.click('#off', {timeout: .5})""")
        self.srv.wait_for('/order')
        self.assertEqual(len(self.srv.requests('/order')), 1)
        self.assertNotIn('No click sent', error['hint'] + error['message'])

    def test_timed_click_warns_about_a_form_still_being_sent(self):
        from threading import Event

        release = Event()

        @self.srv.route('/hold-item')
        def hold(h):
            release.wait(7)
            h.reply(body='go')

        self.srv.log.clear()  # shared by the class
        self.srv.page('/order', 'ok')
        self.srv.page('/off', '<button id=off disabled>Later</button>')
        self.srv.page('/form', '''<form aria-label=Order onsubmit="fetch('/order', {method: 'POST'}); return false">
<label>Item <input name=item></label><button>Order</button></form>
<script>
document.querySelector('input').oninput = () => {
    const hold = new XMLHttpRequest();
    hold.open('GET', '/hold-item', false);
    hold.send();
};
</script>''')
        self.call('open', self.srv.url('/form'), '--tab', 'first')
        self.call('open', self.srv.url('/off'), '--tab', 'second')
        try:
            error = self.failed_script("""await Promise.all([
                umbra.act('here', 'order', {tab: 'first', values: {item: 'map'}, submit: true}),
                umbra.click('#off', {tab: 'second', timeout: 1})
            ])""")
            self.assertEqual(self.srv.requests('/order'), [])
        finally:
            release.set()
        self.assertNotIn('No click sent', error['hint'] + error['message'])
        self.assertIn('may have taken effect', error['hint'])

    def test_timed_submit_warns_after_its_press(self):
        from threading import Event

        release = Event()

        @self.srv.route('/hold-order')
        def hold(h):
            release.wait(9)
            h.reply(body='go')

        self.srv.page('/form', '''<form aria-label=Order onsubmit="return false">
<label>Item <input name=item></label><button>Order</button></form>
<script>
document.querySelector('button').onmousedown = () => {
    const hold = new XMLHttpRequest();
    hold.open('GET', '/hold-order', false);
    hold.send();
};
</script>''')
        self.call('open', self.srv.url('/form'))
        try:
            result = self.umbra('act', 'here', 'order', '--values', '{"item":"map"}', '--submit', '--timeout', '4')
            self.assertExit(result, 2)
            self.assertEqual(len(self.srv.requests('/hold-order')), 1)
        finally:
            release.set()
        self.assertSays(result, 'may have taken effect', 'before retrying')

    def test_timed_frame_click_on_disabled_button_sends_no_press(self):
        self.open_shop()
        main, = [frame['id'] for frame in self.call('frames')['frames'] if frame['main']]
        result = self.umbra('frame', main, 'click', '--args', '{"target": "#off"}')
        self.assertExit(result, 2)
        self.assertSays(result, 'No click sent', 'disabled')

    def test_script_error_quoting_a_failed_read_keeps_the_page_out(self):
        self.open_shop()
        reads = {'guard': "{cookie: 'absent'}", 'throw': "{script: 'throw Error(1)'}"}
        for name, options in reads.items():
            with self.subTest(name):
                error = self.failed_script("""const notes = [];
try { await umbra.click('#off', {timeout: .5}) } catch (error) { notes.push(error.message) }
try { await umbra.read(%s, %s) } catch (error) { notes.push(error.message) }
throw new Error(notes.join('; '))""" % (json.dumps(self.srv.url('/shop')), options))
                self.assertIn('This step sent no click', error['hint'])
                self.assertIn('read: ', error['message'])
                self.assertNotIn('page:', error['message'])
        error = self.failed_script("await umbra.text('#pay'); await umbra.read(%s, %s)" % (json.dumps(self.srv.url('/shop')), reads['throw']))
        self.assertIn('read: ', error['message'])
        self.assertNotIn('page:', error['message'])

    def test_click_stops_when_mouseover_exposes_another_button(self):
        self.srv.page('/swap', '''<!doctype html><title>Confirm</title>
<style>button { position: fixed; left: 80px; top: 230px; width: 180px; height: 64px } #front { z-index: 2 }</style>
<button id=back onclick="document.querySelector('output').textContent = 'Other'">Other</button>
<button id=front onmouseover="if (event.isTrusted) this.remove()">Commit</button><output></output>
<script>
window.presses = [];
for (const type of ['pointerdown', 'mousedown', 'click']) {
  addEventListener(type, e => { if (e.isTrusted) presses.push([type, e.target.id]); }, true);
}
</script>''')
        self.assertExit(self.umbra('open', self.srv.url('/swap')), 0)
        ref = self.ref(self.line(self.snapshot(), 'button "Commit"'))
        result = self.umbra('click', ref)
        state = self.call('eval', '''return {removed: !document.getElementById('front'),
            under: document.elementFromPoint(170, 262).id, presses, effect: document.querySelector('output').textContent}''')['value']
        self.assertEqual(state, {'removed': True, 'under': 'back', 'presses': [], 'effect': ''})
        self.assertExit(result, 2)
        self.assertSays(result, 'snapshot')

    def test_synthetic_move_before_native_move_does_not_block_a_stable_click(self):
        self.srv.page('/move', '''<!doctype html><title>Stable</title>
<button id=save style="position:fixed;left:80px;top:230px;width:180px;height:64px">Save</button>
<script>
window.moves = []; window.clicks = [];
addEventListener('mousemove', e => moves.push(e.isTrusted), true);
save.onmouseover = () => {
  save.style.background = 'gold';
  save.dispatchEvent(new MouseEvent('mousemove', { bubbles: true }));
};
save.onclick = e => clicks.push(e.isTrusted);
</script>''')
        self.assertExit(self.umbra('open', self.srv.url('/move')), 0)
        result = self.umbra('click', '#save')
        state = self.call('eval', 'return {moves, clicks}')['value']
        self.assertEqual(state['moves'][:2], [False, True])
        self.assertEqual(state['clicks'], [True])
        self.assertExit(result, 0)

    def test_click_stops_when_a_card_reveals_a_child_button(self):
        for event, count, expected in [('mouseover', 1, []), ('click', 2, [['mousedown', 'card'], ['click', 'card']])]:
            with self.subTest(event=event):
                path = '/card-' + event
                self.srv.page(path, '''<!doctype html><title>Card</title>
<div role=button id=card style="position:fixed;left:80px;top:230px;width:180px;height:64px">Commit
<button hidden id=other style="position:absolute;inset:0;width:100%;height:100%">Other</button></div>
<script>
window.presses = [];
for (const type of ['mousedown', 'click']) {
  addEventListener(type, e => { if (e.isTrusted) presses.push([type, e.target.id]); }, true);
}
card.addEventListener('EVENT', () => other.hidden = false, { once: true });
</script>'''.replace('EVENT', event))
                self.assertExit(self.umbra('open', self.srv.url(path)), 0)
                result = self.umbra('click', '#card', '--count', str(count))
                state = self.call('eval', 'return {under: document.elementFromPoint(170, 262).id, presses}')['value']
                self.assertEqual(state, {'under': 'other', 'presses': expected})
                self.assertExit(result, 2)
                self.assertSays(result, 'snapshot', 'no click sent' if count == 1 else '1 of 2')

    def test_click_stops_when_the_same_leaf_gains_a_link_ancestor(self):
        self.srv.page('/wrap', '''<!doctype html><title>Card</title>
<div role=button id=card style="position:fixed;left:80px;top:230px;width:180px;height:64px">
<span style="position:absolute;inset:0">Commit</span></div>
<script>
const card = document.getElementById('card'), leaf = card.firstElementChild;
window.presses = [];
for (const type of ['pointerdown', 'mousedown', 'click']) {
  addEventListener(type, e => { if (e.isTrusted) window.presses.push(type); }, true);
}
card.addEventListener('mouseover', () => {
  const link = document.createElement('a');
  link.href = '#other';
  leaf.replaceWith(link);
  link.append(leaf);
}, { once: true });
window.result = () => ({same: document.elementFromPoint(170, 262) === leaf,
  wrapped: leaf.parentElement.localName, presses: window.presses, hash: location.hash});
</script>''')
        self.assertExit(self.umbra('open', self.srv.url('/wrap')), 0)
        result = self.umbra('click', '#card')
        self.assertEqual(self.call('eval', 'return window.result()')['value'],
                         {'same': True, 'wrapped': 'a', 'presses': [], 'hash': ''})
        self.assertExit(result, 2)
        self.assertSays(result, 'snapshot')

    def test_select_rechecks_the_field_and_option_after_focus(self):
        cases = (
            ("west.value = 'n'", 2),
            ("west.label = 'North'", 2),
            ("west.disabled = true", 2),
            ("west.parentElement.disabled = true", 2),
            ("west.hidden = true", 2),
            ("west.parentElement.hidden = true", 2),
            ("west.style.display = 'none'", 2),
            ("west.parentElement.label = 'Tomorrow'", 2),
            ("west.replaceWith(new Option('North', 'n'))", 2),
            ("field.setAttribute('aria-label', 'Origin')", 2),
            ("field.size = 5", 0),
            ("document.querySelector('p').textContent = 'Ready'", 0),
        )
        for index, (mutation, status) in enumerate(cases):
            with self.subTest(mutation=mutation):
                path = f'/select-focus-{index}'
                self.srv.page(path, f"""
                    <p>Waiting</p>
                    <select id="wanted" aria-label="Destination">
                      <option value="e">East</option>
                      <optgroup label="More"><option value="w">West</option></optgroup>
                    </select>
                    <script>
                      const field = document.querySelector('#wanted'), west = field.options[1];
                      window.seen = [];
                      field.onfocus = () => {{ {mutation}; seen.push('focus'); }};
                      field.oninput = field.onchange = e => seen.push(e.type);
                    </script>""")
                self.call('open', self.srv.url(path))
                result = self.umbra('select', '#wanted', 'West')
                self.assertExit(result, status)
                state = self.call('eval', "return [document.querySelector('#wanted').value, window.seen]")['value']
                if status == 2:
                    self.assertSays(result, 'snapshot')
                    self.assertEqual(state, ['e', ['focus']])
                else:
                    self.assertIn('selected "West"', result.text)
                    self.assertEqual(state, ['w', ['focus', 'input', 'change']])

    def test_multi_select_keeps_the_same_options_after_a_sort(self):
        for event in ('focus', 'input', 'change'):
            with self.subTest(event=event):
                path = f'/sort-menu-{event}'
                self.srv.page(path, f"""
<select id=routes multiple>
  <option value=w>West</option><option value=n>North</option><option value=e>East</option>
</select><script>
const field = document.querySelector('#routes');
window.eventsSeen = [];
field.onfocus = field.oninput = field.onchange = e => {{
    eventsSeen.push(e.type);
    if (e.type === '{event}') field.append(field.options[0]);
}};
</script>""")
                self.call('open', self.srv.url(path))
                result = self.call('select', '#routes', 'West', 'North')
                self.assertEqual(result['selected'], ['North', 'West'])
                self.assertEqual(result['values'], ['n', 'w'])
                self.assertEqual(self.call('eval', 'return window.eventsSeen')['value'], ['focus', 'input', 'change'])

    def test_select_stops_if_an_event_changes_the_requested_option(self):
        self.srv.page('/menu-event', """<p>Order</p>
<select id=menu aria-label="Counter">
  <option value="e">East</option>
  <option value="w">West</option>
  <option value="n">North</option>
</select>""")
        for event, mutation, status, value, events in [
                ('input', 'menu.value = "n"', 2, 'n', ['input']),
                ('change', 'menu.value = "n"', 2, 'n', ['input', 'change']),
                ('input', 'menu.options[1].label = "North"', 2, 'w', ['input']),
                ('change', 'menu.options[1].disabled = true', 2, 'w', ['input', 'change']),
                ('input', 'menu.size = 5', 0, 'w', ['input', 'change']),
                ('input', 'document.querySelector("p").textContent = "Ready"', 0, 'w', ['input', 'change'])]:
            with self.subTest(event=event, mutation=mutation):
                self.call('open', self.srv.url('/menu-event'))
                self.call('eval', f"""
const menu = document.querySelector('#menu');
window.eventsSeen = [];
menu.oninput = menu.onchange = e => {{
    eventsSeen.push(e.type);
    if (e.type === '{event}') {{ {mutation}; }}
}};
return true""")
                result = self.umbra('select', '#menu', 'West')
                self.assertExit(result, status)
                if status == 2:
                    self.assertSays(result, 'snapshot')
                else:
                    self.assertIn('selected "West"', result.text)
                state = self.call('eval', "return [document.querySelector('#menu').value, window.eventsSeen]")
                self.assertEqual(state['value'], [value, events])

    def test_hover_cannot_change_the_action_of_a_pending_press(self):
        cases = [
            (('fill', '#f', 'hello'), '<input id=f type=text>', "f.type = 'submit'", 'f.type', 'submit'),
            (('type', 'hello', '--target', '#f'), '<input id=f type=text>', 'f.readOnly = true', 'f.readOnly', True),
            (('check', '#f'), '<input id=f type=checkbox>', "f.type = 'submit'", 'f.type', 'submit'),
            (('check', '#f'), '<input id=f type=checkbox>', 'f.checked = true', 'f.checked', True),
            (('check', 'label'), '<label for=f>Ready</label><input id=f type=checkbox><input id=other type=checkbox>',
             "document.querySelector('label').htmlFor = 'other'", "document.querySelector('label').control.id", 'other'),
            (('click', '#f'), '<a id=f href="#old">Open</a>', "f.href = '#new'", 'f.hash', '#new'),
            (('click', '#f'), '<button id=f>Save</button>', "f.form.action = '#new'", "f.form.getAttribute('action')", '#new'),
            (('check', '#f'), '<input id=f type=radio name=shipping value=standard>',
             "f.value = 'express'", 'f.value', 'express'),
            (('click', '#f'), '<button id=f name=mode value=save>Save</button>', "f.name = 'other'", 'f.name', 'other'),
            (('click', '#f'), '<button id=f name=action value=save>Save</button>', "f.value = 'other'", 'f.value', 'other'),
            (('click', '#f'), '<input name=action><button id=f>Save</button>',
             "f.form.setAttribute('action', '#new')", "f.form.getAttribute('action')", '#new'),
        ]
        for i, (command, control, change, read, expected) in enumerate(cases):
            with self.subTest(command=command, change=change):
                path = f'/action-{i}'
                self.srv.page(path, f'''<!doctype html><title>Confirm</title>
<style>#f {{ position:fixed; left:80px; top:{80 + i * 60}px; width:180px; height:50px; appearance:none; border:1px solid }}</style>
<form action="#old" onsubmit="event.preventDefault()">{control}</form>
<script>
const f = document.getElementById('f');
window.eventsSeen = [];
for (const type of ['pointerdown', 'mousedown', 'click', 'submit', 'input']) {{
  addEventListener(type, () => window.eventsSeen.push(type), true);
}}
f.addEventListener('mouseover', () => {{ {change}; }}, {{ once: true }});
window.result = () => ({{ current: {read}, events: window.eventsSeen }});
</script>''')
                self.assertExit(self.umbra('open', self.srv.url(path)), 0)
                result = self.umbra(*command)
                self.assertEqual(self.call('eval', 'return window.result()')['value'], {'current': expected, 'events': []})
                self.assertExit(result, 2)
                self.assertSays(result, 'snapshot')

    def test_field_named_parent_node_does_not_block_a_sibling_click(self):
        self.srv.page('/named-parent', '''<!doctype html><title>Form</title>
<form><input name=parentNode><button type=button id=save onclick="window.saved = event.isTrusted">Save</button></form>''')
        self.assertExit(self.umbra('open', self.srv.url('/named-parent')), 0)
        self.assertExit(self.umbra('click', '#save', '--timeout', '2', timeout=8), 0)
        self.assertIs(self.call('eval', 'return window.saved')['value'], True)

    def test_click_rechecks_the_same_origin_frame_after_mouse_move(self):
        self.srv.page('/inside', '''<!doctype html><title>Inside</title>
<style>button { position:fixed; width:40px; height:40px; left:30px; top:30px } #other { left:80px; top:80px }</style>
<button id=ask onmousemove="if (frameElement.hasAttribute('data-shrink')) frameElement.style.transform='scale(.5)'">A</button>
<button id=other>B</button>
<script>
window.presses = [];
for (const type of ['mousedown', 'click']) {
  addEventListener(type, e => { if (e.isTrusted) window.presses.push([type, e.target.id]); }, true);
}
</script>''')
        for shrink, width, presses in [(True, 200, []), (False, 400, [['mousedown', 'ask'], ['click', 'ask']])]:
            with self.subTest(shrink=shrink):
                path = '/shrink' if shrink else '/stable'
                self.srv.page(path, f'''<!doctype html><title>Frame</title>
<div style="transform:translateX(12px) translateZ(0)">
<iframe width=400 height=300 style="border:0;transform-origin:0 0" src="/inside" {'data-shrink' if shrink else ''}></iframe></div>''')
                self.assertExit(self.umbra('open', self.srv.url(path)), 0)
                result = self.umbra('click', '#ask')
                state = self.call('eval', '''const frame = document.querySelector('iframe');
                    return [frame.getBoundingClientRect().width, frame.contentWindow.presses]''')['value']
                self.assertEqual(state, [width, presses])
                self.assertExit(result, 2 if shrink else 0)
                if shrink:
                    self.assertSays(result, 'snapshot')

    def test_double_click_can_toggle_the_same_checkbox_twice(self):
        self.srv.page('/twice', '''<!doctype html><title>Toggle</title>
<input id=box type=checkbox><script>
window.toggles = [];
document.getElementById('box').onclick = e => { if (e.isTrusted) window.toggles.push(e.target.checked); };
</script>''')
        self.assertExit(self.umbra('open', self.srv.url('/twice')), 0)
        self.assertExit(self.umbra('click', '#box', '--count', '2'), 0)
        self.assertEqual(self.call('eval', 'return window.toggles')['value'], [True, False])

    def test_refused_upload_preserves_the_existing_file_selection(self):
        self.srv.page('/selection', '''<!doctype html><title>Selection</title>
<input id=pick type=file style="position:fixed;left:80px;top:230px" onmouseover="this.hidden = true">
<script>
const dt = new DataTransfer();
dt.items.add(new File(['old'], 'original.txt'));
pick.files = dt.files;
</script>''')
        path = self.tmp / 'new.txt'
        path.write_text('new')
        self.assertExit(self.umbra('open', self.srv.url('/selection')), 0)
        result = self.umbra('upload', '#pick', str(path))
        state = self.call('eval', 'return {hidden: pick.hidden, files: [...pick.files].map(f => f.name)}')['value']
        self.assertEqual(state, {'hidden': True, 'files': ['original.txt']})
        self.assertExit(result, 2)
        self.assertSays(result, 'snapshot')

    def test_clearing_a_required_upload_cannot_expose_another_button_to_a_press(self):
        self.srv.page('/required', '''<!doctype html><title>Required attachment</title>
<style>button, input { position:fixed; left:80px; top:230px; width:180px; height:64px }
input { z-index:2 } input:invalid { visibility:hidden }</style>
<button id=back>Other</button><input type=file id=pick required multiple>
<script>
window.emptyHit = document.elementFromPoint(170, 262).id;
const dt = new DataTransfer();
dt.items.add(new File(['one'], 'first.txt'));
dt.items.add(new File(['second'], 'second.txt'));
pick.files = dt.files;
window.presses = [];
for (const type of ['pointerdown', 'mousedown', 'click']) {
  addEventListener(type, e => { if (e.isTrusted) presses.push([type, e.target.id]); }, true);
}
</script>''')
        path = self.tmp / 'new.txt'
        path.write_text('new')
        self.assertExit(self.umbra('open', self.srv.url('/required')), 0)
        result = self.umbra('upload', '#pick', str(path))
        state = self.call('eval', '''return {emptyHit, presses, under: document.elementFromPoint(170, 262).id,
            files: [...pick.files].map(f => [f.name, f.size])}''')['value']
        self.assertEqual(state, {'emptyHit': 'back', 'presses': [], 'under': 'pick',
                                 'files': [['first.txt', 3], ['second.txt', 6]]})
        self.assertExit(result, 2)
        self.assertSays(result, 'snapshot')

    def test_cancelled_upload_cannot_supply_a_later_file_chooser(self):
        self.srv.page('/chooser', '''<!doctype html><title>Chooser</title>
<button id=choose onclick="fetch('/pressed')">Choose</button>
<input type=file id=later onchange="window.answered = true" oncancel="window.answered = true">''')
        self.srv.page('/pressed', 'ok')
        path = self.tmp / 'cancelled.txt'
        path.write_text('cancelled')
        self.assertExit(self.umbra('open', self.srv.url('/chooser')), 0)
        upload = base.spawn('upload', '#choose', str(path), '--request', 'pending-upload', profile=self.profile)
        self.srv.wait_for('/pressed', timeout=5)
        self.call('cancel', 'pending-upload')
        upload.communicate(timeout=5)
        self.assertEqual(upload.returncode, 2)
        self.assertExit(self.umbra('click', '#later'), 0)
        self.assertExit(self.umbra('wait', '--js', 'window.answered', '--timeout', '3'), 0)
        self.assertEqual(self.call('eval', 'return later.files.length')['value'], 0)

    # Listener-only clickables

    def test_listener_only_elements_have_refs(self):
        outline = self.snapshot()
        for day in ('1', '7', '14'):
            self.assertRegex(outline, rf'clickable "{day}" \[ref=e\d+\]')
        self.assertIn('clickable "Tools" [ref=', outline)

    def test_clicking_a_listener_only_cell_reports_the_change(self):
        cell = self.ref(self.line(self.snapshot(), 'clickable "9"'))
        result = self.call('click', cell)
        self.assertTrue(any('Picked day 9' in l for l in result['changed']), result['changed'])
        again = self.umbra('click', self.ref(self.line(self.snapshot(), 'clickable "10"')))  # the text form
        self.assertIn('\nchanged:\n  ~ ', again.text)
        self.assertIn('Picked day 10', again.text)

    def test_a_page_wide_delegating_wrapper_is_not_clickable(self):
        self.assertExit(self.umbra('open', self.srv.url('/plain')), 0)
        outline = self.snapshot()
        self.assertIn('button "Plain button"', outline)
        self.assertNotIn('clickable', outline)

    def test_a_page_cannot_hide_a_control_by_overriding_listener_calls(self):
        self.srv.page('/spoof', '<title>s</title><div id=d>Spoof</div><script>'
                      'EventTarget.prototype.addEventListener = function(){}; Element.prototype.dispatchEvent = () => true;'
                      'document.getElementById("d").onclick = () => {}</script>'
                      '<script>const x = document.createElement("div"); x.textContent = "Late"; document.body.append(x);'
                      'x.addEventListener("click", () => {})</script>')
        self.assertExit(self.umbra('open', self.srv.url('/spoof')), 0)
        self.assertIn('clickable "Spoof"', self.snapshot())

    # Changed summaries

    def test_hover_reports_the_submenu_with_refs(self):
        result = self.call('hover', 'text=File')
        text = '\n'.join(result['changed'])
        self.assertRegex(text, r'link "New" \[ref=e\d+\]')
        self.assertRegex(text, r'link "Open" \[ref=e\d+\]')
        self.assertTrue(any(l.startswith('+ ') for l in result['changed']))
        ref = self.ref(self.line(text, 'link "New"'))
        self.assertExit(self.umbra('click', ref), 0)  # the ref is live

    def test_a_class_toggled_panel_is_reported_and_then_gone(self):
        opened = self.call('click', 'text=Tools')
        self.assertIn('Hammer', '\n'.join(opened['changed']))
        closed = self.call('click', 'text=Tools')
        self.assertIn('Hammer', '\n'.join(l for l in closed['changed'] if l.startswith('-')))

    def test_text_changes_are_reported(self):
        star = self.ref(self.line(self.snapshot(), '"star"'))
        result = self.call('click', star)
        self.assertTrue(any(l.startswith('~') and 'Mady *' in l for l in result['changed']), result['changed'])

    def test_targeted_input_stops_if_focus_moves_or_click_locks_the_field(self):
        text = [('fill', '#wanted', 'Afternoon'), ('fill', '#wanted', ''), ('type', 'A', '--target', '#wanted')]
        for mode, reason in [('always', 'focus'), ('once', 'focus'), ('readonly', 'read-only'), ('disabled', 'disabled')]:
            actions = text + [('press', 'a', '--target', '#wanted')] if mode in ('always', 'once') else text
            for args in actions:
                with self.subTest(mode=mode, args=args):
                    path = '/field-' + mode + '-' + (args[0] if args[-1] else 'clear')
                    self.srv.page(path, '''<!doctype html><title>Choose a time</title>
<input id=wanted value=Morning><input id=other value=Evening>
<script>
const [field, other] = document.querySelectorAll('input');
const mode = location.pathname.split('-')[1], events = [];
let focuses = 0;
for (const type of ['keydown', 'keypress', 'keyup', 'beforeinput', 'input']) {
  addEventListener(type, e => { if (e.isTrusted) events.push([type, e.target.id]); }, true);
}
field.onfocus = () => {
  focuses++;
  if (mode === 'always' || (mode === 'once' && focuses === 1)) other.focus();
};
field.onclick = e => {
  if (!e.isTrusted) return;
  if (mode === 'readonly') field.readOnly = true;
  if (mode === 'disabled') { field.disabled = true; other.focus(); }
};
window.fieldState = () => ({focuses, events, untouched: field.value === 'Morning' && other.value === 'Evening',
  changed: mode === 'readonly' ? field.readOnly : mode === 'disabled' ? field.disabled : document.activeElement === other});
</script>''')
                    self.assertExit(self.umbra('open', self.srv.url(path)), 0)
                    result = self.umbra(*args)
                    state = self.call('eval', 'return window.fieldState()')['value']
                    self.assertEqual(state, {'focuses': 1, 'events': [], 'untouched': True, 'changed': True})
                    self.assertExit(result, 2)
                    self.assertSays(result, reason)

    def test_targeted_press_checks_the_starting_field_but_tab_can_move_focus(self):
        self.srv.page('/focus-keys', """<!doctype html>
<input id=first><input id=second><input id=moving>
<script>
const [first, second, moving] = document.querySelectorAll('input');
moving.onfocus = () => queueMicrotask(() => second.focus());
window.keys = [];
addEventListener('keydown', e => { if (e.isTrusted) keys.push(e.target.id); }, true);
</script>""")
        self.call('open', self.srv.url('/focus-keys'))
        result = self.umbra('press', 'x', '--target', '#moving')
        self.assertExit(result, 2)
        self.assertSays(result, 'focus')
        self.assertEqual(self.call('eval', 'return [keys, document.activeElement.id]')['value'], [[], 'second'])
        self.call('press', 'Tab', 'x', '--target', '#first')
        state = self.call('eval', 'return [keys, first.value, second.value, moving.value]')
        self.assertEqual(state['value'], [['first', 'second'], '', 'x', ''])

    def test_targeted_edit_does_not_follow_focus_after_keydown(self):
        self.srv.page('/chord', """<!doctype html>
<input id=first value=Morning><input id=other value=Evening>
<script>
const [first, other] = document.querySelectorAll('input');
first.onkeydown = e => {
  if (e.isTrusted && e.metaKey && e.key.toLowerCase() === 'a') {
    other.focus();
    other.setSelectionRange(2, 2);
  }
};
</script>""")
        self.call('open', self.srv.url('/chord'))
        result = self.umbra('press', 'Meta+a', '--target', '#first')
        read = 'const f = document.activeElement; return [f.id, f.selectionStart, f.selectionEnd]'
        self.assertEqual(self.call('eval', read)['value'], ['other', 2, 2])
        self.assertExit(result, 2)
        self.assertSays(result, 'focus')
        self.call('press', 'Meta+a', '--target', '#other')
        self.assertEqual(self.call('eval', read)['value'], ['other', 0, 7])

    def test_targeted_enter_waits_for_pending_keys_before_checking_focus(self):
        self.srv.page('/delayed', """<!doctype html>
<input id=first><input id=other>
<script>
window.keys = [];
const [first, other] = document.querySelectorAll('input');
first.onfocus = () => setTimeout(() => other.focus(), 30);
addEventListener('keydown', e => { if (e.isTrusted) keys.push(e.target.id); }, true);
</script>""")
        self.assertExit(self.umbra('stop'), 0)
        self.assertExit(self.umbra('open', self.srv.url('/delayed'), env={'UMBRA_FAULTS': 'drop-input-completion'}), 0)
        result = self.umbra('press', 'Enter', '--target', '#first')
        self.assertEqual(self.call('eval', 'return [keys, document.activeElement.id]')['value'], [[], 'other'])
        self.assertExit(result, 2)
        self.assertSays(result, 'focus')

    def test_fill_preserves_editable_body_and_respects_disabled_setter(self):
        self.srv.page('/editor', """<!doctype html>
<body contenteditable>Draft<script>
window.inputs = 0;
document.body.oninput = e => { if (e.isTrusted) window.inputs++; };
</script>""")
        self.call('open', self.srv.url('/editor'))
        self.assertTrue(self.call('fill', 'body', 'Hello')['trusted'])
        self.assertEqual(self.call('eval', 'return [window.inputs, document.body.innerText.trim()]')['value'], [1, 'Hello'])
        self.srv.page('/slider', """<!doctype html>
<input type=range value=30 onfocus="this.disabled = true" oninput="window.changed = true">""")
        self.call('open', self.srv.url('/slider'))
        result = self.umbra('fill', 'input', '60')
        self.assertExit(result, 2)
        self.assertSays(result, 'disabled')
        state = self.call('eval', "const el = document.querySelector('input'); return [el.value, el.disabled, !!window.changed]")
        self.assertEqual(state['value'], ['30', True, False])

    def test_typing_into_a_range_cannot_replace_its_value(self):
        self.srv.page('/range', """<!doctype html><input type=range value=30 oninput="window.changed = true">""")
        self.call('open', self.srv.url('/range'))
        self.call('eval', "document.querySelector('input').focus(); return true")
        for args in [(), ('--target', 'input')]:
            with self.subTest(args=args):
                self.call('type', '', *args)
                result = self.umbra('type', '5', *args)
                self.assertExit(result, 64)
                self.assertSays(result, 'fill')
                state = self.call('eval', "return [document.querySelector('input').value, !!window.changed]")
                self.assertEqual(state['value'], ['30', False])
        self.call('fill', 'input', '60')
        self.assertEqual(self.call('eval', "return document.querySelector('input').value")['value'], '60')

    def test_type_does_not_append_twice_if_the_editor_hides_its_input_events(self):
        self.srv.page('/quiet-editor', """<!doctype html><input id=note value=West>
<script>
window.keys = 0;
addEventListener('keydown', e => { if (e.isTrusted) window.keys++; }, true);
for (const type of ['beforeinput', 'input'])
  addEventListener(type, e => { if (!window.keys) e.stopImmediatePropagation(); }, true);
</script>""")
        self.call('open', self.srv.url('/quiet-editor'))
        self.call('type', ' End', '--target', '#note')
        self.assertEqual(self.call('eval', "return [document.querySelector('#note').value, window.keys]")['value'],
                         ['West End', 0])
        self.call('eval', "document.querySelector('input').setSelectionRange(1, 1); return true")
        self.call('type', 'X')
        self.assertEqual(self.call('eval', "return [document.querySelector('input').value, window.keys]")['value'],
                         ['WXest End', 0])

    def test_a_cancelled_edit_is_not_an_input_or_an_invitation_to_retry(self):
        self.srv.page('/declined', """<input value=West><script>
window.calls = 0;
document.querySelector('input').onbeforeinput = e => { e.preventDefault(); window.calls++; };
</script>""")
        for value in ['East', '']:
            with self.subTest(value=value):
                self.call('open', self.srv.url('/declined'))
                result = self.umbra('fill', 'input', value)
                self.assertEqual(self.call('eval', "return [window.calls, document.querySelector('input').value]")['value'],
                                 [1, 'West'])
                self.assertExit(result, 2)
                self.assertSays(result, 'input')

    def test_a_mask_collapsing_the_selection_cannot_turn_a_fill_into_an_insert(self):
        self.srv.page('/mask', """<input value=West><script>
const field = document.querySelector('input');
window.keys = 0;
field.onkeydown = () => window.keys++;
field.onselect = () => { if (field.selectionEnd > field.selectionStart) field.setSelectionRange(0,0); };
</script>""")
        for value in ['East', '']:
            with self.subTest(value=value):
                self.call('open', self.srv.url('/mask'))
                result = self.umbra('fill', 'input', value)
                self.assertEqual(self.call('eval', "return [window.keys, document.querySelector('input').value]")['value'],
                                 [0, 'West'])
                self.assertExit(result, 2)
                self.assertSays(result, 'selection')

    def test_a_longer_draft_with_the_same_selection_cannot_receive_a_partial_fill(self):
        self.srv.page('/suggest', """<input value=West><script>
const field = document.querySelector('input');
window.edits = 0;
field.oninput = () => window.edits++;
field.onselect = () => {
  if (field.selectionEnd <= field.selectionStart) return;
  field.onselect = null;
  field.value = 'West End';
  field.setSelectionRange(0, 4);
};
</script>""")
        for value in ['East', '']:
            with self.subTest(value=value):
                self.call('open', self.srv.url('/suggest'))
                result = self.umbra('fill', 'input', value)
                state = self.call('eval', "return [window.edits, document.querySelector('input').value]")
                self.assertEqual(state['value'], [0, 'West End'])
                self.assertExit(result, 2)
                self.assertSays(result, 'selection')

    def test_a_new_suggestion_in_an_email_field_cannot_take_the_pending_fill(self):
        self.srv.page('/complete', """<input type=email value=west><script>
const field = document.querySelector('input');
window.edits = 0;
field.oninput = () => window.edits++;
field.onselect = () => {
  field.onselect = null;
  field.value = 'east';
};
</script>""")
        for value in ['north', '']:
            with self.subTest(value=value):
                self.call('open', self.srv.url('/complete'))
                result = self.umbra('fill', 'input', value)
                state = self.call('eval', "return [window.edits, document.querySelector('input').value]")
                self.assertEqual(state['value'], [0, 'east'])
                self.assertExit(result, 2)
                self.assertSays(result, 'selection')

    def test_a_cancelled_backspace_cannot_clear_the_draft_with_a_setter(self):
        self.srv.page('/keep', """<input value=West><script>
const field = document.querySelector('input');
window.edits = 0;
field.oninput = () => window.edits++;
field.onkeydown = e => {
  if (e.key === 'Backspace') e.preventDefault();
};
</script>""")
        self.call('open', self.srv.url('/keep'))
        result = self.umbra('fill', 'input', '')
        state = self.call('eval', "return [window.edits, document.querySelector('input').value]")
        self.assertEqual(state['value'], [0, 'West'])
        self.assertExit(result, 2)
        self.assertSays(result, 'input')

    def test_press_can_target_an_explicitly_focusable_body(self):
        self.srv.page('/game', """<body tabindex=0><input><script>
document.querySelector('input').focus();
document.body.focus();
window.keys = [];
document.body.onkeydown = e => { if (e.isTrusted) window.keys.push(e.target.localName); };
</script>""")
        self.call('open', self.srv.url('/game'))
        self.call('press', 'x', '--target', 'body')
        self.assertEqual(self.call('eval', 'return window.keys')['value'], ['body'])

    def test_fill_stops_if_a_rich_editor_collapses_the_selection(self):
        self.srv.page('/rich', """<!doctype html><div contenteditable>West</div>
<script>
const editor = document.querySelector('div');
document.onselectionchange = () => {
  if (!getSelection().isCollapsed) getSelection().collapseToEnd();
};
</script>""")
        for value in ['East', '']:
            with self.subTest(value=value):
                self.call('open', self.srv.url('/rich'))
                result = self.umbra('fill', 'div', value)
                self.assertEqual(self.call('eval', "return document.querySelector('div').innerText")['value'], 'West')
                self.assertExit(result, 2)
                self.assertSays(result, 'selection')

    def test_fill_does_not_send_input_if_selecting_text_moves_focus(self):
        self.srv.page('/choose-time', """<!doctype html>
<input id=wanted value=Morning><input id=other value=Evening>
<script>
const [first, other] = document.querySelectorAll('input');
window.wrong = 0;
for (const type of ['keydown', 'beforeinput', 'input'])
  other.addEventListener(type, e => { if (e.isTrusted) window.wrong++; });
first.onselect = () => { if (first.selectionEnd > first.selectionStart) other.focus(); };
</script>""")
        self.call('open', self.srv.url('/choose-time'))
        result = self.umbra('fill', '#wanted', 'Noon')
        state = self.call('eval', """
return [document.activeElement.id, window.wrong, ...Array.from(document.querySelectorAll('input'), el => el.value)]""")
        self.assertEqual(state['value'], ['other', 0, 'Morning', 'Evening'])
        self.assertExit(result, 2)
        self.assertSays(result, 'focus')

    def test_a_labeled_field_can_format_its_input_and_move_focus_after_delivery(self):
        self.srv.page('/format', """<!doctype html>
<label id=label>Town<input id=town></label><input id=next>
<script>
const town = document.querySelector('#town');
window.inputs = 0;
town.oninput = e => {
  if (e.isTrusted) inputs++;
  town.value = town.value.toUpperCase();
  document.querySelector('#next').focus();
};
</script>""")
        self.call('open', self.srv.url('/format'))
        outcome = self.call('fill', '#label', 'Bath')
        self.assertTrue(outcome['trusted'])
        self.assertEqual(self.call('eval', 'return [inputs, town.value, document.activeElement.id]')['value'],
                         [1, 'BATH', 'next'])

    def test_nothing_changed_adds_nothing(self):
        result = self.call('hover', 'text=Inbox')
        self.assertNotIn('changed', result)
        self.assertNotIn('changed:', self.umbra('hover', 'text=Inbox').text)

    def test_a_late_render_inside_the_wait_is_caught(self):
        self.assertExit(self.umbra('open', self.srv.url('/late')), 0)
        result = self.call('click', '#go')
        self.assertIn('Later one', '\n'.join(result['changed']))

    def test_a_menu_opened_by_a_timer_after_hover_is_reported(self):
        self.srv.page('/delayed', '<title>d</title><ul><li id=m>Products<ul id=sub style="display:none">'
                      '<li><a href="#p">Phones</a></li><li><a href="#t">Tablets</a></li></ul></li></ul>'
                      '<script>m.addEventListener("mouseover", () => setTimeout(() => sub.style.display = "block", 350))</script>')
        self.assertExit(self.umbra('open', self.srv.url('/delayed')), 0)
        result = self.call('hover', 'text=Products')
        text = '\n'.join(result['changed'])
        self.assertRegex(text, r'link "Phones" \[ref=e\d+\]')
        self.assertRegex(text, r'link "Tablets" \[ref=e\d+\]')

    def test_background_timers_do_not_slow_actions(self):
        self.srv.page('/busy', '<title>b</title><button id=b>Go</button><div id=n>0</div>'
                      '<script>setInterval(() => {}, 100); setTimeout(() => {}, 5000);'
                      'b.addEventListener("click", () => { n.textContent = "1"; setTimeout(() => {}, 5000); setInterval(() => {}, 50) })</script>')
        self.assertExit(self.umbra('open', self.srv.url('/busy')), 0)
        times = sorted(self.umbra('click', '#b').elapsed for _ in range(7))
        self.assertLess(times[3], 0.4, times)

    def test_an_action_on_a_huge_page_does_not_listen_for_wheel_events(self):
        # WebKit restyles the whole document when a wheel listener comes or goes. A page cannot see Umbra's
        # listeners, but one that heard this page-made wheel event would turn `trusted` false.
        self.srv.page('/huge', '<title>h</title><button id=b>Go</button><p id=out>idle</p><div id=rows></div>'
                      '<script>rows.innerHTML = "<div><span>Row</span><b>x</b><i>y</i></div>".repeat(15000);'
                      'b.addEventListener("click", () => { out.textContent = "clicked";'
                      'b.dispatchEvent(new WheelEvent("wheel", { bubbles: true, deltaY: 1 })) })</script>')
        self.assertExit(self.umbra('open', self.srv.url('/huge')), 0)
        self.assertGreater(self.call('eval', 'return document.querySelectorAll("*").length')['value'], 60000)
        result = self.call('click', '#b')
        self.assertIn('clicked', '\n'.join(result['changed']))
        self.assertIs(result['trusted'], True)

    def test_scroll_after_a_click_sends_the_page_a_native_wheel(self):
        self.srv.page('/tall', '<title>t</title><button id=b>Go</button><div style="height: 5000px"></div>'
                      '<script>addEventListener("wheel", e => { window.wheel = e.isTrusted }, { passive: true })</script>')
        self.assertExit(self.umbra('open', self.srv.url('/tall')), 0)
        self.assertIs(self.call('click', '#b')['trusted'], True)
        self.assertEqual(self.call('scroll', '--dy', '300')['y'], 300)
        self.assertIs(self.call('eval', 'return window.wheel')['value'], True)

    def test_other_actions_report_too(self):
        self.srv.page('/form', '<title>f</title><input id=q aria-label=Query><div id=hint></div>'
                      '<select id=s aria-label=Pick><option>a<option>b</select>'
                      '<script>q.addEventListener("input", () => { hint.textContent = "typed " + q.value });'
                      's.addEventListener("change", () => { hint.textContent = "picked " + s.value })</script>')
        self.assertExit(self.umbra('open', self.srv.url('/form')), 0)
        self.assertIn('typed hello', '\n'.join(self.call('fill', '#q', 'hello')['changed']))
        self.assertIn('picked b', '\n'.join(self.call('select', '#s', 'b')['changed']))
        self.assertIn('typed hello!', '\n'.join(self.call('type', '!', '--target', '#q')['changed']))

    def test_the_summary_is_bounded(self):
        self.srv.page('/big', '<title>b</title><button id=g>Grow</button><ul id=l></ul>'
                      '<script>g.addEventListener("click", () => { for (let i = 0; i < 200; i++) '
                      'l.insertAdjacentHTML("beforeend", `<li><a href="#${i}">Item number ${i} with a long label</a></li>`) })</script>')
        self.assertExit(self.umbra('open', self.srv.url('/big')), 0)
        result = self.call('click', '#g')
        self.assertLessEqual(len(result['changed']), 21)
        self.assertLessEqual(len('\n'.join(result['changed'])), 1100)

    def test_checking_a_box_keeps_its_own_flag(self):
        self.srv.page('/box', '<title>c</title><label><input type=checkbox id=c> Agree</label>')
        self.assertExit(self.umbra('open', self.srv.url('/box')), 0)
        self.assertTrue(self.call('check', '#c')['toggled'])
        self.assertFalse(self.call('check', '#c')['toggled'])

    # Boxes

    def test_snapshot_boxes(self):
        outline = self.snapshot('--boxes')
        trash = self.line(outline, '"trash"')
        x, y, w, h = [int(v) for v in trash.split('box=')[1].split()[0].split(',')]
        self.assertGreater(w, 0)
        self.assertGreater(h, 0)
        self.assertGreaterEqual(y, 0)
        got = [round(float(v)) for v in self.umbra('get', self.ref(trash), '--attr', 'box').text.strip().split(',')]
        self.assertLessEqual(max(abs(a - b) for a, b in zip(got, [x, y, w, h])), 1)
        self.assertNotIn('box=', self.snapshot())


if __name__ == '__main__':
    unittest.main()
