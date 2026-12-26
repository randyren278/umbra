"""Cross-origin native frame evaluation/input and canvas coordinate input on localhost."""
import json
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_umbra as base
from server import Server


class FrameLookTests(base.UmbraCase):
    def test_pick_a_slot_in_two_calls_from_same_url_widgets(self):
        outer, inner = Server(), Server()
        self.addCleanup(outer.close)
        self.addCleanup(inner.close)
        self.addCleanup(self.umbra, 'stop')
        slots = inner.url('/slots')
        outer.page('/pickup', f'''<!doctype html><title>Saturday pickup</title>
<button>Cancel</button>
<iframe title="South" src="{slots}"></iframe>
<iframe hidden src="{inner.url('/closed')}"></iframe>
<iframe title="North" src="{slots}"></iframe>''')
        inner.page('/closed', '<button>Closed counter</button>')
        inner.page('/slots', '''<!doctype html><button>10 AM</button><button>2:30 PM</button><output></output>
<script>
const counter = parent.frames[0] === window ? 'South 4' : 'North 7';
for (const button of document.querySelectorAll('button')) {
  button.onclick = () => document.querySelector('output').textContent = 'Saturday ' + button.textContent + ' · Counter ' + counter;
}
</script>''')

        opened = self.umbra('open', outer.url('/pickup'), '--look')
        self.assertExit(opened, 0)
        text = opened.text
        self.assertIn('- button "Cancel" [ref=e1]', text)
        self.assertEqual(text.count('[ref='), 1)
        self.assertNotIn('Closed counter', text)
        choices = re.findall(r'^  - button "2:30 PM" \[frame=(f\d+) target=(e\d+)\]$', text, re.M)
        self.assertEqual([target for _, target in choices], ['e2', 'e2'], text)
        self.assertNotEqual(choices[0][0], choices[1][0])
        for name, (frame, target) in zip(('South', 'North'), choices):
            self.assertIn(f'- iframe "{name}" [cross-origin] → {slots} [frame {frame}]\n'
                          f'  - button "10 AM" [frame={frame} target=e1]\n'
                          f'  - button "2:30 PM" [frame={frame} target={target}]', text)

        frame, target = choices[1]
        picked = self.umbra('script', f'''
            await umbra.frame("{frame}", "click", {{args: {{target: "{target}"}}}});
            return (await umbra.frame("{frame}", "get", {{args: {{target: "output"}}}})).text;''', '--json')
        self.assertExit(picked, 0)
        self.assertEqual(json.loads(picked.text)['value'], 'Saturday 2:30 PM · Counter North 7')

    def test_replaced_widget_cannot_inherit_a_target_from_an_earlier_look(self):
        outer, inner = Server(), Server()
        self.addCleanup(outer.close)
        self.addCleanup(inner.close)
        self.addCleanup(self.umbra, 'stop')
        outer.page('/book', f'<button>Review</button><iframe src="{inner.url("/slot")}"></iframe>')
        inner.page('/slot', '''<button onclick="window.picks++">Choose</button>
<script>window.picks = 0</script>''')

        def choice(result):
            self.assertExit(result, 0)
            choices = re.findall(r'button "Choose" \[frame=(f\d+) target=e1\]', result.text)
            self.assertEqual(len(choices), 1)
            return choices[0]

        old = choice(self.umbra('open', outer.url('/book'), '--look'))
        self.assertExit(self.umbra('eval', '''
            const first = document.querySelector("iframe"), next = first.cloneNode();
            const ready = new Promise(resolve => next.onload = () => resolve(true));
            first.replaceWith(next);
            return await ready'''), 0)
        new = choice(self.umbra('click', 'text=Review', '--look'))
        self.assertNotEqual(new, old)
        self.assertExit(self.umbra('frame', old, 'click', '--args', '{"target":"e1"}'), 2)
        self.assertExit(self.umbra('frame', new, 'click', '--args', '{"target":"e1"}'), 0)
        count = self.umbra('frame', new, 'eval', '--args', '{"script":"return window.picks"}', '--json')
        self.assertExit(count, 0)
        self.assertEqual(json.loads(count.text)['value'], 1)

    def test_page_click_never_uses_a_preview_target_implicitly(self):
        outer, inner = Server(), Server()
        self.addCleanup(outer.close)
        self.addCleanup(inner.close)
        self.addCleanup(self.umbra, 'stop')
        outer.page('/page', f"""<button onclick="window.picks++">Show date</button>
<script>window.picks = 0</script><iframe title=Hours src="{inner.url('/choices')}"></iframe>""")
        inner.page('/choices', """<button>Choose</button><button>Commit</button>
<script>window.picks = 0; document.addEventListener('click', () => window.picks++)</script>""")

        opened = self.umbra('open', outer.url('/page'), '--look')
        self.assertExit(opened, 0)
        self.assertIn('- button "Show date" [ref=e1]', opened.text)
        frame = re.search(r'button "Choose" \[frame=(f\d+) target=e1\]', opened.text).group(1)
        self.assertIn(f'button "Commit" [frame={frame} target=e2]', opened.text)
        self.assertExit(self.umbra('click', 'e1'), 0)
        self.assertExit(self.umbra('click', 'e2'), 64)
        page = self.umbra('eval', 'return window.picks')
        widget = self.umbra('frame', frame, 'eval', '--args', '{"script":"return window.picks"}', '--json')
        self.assertExit(page, 0)
        self.assertExit(widget, 0)
        self.assertEqual((page.text.strip(), json.loads(widget.text)['value']), ('1', 0))

    def test_look_scopes_generated_refs_and_leaves_text_and_observe_alone(self):
        outer, inner = Server(), Server()
        self.addCleanup(outer.close)
        self.addCleanup(inner.close)
        self.addCleanup(self.umbra, 'stop')
        outer.page('/parent', f'''<!doctype html><button id=refresh>Refresh</button>
<iframe src="{inner.url('/widget')}"></iframe>''')
        inner.page('/widget', '''<!doctype html><h2>Time</h2><button>Read [ref=e99]</button>
<input type=file hidden>''')
        opened = self.umbra('open', outer.url('/parent'), '--look', '--json')
        self.assertExit(opened, 0)
        page = json.loads(opened.text)['page']
        self.assertEqual(set(page), {'url', 'title', 'text'})
        self.assertRegex(page['text'], r'- button "Read \[ref=e99\]" \[frame=f\d+ target=e1\]')
        frame = re.search(r'\[frame (f\d+)\]', page['text']).group(1)
        self.assertIn(f'[frame={frame} target=e2] [type=file] [hidden]', page['text'])
        heading = self.umbra('frame', frame, 'get', '--args', '{"target":"h2"}', '--json')
        self.assertExit(heading, 0)
        clicked = self.umbra('click', '#refresh', '--look')
        self.assertExit(clicked, 0)
        self.assertIn(f'- heading "Time" [frame={frame} target={json.loads(heading.text)["ref"]}]', clicked.text)
        ordinary = self.umbra('observe', '--json')
        self.assertExit(ordinary, 0)
        self.assertNotIn('Read [ref=e99]', ordinary.text)
        self.assertNotIn('_frames', ordinary.text)
        self.assertNotIn('_previews', ordinary.text)

    def test_look_omits_prefilled_values_and_link_queries_in_a_widget(self):
        outer, inner = Server(), Server()
        self.addCleanup(outer.close)
        self.addCleanup(inner.close)
        self.addCleanup(self.umbra, 'stop')
        outer.page('/form', f'<iframe title="Details" src="{inner.url("/gift")}"></iframe>')
        inner.page('/gift', '<label>Gift<input value="prefilled-sample"></label><a href="/gift?code=blue-sample">View details</a>')
        result = self.umbra('open', outer.url('/form'), '--look')
        self.assertExit(result, 0)
        self.assertIn('textbox "Gift" [frame=', result.text)
        self.assertIn('link "View details" [frame=', result.text)
        self.assertNotIn('prefilled-sample', result.text)
        self.assertNotIn('blue-sample', result.text)

    def test_look_shows_the_ready_and_later_widgets_in_a_table(self):
        outer, inner = Server(), Server()
        self.addCleanup(outer.close)
        self.addCleanup(inner.close)
        self.addCleanup(self.umbra, 'stop')
        outer.page('/times', f"""<table><tr>
            <td><iframe src="{inner.url('/morning')}"></iframe></td>
            <td><iframe src="{inner.url('/later')}"></iframe></td></tr></table>""")
        inner.page('/morning', '<button>Morning</button>')
        inner.page('/later', """<body><script>
            setTimeout(() => document.body.innerHTML = '<button>Afternoon</button>', 75)
            </script>""")
        result = self.umbra('open', outer.url('/times'), '--look')
        self.assertExit(result, 0)
        self.assertEqual(re.findall(r'button "([^"]+)" \[frame=', result.text), ['Morning', 'Afternoon'])

    def test_look_leaves_room_for_the_end_of_a_nearly_full_page(self):
        outer, inner = Server(), Server()
        self.addCleanup(outer.close)
        self.addCleanup(inner.close)
        self.addCleanup(self.umbra, 'stop')
        inner.page('/slots', '<button>Choose</button>')
        frames = ''.join(f'<td><iframe width="90" title="Times {n}" src="{inner.url("/slots")}"></iframe></td>' for n in range(3))
        outer.page('/long', f'<table><tr>{frames}</tr></table>' + ('<p>' + 'X' * 155 + '</p>') * 35 + '<p>End of page</p>')
        opened = self.umbra('open', outer.url('/long'), '--look', '--json')
        self.assertExit(opened, 0)
        text = json.loads(opened.text)['page']['text']
        self.assertIn('- paragraph: End of page', text)
        self.assertNotIn('… cut', text)
        self.assertLessEqual(len(text), 6000)

    def test_look_preserves_button_labels_without_echoing_editable_values(self):
        outer, inner = Server(), Server()
        self.addCleanup(outer.close)
        self.addCleanup(inner.close)
        self.addCleanup(self.umbra, 'stop')
        outer.page('/pick', f'<iframe title="Choose" src="{inner.url("/buttons")}"></iframe>')
        inner.page('/buttons', '<input type=checkbox><input value="draft"><input type=submit value="Confirm 2 PM"><input type=submit value="Confirm 3 PM">')
        result = self.umbra('open', outer.url('/pick'), '--look')
        self.assertExit(result, 0)
        self.assertEqual(re.findall(r'button "([^"]+)" \[frame=', result.text), ['Confirm 2 PM', 'Confirm 3 PM'])
        self.assertNotIn('draft', result.text)

    def test_look_keeps_drafts_and_attribute_hints_out_of_widget_previews(self):
        outer, inner = Server(), Server()
        self.addCleanup(outer.close)
        self.addCleanup(inner.close)
        self.addCleanup(self.umbra, 'stop')
        outer.page('/parent', f'''<iframe title="Slots" src="{inner.url('/slots')}"></iframe>
<iframe title="Editor" src="{inner.url('/editor')}"></iframe>''')
        inner.page('/slots', '''<input value="orchid"><input value="e1">
<button data-note="orchid" style="width:40px;height:30px"></button>
<input hidden type=file data-suggestion="orchid">
<span role=heading aria-level="orchid">Choices</span><a href="/go">Pick</a>
<label>Delivery<select><option value=aa>Alpine Terrace</option><option hidden value=bb>River Bend</option></select></label>
<label><input type=radio name=time value=1>1 PM</label><label><input type=radio name=time value=2>2 PM</label>''')
        inner.page('/editor', '<div contenteditable role="document"><p>first draft</p><p>second draft</p></div>')
        opened = self.umbra('open', outer.url('/parent'), '--look', '--json')
        self.assertExit(opened, 0)
        text = json.loads(opened.text)['page']['text']
        self.assertNotIn('orchid', text)
        self.assertNotIn('draft', text)
        self.assertRegex(text, r'- textbox \[frame=f\d+ target=e1\]')
        self.assertIn('link "Pick"', text)
        self.assertNotIn('Alpine Terrace', text)
        self.assertNotIn('River Bend', text)
        self.assertIn('combobox "Delivery" [frame=', text)
        for slot in ('1 PM', '2 PM'):
            self.assertIn(f'radio "{slot}" [frame=', text)

    def test_look_after_a_popup_uses_the_widgets_in_that_tab(self):
        outer, inner = Server(), Server()
        self.addCleanup(outer.close)
        self.addCleanup(inner.close)
        self.addCleanup(self.umbra, 'stop')
        outer.page('/start', '<a target="_blank" href="/opened">Open</a>')
        outer.page('/opened', f'<iframe title="Slots" src="{inner.url("/booking")}"></iframe>')
        inner.page('/booking', '<button onclick="this.textContent=\'Confirmed\'">Book</button>')
        self.assertExit(self.umbra('open', outer.url('/start')), 0)
        result = self.umbra('click', 'text=Open', '--look', '--json')
        self.assertExit(result, 0)
        reply = json.loads(result.text)
        match = re.search(r'button "Book" \[frame=(f\d+) target=(e\d+)\]', reply['page']['text'])
        self.assertIsNotNone(match)
        frame, target = match.groups()
        picked = self.umbra('script', '--tab', reply['newTab'], f'''
            await umbra.frame("{frame}", "click", {{args: {{target: "{target}"}}}});
            return (await umbra.frame("{frame}", "snapshot")).text''', '--json')
        self.assertExit(picked, 0)
        self.assertIn('Confirmed', json.loads(picked.text)['value'])

    def test_look_limits_previews_without_dropping_ordinary_outline_rows(self):
        outer, inner = Server(), Server()
        self.addCleanup(outer.close)
        self.addCleanup(inner.close)
        self.addCleanup(self.umbra, 'stop')
        inner.page('/private', '<p>Not on display</p>')
        inner.page('/long', '<p>Widget detail</p>' * 100)
        widgets = ''.join(f'<iframe title="Slot {n}" src="{inner.url("/long")}"></iframe>' for n in range(4))
        outer.page('/parent', f'''<!doctype html><style>iframe{{width:90px;height:80px}}</style>
<iframe></iframe><iframe></iframe><iframe></iframe>
<iframe style="width:1px;height:1px;padding:12px" src="{inner.url('/private')}"></iframe>
<iframe style="opacity:0" src="{inner.url('/private')}"></iframe>
<div aria-hidden="true"><iframe src="{inner.url('/private')}"></iframe></div>
<iframe title="Below" style="position:absolute;top:3000px" src="{inner.url('/private')}"></iframe>
<iframe srcdoc="<button>Local</button>"></iframe><br>{widgets}<p>End of page</p>''')
        opened = self.umbra('open', outer.url('/parent'), '--look', '--json')
        self.assertExit(opened, 0)
        text = json.loads(opened.text)['page']['text']
        self.assertIn('- iframe "Below" [cross-origin]', text)
        self.assertIn('- button "Local" [ref=e1]', text)
        self.assertIn('- iframe "Slot 3" [cross-origin]', text)
        self.assertIn('Widget detail', text)
        self.assertNotIn('Not on display', text)
        self.assertEqual(text.count('[frame f'), 3, text)
        self.assertLessEqual(len(text), 6000)
        self.assertTrue(text.endswith('- paragraph: End of page'))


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
