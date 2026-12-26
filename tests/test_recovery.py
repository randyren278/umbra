"""Recovery: a ref whose element a re-render replaced still works when exactly one element matches it,
and a tab whose web process crashed reloads itself.

    python3 tests/test_recovery.py [-v] [RecoveryTests.test_name ...]
"""
import json
import os
import signal
import time
import unittest

import test_umbra as base
from server import Server

# The list is rebuilt from scratch by a button: new nodes, same content.
LIST = """<!doctype html><title>list</title><main>
<ul id=l></ul><button id=r onclick="draw()">Redraw</button><p id=out></p></main><script>
const rows = %s;
function draw() {
  const l = document.getElementById('l'); l.innerHTML = '';
  for (const n of rows) {
    const li = document.createElement('li'); li.textContent = n + ' ';
    const b = document.createElement('button'); b.textContent = %s; b.setAttribute('aria-label', %s);
    b.onclick = () => document.getElementById('out').textContent = 'did ' + n + ' ' + b.getAttribute('aria-label');
    li.appendChild(b); l.appendChild(li);
  }
}
draw();
</script>"""

NAV = """<!doctype html><title>nav</title><button id=go onclick="location.href='/other'">Save</button>"""
OTHER = """<!doctype html><title>other</title><button>Save</button>"""


class RecoveryTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        srv.page('/robots.txt', 'User-agent: *\n', ctype='text/plain')
        srv.page('/one', LIST % (json.dumps(['alpha', 'beta']), "n + ' item'", "'open ' + n"))
        srv.page('/rows', LIST % (json.dumps(['alpha', 'beta']), "'Delete'", "'Delete'"))
        srv.page('/dup', LIST % (json.dumps(['same', 'same']), "'Delete'", "'Delete'"))
        srv.page('/nav', NAV)
        srv.page('/other', OTHER)

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def tearDown(self):
        self.umbra('stop')

    def run_json(self, *args, code=0):
        r = self.umbra(*args, '--json')
        self.assertExit(r, code)
        return json.loads(r.text or r.err)

    def ref(self, page, name):
        self.assertExit(self.umbra('open', self.srv.url(page), '--tab', 't'), 0)
        for line in self.umbra('snapshot', '--tab', 't').text.splitlines():
            if name in line and '[ref=' in line:
                return line.split('[ref=')[1].split(']')[0]
        self.fail(f'no {name} in snapshot')

    def test_click_on_a_rerendered_element_heals(self):
        ref = self.ref('/one', 'open beta')
        self.assertExit(self.umbra('click', 'text=Redraw', '--tab', 't'), 0)
        got = self.run_json('click', ref, '--tab', 't')
        self.assertTrue(got['healed'])
        self.assertEqual(got['healedFrom'], ref)
        self.assertEqual(self.umbra('eval', 'return document.getElementById("out").textContent', '--tab', 't').text.strip(), 'did beta open beta')

    def test_same_name_in_different_rows_heals_to_its_own_row(self):
        self.assertExit(self.umbra('open', self.srv.url('/rows'), '--tab', 't'), 0)
        ref = [l.split('[ref=')[1].split(']')[0] for l in self.umbra('snapshot', '--tab', 't').text.splitlines() if 'Delete' in l and '[ref=' in l][1]
        self.assertExit(self.umbra('click', 'text=Redraw', '--tab', 't'), 0)
        self.assertTrue(self.run_json('click', ref, '--tab', 't')['healed'])
        self.assertEqual(self.umbra('eval', 'return document.getElementById("out").textContent', '--tab', 't').text.strip(), 'did beta Delete')

    def test_removed_row_does_not_heal_to_the_only_other_delete_button(self):
        self.assertExit(self.umbra('open', self.srv.url('/rows'), '--tab', 't'), 0)
        lines = self.umbra('snapshot', '--tab', 't').text.splitlines()
        _, beta = [line.split('[ref=')[1].split(']')[0] for line in lines if 'Delete' in line and '[ref=' in line]
        remove = 'document.querySelector("#l li:last-child").remove(); return document.getElementById("l").textContent'
        self.assertEqual(self.run_json('eval', remove, '--tab', 't')['value'], 'alpha Delete')
        result = self.umbra('click', beta, '--tab', 't')
        self.assertEqual(self.run_json('eval', 'return document.getElementById("out").textContent', '--tab', 't')['value'], '')
        self.assertExit(result, 64)
        self.assertIn('take a new snapshot', result.err + result.text)

    def assert_refused_click(self, ref):
        result = self.umbra('click', ref, '--tab', 't')
        self.assertEqual(self.run_json('eval', 'return document.querySelector("p").textContent', '--tab', 't')['value'], '')
        self.assertExit(result, 64)

    def test_a_duplicate_that_disappears_does_not_heal_to_its_twin(self):
        for index in (0, 1):
            with self.subTest(removed=index):
                self.assertExit(self.umbra('open', self.srv.url('/dup'), '--tab', 't'), 0)
                lines = self.umbra('snapshot', '--tab', 't').text.splitlines()
                refs = [line.split('[ref=')[1].split(']')[0] for line in lines if 'Delete' in line and '[ref=' in line]
                self.assertEqual(len(refs), 2)
                remove = f'document.querySelectorAll("#l li")[{index}].remove(); return document.querySelectorAll("#l li").length'
                self.assertEqual(self.run_json('eval', remove, '--tab', 't')['value'], 1)
                self.assert_refused_click(refs[index])

    def test_a_partial_outline_cannot_make_a_duplicate_unique(self):
        for options in (('--scope', '#l li:first-child'), ('--max', '100')):
            with self.subTest(options=options):
                self.assertExit(self.umbra('open', self.srv.url('/dup'), '--tab', 't'), 0)
                self.assertEqual(self.umbra('snapshot', '--tab', 't').text.count('button "Delete"'), 2)
                lines = self.umbra('snapshot', *options, '--tab', 't').text.splitlines()
                [ref] = [line.split('[ref=')[1].split(']')[0] for line in lines if 'button "Delete"' in line]
                self.assertExit(self.umbra('eval', 'document.querySelector("#l li").remove()', '--tab', 't'), 0)
                self.assert_refused_click(ref)

    def test_recovery_does_not_click_a_control_skipped_by_the_snapshot(self):
        self.srv.page('/hidden-twin', """<main><button>Delete</button><div aria-hidden="true">
            <button onclick="document.querySelector('p').textContent='wrong'">Delete</button></div><p></p></main>""")
        ref = self.ref('/hidden-twin', 'Delete')
        self.assertExit(self.umbra('eval', 'document.querySelector("button").remove()', '--tab', 't'), 0)
        self.assert_refused_click(ref)

    def test_a_partial_snapshot_retires_previous_recovery_matches(self):
        ref = self.ref('/rows', 'Delete')
        append = ('const row = document.querySelector("#l li"); const other = row.cloneNode(true); '
                  'other.querySelector("button").onclick = () => document.getElementById("out").textContent = "wrong"; '
                  'row.after(other)')
        self.assertExit(self.umbra('eval', append, '--tab', 't'), 0)
        self.assertIn('button "Delete"', self.umbra('snapshot', '--scope', '#l li:nth-child(2)', '--tab', 't').text)
        self.assertExit(self.umbra('eval', 'document.querySelector("#l li").remove()', '--tab', 't'), 0)
        self.assert_refused_click(ref)

    def test_a_rendered_shadow_twin_still_makes_recovery_ambiguous(self):
        self.srv.page('/shadow', '<main><button>Delete</button><div id=host aria-hidden=true></div><p></p></main>')
        ref = self.ref('/shadow', 'Delete')
        swap = """const b = document.querySelector('button');
            host.attachShadow({mode: 'open'}).appendChild(b.cloneNode(true));
            const x = b.cloneNode(true);
            x.onclick = () => document.querySelector('p').textContent = 'wrong';
            b.replaceWith(x)"""
        self.assertExit(self.umbra('eval', swap, '--tab', 't'), 0)
        self.assert_refused_click(ref)

    def test_moving_a_label_does_not_move_an_unnamed_fields_ref(self):
        self.srv.page('/move', '<main><div contenteditable>draft</div><div contenteditable aria-label="Beta">draft</div></main>')
        ref = self.ref('/move', 'textbox')
        swap = """document.querySelector('main').innerHTML =
            '<div contenteditable aria-label="Alpha">draft</div><div contenteditable>draft</div>'"""
        self.assertExit(self.umbra('eval', swap, '--tab', 't'), 0)
        result = self.umbra('fill', ref, 'edited', '--tab', 't')
        values = 'return [...document.querySelectorAll("div")].map(el => el.textContent)'
        self.assertEqual(self.run_json('eval', values, '--tab', 't')['value'], ['draft', 'draft'])
        self.assertExit(result, 64)

    def test_a_panel_swap_is_not_a_redraw_of_the_same_control(self):
        self.srv.page('/panels', """<main><div><button>Delete</button></div><div aria-hidden="true">
            <button onclick="document.querySelector('p').textContent='wrong'">Delete</button></div><p></p></main>""")
        for redraw_twin in (False, True):
            with self.subTest(redraw_twin=redraw_twin):
                ref = self.ref('/panels', 'Delete')
                swap = ('const a = document.querySelector("div"); a.setAttribute("aria-hidden", "true"); '
                        'a.nextElementSibling.removeAttribute("aria-hidden"); a.innerHTML += ""')
                if redraw_twin:
                    swap += '; a.nextElementSibling.innerHTML += ""'
                self.assertExit(self.umbra('eval', swap, '--tab', 't'), 0)
                self.assert_refused_click(ref)

    def test_a_changed_control_retires_its_previous_name(self):
        for hidden in (False, True):
            with self.subTest(hidden=hidden):
                self.srv.page('/show', """<main><button id=first>Delete</button>
                    <button onclick="first.hidden=false;first.textContent='Archive'">Show</button><p></p></main>""")
                ref = self.ref('/show', 'Delete')
                if hidden:
                    self.assertExit(self.umbra('eval', 'first.hidden = true', '--tab', 't'), 0)
                self.assertIn(f'button "Archive" [ref={ref}]', self.umbra('click', 'text=Show', '--tab', 't').text)
                redraw = """const b = document.createElement('button'); b.textContent = 'Delete';
                    b.onclick = () => document.querySelector('p').textContent = 'wrong'; first.replaceWith(first.cloneNode(true), b)"""
                self.assertExit(self.umbra('eval', redraw, '--tab', 't'), 0)
                self.assert_refused_click(ref)

    def test_a_proxy_label_cannot_retarget_a_replaced_checkbox(self):
        self.srv.page('/proxy', '<main><label for=a>Manage</label><input hidden type=checkbox id=a aria-label="Alpha"></main>')
        ref = self.ref('/proxy', 'Alpha')
        swap = """document.querySelector("main").innerHTML = '<label for=b>Manage</label><input hidden type=checkbox id=b aria-label="Beta">'"""
        self.assertExit(self.umbra('eval', swap, '--tab', 't'), 0)
        result = self.umbra('check', ref, '--tab', 't')
        self.assertFalse(self.run_json('eval', 'return document.querySelector("input").checked', '--tab', 't')['value'])
        self.assertExit(result, 64)

    def test_recovery_uses_the_same_outline_mode(self):
        self.srv.page('/image', """<main><button>Delete</button><div role="img">
            <button onclick="document.querySelector('p').textContent='wrong'">Delete</button></div><p></p></main>""")
        ref = self.ref('/image', 'Delete')
        self.assertExit(self.umbra('eval', 'document.querySelector("button").remove()', '--tab', 't'), 0)
        self.assert_refused_click(ref)

    def test_reinserted_original_gets_a_ref_distinct_from_the_healed_one(self):
        ref = self.ref('/one', 'open alpha')
        keep = 'window.first = document.querySelector("li"); first.replaceWith(first.cloneNode(true))'
        self.assertExit(self.umbra('eval', keep, '--tab', 't'), 0)
        self.assertTrue(self.run_json('click', ref, '--tab', 't')['healed'])
        self.assertExit(self.umbra('eval', 'document.querySelector("li").replaceWith(window.first)', '--tab', 't'), 0)
        line = next(line for line in self.umbra('snapshot', '--tab', 't').text.splitlines() if 'open alpha' in line)
        returned = line.split('[ref=')[1].split(']')[0]
        self.assertNotEqual(returned, ref)
        self.assertExit(self.umbra('click', returned, '--tab', 't'), 0)
        self.assertEqual(self.run_json('eval', 'return document.getElementById("out").textContent', '--tab', 't')['value'], 'did alpha open alpha')

    def test_an_unnamed_field_does_not_heal_to_a_named_field_with_the_same_text(self):
        self.srv.page('/fields', '<main><div contenteditable>draft</div><div contenteditable aria-label="Other">draft</div></main>')
        ref = self.ref('/fields', 'textbox')
        self.assertExit(self.umbra('eval', 'document.querySelector("div").remove()', '--tab', 't'), 0)
        result = self.umbra('fill', ref, 'edited', '--tab', 't')
        self.assertEqual(self.run_json('eval', 'return document.querySelector("div").textContent', '--tab', 't')['value'], 'draft')
        self.assertExit(result, 64)

    def test_a_healed_ref_cannot_outlive_its_replacement(self):
        ref = self.ref('/rows', 'Delete')
        self.assertExit(self.umbra('click', 'text=Redraw', '--tab', 't'), 0)
        self.assertTrue(self.run_json('click', ref, '--tab', 't')['healed'])
        duplicate = ('const row = document.querySelector("#l li"); const twin = row.cloneNode(true); '
                     'twin.querySelector("button").onclick = () => document.getElementById("out").textContent = "wrong"; '
                     'row.after(twin); document.getElementById("out").textContent = ""')
        self.assertExit(self.umbra('eval', duplicate, '--tab', 't'), 0)
        self.assertEqual(self.umbra('snapshot', '--tab', 't').text.count('button "Delete"'), 3)
        self.assertExit(self.umbra('eval', 'document.querySelector("#l li").remove()', '--tab', 't'), 0)
        self.assert_refused_click(ref)

    def test_row_button_does_not_heal_to_a_standalone_button(self):
        ref = self.ref('/rows', 'Delete')
        move = 'document.getElementById("l").replaceWith(document.querySelector("#l li:last-child button"))'
        self.assertExit(self.umbra('eval', move, '--tab', 't'), 0)
        self.assert_refused_click(ref)

    def test_unique_standalone_button_still_heals(self):
        ref = self.ref('/rows', 'Redraw')
        replace = ('const b = document.getElementById("r"); b.replaceWith(b.cloneNode(true)); '
                   'document.getElementById("l").replaceChildren()')
        self.assertExit(self.umbra('eval', replace, '--tab', 't'), 0)
        self.assertTrue(self.run_json('click', ref, '--tab', 't')['healed'])
        self.assertEqual(self.run_json('eval', 'return document.querySelectorAll("#l li").length', '--tab', 't')['value'], 2)

    def test_identical_rows_do_not_heal(self):
        ref = self.ref('/dup', 'Delete')
        self.assertExit(self.umbra('click', 'text=Redraw', '--tab', 't'), 0)
        r = self.umbra('click', ref, '--tab', 't')
        self.assertExit(r, 64)
        self.assertIn('no longer on the page', r.err + r.text)

    def test_a_ref_after_navigation_does_not_heal(self):
        ref = self.ref('/nav', 'Save')
        self.assertExit(self.umbra('click', ref, '--tab', 't'), 0)
        self.assertIn('other', self.umbra('info', '--tab', 't').text)
        r = self.umbra('click', ref, '--tab', 't')
        self.assertExit(r, 64)
        self.assertNotIn('healed', r.text)

    def test_a_crashed_web_process_reloads_and_the_next_command_says_so(self):
        self.assertExit(self.umbra('open', self.srv.url('/one'), '--tab', 't'), 0)
        pids = [r['pid'] for r in self.run_json('processes')['tabs'] if r.get('pid')]
        self.assertTrue(pids)
        os.kill(pids[0], signal.SIGKILL)
        time.sleep(1)
        got = self.run_json('snapshot', '--tab', 't')
        self.assertEqual(got['recovered'], 'web process restarted')
        self.assertIn('open alpha', self.umbra('snapshot', '--tab', 't').text)
        again = self.run_json('snapshot', '--tab', 't')
        self.assertNotIn('recovered', again)

    def test_a_second_crash_within_a_minute_is_not_reloaded(self):
        self.assertExit(self.umbra('open', self.srv.url('/one'), '--tab', 't'), 0)
        for _ in range(2):
            pid = [r['pid'] for r in self.run_json('processes')['tabs'] if r.get('pid')][0]
            os.kill(pid, signal.SIGKILL)
            time.sleep(1.5)
            if _ == 0:
                self.assertExit(self.umbra('snapshot', '--tab', 't'), 0)
        r = self.umbra('open', self.srv.url('/one'), '--tab', 't', '--json')
        self.assertExit(r, 0)
        self.assertIn('crashed again', json.loads(r.text).get('recovered', ''))


if __name__ == '__main__':
    unittest.main()
