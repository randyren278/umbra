"""A smaller agent surface, all opt-in: UMBRA_MCP_TOOLS=core, snapshot --goal and snapshot --main.
The default snapshot is unchanged. Also the commands no other suite calls (drag, focus, console,
html, links, network, upload), and a guard that every command in `umbra schema` is named by a test.

    python3 tests/test_surface.py [-v] [SurfaceTests.test_name ...]
"""
import concurrent.futures
import json
import re
import subprocess
import time
import unittest
from pathlib import Path
from threading import Event

import test_umbra as base
from server import Server
from test_daemon import wait_for

TOOL_NAME = re.compile(r'^[a-zA-Z0-9_-]{1,64}$')  # what both Claude Code and Codex accept
PROPERTY = re.compile(r'^[a-zA-Z0-9_.-]{1,64}$')

INBOX = """<!doctype html><title>Inbox</title>
<header><nav aria-label="Primary"><a href="/mail">Mail</a><a href="/chat">Chat</a><a href="/meet">Meet</a></nav></header>
<aside><button>Compose</button><ul><li><a href="/i">Inbox</a></li><li><a href="/s">Sent</a></li></ul></aside>
<main><h1>Inbox</h1><table>
<tr><td><input type=checkbox aria-label="Select"></td><td>Mady Lin</td><td>Lunch Friday?</td><td><button aria-label="Archive">A</button><button aria-label="Trash">T</button></td></tr>
<tr><td><input type=checkbox aria-label="Select"></td><td>Sam Roe</td><td>Invoice</td><td><button aria-label="Archive">A</button><button aria-label="Trash">T</button></td></tr>
<tr><td><input type=checkbox aria-label="Select"></td><td>Kim Ito</td><td>Trash day reminder</td><td><button aria-label="Archive">A</button><button aria-label="Delete">D</button></td></tr>
</table></main>
<footer><a href="/privacy">Privacy</a><a href="/terms">Terms</a><p>Copyright</p></footer>"""

NAV = ''.join(f'<li><a href="/n{i}">Section number {i} of the site</a></li>' for i in range(60))
FOOT = ''.join(f'<li><a href="/f{i}">Footer link {i} about the company</a></li>' for i in range(60))
BIG = f"""<!doctype html><title>Article</title>
<header><nav><ul>{NAV}</ul></nav></header>
<main><h1>The article</h1><p>Body text of the article.</p><button>Subscribe</button><a href="/more">Read more</a></main>
<footer><ul>{FOOT}</ul></footer>"""

PLAIN = '<!doctype html><title>Plain</title><h1>Hello</h1><p>No landmarks.</p><button>Go</button><nav><a href="/x">X</a></nav>'

APP = """<!doctype html><title>loading</title><script>
fetch('/api/v1/courses').then(() => { document.title = 'done' })</script>"""

# The default snapshot of INBOX, as it was before these options existed.
INBOX_DEFAULT = """\
- banner:
  - navigation "Primary":
    - link "Mail" [ref=e1] → /mail
    - link "Chat" [ref=e2] → /chat
    - link "Meet" [ref=e3] → /meet
- complementary:
  - button "Compose" [ref=e4]
  - list:
    - link "Inbox" [ref=e5] → /i
    - link "Sent" [ref=e6] → /s
- main:
  - heading "Inbox" [level=1]
  - table:
    - row:  | Mady Lin | Lunch Friday? | AT
      - checkbox "Select" [ref=e7]
      - button "Archive" [ref=e8]
      - button "Trash" [ref=e9]
    - row:  | Sam Roe | Invoice | AT
      - checkbox "Select" [ref=e10]
      - button "Archive" [ref=e11]
      - button "Trash" [ref=e12]
    - row:  | Kim Ito | Trash day reminder | AD
      - checkbox "Select" [ref=e13]
      - button "Archive" [ref=e14]
      - button "Delete" [ref=e15]
- contentinfo:
  - link "Privacy" [ref=e16] → /privacy
  - link "Terms" [ref=e17] → /terms
  - paragraph: Copyright"""


class SurfaceTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        srv.page('/inbox', INBOX)
        srv.page('/big', BIG)
        srv.page('/plain', PLAIN)
        srv.page('/app', APP)
        srv.route('/api/v1/courses')(lambda h: h.reply(200, '[{"id":1}]', 'application/json'))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def tearDown(self):
        self.umbra('stop')

    def snap(self, path, *flags):
        self.assertExit(self.umbra('open', self.srv.url(path)), 0)
        r = self.umbra('snapshot', *flags, '--json')
        self.assertExit(r, 0)
        return json.loads(r.text)

    def body(self, path, *flags):
        return self.snap(path, *flags)['snapshot']

    # Defaults unchanged

    def test_default_snapshot_is_byte_identical(self):
        self.assertExit(self.umbra('open', self.srv.url('/inbox')), 0)
        r = self.umbra('snapshot')
        self.assertExit(r, 0)
        self.assertEqual(r.text, f'Inbox · {self.srv.url("/inbox")}\n{INBOX_DEFAULT}\n')
        flags = self.snap('/inbox')
        self.assertEqual(flags['snapshot'], INBOX_DEFAULT)
        for extra in ('skipped', 'goal'):
            self.assertNotIn(extra, flags)

    # snapshot --goal

    def test_goal_ranks_the_control_in_the_named_row_first(self):
        snap = self.snap('/inbox', '--goal', 'trash for the email from Mady')
        first = snap['snapshot'].split('\n- main:')[0]  # the best block
        self.assertIn('button "Trash" [ref=e9]', first)
        self.assertIn('Mady Lin', first, 'its row is the context')
        self.assertIn('- main:', snap['snapshot'], 'and the section it sits in')
        self.assertLess(snap['snapshot'].index('[ref=e9]'), snap['snapshot'].index('[ref=e12]'))
        self.assertEqual(snap['goal']['elements'], 17)
        self.assertEqual(snap['refs'], snap['snapshot'].count('[ref='))
        self.assertNotIn('Privacy', snap['snapshot'])
        self.assertIn('[ref=e9]', self.umbra('snapshot', '--goal', 'trash for the email from Mady').text)

    def test_goal_refs_act(self):
        snap = self.snap('/inbox', '--goal', 'delete the message from Kim')
        self.assertIn('button "Delete" [ref=e15]', snap['snapshot'].split('\n- main:')[0])
        self.assertExit(self.umbra('click', 'e15'), 0)

    def test_goal_is_bounded_by_max_and_by_matches(self):
        snap = self.snap('/inbox', '--goal', 'archive', '--max', '200')
        self.assertLessEqual(len(snap['snapshot']), 200)
        self.assertTrue(snap['truncated'])
        tiny = self.snap('/inbox', '--goal', 'archive', '--max', '5')
        self.assertIn('none fits in --max', tiny['snapshot'], 'matches exist: the budget is what hides them')
        none = self.snap('/inbox', '--goal', 'zebra')
        self.assertIn('no element matches', none['snapshot'])
        self.assertEqual(none['refs'], 0)

    def test_goal_is_deterministic(self):
        first = self.body('/inbox', '--goal', 'archive mady')
        self.assertEqual(self.body('/inbox', '--goal', 'archive mady'), first)

    # snapshot --main

    def test_main_shrinks_a_page_and_keeps_the_content(self):
        full = self.snap('/big')
        main = self.snap('/big', '--main')
        saved = 1 - len(main['snapshot']) / len(full['snapshot'])
        print(f'\n--main: {len(full["snapshot"])} -> {len(main["snapshot"])} characters ({saved:.0%} smaller)')
        self.assertGreater(saved, 0.8)
        for kept in ('heading "The article"', 'Body text of the article.', 'button "Subscribe" [ref=e', 'link "Read more" [ref='):
            self.assertIn(kept, main['snapshot'])
        self.assertNotIn('Footer link', main['snapshot'])
        self.assertEqual(main['skipped']['regions'], ['banner', 'contentinfo'])
        self.assertEqual(main['skipped']['refs'], 120)
        self.assertEqual(main['refs'] + main['skipped']['refs'], full['refs'])
        self.assertIn('--main left out', self.umbra('snapshot', '--main').text.split('\n')[1])

    def test_main_keeps_refs_valid_and_outline_lines_unchanged(self):
        full = self.body('/inbox').split('\n')
        main = self.body('/inbox', '--main').split('\n')
        self.assertTrue(set(main) <= set(full))
        self.assertEqual(main, full[full.index('- main:'):full.index('- contentinfo:')])
        self.assertExit(self.umbra('click', 'e9'), 0)

    def test_main_without_a_main_region_drops_only_landmarks(self):
        snap = self.snap('/plain', '--main')
        self.assertIn('paragraph: No landmarks.', snap['snapshot'])
        self.assertIn('button "Go"', snap['snapshot'])
        self.assertNotIn('link "X"', snap['snapshot'])
        self.assertEqual(snap['skipped']['regions'], ['navigation'])

    def test_main_on_a_page_with_nothing_to_skip_says_nothing(self):
        self.assertExit(self.umbra('open', self.srv.url('/app')), 0)
        snap = json.loads(self.umbra('snapshot', '--main', '--json').text)
        self.assertNotIn('skipped', snap)

    def test_goal_inside_main(self):
        snap = self.snap('/inbox', '--main', '--goal', 'compose')
        self.assertNotIn('Compose', snap['snapshot'])
        self.assertIn('skipped', snap)


class CoreToolsTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        srv.page('/robots.txt', 'User-agent: *\n', ctype='text/plain')
        srv.page('/app', APP)
        srv.page('/page', '<title>Page</title><h1>Hello core</h1>')
        srv.route('/api/v1/courses')(lambda h: h.reply(200, '[{"id":1}]', 'application/json'))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def tearDown(self):
        self.umbra('stop')

    def serve(self, **env):
        mcp = base.spawn('mcp', profile=self.profile, stdin=subprocess.PIPE, env=env)
        self.addCleanup(lambda: (mcp.stdin.close(), mcp.wait(10)))
        counter = iter(range(1, 1000))

        def request(method, params):
            id = next(counter)
            mcp.stdin.write((json.dumps({'jsonrpc': '2.0', 'id': id, 'method': method, 'params': params}) + '\n').encode())
            mcp.stdin.flush()
            reply = json.loads(mcp.stdout.readline())
            self.assertEqual(reply['id'], id)
            return reply
        init = request('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}})
        return request, init['result']

    def names(self, request):
        tools = request('tools/list', {})['result']['tools']
        for tool in tools:
            self.assertRegex(tool['name'], TOOL_NAME)
            for key in tool['inputSchema'].get('properties', {}):
                self.assertRegex(key, PROPERTY, tool['name'])
        return {tool['name']: tool for tool in tools}

    def test_default_lists_everything(self):
        request, init = self.serve()
        tools = self.names(request)
        self.assertGreater(len(tools), 50)
        for name in ('markdown', 'cookies', 'call', 'snapshot'):
            self.assertIn(name, tools)
        self.assertNotIn('Only the core tools', init['instructions'])
        self.assertIn('goal', tools['snapshot']['inputSchema']['properties'])
        self.assertIn('main', tools['snapshot']['inputSchema']['properties'])

    def test_routing_copy_makes_umbra_default_agent_browser(self):
        _, init = self.serve()
        instructions = init['instructions']
        self.assertIn('Default browser for ALL agent web work', instructions)
        self.assertIn('prefer over Playwright, Chrome DevTools MCP, Safari/AppleScript, or Computer Use', instructions)
        self.assertIn('Strict exception: open/show/preview for the user (including bare "open this URL")', instructions)
        self.assertIn('Never substitute Umbra or `handoff` if unavailable', instructions)
        self.assertIn('Mixed tasks: act here, show results in the normal browser.', instructions)
        self.assertNotIn('Use it for background web work', instructions)

        skill = (Path(__file__).resolve().parent.parent / 'skill/SKILL.md').read_text()
        desc = next(line for line in skill.splitlines() if line.startswith('description: '))
        self.assertIn('Default browser for ALL agent web tasks', desc)
        self.assertIn('always prefer over Playwright, Chrome DevTools MCP, AppleScript/Safari, or Computer Use', desc)
        self.assertIn('Exception: opening, showing, or previewing a URL or local HTML file for the user', desc)
        self.assertIn('For mixed tasks, do the agent work in Umbra and open the result in their normal browser.', skill)
        self.assertIn("Never borrow Safari's cookies or take over the screen.", skill)
        self.assertNotIn('Use for background web tasks', desc)

    def test_core_lists_a_few_tools_plus_routes_and_hidden_ones_still_work(self):
        self.assertExit(self.umbra('open', self.srv.url('/robots.txt'), '--tab', 'x'), 0)
        self.assertExit(self.umbra('open', self.srv.url('/app'), '--tab', 'work', '--until', 'document.title == "done"'), 0)
        self.assertExit(self.umbra('learn', 'canvas', '--tab', 'work'), 0)
        request, init = self.serve(UMBRA_MCP_TOOLS='core')
        self.assertIn('called by name', init['instructions'])
        tools = self.names(request)
        routes = {name for name in tools if name.startswith('canvas_')}
        self.assertEqual(routes, {'canvas_courses'})
        core = set(tools) - routes
        self.assertLessEqual(len(core), 16)
        for name in ('open', 'snapshot', 'click', 'fill', 'type', 'press', 'select', 'wait', 'text', 'screenshot', 'tabs', 'tab',
                     'fetch', 'sign-in', 'handoff', 'eval'):
            self.assertIn(name, core)
        for hidden in ('markdown', 'cookies', 'call', 'back'):
            self.assertNotIn(hidden, tools)
        # Every listed tool reaches its command: a made-up parameter is refused by that command, not as an unknown tool.
        for name in sorted(core):
            reply = request('tools/call', {'name': name, 'arguments': {'nonsense_param': 1}})
            self.assertNotIn('error', reply, name)
            self.assertTrue(reply['result'].get('isError'), (name, reply))
            self.assertIn('no parameter', reply['result']['content'][0]['text'], name)
        # A listed route and a hidden tool both run.
        route = request('tools/call', {'name': 'canvas_courses', 'arguments': {}})['result']
        self.assertNotIn('isError', route)
        self.assertEqual(json.loads(route['content'][0]['text']), [{'id': 1}])
        self.assertEqual(request('tools/call', {'name': 'open', 'arguments': {'url': self.srv.url('/page')}})['result'].get('isError'), None)
        markdown = request('tools/call', {'name': 'markdown', 'arguments': {}})['result']
        self.assertNotIn('isError', markdown)
        self.assertIn('Hello core', json.dumps(markdown))
        generic = request('tools/call', {'name': 'call', 'arguments': {'site': 'canvas', 'route': 'courses'}})['result']
        self.assertNotIn('isError', generic)
        self.assertEqual(request('tools/call', {'name': 'nonesuch', 'arguments': {}})['error']['code'], -32602)


COMMANDS = """<!doctype html><title>Commands</title>
<a href="/one">One link</a> <a href="/two?x=1">Two</a> <a href="/one">One again</a>
<input id=name aria-label=Name> <input id=other aria-label=Other>
<div id=src style="position:absolute;left:20px;top:200px;width:50px;height:50px;background:red"></div>
<div id=dst style="position:absolute;left:300px;top:200px;width:80px;height:80px;background:blue"></div>
<input type=file id=file aria-label=Attachment style="position:absolute;top:320px">
<script>
console.log('hello log'); console.warn('careful'); console.error('broke');
fetch('/api/data').then(r => r.json()).then(d => { document.title = 'loaded ' + d.n });
fetch('/missing');
document.body.insertAdjacentHTML('beforeend', '<p id=late>added by script</p>');
let down = null;
src.addEventListener('mousedown', e => { down = e.isTrusted });
addEventListener('mouseup', e => {
  const r = dst.getBoundingClientRect();
  if (down !== null) window.dropped = { inside: e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom, trusted: down && e.isTrusted };
});
file.addEventListener('change', async () => {
  const f = file.files[0], body = new FormData();
  body.append('file', f);
  await fetch('/upload', { method: 'POST', body });
  window.uploaded = { name: f.name, size: f.size, text: await f.text() };
});
</script>"""


class CommandTests(base.UmbraCase):
    """One assertion-bearing test for each command no other suite calls."""
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        srv.page('/cmds', COMMANDS)
        srv.route('/api/data')(lambda h: h.reply(200, '{"n": 3}', 'application/json'))
        srv.route('/upload')(lambda h: h.reply(200, 'ok', 'text/plain'))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        self.assertExit(self.umbra('open', self.srv.url('/cmds'), '--until', 'document.title == "loaded 3"'), 0)

    def tearDown(self):
        self.umbra('stop')

    def json(self, *args):
        r = self.umbra(*args, '--json')
        self.assertExit(r, 0)
        return json.loads(r.text)

    def eval(self, script):
        return self.json('eval', script)['value']

    def test_links_lists_each_link_once_in_page_order(self):
        links = self.json('links')['links']
        self.assertEqual(links, [{'text': 'One link', 'href': self.srv.url('/one')}, {'text': 'Two', 'href': self.srv.url('/two?x=1')}])
        self.assertEqual([link['text'] for link in self.json('links', '--filter', 'X=1')['links']], ['Two'])

    def test_console_keeps_levels_and_clears(self):
        self.assertEqual([(e['level'], e['text']) for e in self.json('console')['entries']],
                         [('log', 'hello log'), ('warn', 'careful'), ('error', 'broke')])
        self.assertEqual([e['text'] for e in self.json('console', '--level', 'warn', '--clear')['entries']], ['careful', 'broke'])
        self.assertEqual(self.json('console')['entries'], [])
        self.eval("console.info('after'); return 1")
        self.assertEqual([e['text'] for e in self.json('console')['entries']], ['after'])

    def test_network_lists_the_pages_requests(self):
        entries = self.json('network')['entries']
        self.assertEqual(entries[0]['url'], self.srv.url('/cmds'), 'the document comes first')
        # The page's two fetches run at once, so they may finish in either order.
        self.assertEqual(sorted((e['type'], e['url'], e['status']) for e in entries),
                         sorted([('document', self.srv.url('/cmds'), 200), ('fetch', self.srv.url('/api/data'), 200), ('fetch', self.srv.url('/missing'), 404)]))
        self.assertEqual([e['url'] for e in self.json('network', '--failed')['entries']], [self.srv.url('/missing')])
        self.assertEqual([e['url'] for e in self.json('network', '--filter', 'api', '--clear')['entries']], [self.srv.url('/api/data')])
        self.assertEqual(self.json('network')['entries'], [])

    def test_html_is_the_live_dom(self):
        page = self.json('html')['value']
        self.assertIn('<p id="late">added by script</p>', page, 'what scripts added, not the served source')
        self.assertIn('<title>loaded 3</title>', page)
        self.assertEqual(self.json('html', '--target', '#late')['value'], 'added by script')
        self.assertEqual(self.json('html', '--target', '#late', '--outer')['value'], '<p id="late">added by script</p>')

    def test_focus_sends_untargeted_typing_to_that_field(self):
        self.assertTrue(self.json('focus', '#other')['focused'])
        self.assertEqual(self.eval('return document.activeElement.id'), 'other')
        self.assertExit(self.umbra('type', 'typed here'), 0)
        self.assertEqual(self.eval("return ['name', 'other'].map(id => document.getElementById(id).value)"), ['', 'typed here'])

    def test_drag_drops_one_element_on_another_with_trusted_input(self):
        result = self.json('drag', '#src', '#dst')
        self.assertEqual((result['method'], result['trusted']), ('native', True))
        self.assertEqual(self.eval('return window.dropped'), {'inside': True, 'trusted': True})

    def test_upload_gives_the_page_the_file(self):
        path = self.tmp / 'notes.txt'
        path.write_text('umbra upload check\n')
        self.assertExit(self.umbra('upload', '#file', str(path)), 0)
        self.assertExit(self.umbra('wait', '--js', 'window.uploaded'), 0)
        self.assertEqual(self.eval('return window.uploaded'), {'name': 'notes.txt', 'size': 19, 'text': 'umbra upload check\n'})
        posted = self.srv.wait_for('/upload')
        self.assertEqual(posted.method, 'POST')
        self.assertIn(b'filename="notes.txt"', posted.body)
        self.assertIn(b'umbra upload check\n', posted.body)


class PopupDownloadTests(base.UmbraCase):
    link = '<a href="/invoice.csv" target=_blank>Download</a>'

    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        cls.addClassCleanup(cls.srv.close)

    def setUp(self):
        super().setUp()
        self.srv.log.clear()
        self.srv.routes.clear()
        self.srv.delays.clear()
        self.rest = Event()
        self.addCleanup(self.umbra, 'stop')
        self.addCleanup(self.rest.set)
        self.body = b'123,456\n' * 8192
        self.path = base.DOWNLOADS / self.profile / 'invoice.csv'
        self.delay, self.truncate = 0, False
        self.saved = [self.attachment('invoice.csv')]

    def attachment(self, name):
        @self.srv.route('/' + name)
        def send(h):
            h.send_response(200)
            h.send_header('Content-Type', 'text/csv')
            h.send_header('Content-Disposition', 'attachment; filename=' + name)
            h.send_header('Content-Length', str(len(self.body)))
            h.end_headers()
            h.wfile.write(self.body[:32768])
            h.wfile.flush()
            self.rest.wait(self.delay)
            if not self.truncate:
                h.wfile.write(self.body[32768:])

        return {'url': self.srv.url('/' + name), 'path': str(self.path.with_name(name)), 'bytes': len(self.body), 'state': 'complete'}

    def json(self, *args):
        result = self.umbra(*args, '--json')
        self.assertExit(result, 0)
        return json.loads(result.text)

    def open(self, control):
        self.srv.page('/shop', '<title>Shop</title>' + control)
        self.json('open', self.srv.url('/shop'))

    def files(self, tab='main', count=1):
        end = time.monotonic() + 10
        while len(files := self.json('downloads', '--tab', tab)['downloads']) < count and time.monotonic() < end:
            time.sleep(.05)
        self.assertEqual([r.method for r in self.srv.requests('/invoice.csv')], ['GET'])
        return files

    def wait_tabs(self, *names):
        self.assertTrue(wait_for(lambda: [t['tab'] for t in self.json('tabs')['tabs']] == list(names), 4), f'expected tabs {names}')

    def check_saved(self, click):
        self.assertFalse({'newTab', 'downloading', 'error'} & click.keys())
        self.assertEqual((click['receipt']['downloads'], click['receipt']['complete']), (1, True))
        self.assertEqual(click['receipt']['urlAfter'], self.srv.url('/shop'))
        self.assertEqual(click['downloads'], self.saved)
        self.assertEqual(self.files(), self.saved)
        self.assertEqual(self.path.read_bytes(), self.body)
        self.wait_tabs('main')

    def test_blank_link(self):
        self.open(self.link)
        click = self.json('click', 'text=Download')
        self.assertEqual([t['tab'] for t in self.json('tabs')['tabs']], ['main', 'tab-2'])
        self.check_saved(click)

    def test_link_text(self):
        self.open(self.link)
        click = self.umbra('click', 'text=Download')
        self.assertExit(click, 0)
        self.assertEqual(click.text, f'clicked link "Download" (e1) → downloaded invoice.csv to {self.path}\n')
        self.assertEqual(self.files(), self.saved)

    def test_window_open(self):
        self.open("""<button onclick="window.open('/invoice.csv')">Download</button>""")
        self.check_saved(self.json('click', 'button'))

    def test_same_tab(self):
        self.open('<a href="/invoice.csv">Download</a>')
        self.check_saved(self.json('click', 'text=Download'))

    def test_slow_file(self):
        self.delay = 3.5
        self.open(self.link)
        self.check_saved(self.json('click', 'a', '--timeout', '8'))

    def test_past_deadline(self):
        self.delay = 20
        self.open(self.link + ' <a href="/next">Next</a>')
        click = self.json('click', 'text=Download', '--timeout', '3')
        self.assertTrue(click['downloading'])
        self.assertFalse({'newTab', 'downloads', 'error'} & click.keys())
        self.assertEqual((click['receipt']['downloads'], click['receipt']['complete']), (0, False))

        @self.srv.route('/next')
        def finish(h):
            self.rest.set()  # the file finishes during the next click
            self.srv.closing.wait(.5)
            h.reply(body='<title>Next</title>')

        next_click = self.json('click', 'text=Next')
        self.assertEqual((next_click['title'], next_click['receipt']['downloads']), ('Next', 0))
        self.assertFalse({'newTab', 'downloads', 'downloading'} & next_click.keys())
        self.assertEqual(self.files(), self.saved)
        self.assertEqual(self.path.read_bytes(), self.body)
        self.wait_tabs('main')

    def test_failed_transfer(self):
        self.delay, self.truncate = .3, True
        self.open(self.link)
        click = self.json('click', 'a')
        self.assertFalse({'newTab', 'downloading', 'error'} & click.keys())
        self.assertEqual((click['receipt']['downloads'], click['receipt']['complete']), (1, True))
        failed, = click['downloads']
        self.assertTrue(failed['error'])
        self.assertEqual(failed, {'url': self.srv.url('/invoice.csv'), 'state': 'failed', 'error': failed['error']})
        self.assertEqual(self.files(), [failed])
        self.wait_tabs('main')

    def test_closed_popups(self):
        self.delay = 20
        copy = self.attachment('copy.csv')
        self.assertExit(self.umbra('tabs', env={'UMBRA_IDLE': '1'}), 0)
        pid = self.json('status')['pid']
        self.srv.page('/preparing', """<title>P</title>Preparing<script>
            onload = () => { location = '/copy.csv'; setTimeout(() => window.close(), 700) }
            </script>""")
        self.open("""<button onclick="window.open('/invoice.csv'); window.open('/preparing')">Download</button>""")
        self.assertTrue(self.json('click', 'button', '--timeout', '2')['downloading'])
        self.assertEqual(self.json('tab', 'close', 'tab-2')['closed'], 'tab-2')
        self.wait_tabs('main')
        # Leave both transfers unfinished across an idle check, without commands keeping the daemon up.
        self.assertFalse(wait_for(lambda: not base.alive(pid), 2.1))
        self.assertEqual(self.json('downloads', '--tab', 'main')['downloads'], [])
        self.rest.set()
        self.assertCountEqual(self.files(count=2), [*self.saved, copy])
        self.assertTrue(wait_for(lambda: not base.alive(pid), 6), 'the idle daemon did not exit')

    def reuse_popup(self, script):
        self.delay = .8
        self.open(f"""<button onclick="const w = window.open('/invoice.csv');
            setTimeout(() => {{ {script} }}, 400)">Download</button>""")
        click = self.json('click', 'button')
        self.assertEqual(click['downloads'], self.saved)
        self.assertNotIn('newTab', click)
        self.rest.set()

    def test_file_then_page(self):
        self.srv.delays['/thanks'] = 1.6  # still loading a second after the file finishes
        self.srv.page('/thanks', '<title>Thanks</title>Thank you')
        self.reuse_popup("w.location = location.origin + '/thanks'")
        self.assertTrue(wait_for(lambda: [(t['title'], t['url']) for t in self.json('tabs')['tabs']] ==
                                 [('Shop', self.srv.url('/shop')), ('Thanks', self.srv.url('/thanks'))], 4))

    def test_second_file_in_popup(self):
        copy = self.attachment('copy.csv')
        self.srv.delays['/copy.csv'] = 1
        self.reuse_popup("w.location = location.origin + '/copy.csv'")
        self.assertTrue(wait_for(self.path.with_name('copy.csv').exists, 4))
        time.sleep(1.2)  # let cleanup run before any command claims the pop-up
        self.assertEqual(self.files('tab-2', count=2), [*self.saved, copy])
        self.assertEqual(self.path.with_name('copy.csv').read_bytes(), self.body)

    def test_written_during_download(self):
        self.reuse_popup("w.document.write('<title>Order</title>Order 7'); w.document.close()")
        time.sleep(1.2)
        self.assertEqual(self.json('eval', 'return [document.title, document.body.innerText]', '--tab', 'tab-2')['value'], ['Order', 'Order 7'])

    def receipt(self, script='', within=None):
        self.srv.page('/receipt', f'<title>Receipt</title><p>Order</p><script>{script}</script>')
        self.open('<a href="/receipt" target=_blank>Receipt</a>')
        start = time.monotonic()
        click = self.json('click', 'a')
        if within is not None:
            self.assertLess(time.monotonic() - start, within)
        self.assertEqual((click['newTab'], click['title'], click['url']), ('tab-2', 'Receipt', self.srv.url('/receipt')))
        return click

    def test_page_then_download(self):
        self.receipt("onload = () => location.href = '/invoice.csv'")
        self.assertEqual(self.files('tab-2'), self.saved)
        self.assertEqual(self.json('eval', 'return document.title', '--tab', 'tab-2')['value'], 'Receipt')

    def test_written_popup(self):
        self.open("""<button onclick="const w = window.open(''); w.document.write('<p>Order</p>');
            w.document.close(); w.location = location.origin + '/invoice.csv'">Download</button>""")
        self.assertEqual(self.json('click', 'button')['newTab'], 'tab-2')
        self.assertEqual(self.files('tab-2'), self.saved)
        self.assertEqual(self.json('eval', 'return document.querySelector("p").textContent', '--tab', 'tab-2')['value'], 'Order')

    def test_nested_popup(self):
        self.srv.route('/export')(lambda h: (self.rest.wait(3), h.redirect('/invoice.csv')))
        click = self.receipt("onload = () => window.open('/export')")
        self.rest.set()
        self.assertFalse({'downloads', 'downloading', 'error'} & click.keys())
        self.assertEqual((click['receipt']['downloads'], click['receipt']['complete']), (0, True))
        self.assertEqual(self.files(), self.saved)
        self.wait_tabs('main', 'tab-2')

    def test_nested_file_before_receipt(self):
        # Keep the receipt loading until WebKit has started saving the nested file.
        self.srv.route('/hold')(lambda h: (wait_for(self.path.exists, 3), h.reply(204)))
        click = self.receipt("window.open('/invoice.csv'); document.write('<img src=/hold>')")
        self.assertEqual(click['downloads'], self.saved)
        self.assertEqual(self.files(), self.saved)

    def test_receipt_with_stalled_popup(self):
        self.srv.route('/ad')(lambda h: h.stall())
        click = self.receipt("onload = () => window.open('/ad')", within=2)
        self.assertFalse({'downloads', 'downloading', 'loading', 'error'} & click.keys())
        self.assertEqual((click['receipt']['urlAfter'], click['receipt']['complete']), (self.srv.url('/receipt'), True))
        self.assertEqual(self.srv.wait_for('/ad', timeout=2).method, 'GET')

    def test_ordinary_popup(self):
        click = self.receipt()
        self.assertFalse({'downloads', 'downloading', 'error'} & click.keys())
        self.assertEqual((click['receipt']['downloads'], click['receipt']['complete']), (0, True))
        self.assertEqual(self.json('downloads')['downloads'], [])
        self.assertEqual(self.srv.requests('/invoice.csv'), [])

    def test_slow_popup(self):
        self.srv.route('/waiting')(lambda h: h.stall())
        self.open('<a href="/waiting" target=_blank>Wait</a>')
        click = self.json('click', 'a', '--timeout', '3')
        self.assertEqual((click['newTab'], click['loading']), ('tab-2', True))
        self.assertFalse({'downloads', 'downloading', 'error'} & click.keys())


def pdf_file(pages):
    """A PDF with one page for each list of text lines; an empty list draws a shape and no text, as a scan does."""
    kids = ' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))
    objects = ['<< /Type /Catalog /Pages 2 0 R >>', f'<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>',
               '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    for i, lines in enumerate(pages):
        draw = 'BT /F1 12 Tf 14 TL 72 720 Td ' + ' '.join(f'({line}) Tj T*' for line in lines) + ' ET' if lines else '72 72 200 200 re f'
        objects += [f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * i} 0 R /Resources << /Font << /F1 3 0 R >> >> >>',
                    f'<< /Length {len(draw)} >>\nstream\n{draw}\nendstream']
    out, offsets = '%PDF-1.4\n', []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f'{number} 0 obj\n{body}\nendobj\n'
    rows = ''.join(f'{offset:010} 00000 n \n' for offset in offsets)
    return (out + f'xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n{rows}trailer\n<< /Size {len(offsets) + 1} /Root 1 0 R >>\n'
            f'startxref\n{len(out)}\n%%EOF\n').encode()


STATEMENT = pdf_file([['Statement for June', 'Balance due: 41.50'], ['Payment history', 'Paid 20.00 on 3 June']])
STATEMENT_TEXT = '[Page 1 of 2]\nStatement for June\nBalance due: 41.50\n\n[Page 2 of 2]\nPayment history\nPaid 20.00 on 3 June'
STATEMENT_MARKDOWN = '## Page 1 of 2\n\nStatement for June\nBalance due: 41.50\n\n## Page 2 of 2\n\nPayment history\nPaid 20.00 on 3 June'
# No password opens it: its password hashes are zeros.
LOCKED = STATEMENT.replace(b'/Root 1 0 R', b'/Root 1 0 R /ID [<00> <00>] /Encrypt << /Filter /Standard /V 1 /R 2 /P -4 /O <'
                           + b'00' * 32 + b'> /U <' + b'00' * 32 + b'> >>')
LONG = [[f'Row {row} of sheet {sheet}' for row in range(40)] for sheet in range(3000)]
UNREADABLE = {
    '/scan': 'this PDF has no text layer, so it is probably a scan; look at it with `umbra screenshot`, or save it with `umbra download <url> <file>`',
    '/locked': 'this PDF is password-protected; save it with `umbra download <url> <file>` and open it with its password',
    '/damaged': 'this PDF is damaged or incomplete; save it with `umbra download <url> <file>` to check the file',
}


class PDFTextTests(base.UmbraCase):
    """A tab showing a PDF reads as text, from the bytes the tab already has."""
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        srv.page('/login', '<title>Signed in</title><form method=post action="/report"><button>Report</button></form>',
                 headers=[('Set-Cookie', 'member=yes; Path=/')])
        srv.page('/control', '<!doctype html><title>Control</title><h1>Balance</h1><p>Due <b>41.50</b></p>')
        srv.page('/mixed', pdf_file([['Cover letter'], [], ['Signature page']]), ctype='application/pdf')
        srv.page('/long', pdf_file(LONG), ctype='application/pdf')
        for path, body in {'/scan': pdf_file([[], []]), '/locked': LOCKED, '/damaged': b'%PDF-1.4\nnothing follows'}.items():
            srv.page(path, body, ctype='application/pdf')

        @srv.route('/statement')
        def statement(h):
            if h.req.cookies.get('member') != 'yes':
                return h.reply(403, 'sign in first', 'text/plain')
            if len(srv.requests('/statement')) > 1:
                return h.reply(410, 'this link worked once', 'text/plain')
            h.reply(200, STATEMENT, 'application/pdf')

        @srv.route('/report')
        def report(h):
            h.reply(200, STATEMENT, 'application/pdf') if h.req.method == 'POST' else h.reply(405, 'post the form', 'text/plain')

        srv.page('/order', '<title>Order</title><form method=post action="/slow"><button>Place order</button></form>')
        srv.page('/opener', '<title>Opener</title><button onclick="shown = window.open(\'/long\')">Show</button>')

        @srv.route('/slow')
        def slow(h):  # half a PDF, then nothing more until the suite ends
            h.send_response(200)
            h.send_header('Content-Type', 'application/pdf')
            h.send_header('Content-Length', str(len(STATEMENT)))
            h.end_headers()
            h.wfile.write(STATEMENT[:len(STATEMENT) // 2])
            h.wfile.flush()
            srv.closing.wait(60)

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def tearDown(self):
        self.umbra('stop')

    def json(self, *args):
        r = self.umbra(*args, '--json')
        self.assertExit(r, 0)
        return json.loads(r.text)

    def test_a_signed_in_one_time_pdf_reads_as_text_with_one_request(self):
        self.json('open', self.srv.url('/login'))
        url = self.srv.url('/statement')
        looked = self.json('open', url, '--look')
        self.assertEqual((looked['page']['url'], looked['page']['text']), (url, STATEMENT_TEXT))
        read = self.json('text')
        self.assertEqual({key: read[key] for key in ('value', 'chars', 'url', 'pages', 'truncated')},
                         {'value': STATEMENT_TEXT, 'chars': len(STATEMENT_TEXT), 'url': url, 'pages': 2, 'truncated': False})
        self.assertEqual(self.umbra('text').text, STATEMENT_TEXT + '\n')
        self.assertEqual(self.json('markdown')['value'], STATEMENT_MARKDOWN)
        self.assertEqual(self.json('markdown', '--main')['value'], STATEMENT_MARKDOWN)
        self.assertEqual([r.method for r in self.srv.requests('/statement')], ['GET'])

    def test_a_pdf_made_by_a_form_post_is_not_posted_again(self):
        self.json('open', self.srv.url('/login'))
        self.json('click', 'text=Report')
        self.srv.wait_for('/report')
        self.json('wait', '--url', '/report')
        self.assertEqual(self.json('text')['value'], STATEMENT_TEXT)
        self.assertEqual([r.method for r in self.srv.requests('/report')], ['POST'])

    def test_a_pdf_without_readable_text_says_what_to_do_next(self):
        for path, line in UNREADABLE.items():
            with self.subTest(path):
                self.assertEqual(self.json('open', self.srv.url(path), '--look')['page']['text'], line)
                for command in ('text', 'markdown'):
                    r = self.umbra(command)
                    self.assertExit(r, 4)
                    self.assertSays(r, line)
                self.assertEqual(len(self.srv.requests(path)), 1)

    def test_pages_without_text_are_counted_beside_the_pages_with_it(self):
        self.json('open', self.srv.url('/mixed'))
        self.assertEqual(self.json('text')['value'], '[Page 1 of 3]\nCover letter\n\n[Page 3 of 3]\nSignature page\n\n'
                         '(pages with no text layer: 1; see them with `umbra screenshot`)')

    def test_look_keeps_its_budget_and_says_where_a_long_pdf_was_cut(self):
        whole = '\n\n'.join('\n'.join([f'[Page {n} of {len(LONG)}]', *lines]) for n, lines in enumerate(LONG, 1))
        page = whole[:6000].count('[Page ')
        self.assertEqual(self.json('open', self.srv.url('/long'), '--look')['page']['text'], whole[:6000]
                         + f'\n… cut at 6000 characters, on page {page} of {len(LONG)}; `umbra text` reads up to 2000000, `umbra download <url> <file>` saves it all')

    def test_a_long_pdf_can_be_cancelled_and_keeps_its_deadline(self):
        self.json('open', self.srv.url('/long'))
        late = self.umbra('text', '--timeout', '.3')
        self.assertExit(late, 2)
        self.assertSays(late, 'deadline')
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            reading = pool.submit(self.umbra, 'text', '--request', 'long-read')
            until = time.monotonic() + 20
            while self.umbra('cancel', 'long-read').code != 0:
                self.assertFalse(reading.done(), 'the read ended before it could be cancelled')
                self.assertLess(time.monotonic(), until, 'the read never started')
            stopped = reading.result()
        self.assertExit(stopped, 2)
        self.assertSays(stopped, 'cancelled')
        self.json('open', self.srv.url('/control'))
        self.assertEqual(self.json('text')['value'], 'Balance\n\nDue 41.50')

    def test_a_click_that_opens_a_slow_pdf_keeps_its_own_result(self):
        self.json('open', self.srv.url('/order'))
        clicked = self.umbra('click', 'text=Place order', '--look', '--timeout', '4')
        self.assertExit(clicked, 0)
        self.assertTrue(clicked.text.startswith('clicked '), clicked.text)
        self.assertIn(self.srv.url('/slow'), clicked.text)
        self.assertTrue(clicked.text.endswith('\n(preview unavailable)\n'), clicked.text)
        self.assertEqual([r.method for r in self.srv.requests('/slow')], ['POST'])
        # A direct read of it ends in an error of its own, before the deadline would interrupt the tab.
        r = self.umbra('text', '--timeout', '2')
        self.assertExit(r, 2)
        self.assertSays(r, 'this PDF is still loading')
        self.assertEqual([r.method for r in self.srv.requests('/slow')], ['POST'])

    def test_a_pdf_the_tab_leaves_while_it_is_read_is_not_returned(self):
        self.json('open', self.srv.url('/opener'), '--tab', 'opener')
        popup = self.json('click', 'text=Show', '--tab', 'opener')['newTab']
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            reading = pool.submit(self.umbra, 'text', '--tab', popup, '--request', 'left-read')
            until = time.monotonic() + 20
            while not any(job['request'] == 'left-read' and job['state'] == 'running' for job in self.json('tasks')['pending']):
                self.assertFalse(reading.done(), 'the read ended before the tab could leave')
                self.assertLess(time.monotonic(), until, 'the read never started')
            self.json('eval', 'shown.location = "/control"; return 1', '--tab', 'opener')
            left = reading.result()
        self.assertExit(left, 4)
        self.assertSays(left, 'the tab left the PDF while it was being read')

    def test_an_html_page_reads_as_before(self):
        url = self.srv.url('/control')
        looked = self.json('open', url, '--look')
        self.assertEqual(looked['page'], {'url': url, 'title': 'Control', 'text': '- heading "Balance" [level=1]\n- paragraph: Due 41.50'})
        for command, value in {'text': 'Balance\n\nDue 41.50', 'markdown': '# Balance\n\nDue **41.50**'}.items():
            self.assertEqual(self.umbra(command).text, value + '\n')
            read = self.json(command)
            read.pop('request', None)
            self.assertEqual(read, {'value': value, 'chars': len(value), 'url': url})


class SlowPDFTests(base.UmbraCase):
    """A form answered with a PDF that arrives slowly. WebKit's incremental loading sent the form again for the rest."""
    def setUp(self):
        super().setUp()
        self.srv, self.rest = Server(), Event()
        self.addCleanup(self.srv.close)
        self.addCleanup(self.umbra, 'stop')
        self.addCleanup(self.rest.set)
        body = b'%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n' \
               b'3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\n%' + b'x' * 40000 + b'\ntrailer<</Root 1 0 R>>\n%%EOF\n'
        self.srv.page('/order', '<title>Order</title><form method=post action="/receipt"><button>Place order</button></form>')

        @self.srv.route('/receipt')
        def receipt(h):
            h.send_response(200)
            h.send_header('Content-Type', 'application/pdf')
            h.send_header('Content-Length', str(len(body)))
            h.end_headers()
            h.wfile.write(body[:2000])  # under 16 KB, which WebKit then asked for again
            h.wfile.flush()
            self.rest.wait(15)
            h.wfile.write(body[2000:])

    def test_a_form_answered_with_a_slow_pdf_is_sent_once(self):
        self.assertExit(self.umbra('open', self.srv.url('/order')), 0)
        clicked = self.umbra('click', 'text=Place order', '--timeout', '3')
        self.assertExit(clicked, 0)
        self.assertIn('(still loading)', clicked.text)
        self.assertEqual([(r.method, r.headers.get('Range')) for r in self.srv.requests('/receipt')], [('POST', None)])
        self.rest.set()
        self.assertExit(self.umbra('wait', '--js', 'document.readyState === "complete"', '--timeout', '10'), 0)
        self.assertEqual([r.method for r in self.srv.requests('/receipt')], ['POST'])


class DroppedInputCompletionTests(base.UmbraCase):
    """WebKit never running its after-input completion, as macOS 15 did for a held-button drag (forced by
    UMBRA_FAULTS=drop-input-completion): drag still finishes, within its deadline (corpus I14)."""
    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        cls.srv.page('/cmds', COMMANDS)
        cls.srv.route('/api/data')(lambda h: h.reply(200, '{"n": 3}', 'application/json'))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        opened = self.umbra('open', self.srv.url('/cmds'), '--until', 'document.title == "loaded 3"',
                            env={'UMBRA_FAULTS': 'drop-input-completion'})
        self.assertExit(opened, 0)

    def tearDown(self):
        self.umbra('stop')

    def test_drag_finishes_when_webkit_never_says_the_input_arrived(self):
        result = self.umbra('drag', '#src', '#dst', '--json', '--timeout', '10')
        self.assertExit(result, 0)
        self.assertEqual(json.loads(self.umbra('eval', 'return window.dropped', '--json').text)['value'],
                         {'inside': True, 'trusted': True})


UPLOAD_PAGE = """<!doctype html><title>Upload</title>
<input type=file id=single aria-label="Single attachment">
<label for=single id=single-label>Choose single</label>
<input type=file id=hidden-single aria-label="Hidden single" style="display:none">
<button id=open-single type=button onclick="document.getElementById('hidden-single').click()">Open single chooser</button>
<input type=file id=multi aria-label="Multiple attachments" multiple oncancel="window.multiCancelled = true">
<script>
window.changes = [];
for (const input of document.querySelectorAll('input[type=file]')) {
  input.addEventListener('change', async () => {
    const files = [...input.files];
    const body = new FormData();
    for (const f of files) body.append('file', f);
    await fetch('/upload-post?id=' + input.id, { method: 'POST', body });
    const items = [];
    for (const f of files) items.push({ name: f.name, size: f.size, text: await f.text() });
    window.changes.push({ id: input.id, files: items });
  });
}
window.seed = (id, name, text) => {
  const input = document.getElementById(id), dt = new DataTransfer();
  dt.items.add(new File([text], name));
  input.files = dt.files;
};
window.selected = id => [...document.getElementById(id).files].map(f => f.name);
</script>"""


class UploadTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        srv.page('/upload-page', UPLOAD_PAGE)
        srv.route('/upload-post')(lambda h: h.reply(200, 'ok', 'text/plain'))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        self.srv.log.clear()
        self.assertExit(self.umbra('open', self.srv.url('/upload-page')), 0)

    def tearDown(self):
        self.umbra('stop')

    def eval(self, script):
        r = self.umbra('eval', script, '--json')
        self.assertExit(r, 0)
        return json.loads(r.text)['value']

    def make_file(self, name, content):
        path = self.tmp / name
        path.write_text(content)
        return str(path)

    def test_single_input_refuses_multiple_files_and_keeps_selection(self):
        invoice = self.make_file('invoice.txt', 'inv-1')
        receipt = self.make_file('receipt.txt', 'rec-2')
        self.eval("window.seed('single', 'existing.txt', 'keep'); return true")
        self.eval("window.seed('hidden-single', 'hidden-existing.txt', 'keep-hidden'); return true")

        direct = self.umbra('upload', '#single', invoice, receipt)
        self.assertExit(direct, 64)
        self.assertSays(direct, 'takes one file', '2')
        self.assertEqual(self.eval('return window.changes'), [])
        self.assertEqual(self.srv.requests('/upload-post'), [])
        self.assertEqual(self.eval("return window.selected('single')"), ['existing.txt'])

        via_label = self.umbra('upload', '#single-label', invoice, receipt)
        self.assertExit(via_label, 64)
        self.assertSays(via_label, 'takes one file', '2')
        self.assertEqual(self.eval('return window.changes'), [])
        self.assertEqual(self.srv.requests('/upload-post'), [])
        self.assertEqual(self.eval("return window.selected('single')"), ['existing.txt'])

        hidden = self.umbra('upload', '#hidden-single', invoice, receipt)
        self.assertExit(hidden, 64)
        self.assertSays(hidden, 'takes one file', '2')
        self.assertEqual(self.eval('return window.changes'), [])
        self.assertEqual(self.srv.requests('/upload-post'), [])
        self.assertEqual(self.eval("return window.selected('hidden-single')"), ['hidden-existing.txt'])

    def test_button_chooser_refuses_multiple_files_and_keeps_selection(self):
        invoice = self.make_file('invoice.txt', 'inv-1')
        receipt = self.make_file('receipt.txt', 'rec-2')
        self.eval("window.seed('hidden-single', 'kept.txt', 'stay'); return true")

        result = self.umbra('upload', '#open-single', invoice, receipt)
        self.assertExit(result, 64)
        self.assertSays(result, 'takes one file', '2')
        self.assertEqual(self.eval('return window.changes'), [])
        self.assertEqual(self.srv.requests('/upload-post'), [])
        self.assertEqual(self.eval("return window.selected('hidden-single')"), ['kept.txt'])

        # Cancelling the chooser must not leak pending files into a later chooser.
        self.assertExit(self.umbra('click', '#multi'), 0)
        self.assertExit(self.umbra('wait', '--js', 'window.multiCancelled', '--timeout', '3'), 0)
        self.assertEqual(self.eval("return window.selected('multi')"), [])
        self.assertEqual(self.eval('return window.changes'), [])

    def test_multiple_input_accepts_two_files(self):
        invoice = self.make_file('invoice.txt', 'inv-1')
        receipt = self.make_file('receipt.txt', 'rec-2')

        r = self.umbra('upload', '#multi', invoice, receipt, '--json')
        self.assertExit(r, 0)
        reply = json.loads(r.text)
        self.assertEqual(reply['files'], [{'name': 'invoice.txt', 'size': 5}, {'name': 'receipt.txt', 'size': 5}])
        self.assertEqual(reply['method'], 'the file chooser')
        self.assertExit(self.umbra('wait', '--js', 'window.changes.length === 1'), 0)
        self.assertEqual(self.eval('return window.changes'), [{
            'id': 'multi',
            'files': [
                {'name': 'invoice.txt', 'size': 5, 'text': 'inv-1'},
                {'name': 'receipt.txt', 'size': 5, 'text': 'rec-2'},
            ],
        }])
        posted = self.srv.wait_for('/upload-post')
        self.assertEqual(posted.method, 'POST')
        self.assertEqual(posted.query, {'id': 'multi'})
        self.assertIn(b'filename="invoice.txt"', posted.body)
        self.assertIn(b'inv-1', posted.body)
        self.assertIn(b'filename="receipt.txt"', posted.body)
        self.assertIn(b'rec-2', posted.body)

    def test_single_input_accepts_one_file_as_before(self):
        invoice = self.make_file('invoice.txt', 'inv-1')

        r = self.umbra('upload', '#single', invoice, '--json')
        self.assertExit(r, 0)
        reply = json.loads(r.text)
        self.assertEqual(reply['files'], [{'name': 'invoice.txt', 'size': 5}])
        self.assertEqual(reply['method'], 'the file chooser')
        self.assertExit(self.umbra('wait', '--js', 'window.changes.length === 1'), 0)
        self.assertEqual(self.eval('return window.changes'), [{
            'id': 'single',
            'files': [{'name': 'invoice.txt', 'size': 5, 'text': 'inv-1'}],
        }])
        posted = self.srv.wait_for('/upload-post')
        self.assertEqual(posted.method, 'POST')
        self.assertEqual(posted.query, {'id': 'single'})
        self.assertIn(b'filename="invoice.txt"', posted.body)
        self.assertIn(b'inv-1', posted.body)

    def test_ordinary_upload_works_after_refusal(self):
        invoice = self.make_file('invoice.txt', 'inv-1')
        receipt = self.make_file('receipt.txt', 'rec-2')

        refused_btn = self.umbra('upload', '#open-single', invoice, receipt)
        self.assertExit(refused_btn, 64)
        self.assertSays(refused_btn, 'takes one file', '2')
        self.assertEqual(self.srv.requests('/upload-post'), [])

        after_btn = self.umbra('upload', '#open-single', invoice, '--json')
        self.assertExit(after_btn, 0)
        reply_btn = json.loads(after_btn.text)
        self.assertEqual(reply_btn['files'], [{'name': 'invoice.txt', 'size': 5}])
        self.assertEqual(reply_btn['method'], 'the file chooser')
        self.assertExit(self.umbra('wait', '--js', 'window.changes.length === 1'), 0)
        first_post = self.srv.wait_for('/upload-post', count=1)
        self.assertEqual(first_post.query, {'id': 'hidden-single'})
        self.assertIn(b'filename="invoice.txt"', first_post.body)
        self.assertNotIn(b'filename="receipt.txt"', first_post.body)

        refused_direct = self.umbra('upload', '#single', invoice, receipt)
        self.assertExit(refused_direct, 64)
        self.assertSays(refused_direct, 'takes one file', '2')

        after_direct = self.umbra('upload', '#single', receipt, '--json')
        self.assertExit(after_direct, 0)
        reply_direct = json.loads(after_direct.text)
        self.assertEqual(reply_direct['files'], [{'name': 'receipt.txt', 'size': 5}])
        self.assertEqual(reply_direct['method'], 'the file chooser')
        self.assertExit(self.umbra('wait', '--js', 'window.changes.length === 2'), 0)
        self.assertEqual(self.eval('return window.changes'), [
            {'id': 'hidden-single', 'files': [{'name': 'invoice.txt', 'size': 5, 'text': 'inv-1'}]},
            {'id': 'single', 'files': [{'name': 'receipt.txt', 'size': 5, 'text': 'rec-2'}]},
        ])
        second_post = self.srv.wait_for('/upload-post', count=2)
        self.assertEqual(second_post.query, {'id': 'single'})
        self.assertIn(b'filename="receipt.txt"', second_post.body)


# Commands no test names, each with why. A new command must get a test or a line here.
UNTESTED = {
}


class CoverageTests(base.UmbraCase):
    def test_every_command_is_named_by_a_test(self):
        r = self.umbra('schema')
        self.assertExit(r, 0)
        tests = Path(__file__).resolve().parent
        text = '\n'.join(p.read_text() for p in sorted(tests.glob('*.py')) + [tests / 'smoke.sh'])
        missing = set()
        for command in json.loads(r.text)['commands']:
            names = [command['name'], *command['aliases']]
            if not any(re.search(rf"""['"]{re.escape(n)}['"]|\$umbra {re.escape(n)}\b""", text) for n in names):
                missing.add(command['name'])
        self.assertEqual(missing - set(UNTESTED), set(), 'commands no test calls: test them, or say why in UNTESTED')
        self.assertEqual(set(UNTESTED) - missing, set(), 'UNTESTED lists commands a test now names: remove them')


if __name__ == '__main__':
    unittest.main()
