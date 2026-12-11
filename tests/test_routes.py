"""Learned routes: `learn` saves the JSON GETs a page made, `call` replays them with the browser's
session, and `umbra mcp` offers each one as a tool, for Claude Code and Codex alike.

    python3 tests/test_routes.py [-v] [RoutesTests.test_name ...]
"""
import json
import re
import subprocess
import unittest

import test_umbra as base
from server import Server

APP = """<!doctype html><title>loading</title><script>
(async () => {
  await fetch('/api/v1/courses?per_page=50&access_token=leak-me');
  await new Promise(done => { const x = new XMLHttpRequest(); x.open('GET', '/api/v1/courses/123/assignments?include=due');
                              x.onload = done; x.send() });
  await fetch('/api/v1/mark', {method: 'POST', body: '{}'});
  await fetch('/page.html');
  await fetch('/api/v1/courses/123/assignment_groups?include[]=assignments&include[]=discussion_topic&enrollment_state=active&since=2026-01-01T00:00:00%2B00:00');
  await fetch('/api/share/0123456789abcdef0123456789abcdef/items');
  await fetch('/api/logout');
  await fetch('/api/broken');
  document.title = 'done';
})()
</script>"""

TOOL_NAME = re.compile(r'^[a-zA-Z0-9_-]{1,64}$')  # what both Claude and Codex (OpenAI) accept
PROPERTY = re.compile(r'^[a-zA-Z0-9_.-]{1,64}$')


class RoutesTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        srv.page('/robots.txt', 'User-agent: *\n', ctype='text/plain')
        srv.page('/login', '<title>in</title>', headers=[('Set-Cookie', 'sid=s1; Path=/')])
        srv.page('/app', APP)
        srv.page('/plain', '<title>plain</title>')
        srv.page('/page.html', '<p>not json</p>')
        cls.changed = False

        def signed(h, body):
            if h.req.cookies.get('sid') != 's1':
                return h.reply(401, '{"error":"unauthorized"}', 'application/json')
            if cls.changed:
                return h.reply(200, '<html>moved</html>')
            h.reply(200, body, 'application/json; charset=utf-8')
        srv.route('/api/v1/courses')(lambda h: signed(h, 'while(1);[{"id":123,"name":"ELEC 341"}]'))
        for course in (123, 456):
            srv.route(f'/api/v1/courses/{course}/assignments')(
                lambda h, course=course: signed(h, json.dumps([{'course': course, 'include': h.req.query.get('include')}])))
        srv.route('/api/v1/mark')(lambda h: h.reply(200, '{"ok":true}', 'application/json'))
        raw = lambda h: signed(h, json.dumps({'raw': h.path}))
        srv.route('/api/v1/courses/123/assignment_groups')(raw)
        srv.route('/api/v1/courses/7/assignment_groups')(raw)
        srv.route('/api/share/0123456789abcdef0123456789abcdef/items')(raw)
        srv.route('/api/logout')(lambda h: h.reply(200, '{"ok":true}', 'application/json'))
        srv.route('/api/broken')(lambda h: h.reply(200 if not cls.changed else 500, '{}', 'application/json'))
        long = 'averyveryverylongsegmentnamethatgoes'
        srv.page('/long', f"<title>l</title><script>fetch('/api/{long}').then(() => fetch('/api/{long}/5')).then(() => document.title = 'done')</script>")
        srv.route(f'/api/{long}')(lambda h: h.reply(200, '[]', 'application/json'))
        srv.route(f'/api/{long}/5')(lambda h: h.reply(200, '[]', 'application/json'))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        type(self).changed = False
        self.assertExit(self.umbra('open', self.srv.url('/login'), '--tab', 'work'), 0)
        self.assertExit(self.umbra('open', self.srv.url('/app'), '--tab', 'work', '--until', 'document.title == "done"'), 0)

    def tearDown(self):
        self.umbra('stop')

    def json(self, *args, code=0):
        r = self.umbra(*args, '--json')
        self.assertExit(r, code)
        return json.loads(r.out or r.err)

    def learn(self):
        return self.json('learn', 'canvas', '--tab', 'work')

    def test_learn_keeps_json_reads_with_ids_as_params_and_drops_secrets(self):
        learned = {r['name']: r for r in self.learn()['routes']}
        self.assertEqual(set(learned), {'courses', 'courses_assignments', 'courses_assignment_groups', 'share_items', 'broken'},
                         'no POST, no HTML, no logout')
        self.assertEqual(learned['courses']['url'], self.srv.url('/api/v1/courses'))
        self.assertEqual(learned['courses']['query'], [['per_page', '50']], 'access_token is never kept')
        self.assertEqual(learned['courses_assignment_groups']['query'],
                         [['include%5B%5D', 'assignments'], ['include%5B%5D', 'discussion_topic'], ['enrollment_state', 'active'],
                          ['since', '2026-01-01T00:00:00%2B00:00']], 'repeats, state-like names and encoding kept as sent')
        self.assertEqual(learned['courses_assignments']['url'], self.srv.url('/api/v1/courses/{course_id}/assignments'))
        self.assertEqual(learned['courses_assignments']['params'], ['course_id'])
        self.assertEqual(learned['courses_assignments']['tool'], 'canvas_courses_assignments')
        saved = (base.LOCKS / f'routes-{self.profile}.json')
        self.assertNotIn('leak-me', saved.read_text())
        self.assertNotIn('0123456789abcdef', saved.read_text(), 'a long path token is never kept as an example')
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        again = self.learn()
        self.assertEqual({r['name'] for r in again['routes']}, set(learned), 'learning again updates, never duplicates')
        listed = self.umbra('routes')
        self.assertExit(listed, 0)
        self.assertIn(f'canvas courses_assignments  GET {self.srv.url("/api/v1/courses/{course_id}/assignments")}', listed.text)

    def test_call_uses_the_session_fills_params_and_strips_json_guards(self):
        self.learn()
        r = self.umbra('call', 'canvas', 'courses_assignments', '--params', '{"course_id": 456}')
        self.assertExit(r, 0)
        self.assertEqual(json.loads(r.out), [{'course': 456, 'include': 'due'}])
        sent = self.srv.requests('/api/v1/courses/456/assignments')[-1]
        self.assertEqual(sent.cookies.get('sid'), 's1')
        self.assertEqual(sent.query, {'include': 'due'})
        courses = self.json('call', 'canvas', 'courses', '--params', '{"per_page": 5}')
        self.assertEqual(courses['data'], [{'id': 123, 'name': 'ELEC 341'}], 'while(1); is stripped')
        self.assertEqual(self.srv.requests('/api/v1/courses')[-1].query, {'per_page': '5'})

    def test_call_replays_query_repeats_and_encoding_and_takes_arrays(self):
        self.learn()
        sent = self.json('call', 'canvas', 'courses_assignment_groups', '--params', '{"course_id": 7}')['data']['raw']
        self.assertEqual(sent, '/api/v1/courses/7/assignment_groups?include%5B%5D=assignments&include%5B%5D=discussion_topic'
                               '&enrollment_state=active&since=2026-01-01T00:00:00%2B00:00')
        sent = self.json('call', 'canvas', 'courses_assignment_groups', '--params',
                         '{"course_id": 7, "include": ["a", "b c"], "enrollment_state": null}')['data']['raw']
        self.assertEqual(sent, '/api/v1/courses/7/assignment_groups?enrollment_state=active&since=2026-01-01T00:00:00%2B00:00'
                               '&include%5B%5D=a&include%5B%5D=b%20c')
        self.assertExit(self.umbra('call', 'canvas', 'share_items', '--params', '{"share_id": ".."}'), 64)
        missing = self.umbra('call', 'canvas', 'share_items')
        self.assertExit(missing, 64)
        self.assertNotIn('0123456789abcdef', missing.err)

    def test_long_names_stay_within_the_tool_limit_and_a_broken_file_is_kept(self):
        self.assertExit(self.umbra('open', self.srv.url('/long'), '--tab', 'long', '--until', 'document.title == "done"'), 0)
        site = 'a' * 32
        names = [r['tool'] for r in self.json('learn', site, '--tab', 'long')['routes']]
        self.assertEqual(len(set(names)), 2)
        self.assertTrue(all(TOOL_NAME.match(n) for n in names), names)
        saved = base.LOCKS / f'routes-{self.profile}.json'
        saved.write_text('{not json')
        self.assertExit(self.umbra('learn', 'canvas', '--tab', 'work'), 78)
        self.assertEqual(saved.read_text(), '{not json')

    def test_call_errors_say_what_to_do(self):
        self.learn()
        missing = self.umbra('call', 'canvas', 'courses_assignments')
        self.assertExit(missing, 64)
        self.assertSays(missing, 'course_id', '123')
        self.assertExit(self.umbra('call', 'canvas', 'nope'), 64)
        self.assertExit(self.umbra('call', 'canvas', 'courses', '--params', '[1]'), 64)
        type(self).changed = True
        self.assertExit(self.umbra('call', 'canvas', 'broken'), 5)
        moved = self.umbra('call', 'canvas', 'courses')
        self.assertExit(moved, 4)
        self.assertSays(moved, 'learn canvas')
        type(self).changed = False
        self.assertExit(self.umbra('eval', 'document.cookie = "sid=; Max-Age=0; Path=/"', '--tab', 'work'), 0)
        self.assertExit(self.umbra('call', 'canvas', 'courses'), 3)

    def test_learn_refuses_bad_names_and_pages_without_json(self):
        self.assertExit(self.umbra('learn', 'Canvas_1', '--tab', 'work'), 64)
        self.assertExit(self.umbra('open', self.srv.url('/plain'), '--tab', 'plain'), 0)
        self.assertExit(self.umbra('learn', 'plain', '--tab', 'plain'), 4)
        self.assertExit(self.umbra('routes', 'plain'), 64)

    def test_forget(self):
        self.learn()
        self.assertExit(self.umbra('routes', 'canvas', '--forget'), 0)
        self.assertIn('no routes learned', self.umbra('routes').text)
        self.assertExit(self.umbra('call', 'canvas', 'courses'), 64)

    def test_mcp_offers_each_route_as_a_tool(self):
        self.learn()
        mcp = base.spawn('mcp', profile=self.profile, stdin=subprocess.PIPE)
        try:
            def request(id, method, params):
                mcp.stdin.write((json.dumps({'jsonrpc': '2.0', 'id': id, 'method': method, 'params': params}) + '\n').encode())
                mcp.stdin.flush()
                return json.loads(mcp.stdout.readline())['result']
            request(1, 'initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}})
            tools = {t['name']: t for t in request(2, 'tools/list', {})['tools']}
            self.assertTrue(all(TOOL_NAME.match(name) for name in tools))
            for t in tools.values():  # the Anthropic API rejects a tool with any other property name
                self.assertTrue(all(PROPERTY.match(key) for key in t['inputSchema']['properties']), t['name'])
            groups = tools['canvas_courses_assignment_groups']['inputSchema']['properties']
            self.assertEqual(groups['include']['type'], 'array')
            self.assertNotIn('0123456789abcdef', json.dumps(tools))
            tool = tools['canvas_courses_assignments']
            self.assertEqual(tool['inputSchema']['required'], ['course_id'])
            self.assertEqual(set(tool['inputSchema']['properties']), {'course_id', 'include', 'records', 'fields'})
            self.assertTrue(tool['annotations']['readOnlyHint'])
            result = request(3, 'tools/call', {'name': 'canvas_courses_assignments', 'arguments': {'course_id': '456'}})
            self.assertNotIn('isError', result)
            self.assertEqual(json.loads(result['content'][0]['text']), [{'course': 456, 'include': 'due'}])
            generic = request(4, 'tools/call', {'name': 'call', 'arguments': {'site': 'canvas', 'route': 'courses', 'params': {'per_page': 2}}})
            self.assertEqual(json.loads(generic['content'][0]['text']), [{'id': 123, 'name': 'ELEC 341'}])
            missing = request(5, 'tools/call', {'name': 'canvas_courses_assignments', 'arguments': {}})
            self.assertTrue(missing['isError'])
        finally:
            mcp.stdin.close()
            mcp.wait(10)


if __name__ == '__main__':
    unittest.main()
