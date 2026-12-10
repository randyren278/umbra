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
