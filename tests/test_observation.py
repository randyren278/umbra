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
