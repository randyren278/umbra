"""Cross-origin native frame evaluation/input and canvas coordinate input on localhost."""
import json
import re
import sys
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_umbra as base
from server import Server


class FrameTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.outer = Server()
        cls.inner = Server()
        cls.outer.page('/main', f'''<!doctype html><title>Frame parent</title>
<style>body{{margin:30px}} iframe{{border:3px solid black;width:700px;height:450px}}</style>
<iframe id=child src="{cls.inner.url('/child')}"></iframe><br><canvas id=canvas width=200 height=80></canvas>
<script>document.querySelector('#canvas').onclick=e=>window.canvasClick={{trusted:e.isTrusted,x:e.offsetX,y:e.offsetY}};</script>''')
        cls.inner.page('/child', f'''<!doctype html><title>Cross origin child</title><style>body{{margin:20px}} iframe{{width:450px;height:220px;border:5px solid black}}</style>
<label>Name<input id=name value=Before oninput="window.inputTrusted=event.isTrusted"></label>
<input id=secret type=password value=never-return-this><br>
<iframe src="{cls.outer.url('/grand')}"></iframe>''')
        cls.outer.page('/grand', '''<!doctype html><title>Nested grandchild</title>
<button id=button onclick="window.clicked=event.isTrusted">Grandchild button</button>
<label>Ready<input id=ready type=checkbox></label><p id=status>Before</p>
<table id=table><tr><td>Nested data</td></tr></table>
<select id=choice multiple oninput="window.selectInputs=(window.selectInputs||0)+1" onchange="window.selectChanges=(window.selectChanges||0)+1">
<option value=a selected>A</option><option value=b>B</option></select>''')
        cls.inner.page('/other', '<title>Replacement</title><button>Replacement</button>')

    @classmethod
    def tearDownClass(cls):
        cls.outer.close()
        cls.inner.close()

    def setUp(self):
        super().setUp()
        self.assertExit(self.umbra('open', self.outer.url('/main')), 0)

    def tearDown(self):
        self.umbra('stop')

    def result(self, *args):
        result = self.umbra(*args, '--json')
        self.assertExit(result, 0)
        return json.loads(result.text)

    def frame_id(self, url):
        frames = self.result('frames')['frames']
        self.assertGreaterEqual(len(frames), 3)
        return next(f['id'] for f in frames if f['url'] == url)

    def frame(self, frame_id, operation, **args):
        return self.result('frame', frame_id, operation, '--args', json.dumps(args))

    def test_native_cross_origin_snapshot_extraction_and_sop(self):
        child = self.frame_id(self.inner.url('/child'))
        grand = self.frame_id(self.outer.url('/grand'))
        self.assertIn('Name', self.frame(child, 'snapshot')['snapshot'])
        self.assertIn('Grandchild button', self.frame(grand, 'snapshot')['snapshot'])
        extracted = self.frame(grand, 'extract', target='#table', kind='table')
        self.assertEqual(extracted['data'][0]['cells'][0]['text'], 'Nested data')
        sop = self.result('eval', "return (() => {try {return !!document.querySelector('iframe').contentWindow.document.body} catch(e) {return e.name}})()")
        self.assertEqual(sop['value'], 'SecurityError')

    def test_trusted_click_and_check_in_nested_cross_origin_frame(self):
        grand = self.frame_id(self.outer.url('/grand'))
        click = self.frame(grand, 'click', target='#button')
        self.assertTrue(self.frame(grand, 'eval', script='return window.clicked')['value'])
        self.assertGreater(click['x'], 30)
        checked = self.frame(grand, 'check', target='#ready')
        self.assertTrue(checked['checked'])
        unchecked = self.frame(grand, 'uncheck', target='#ready')
        self.assertFalse(unchecked['checked'])

    def test_trusted_fill_and_password_redaction(self):
        child = self.frame_id(self.inner.url('/child'))
        result = self.frame(child, 'fill', target='#name', value='After')
        self.assertEqual(result['value'], 'After')
        self.assertTrue(result['trusted'])
        self.assertTrue(self.frame(child, 'eval', script='return window.inputTrusted')['value'])
        secret = self.frame(child, 'fill', target='#secret', value='replacement-secret')
        self.assertNotIn('never-return-this', json.dumps(secret))
        self.assertNotIn('replacement-secret', json.dumps(secret))

    def test_frame_watch_and_delta(self):
        grand = self.frame_id(self.outer.url('/grand'))
        first = self.frame(grand, 'observe')
        unchanged = self.frame(grand, 'observe', since=first['baseline'])
        self.assertFalse(unchanged['changed'])
        self.frame(grand, 'eval', script="setTimeout(()=>document.querySelector('#status').textContent='Later',600); true")
        watched = self.frame(grand, 'watch', target='#status', state='text', equals='Later', duration=2)
        self.assertTrue(watched['matched'])

    def selection(self, frame_id):
        return self.frame(frame_id, 'eval', script="return {values:[...document.querySelector('#choice').selectedOptions].map(o=>o.value),inputs:window.selectInputs||0,changes:window.selectChanges||0}")['value']

    def test_frame_select_can_explicitly_clear_a_single_menu(self):
        child = self.frame_id(self.inner.url('/child'))
        self.frame(child, 'eval', script="""
document.body.innerHTML = '<select><option>East</option><option selected>West</option></select>';
window.seen = [];
const field = document.querySelector('select');
field.oninput = field.onchange = e => seen.push([e.type, field.selectedIndex]);
return true""")
        result = self.frame(child, 'select', target='select', values=[])
        self.assertEqual(result['values'], [])
        self.assertEqual(self.frame(child, 'eval', script="return window.seen")['value'], [['input', -1], ['change', -1]])

    def test_frame_select_cannot_change_delivery_when_focusing_the_menu(self):
        child = self.frame_id(self.inner.url('/child'))
        self.frame(child, 'eval', script="""
document.body.innerHTML = '<select><option>East</option><option>West</option></select>';
const f = document.querySelector('select');
window.changes = 0;
f.onchange = () => window.changes++;
f.onfocus = () => { f.options[1].value = 'North'; };
return true""")
        result = self.umbra('frame', child, 'select', '--args', json.dumps({'target': 'select', 'values': ['West']}))
        state = self.frame(child, 'eval', script="return [document.querySelector('select').value, window.changes]")
        self.assertEqual(state['value'], ['East', 0])
        self.assertExit(result, 2)
        self.assertSays(result, 'snapshot')

    def test_frame_fill_distinguishes_an_attachment_from_an_empty_draft(self):
        child = self.frame_id(self.inner.url('/child'))
        for kind, shadow, cancel in [
                ('text', False, False), ('text', True, False), ('image', False, False),
                ('image', True, False), ('rule', False, False), ('image', False, True),
                ('blank', False, False), ('break', False, False)]:
            with self.subTest(kind=kind, shadow=shadow, cancel=cancel):
                self.frame(child, 'eval', script="""
document.body.innerHTML = '<div id=host></div>';
const host = document.querySelector('#host');
const root = SHADOW ? host.attachShadow({mode:'open'}) : host;
const draft = document.createElement('div');
draft.contentEditable = 'true';
draft.id = 'draft';
draft.style.minHeight = '45px';
draft.innerHTML = {text: 'old', image: '<img width=20 height=20>', rule: '<hr>', blank: '', break: '<br>'}[KIND];
root.append(draft);
let keys = 0, edits = 0;
draft.onkeydown = e => { if (e.key === 'Backspace') keys++; };
draft.onbeforeinput = e => { if (CANCEL) e.preventDefault(); };
draft.oninput = e => { if (e.isTrusted) edits++; };
window.report = () => [draft.innerText.trim(), !!draft.querySelector('img,hr'), keys, edits];
return true""".replace('SHADOW', json.dumps(shadow)).replace('KIND', json.dumps(kind)).replace('CANCEL', json.dumps(cancel)))
                value = 'new' if kind == 'text' else ''
                args = json.dumps({'target': '#draft', 'value': value})
                result = self.umbra('frame', child, 'fill', '--args', args)
                state = self.frame(child, 'eval', script='return window.report()')
                self.assertEqual(state['value'], [value, cancel, int(kind in ('image', 'rule')),
                                                  int(not cancel and kind in ('text', 'image', 'rule'))])
                self.assertExit(result, 2 if cancel else 0)

    def test_clearing_an_empty_frame_draft_leaves_previous_tags_alone(self):
        child = self.frame_id(self.inner.url('/child'))
        for start in ['', 'East']:
            with self.subTest(start=start):
                self.frame(child, 'eval', script="""
document.body.innerHTML = '<input><output>Library</output>';
const field = document.querySelector('input');
field.value = START;
field.onkeydown = e => {
  if (e.key === 'Backspace' && !field.value) document.querySelector('output').value = '';
};
return true""".replace('START', json.dumps(start)))
                self.frame(child, 'fill', target='input', value='')
                state = self.frame(child, 'eval', script="return [document.querySelector('input').value,document.querySelector('output').value]")
                self.assertEqual(state['value'], ['', 'Library'])

    def test_frame_select_rejects_malformed_values_before_mutation(self):
        grand = self.frame_id(self.outer.url('/grand'))
        for options in ({}, {'values': None}, {'values': True}, {'values': 1},
                        {'values': 'b'}, {'values': ['b', 1]}, {'values': {'value': 'b'}}):
            with self.subTest(options=options):
                result = self.umbra('frame', grand, 'select', '--args', json.dumps({'target': '#choice', **options}))
                self.assertExit(result, 64)
                self.assertIn('values', result.err)
                self.assertEqual(self.selection(grand), {'values': ['a'], 'inputs': 0, 'changes': 0})

    def test_frame_select_accepts_values_and_explicit_empty_clear(self):
        grand = self.frame_id(self.outer.url('/grand'))
        self.assertEqual(self.frame(grand, 'select', target='#choice', values=['b'])['values'], ['b'])
        self.assertEqual(self.selection(grand), {'values': ['b'], 'inputs': 1, 'changes': 1})
        self.assertEqual(self.frame(grand, 'select', target='#choice', values=[])['values'], [])
        self.assertEqual(self.selection(grand), {'values': [], 'inputs': 2, 'changes': 2})

    def test_transformed_frame_and_unknown_operation_fail_explicitly(self):
        child = self.frame_id(self.inner.url('/child'))
        self.result('eval', "document.querySelector('iframe').style.transform='translateX(1px)'")
        result = self.umbra('frame', child, 'fill', '--args', json.dumps({'target': '#name', 'value': 'After'}))
        self.assertExit(result, 2)
        self.assertIn('geometry', result.err)
        self.assertEqual(self.frame(child, 'eval', script="return document.querySelector('#name').value")['value'], 'Before')
        self.assertExit(self.umbra('frame', child, 'unsupported'), 64)

    def test_frame_fill_respects_cancelled_input_and_changed_selection(self):
        child = self.frame_id(self.inner.url('/child'))
        for mode in ['cancel', 'collapse', 'complete']:
            for value in ['East', '']:
                with self.subTest(mode=mode, value=value):
                    self.frame(child, 'eval', script="""
document.body.innerHTML = '<input value=West>';
const field = document.querySelector('input');
if (MODE === 'cancel') field.onbeforeinput = e => e.preventDefault();
else if (MODE === 'complete') field.onselect = () => {
  if (field.selectionEnd <= field.selectionStart) return;
  field.onselect = null;
  field.value = 'West End';
  field.setSelectionRange(0, 4);
};
else field.onselect = () => { if (field.selectionEnd > field.selectionStart) field.setSelectionRange(0,0); };
return true""".replace('MODE', json.dumps(mode)))
                    result = self.umbra('frame', child, 'fill', '--args', json.dumps({'target': 'input', 'value': value}))
                    state = self.frame(child, 'eval', script="return document.querySelector('input').value")
                    self.assertEqual(state['value'], 'West End' if mode == 'complete' else 'West')
                    self.assertExit(result, 2)
                    self.assertSays(result, 'input' if mode == 'cancel' else 'selection')

    def test_type_reaches_one_focused_editor_in_an_embedded_page(self):
        child = self.frame_id(self.inner.url('/child'))
        self.frame(child, 'eval', script="""
document.body.innerHTML = '<input value=West><input value=East>';
const [first, second] = document.querySelectorAll('input');
first.focus();
first.setSelectionRange(1,1);
first.oninput = e => { if (e.isTrusted) second.focus(); };
return true""")
        self.result('type', 'abc')
        state = self.frame(child, 'eval', script="return Array.from(document.querySelectorAll('input'), f => f.value)")
        self.assertEqual(state['value'], ['Wabcest', 'East'])

    def test_type_reports_when_a_focused_frame_accepts_only_one_character(self):
        child = self.frame_id(self.inner.url('/child'))
        self.frame(child, 'eval', script="""
document.body.innerHTML = '<input maxlength=1><input>';
const [first, second] = document.querySelectorAll('input');
first.focus();
first.oninput = () => second.focus();
return true""")
        result = self.umbra('type', '42')
        self.assertExit(result, 2)
        self.assertSays(result, 'field length limit', 'No text sent')
        state = self.frame(child, 'eval', script="return Array.from(document.querySelectorAll('input'), f => f.value)")
        self.assertEqual(state['value'], ['', ''])
        self.result('type', '4')
        state = self.frame(child, 'eval', script="return Array.from(document.querySelectorAll('input'), f => f.value)")
        self.assertEqual(state['value'], ['4', ''])

    def test_scripted_frame_edit_keeps_the_unsaved_tab_during_reclaim(self):
        child = self.frame_id(self.inner.url('/child'))
        self.frame(child, 'eval', script="""
document.body.innerHTML = '<input>';
const t = document.querySelector('input');
t.onbeforeinput = e => { e.preventDefault(); t.value = e.data; };
t.focus();
return true""")
        result = self.result('type', 'X')
        self.assertFalse(result['trusted'])
        self.assertNotIn('value', result)
        self.assertEqual(self.frame(child, 'eval', script="return document.querySelector('input').value")['value'], 'X')
        self.result('open', self.outer.url('/main'), '--new', '--tab', 'clean')
        time.sleep(5.2)  # critical reclaim starts after five idle seconds
        self.result('runtime', '--reclaim')
        self.assertEqual([t['tab'] for t in self.result('tabs')['tabs']], ['main'])
        self.assertEqual(self.result('frame', child, 'eval', '--args', json.dumps({
            'script': "return document.querySelector('input').value"}), '--tab', 'main')['value'], 'X')

    def test_type_in_a_quiet_embedded_editor_uses_the_selection_once(self):
        child = self.frame_id(self.inner.url('/child'))
        self.frame(child, 'eval', script="""
document.body.innerHTML = '<input value=West>';
const field = document.querySelector('input');
field.focus();
field.setSelectionRange(1,3);
for (const name of ['beforeinput', 'input']) addEventListener(name, e => e.stopImmediatePropagation(), true);
return true""")
        result = self.result('type', 'abc')
        self.assertFalse(result['trusted'])
        self.assertEqual(self.frame(child, 'eval', script="return document.querySelector('input').value")['value'], 'Wabct')

    def test_type_replaces_a_selection_across_quiet_rich_text_nodes_once(self):
        child = self.frame_id(self.inner.url('/child'))
        self.frame(child, 'eval', script="""
document.body.innerHTML = '<div contenteditable>We<b>st</b></div>';
const field = document.querySelector('div');
field.focus();
getSelection().setBaseAndExtent(field.firstChild, 1, field.lastChild.firstChild, 1);
for (const name of ['beforeinput', 'input']) addEventListener(name, e => e.stopImmediatePropagation(), true);
return true""")
        result = self.umbra('type', 'abc', '--json')
        state = self.frame(child, 'eval', script="return document.querySelector('div').innerText")
        self.assertEqual(state['value'], 'Wabct')
        self.assertExit(result, 0)
        self.assertIs(json.loads(result.text)['trusted'], False)

    def test_a_cancelled_edit_over_the_same_text_cannot_confirm_delivery(self):
        child = self.frame_id(self.inner.url('/child'))
        self.frame(child, 'eval', script="""
document.body.innerHTML = '<div contenteditable>We<b>st</b></div>';
const field = document.querySelector('div');
field.focus();
getSelection().setBaseAndExtent(field.firstChild, 1, field.lastChild.firstChild, 1);
field.onbeforeinput = e => e.preventDefault();
return true""")
        result = self.umbra('type', 'es')
        self.assertEqual(self.frame(child, 'eval', script='return getSelection().toString()')['value'], 'es')
        self.assertExit(result, 2)
        self.assertSays(result, 'input')

    def test_a_focused_embedded_picker_refuses_keys_and_points_to_select(self):
        child = self.frame_id(self.inner.url('/child'))
        self.frame(child, 'eval', script="""
document.body.innerHTML = '<select><option>East</option><option>West</option></select>';
const field = document.querySelector('select');
field.focus();
window.keys = 0;
field.onkeydown = e => { e.preventDefault(); window.keys++; };
return true""")
        for args in [('type', 'x'), ('press', 'Space')]:
            with self.subTest(args=args):
                result = self.umbra(*args)
                self.assertExit(result, 64)
                self.assertSays(result, 'select')
        self.assertEqual(self.frame(child, 'eval', script='return window.keys')['value'], 0)

    def test_frame_input_stops_after_selection_moves_to_a_sibling(self):
        grand = self.frame_id(self.outer.url('/grand'))
        for value in ['Evening', '']:
            with self.subTest(value=value):
                self.frame(grand, 'eval', script="""
document.body.innerHTML = '<input id=wanted value=Morning><input id=other value=Noon>';
const [field, other] = document.querySelectorAll('input');
window.wrong = 0;
for (const type of ['beforeinput', 'input', 'keydown'])
  other.addEventListener(type, e => { if (e.isTrusted) window.wrong++; });
field.onselect = () => { if (field.selectionEnd > field.selectionStart) other.focus(); };
return true""")
                args = json.dumps({'target': '#wanted', 'value': value})
                result = self.umbra('frame', grand, 'fill', '--args', args)
                state = self.frame(grand, 'eval', script="""
return [document.activeElement.id, window.wrong, ...Array.from(document.querySelectorAll('input'), el => el.value)]""")
                self.assertEqual(state['value'], ['other', 0, 'Morning', 'Noon'])
                self.assertExit(result, 2)
                self.assertSays(result, 'focus')

    def test_frame_fill_cannot_count_an_unrelated_input_as_delivery(self):
        grand = self.frame_id(self.outer.url('/grand'))
        self.frame(grand, 'eval', script="""
const field = document.createElement('input');
field.id = 'reservation';
field.value = 'Morning';
document.body.prepend(field);
window.intercepted = 0;
addEventListener('beforeinput', e => {
  if (e.target !== field) return;
  window.intercepted++;
  e.preventDefault();
  e.stopImmediatePropagation();
  document.body.dispatchEvent(new Event('input', {bubbles:true}));
}, true);
return true""")
        args = json.dumps({'target': '#reservation', 'value': 'Evening'})
        result = self.umbra('frame', grand, 'fill', '--args', args)
        state = self.frame(grand, 'eval', script="return [window.intercepted, document.querySelector('#reservation').value]")
        self.assertEqual(state['value'], [1, 'Morning'])
        self.assertExit(result, 2)
        self.assertSays(result, 'input')

    def test_frame_body_editor_loses_focus_to_a_parent_field(self):
        grand = self.frame_id(self.outer.url('/grand'))
        self.result('eval', """
const other = document.createElement('input');
other.value = 'Evening';
window.events = 0;
for (const type of ['keydown', 'beforeinput', 'input'])
  other.addEventListener(type, e => { if (e.isTrusted) window.events++; });
document.body.append(other);
return true""")
        self.frame(grand, 'eval', script="""
document.body.textContent = 'Draft';
document.body.contentEditable = 'true';
document.body.onclick = () => top.document.querySelector('input').focus();
return true""")
        result = self.umbra('frame', grand, 'fill', '--args', json.dumps({'target': 'body', 'value': 'Lunch'}))
        top = self.result('eval', 'return [window.events, document.activeElement.value]')
        self.assertEqual(top['value'], [0, 'Evening'])
        self.assertExit(result, 2)
        self.assertSays(result, 'focus')
        self.assertEqual(self.frame(grand, 'eval', script='return document.body.innerText.trim()')['value'], 'Draft')
        self.frame(grand, 'eval', script='document.body.onclick = null; return true')
        self.frame(grand, 'fill', target='body', value='Lunch')
        self.assertEqual(self.frame(grand, 'eval', script='return document.body.innerText.trim()')['value'], 'Lunch')

    def test_frame_fill_stops_when_focus_moves_to_a_parent_field(self):
        grand = self.frame_id(self.outer.url('/grand'))
        self.result('eval', """
const other = document.createElement('input');
other.value = 'evening';
window.events = 0;
for (const type of ['keydown', 'beforeinput', 'input'])
  other.addEventListener(type, e => { if (e.isTrusted) window.events++; });
document.body.append(other);
return true""")
        self.frame(grand, 'eval', script="""
const field = document.createElement('input');
field.id = 'morning';
field.value = 'morning';
window.focuses = 0;
field.onfocus = () => { if (++window.focuses === 1) top.document.querySelector('input').focus(); };
document.body.prepend(field);
return true""")
        result = self.umbra('frame', grand, 'fill', '--args', json.dumps({'target': '#morning', 'value': 'noon'}))
        self.assertExit(result, 2)
        self.assertSays(result, 'focus')
        state = self.frame(grand, 'eval', script="return [window.focuses, document.querySelector('#morning').value]")
        self.assertEqual(state['value'], [1, 'morning'])
        top = self.result('eval', 'return [window.events, document.activeElement.value]')
        self.assertEqual(top['value'], [0, 'evening'])

    def test_frame_get_of_a_missing_or_malformed_target_fails_like_get(self):
        grand = self.frame_id(self.outer.url('/grand'))
        self.assertEqual(self.frame(grand, 'get', target='#button')['name'], 'Grandchild button')
        for target, code, said in [('#nothing-here', 2, 'nothing matches #nothing-here'), ('[[', 64, 'not a valid CSS selector')]:
            with self.subTest(target):
                result = self.umbra('frame', grand, 'get', '--args', json.dumps({'target': target}))
                self.assertExit(result, code)
                self.assertIn(said, result.err)

    def assert_frame_hover_refused(self, url, setup):
        self.result('pointer', 'move', '--x', '5', '--y', '5')
        pages = (self.outer.url('/main'), self.inner.url('/child'), self.outer.url('/grand'))
        ids = {page: self.frame_id(page) for page in pages}
        for frame in ids.values():
            self.frame(frame, 'eval', script='''
                window.presses = [];
                for (const type of ['pointerdown', 'mousedown', 'mouseup', 'click'])
                    document.addEventListener(type, e => window.presses.push([type, e.target.id]), true);
            ''')
        target = ids[url]
        self.frame(target, 'eval', script=setup)
        ready = self.frame(target, 'watch', target='#wanted', state='visible', duration=3)
        self.assertTrue(ready['matched'])
        result = self.umbra('frame', target, 'click', '--args', json.dumps({'target': ready['ref']}))
        self.assertIs(self.frame(target, 'eval', script='return window.changed')['value'], True)
        for page, frame in ids.items():
            self.assertEqual(self.frame(frame, 'eval', script='return window.presses')['value'], [], page)
        self.assertExit(result, 2)
        self.assertSays(result, 'no click sent')

    def test_frame_click_refuses_target_removed_on_hover(self):
        self.assert_frame_hover_refused(self.inner.url('/child'), '''
            const other = document.createElement('button');
            other.style.cssText = 'position:fixed;left:32px;top:24px;width:152px;height:52px';
            const wanted = other.cloneNode();
            other.id = 'other';
            wanted.id = 'wanted';
            document.body.append(other, wanted);
            wanted.onmouseover = e => {
                if (!e.isTrusted) return;
                wanted.remove();
                window.changed = document.elementFromPoint(e.clientX, e.clientY) === other;
            };
        ''')

    def test_frame_click_refuses_ancestor_covered_on_hover(self):
        # The grandchild can synchronously cover the top frame through a cross-origin parent.
        self.assert_frame_hover_refused(self.outer.url('/grand'), '''
            const wanted = document.querySelector('#button');
            wanted.id = 'wanted';
            wanted.onmouseover = e => {
                if (!e.isTrusted) return;
                const cover = top.document.createElement('button');
                cover.id = 'cover';
                cover.style.cssText = 'position:fixed;inset:0;width:100%;height:100%';
                top.document.body.append(cover);
                const rect = top.document.querySelector('#child').getBoundingClientRect();
                window.changed = top.document.elementFromPoint(rect.left + 10, rect.top + 10) === cover;
            };
        ''')

    def test_frame_click_refuses_ancestor_scaled_on_hover(self):
        self.assert_frame_hover_refused(self.outer.url('/grand'), '''
            const wanted = document.querySelector('#button');
            wanted.id = 'wanted';
            wanted.onmouseover = e => {
                if (!e.isTrusted) return;
                const host = top.document.querySelector('#child');
                host.style.transformOrigin = '0 0';
                host.style.scale = '2';
                window.changed = host.getBoundingClientRect().width > host.offsetWidth * 1.9;
            };
        ''')

    def test_ancestor_overlay_refuses_native_click(self):
        grand = self.frame_id(self.outer.url('/grand'))
        self.result('eval', "const overlay=document.createElement('div'); overlay.style='position:fixed;inset:0;background:transparent;z-index:99999';document.body.append(overlay)")
        result = self.umbra('frame', grand, 'click', '--args', json.dumps({'target': '#button'}))
        self.assertExit(result, 2)
        self.assertIn('covered', result.err)
        self.assertFalse(self.frame(grand, 'eval', script='return window.clicked === true')['value'])

    def test_frame_navigation_invalidates_old_handle(self):
        child = self.frame_id(self.inner.url('/child'))
        self.frame(child, 'eval', script='location.href=' + json.dumps(self.inner.url('/other')))
        self.inner.wait_for('/other')
        self.result('wait', '--ms', '200')
        frames = self.result('frames')['frames']
        replacement = [f for f in frames if f['url'] == self.inner.url('/other')]
        self.assertEqual(len(replacement), 1)
        self.assertNotEqual(replacement[0]['id'], child)
        self.assertExit(self.umbra('frame', child, 'snapshot'), 64)

    def test_popup_frames_belong_to_popup_tab(self):
        before = self.result('frames')['frames']
        self.result('eval', 'window.open(' + json.dumps(self.inner.url('/other')) + ')')
        tabs = self.result('tabs')['tabs']
        self.assertEqual(len(tabs), 2)
        popup = next(t for t in tabs if t['url'] == self.inner.url('/other'))
        frames = self.result('frames', '--tab', popup['tab'])['frames']
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]['url'], self.inner.url('/other'))
        parent = next(t for t in tabs if t['url'] == self.outer.url('/main'))
        after = self.result('frames', '--tab', parent['tab'])['frames']
        self.assertEqual({f['id'] for f in before}, {f['id'] for f in after})

    def test_canvas_pointer_trusted_and_validated(self):
        box = self.result('eval', "return (() => {const r=document.querySelector('#canvas').getBoundingClientRect();return {x:r.x+50,y:r.y+30}})()")['value']
        self.result('pointer', 'click', '--x', str(box['x']), '--y', str(box['y']))
        click = self.result('eval', 'return window.canvasClick')['value']
        self.assertTrue(click['trusted'])
        self.assertAlmostEqual(click['x'], 50, delta=2)
        self.assertAlmostEqual(click['y'], 30, delta=2)
        self.assertExit(self.umbra('pointer', 'click', '--x', '-1', '--y', '0'), 64)


class FrameLookTests(base.UmbraCase):
    """--look names the frame of a widget from another site. It shows nothing from inside it."""

    def setUp(self):
        super().setUp()
        self.outer, self.inner = Server(), Server()
        self.addCleanup(self.outer.close)
        self.addCleanup(self.inner.close)
        self.addCleanup(self.umbra, 'stop')
        self.inner.page('/slots', """<!doctype html><button onclick="book('10:00')">10:00</button>
<button onclick="book('14:30')">14:30</button><script>
const place = parent.frames[0] === window ? 'first' : 'second';
const book = time => fetch('/book-' + place + '-' + time.replace(':', ''));
</script>""")
        for place in ('first', 'second'):
            for time_ in ('1000', '1430'):
                self.inner.page(f'/book-{place}-{time_}', 'booked')

    def look(self, body, *args):
        self.outer.page('/page', '<!doctype html><title>Pickup</title><h1>Pickup</h1>' + body)
        page = self.umbra('open', self.outer.url('/page'), '--look', *args)
        self.assertExit(page, 0)
        return page.text

    def bookings(self):
        return [r.path for r in self.inner.requests() if r.path.startswith('/book-')]

    def commands(self, text):
        """The commands the reply names, ready to run."""
        return [c.split() for c in re.findall(r'umbra (frame f\d+ snapshot(?: --tab \S+)?)', text)]

    def book(self, command, slot):
        shown = self.umbra(*command)
        self.assertExit(shown, 0)
        ref, = re.findall(rf'button "{slot}" \[ref=(e\d+)\]', shown.text)
        self.assertExit(self.umbra('frame', command[1], 'click', '--args', json.dumps({'target': ref}), *command[3:]), 0)

    def test_a_scheduler_from_another_site_is_booked_in_three_calls(self):
        for tab in ([], ['--tab', 'booking']):
            with self.subTest(tab=tab):
                before = len(self.bookings())
                url = self.inner.url('/slots')
                text = self.look(f'<iframe title="Times" src="{url}"></iframe>', *tab)
                command, = self.commands(text)
                self.assertEqual(command[3:], tab)
                self.assertIn(f'- iframe "Times" [cross-origin] [frame={command[1]}] → {url}\n', text)
                self.assertNotIn('14:30', text)
                self.book(command, '14:30')
                self.inner.wait_for('/book-first-1430', count=before + 1)
                time.sleep(0.2)
                self.assertEqual(self.bookings(), ['/book-first-1430'] * (before + 1))

    def test_two_widgets_at_one_address_have_their_own_ids(self):
        widget = f'src="{self.inner.url("/slots")}"></iframe>'
        text = self.look(f'<iframe title="North" {widget}<iframe title="South" {widget}')
        north, south = self.commands(text)
        self.assertNotEqual(north[1], south[1])
        self.assertIn(f'"South" [cross-origin] [frame={south[1]}]', text)
        self.book(south, '10:00')
        self.inner.wait_for('/book-second-1000')
        self.assertEqual(self.bookings(), ['/book-second-1000'])

    def test_hidden_and_tiny_frames_are_not_offered_and_the_rest_are_capped(self):
        src = f'src="{self.inner.url("/slots")}"'
        text = self.look(f"""<iframe title=Gone hidden {src}></iframe><iframe title=Pixel width=1 height=1 {src}></iframe>
<iframe title=Clear style="opacity:0" {src}></iframe><iframe title=Parked style="position:absolute;left:-9999px" {src}></iframe>
""" + ''.join(f'<iframe title="Shown {n}" width=90 height=60 {src}></iframe>' for n in range(4)))
        self.assertEqual(re.findall(r'iframe "([^"]+)" \[cross-origin\] \[frame=', text), ['Shown 0', 'Shown 1', 'Shown 2'])
        self.assertEqual(len(self.commands(text)), 3)
        self.assertIn('- iframe "Pixel" [cross-origin] → ', text)

    def test_a_page_without_widgets_reads_as_observe_shows_it(self):
        for body in ('<button>Go</button>', '<iframe title=Own srcdoc="<button>Go</button>"></iframe>'):
            with self.subTest(body=body):
                text = self.look(body)
                plain = self.umbra('observe', '--max', '6000', '--json')
                self.assertExit(plain, 0)
                self.assertTrue(text.rstrip('\n').endswith(json.loads(plain.text)['text'].rstrip('\n')), text)
                self.assertNotIn('frame=', text)
                self.assertEqual(self.commands(text), [])

    def test_an_id_from_before_the_frame_moved_on_is_refused(self):
        self.inner.page('/later', '<button onclick="fetch(\'/book-first-1000\')">10:00</button>')
        text = self.look(f'<button>Stay</button><iframe title="Times" src="{self.inner.url("/slots")}"></iframe>')
        old, = self.commands(text)
        self.assertExit(self.umbra('eval', """const frame = document.querySelector('iframe');
            return await new Promise(done => { frame.onload = () => done(true); frame.src = '""" + self.inner.url('/later') + "'; })"), 0)
        self.assertNotEqual(self.umbra(*old).code, 0)
        self.assertNotEqual(self.umbra('frame', old[1], 'click', '--args', '{"target":"button"}').code, 0)
        self.assertEqual(self.bookings(), [])
        again = self.umbra('click', 'text=Stay', '--look')
        self.assertExit(again, 0)
        new, = self.commands(again.text)
        self.assertNotEqual(new, old)
        self.book(new, '10:00')
        self.inner.wait_for('/book-first-1000')


if __name__ == '__main__':
    unittest.main()
