"""Cross-origin native frame evaluation/input and canvas coordinate input on localhost."""
import json
import sys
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


if __name__ == '__main__':
    unittest.main()
