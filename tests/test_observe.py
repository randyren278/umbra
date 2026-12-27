"""Real-WebKit observation/extraction/watch tests on disposable localhost profiles."""
import json
import sys
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_umbra as base
from server import Server


PAGE = '''<!doctype html><title>Observe fixture</title>
<main><h1>Observation</h1><p id=message>Before</p>
<button id=change onclick="document.querySelector('#message').textContent='After'">Change</button>
<form id=form><label>Name<input id=name name=name value=Randy></label>
<label>Age<input name=age type=number value=24></label>
<label>Ready<input name=ready type=checkbox checked></label>
<input name=secret type=password value=never-return-this>
<input name=hidden type=hidden value=hidden-secret></form>
<table id=table><tr><th>Name</th><th>Time</th></tr><tr><td>Randy</td><td>10</td></tr></table>
<ul id=list><li>First</li><li>Second</li><li>Third</li></ul>
<section id=deep aria-label=Nested><div><div><button>Deep</button></div></div></section>
<div id=shadow></div></main>
<script>document.querySelector('#shadow').attachShadow({mode:'open'}).innerHTML='<button>Shadow</button>';</script>'''


class ObserveTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        cls.srv.page('/page', PAGE)
        cls.srv.page('/other', '<title>Other</title><button>New document</button>')

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        self.assertExit(self.umbra('open', self.srv.url('/page')), 0)

    def tearDown(self):
        self.umbra('stop')

    def result(self, *args):
        result = self.umbra(*args, '--json')
        self.assertExit(result, 0)
        return json.loads(result.text)

    def evaluate(self, expression):
        return self.result('eval', expression)

    def test_delta_reconstructs_snapshot_and_nochange(self):
        initial = self.result('observe')
        self.assertEqual(initial['mode'], 'full')
        unchanged = self.result('observe', '--since', initial['baseline'])
        self.assertEqual(unchanged['mode'], 'delta')
        self.assertFalse(unchanged['changed'])
        self.assertEqual(unchanged['patch']['delete'], 0)
        self.result('click', '#change')
        delta = self.result('observe', '--since', initial['baseline'])
        self.assertTrue(delta['changed'])
        patch = delta['patch']
        lines = initial['snapshot'].split('\n')
        lines[patch['start']:patch['start'] + patch['delete']] = patch['lines']
        self.assertEqual('\n'.join(lines), self.result('snapshot')['snapshot'])
        self.assertLess(len(unchanged['snapshot']), len(initial['snapshot']) // 2)

    def test_baselines_invalidate_after_navigation_options_or_eviction(self):
        first = self.result('observe')
        changed = self.result('observe', '--since', first['baseline'], '--scope', '#form')
        self.assertEqual(changed['reset'], 'options-changed')
        for _ in range(8):
            self.result('observe')
        self.assertEqual(self.result('observe', '--since', first['baseline'])['reset'], 'baseline-unavailable')
        self.result('open', self.srv.url('/other'))
        self.assertEqual(self.result('observe', '--since', changed['baseline'])['mode'], 'full')

    def test_budget_depth_and_shadow(self):
        full = self.result('observe')
        self.assertIn('Shadow', full['snapshot'])
        bounded = self.result('observe', '--max', '80')
        self.assertTrue(bounded['truncated'])
        self.assertLess(len(bounded['snapshot']), 250)
        shallow = self.result('snapshot', '--depth', '0')
        self.assertTrue(shallow['depthLimited'])
        self.assertNotIn('Deep', shallow['snapshot'])
        for flag, value in [('max', '0'), ('max', '100001'), ('depth', '-1'), ('depth', '1.5')]:
            self.assertExit(self.umbra('observe', '--' + flag, value), 64)

    def test_table_extraction_has_source_refs_and_limit(self):
        result = self.result('extract', '#table', '--kind', 'table', '--limit', '1')
        self.assertTrue(result['truncated'])
        self.assertEqual([v['text'] for v in result['data'][0]['cells']], ['Name', 'Time'])
        self.assertTrue(result['data'][0]['cells'][0]['header'])
        cell = result['data'][0]['cells'][0]['ref']
        self.assertIn('Name', self.result('get', cell)['name'])
        self.assertEqual(result['source']['url'], self.srv.url('/page'))

    def test_table_rowcount_cli_and_mcp(self):
        self.evaluate("""
const table = document.querySelector('#table');
table.innerHTML = '<thead><tr><th>Charge</th></tr></thead><tbody>' +
    [1,2,3,4,5,6].map(n => '<tr><td>' + n + '</td></tr>').join('') + '</tbody>';
""")
        ordinary = self.result('extract', '#table')
        self.assertNotIn('warnings', ordinary)
        self.assertFalse(ordinary['truncated'])
        self.assertEqual([r['cells'][0]['text'] for r in ordinary['data']], ['Charge', '1', '2', '3', '4', '5', '6'])
        self.evaluate("document.querySelector('#table').setAttribute('aria-rowcount', '13')")
        warning = 'The table reports 13 rows but contains 7 (including headers). Check the count before totaling.'
        plain = self.umbra('extract', '#table')
        self.assertExit(plain, 0)
        self.assertEqual(plain.err, warning + '\n')
        self.assertEqual(json.loads(plain.text), ordinary['data'])
        raw = self.umbra('extract', '#table', '--json')
        self.assertExit(raw, 0)
        self.assertEqual(raw.err, warning + '\n')
        reply = json.loads(raw.text)
        self.assertEqual(reply, {**ordinary, 'request': reply['request'], 'warnings': [warning]})

        request = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                   'params': {'name': 'extract', 'arguments': {'target': '#table'}}}
        mcp = self.umbra('mcp', input=json.dumps(request) + '\n')
        self.assertExit(mcp, 0)
        result = json.loads(mcp.text)['result']
        self.assertEqual(result['structuredContent']['warnings'], [warning])
        self.assertEqual(result['content'], [{'type': 'text', 'text': plain.text.rstrip('\n')},
                                             {'type': 'text', 'text': warning}])

    def test_table_rowcount_before_limit(self):
        for count, warning in [
                ('2', None),
                ('1', 'The table reports 1 row but contains 2 (including headers). Check the count before totaling.'),
                (' -1 ', 'The table reports an unknown row count. Check for more rows before totaling (2 present including headers).')]:
            with self.subTest(count=count):
                self.evaluate(f"document.querySelector('#table').setAttribute('aria-rowcount', '{count}')")
                result = self.result('extract', '#table', '--kind', 'table', '--limit', '1')
                self.assertTrue(result['truncated'])
                self.assertEqual([[c['text'] for c in r['cells']] for r in result['data']], [['Name', 'Time']])
                if warning:
                    self.assertEqual(result['warnings'], [warning])
                else:
                    self.assertNotIn('warnings', result)

    def test_table_rowcount_ignores_invalid_counts(self):
        for count in ('', '  ', '0', '-2', '3.5', '3e2', '4x', '9007199254740992'):
            with self.subTest(count=count):
                self.evaluate(f"document.querySelector('#table').setAttribute('aria-rowcount', '{count}')")
                result = self.umbra('extract', '#table', '--json')
                self.assertExit(result, 0)
                self.assertEqual(result.err, '')
                self.assertNotIn('warnings', json.loads(result.text))

    def test_table_rowcount_uses_own_rows(self):
        self.evaluate("""
document.querySelector('#table td').innerHTML = '<table id=inner aria-rowcount=8><tr><td>Detail</td></tr></table>' +
    '<div role=grid><div role=row></div></div>';
""")
        ordinary = self.result('extract', '#table')
        self.assertNotIn('warnings', ordinary)
        self.evaluate("document.querySelector('#table').setAttribute('aria-rowcount', '2')")
        self.assertNotIn('warnings', self.result('extract', '#table'))
        self.evaluate("document.querySelector('#table').setAttribute('aria-rowcount', '4')")
        result = self.result('extract', '#table')
        self.assertEqual(result['data'], ordinary['data'])
        self.assertEqual(result['warnings'], ['The table reports 4 rows but contains 2 (including headers). Check the count before totaling.'])
        self.assertEqual(self.result('extract', '#inner')['warnings'],
                         ['The table reports 8 rows but contains 1 (including headers). Check the count before totaling.'])

    def test_table_rowcount_explicit_grids(self):
        for role in ('table', 'grid', 'treegrid'):
            with self.subTest(role=role):
                self.evaluate(f"""
document.querySelector('#deep').innerHTML = '<div id=grid role={role} aria-rowcount=" 3 ">' +
    '<div role=row><span role=columnheader>Charge</span></div><div role=row><span role=cell>5</span></div></div>';
""")
                inferred = self.result('extract', '#grid')
                self.assertEqual(inferred['kind'], 'list')
                self.assertNotIn('warnings', inferred)
                result = self.result('extract', '#grid', '--kind', 'table')
                self.assertEqual([r['cells'][0]['text'] for r in result['data']], ['Charge', '5'])
                self.assertEqual(result['warnings'], ['The table reports 3 rows but contains 2 (including headers). Check the count before totaling.'])

    def test_form_types_and_password_redaction(self):
        result = self.result('extract', '#form')
        fields = {f['name']: f for f in result['data']}
        self.assertEqual(fields['name']['value'], 'Randy')
        self.assertEqual(fields['age']['value'], 24)
        self.assertIs(fields['ready']['value'], True)
        self.assertTrue(fields['secret']['redacted'])
        self.assertNotIn('value', fields['secret'])
        self.assertNotIn('hidden', fields)
        self.assertNotIn('never-return-this', json.dumps(result))
        self.assertNotIn('hidden-secret', json.dumps(result))

    def test_list_and_schema_rejection(self):
        schema = {'type': 'array', 'minItems': 3, 'items': {'type': 'object', 'required': ['text', 'ref'], 'properties': {'text': {'type': 'string'}, 'ref': {'type': 'string'}}, 'additionalProperties': False}}
        result = self.result('extract', '#list', '--schema', json.dumps(schema))
        self.assertEqual([r['text'] for r in result['data']], ['First', 'Second', 'Third'])
        for invalid in [{'type': 'array', 'minItems': 4}, {'type': 'object'}, {'items': {'pattern': 'x'}}, False]:
            result = self.umbra('extract', '#list', '--schema', json.dumps(invalid))
            self.assertExit(result, 2)
        self.assertExit(self.umbra('extract', '#list', '--schema', '{bad'), 64)

    def test_watch_events_match_mutation_and_input(self):
        self.evaluate("setTimeout(() => document.querySelector('#message').textContent='Later', 600); true")
        watched = self.result('watch', '#message', '--state', 'text', '--equals', 'Later', '--duration', '2')
        self.assertTrue(watched['matched'])
        self.assertEqual(watched['value'], 'Later')
        self.evaluate("setTimeout(() => {const x=document.querySelector('#name'); x.value='Changed'; x.dispatchEvent(new Event('input',{bubbles:true}));},600); true")
        watched = self.result('watch', '#name', '--state', 'value', '--equals', 'Changed', '--duration', '2')
        self.assertTrue(watched['matched'])

    def test_watch_expiry_and_removed_element(self):
        result = self.result('watch', '#missing', '--duration', '.1')
        self.assertFalse(result['matched'])
        self.assertLess(result['elapsed'], 1000)
        self.evaluate("setTimeout(() => document.querySelector('#message').remove(),600); true")
        result = self.result('watch', '#message', '--state', 'detached', '--duration', '2')
        self.assertTrue(result['matched'])
        self.assertExit(self.umbra('watch', 'body', '--duration', '26'), 64)
        self.assertExit(self.umbra('watch', 'body', '--state', 'text'), 64)

    def test_receipt_observes_fill_and_redacts_password(self):
        filled = self.result('fill', '#name', 'Ren', '--receipt')
        self.assertEqual(filled['receipt']['before']['value'], 'Randy')
        self.assertEqual(filled['receipt']['after']['value'], 'Ren')
        self.assertTrue(filled['receipt']['changed'])
        secret = self.result('fill', '[name=secret]', 'replacement-secret', '--receipt')
        self.assertNotIn('never-return-this', json.dumps(secret['receipt']))
        self.assertNotIn('replacement-secret', json.dumps(secret['receipt']))

    def cancel_running(self, request, *command, delay=.1):
        process = base.spawn(*command, '--request', request, profile=self.profile)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            tasks = self.result('tasks')['pending']
            if any(t['request'] == request and t['state'] == 'running' for t in tasks):
                break
            time.sleep(.01)
        else:
            self.fail('request did not enter running state')
        time.sleep(delay)
        self.result('cancel', request)
        out, err = process.communicate(timeout=3)
        self.assertEqual(process.returncode, 2, (out, err))

    def test_cancelled_delayed_click_never_fires_after_target_appears(self):
        self.evaluate("window.lateClicks=0; setTimeout(()=>{const b=document.createElement('button');b.id='late';b.textContent='Late';b.onclick=()=>window.lateClicks++;document.body.append(b)},700)")
        self.cancel_running('cancel-late-click', 'click', '#late')
        self.result('wait', '--ms', '900')
        self.assertEqual(self.result('eval', 'return window.lateClicks')['value'], 0)
        self.result('click', '#late')
        self.assertEqual(self.result('eval', 'return window.lateClicks')['value'], 1)

    def test_cancelled_fill_cannot_type_into_following_command(self):
        self.evaluate("setTimeout(()=>{const x=document.createElement('input');x.id='latefield';document.body.append(x)},700)")
        self.cancel_running('cancel-late-fill', 'fill', '#latefield', 'CANCELLED')
        began = time.monotonic()
        self.result('fill', '#name', 'Following')
        self.assertLess(time.monotonic() - began, 2, 'cancelled action did not release its queue')
        self.result('wait', '--ms', '900')
        self.assertEqual(self.result('eval', "return document.querySelector('#latefield').value")['value'], '')
        self.assertEqual(self.result('eval', "return document.querySelector('#name').value")['value'], 'Following')

    def force_key_fallback(self, name):
        # An editor can intercept insertText. Keep the field focused so the native
        # key fallback runs, then let the first real key through.
        self.evaluate("const field=document.createElement('input');field.id='" + name + "';document.body.append(field);"
                      "window.lateKeys=0;addEventListener('beforeinput',e=>{if(e.target===field&&!window.lateKeys){"
                      "e.preventDefault();e.stopImmediatePropagation();}},true)")

    def test_fallback_cannot_use_the_first_edit_to_confirm_a_cancelled_last_key(self):
        for event in ['keydown', 'beforeinput', 'capture']:
            with self.subTest(event=event):
                self.evaluate("""
document.body.innerHTML = '<input id=draft>';
const field = document.querySelector('#draft');
field.focus();
window.keysSeen = [];
const when = '""" + event + """';
addEventListener('keydown', e => {
    if (e.target !== field) return;
    window.keysSeen.push(e.key);
    if (when === 'capture' && window.keysSeen.length === 2) {
        e.preventDefault();
        e.stopImmediatePropagation();
    }
}, true);
addEventListener('beforeinput', e => {
    if (e.target === field && !window.keysSeen.length) {
        e.preventDefault();
        e.stopImmediatePropagation();
    }
}, true);
field.addEventListener(when, e => {
    if (window.keysSeen.length === 2) e.preventDefault();
});
return true""")
                result = self.umbra('type', 'xy', '--target', '#draft')
                state = self.evaluate('return [document.querySelector("#draft").value,window.keysSeen]')
                self.assertEqual(state['value'], ['x', ['x', 'y']])
                self.assertExit(result, 2)
                self.assertSays(result, 'input')

    def test_type_fallback_stops_if_the_editor_selects_the_draft(self):
        for event, value, keys in [('beforeinput', 'West', []), ('input', 'Westx', ['x']), ('rewind', 'Westx', ['x'])]:
            with self.subTest(event=event):
                self.evaluate("""
document.body.innerHTML = '<input id=draft value=West>';
const t = document.querySelector('#draft');
t.focus();
t.setSelectionRange(4, 4);
window.keysSeen = [];
t.onkeydown = e => window.keysSeen.push(e.key);
window.addEventListener('beforeinput', e => {
    if (e.target !== t) return;
    if (!window.keysSeen.length) {
        e.preventDefault();
        e.stopImmediatePropagation();
        if (t.dataset.when === 'beforeinput') t.select();
    }
}, true);
t.oninput = () => {
    if (t.dataset.when === 'input') t.select();
    if (t.dataset.when === 'rewind') t.setSelectionRange(0, 0);
};
t.dataset.when = '""" + event + """';
return true""")
                result = self.umbra('type', 'xy', '--target', '#draft')
                self.assertExit(result, 2)
                self.assertSays(result, 'selection')
                state = self.evaluate('return [document.querySelector("#draft").value,window.keysSeen]')
                self.assertEqual(state['value'], [value, keys])

    def test_key_fallback_can_type_in_the_middle_of_a_draft(self):
        self.force_key_fallback('draft')
        self.evaluate("""
const t = document.querySelector('#draft');
t.value = 'West';
t.focus();
t.setSelectionRange(1, 2);
t.onkeydown = () => ++window.lateKeys;
return true""")
        self.result('type', 'xyz')
        self.assertEqual(self.evaluate("return document.querySelector('#draft').value")['value'], 'Wxyzst')

    def test_a_formatting_editor_can_send_an_input_before_the_trusted_edit(self):
        self.evaluate("""
document.body.innerHTML = '<input id=town>';
const t = document.querySelector('#town');
t.onbeforeinput = () => t.dispatchEvent(new Event('input', {bubbles:true}));
window.changes = [];
t.oninput = e => {
    changes.push(e.isTrusted);
    if (e.isTrusted) t.value = t.value.toUpperCase();
};
return true""")
        result = self.result('fill', '#town', 'Bath')
        self.assertTrue(result['trusted'])
        self.assertEqual(self.evaluate('return [changes, document.querySelector("#town").value]')['value'],
                         [[False, True], 'BATH'])

    def test_typing_at_a_readonly_editor_cannot_follow_its_keys_to_another_field(self):
        self.evaluate("""
document.body.innerHTML = '<input id=review readonly value=West><input id=other>';
const review = document.querySelector('#review');
window.keyCount = 0;
review.onkeydown = () => { keyCount++; document.querySelector('#other').focus(); };
review.focus();
return true""")
        result = self.umbra('type', 'east')
        self.assertEqual(self.evaluate('return [keyCount, document.querySelector("#other").value]')['value'], [0, ''])
        self.assertExit(result, 2)
        self.assertSays(result, 'read-only')

    def test_targeted_type_cannot_replace_a_populated_field_with_no_caret_api(self):
        for kind, value, suffix in [('email', 'north', 'east'), ('number', '123', '4')]:
            with self.subTest(kind=kind):
                self.evaluate("""
document.body.innerHTML = '<input id=region type=""" + kind + """ value=""" + value + """>';
const field = document.querySelector('#region');
field.onclick = () => field.select();
return true""")
                result = self.umbra('type', suffix, '--target', '#region')
                self.assertEqual(self.evaluate('return document.querySelector("#region").value')['value'], value)
                self.assertExit(result, 2)
                self.assertSays(result, 'caret', 'fill')
                self.result('fill', '#region', value + suffix)
                self.assertEqual(self.evaluate('return document.querySelector("#region").value')['value'], value + suffix)

    def test_fill_rejects_a_synthetic_input_that_did_not_edit_the_field(self):
        self.evaluate("""
document.body.innerHTML = '<input id=draft value=West>';
const t = document.querySelector('#draft');
t.onbeforeinput = e => {
    e.preventDefault();
    t.dispatchEvent(new Event('input', {bubbles:true}));
};
return true""")
        result = self.umbra('fill', '#draft', 'East')
        self.assertExit(result, 2)
        self.assertEqual(self.evaluate('return document.querySelector("#draft").value')['value'], 'West')

    def test_focused_email_can_replace_a_full_selection_at_its_length_limit(self):
        for method in ('select', 'shortcut', 'other'):
            with self.subTest(method=method):
                self.evaluate("""
document.body.innerHTML = '<input id=mail type=email maxlength=7><p>north@x</p>';
const field = document.querySelector('#mail');
field.focus();
field.value = 'north@x';
window.edits = 0;
field.oninput = e => { if (e.isTrusted) window.edits++; };
if (METHOD === 'select') field.select();
if (METHOD === 'other') getSelection().selectAllChildren(document.querySelector('p'));
return true""".replace('METHOD', json.dumps(method)))
                if method == 'shortcut':
                    self.assertExit(self.umbra('press', 'Meta+a', '--target', '#mail'), 0)
                result = self.umbra('type', 'south@y')
                state = self.evaluate("return [document.querySelector('#mail').value, window.edits]")
                if method == 'other':
                    self.assertEqual(state['value'], ['north@x', 0])
                    self.assertExit(result, 2)
                else:
                    self.assertEqual(state['value'], ['south@y', 1])
                    self.assertExit(result, 0)

    def test_focused_email_does_not_truncate_typing(self):
        for limit in (6, 7):
            with self.subTest(limit=limit):
                self.evaluate("""
document.body.innerHTML = '<input id=draft type=email maxlength=""" + str(limit) + """>';
const t = document.querySelector('#draft');
t.focus();
// Assign after focus to put the caret at the end without setSelectionRange.
t.value = 'North';
window.edited = false;
t.oninput = () => { window.edited = true; };
return true""")
                result = self.umbra('type', 'xy')
                self.assertExit(result, 2 if limit == 6 else 0)
                state = self.evaluate("return [document.querySelector('#draft').value, window.edited]")
                self.assertEqual(state['value'], ['North', False] if limit == 6 else ['Northxy', True])

    def test_fill_rechecks_the_length_limit_after_select(self):
        for limit in (4, 5):
            with self.subTest(limit=limit):
                start = self.evaluate("""
document.body.innerHTML = '<input id=draft maxlength=8 value=West>';
const t = document.querySelector('#draft');
t.focus();
// WebKit may select the whole draft on focus. Start with a caret instead.
t.setSelectionRange(2, 2);
window.edited = false;
t.oninput = () => { window.edited = true; };
t.onselect = () => { if (t.selectionStart !== t.selectionEnd) t.maxLength = """ + str(limit) + """; };
return [t.selectionStart, t.selectionEnd, t.maxLength]""")
                self.assertEqual(start['value'], [2, 2, 8])
                result = self.umbra('fill', '#draft', 'North')
                self.assertExit(result, 2 if limit == 4 else 0)
                state = self.evaluate("const t = document.querySelector('#draft'); return [t.maxLength, t.value, window.edited]")
                self.assertEqual(state['value'], [4, 'West', False] if limit == 4 else [5, 'North', True])

    def test_range_fill_rechecks_focus_and_type(self):
        for mode in ('redirect', 'color', 'stable'):
            with self.subTest(mode=mode):
                self.evaluate("""
document.body.innerHTML = '<input id=level type=range value=25><input id=other value=West>';
const t = document.querySelector('#level'), other = document.querySelector('#other');
const mode = '""" + mode + """';
window.eventsSeen = [];
for (const el of [t, other]) {
    el.oninput = el.onchange = e => window.eventsSeen.push([el.id, e.type]);
}
t.onfocus = () => {
    if (mode === 'redirect') other.focus();
    if (mode === 'color') {
        t.type = 'color';
        t.value = '#112233';
    }
};
return true""")
                result = self.umbra('fill', '#level', '75')
                self.assertExit(result, 0 if mode == 'stable' else 2)
                state = self.evaluate("""
const t = document.querySelector('#level'), other = document.querySelector('#other');
return [t.type, t.value, other.value, document.activeElement === other, window.eventsSeen]""")
                if mode == 'redirect':
                    self.assertEqual(state['value'], ['range', '25', 'West', True, []])
                elif mode == 'color':
                    self.assertEqual(state['value'], ['color', '#112233', 'West', False, []])
                else:
                    self.assertEqual(state['value'], ['range', '75', 'West', False, [['level', 'input'], ['level', 'change']]])

    def test_cancelled_select_all_leaves_the_caret_where_the_field_put_it(self):
        for blocked in (True, False):
            with self.subTest(blocked=blocked):
                self.evaluate("""
document.body.innerHTML = '<input id=draft value=West>';
const field = document.querySelector('#draft');
field.focus();
field.setSelectionRange(2,2);
window.keyed = 0;
field.onkeydown = e => {
  if (e.metaKey && e.key.toLowerCase() === 'a') {
    window.keyed++;
    if (BLOCKED) { e.preventDefault(); e.stopPropagation(); }
  }
};
return true""".replace("BLOCKED",json.dumps(blocked)))
                result = self.umbra('press','Meta+a','--target','#draft')
                state = self.evaluate("const t=document.querySelector('#draft'); return [keyed,t.selectionStart,t.selectionEnd,t.value]")
                self.assertEqual(state['value'], [1, 2, 2, 'West'] if blocked else [1, 0, 4, 'West'])
                self.assertExit(result,0)

    def test_fill_fallback_stops_if_the_first_key_moves_focus(self):
        # A different control updating during the intercepted insertion is not delivery.
        self.evaluate("addEventListener('beforeinput', () => document.querySelector('#name')"
                      ".dispatchEvent(new Event('input', {bubbles: true})), true)")
        self.force_key_fallback('field')
        self.evaluate("""
const field = document.querySelector('#field'), other = document.createElement('input');
other.id = 'nextfield';
other.value = 'Evening';
document.body.append(other);
window.targets = [];
addEventListener('keydown', e => { if (e.isTrusted) { window.lateKeys++; window.targets.push(e.target.id); } });
field.oninput = () => other.focus();
return true""")
        result = self.umbra('fill', '#field', 'abc')
        self.assertExit(result, 2)
        self.assertSays(result, 'focus')
        state = self.evaluate("return [window.targets, document.querySelector('#field').value, document.activeElement.value]")
        self.assertEqual(state['value'], [['field'], 'a', 'Evening'])

    def test_cancelled_fill_fallback_cannot_emit_late_native_keys(self):
        self.force_key_fallback('fallbackfield')
        # Each key takes the page 10 ms, so a cancel 0.3 s late still finds the fill typing (corpus I20).
        self.evaluate("addEventListener('keydown',()=>{window.lateKeys++;const t=performance.now();while(performance.now()-t<10){}})")
        self.cancel_running('cancel-fallback-fill', 'fill', '#fallbackfield', 'CANCELLED ' * 10, delay=.3)
        keys_after_cancel = self.result('eval', 'return window.lateKeys')['value']
        self.result('fill', '#name', 'Following')
        self.result('wait', '--ms', '350')
        self.assertEqual(self.result('eval', 'return window.lateKeys')['value'], keys_after_cancel)
        self.assertEqual(self.result('eval', "return document.querySelector('#name').value")['value'], 'Following')

    def test_cancelled_fill_sends_no_more_keys_to_a_page_slow_to_take_them(self):
        """Each key takes the page 40 ms. Cancelled once the page has its first key, a fill pressing one key at a
        time stops within a key of the cancel; one that pressed them all at once has every key still arriving (corpus
        I07): 53 by the read, Shift keydowns included. The keys before the cancel count too, so the line is half the text:
        8 runs at once on the laptop saw 2 to 10."""
        first = f'/first-key-{time.monotonic_ns()}'  # the page says so itself: an eval would wait behind the fill
        self.force_key_fallback('slowfield')
        self.evaluate("addEventListener('keydown',()=>{if(!window.lateKeys++)navigator.sendBeacon('" + first + "');"
                      "const t=performance.now();while(performance.now()-t<40){}})")
        text = 'CANCELLED EARLY ' * 3
        process = base.spawn('fill', '#slowfield', text, '--request', 'cancel-slow-fill', profile=self.profile)
        self.assertIsNotNone(self.srv.wait_for(first, timeout=10), 'the page never got a key')
        self.result('cancel', 'cancel-slow-fill')
        out, err = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 2, (out, err))
        self.result('wait', '--ms', '1000')
        self.assertLess(self.result('eval', 'return window.lateKeys')['value'], len(text) // 2, 'keys kept arriving after the cancel')

    def test_capability_disclosure(self):
        result = self.result('capabilities')
        self.assertTrue(result['sameOriginFrames'])
        self.assertTrue(result['crossOriginDOM'])
        self.assertFalse(result['canvasSemantics'])


if __name__ == '__main__':
    unittest.main()
