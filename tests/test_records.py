"""Records: a learned route knows where its rows are, which field keys them and each field's type,
so `call --records` (and a route tool's `records`) answers keyed rows instead of raw JSON.

    python3 tests/test_records.py [-v] [RecordsTests.test_name ...]
"""
import json
import re
import subprocess
import unittest

import test_umbra as base
from server import Server

READS = ['/api/v1/courses', '/api/v1/feed', '/api/v1/profiles/7', '/api/v1/notes', '/api/v1/grades',
         '/api/v1/empty', '/api/v1/many', '/api/v1/search?fields=title', '/api/v1/scores']
APP = ('<!doctype html><title>loading</title><script>(async () => {'
       f'for (const url of {json.dumps(READS)}) await fetch(url);'
       "document.title = 'done' })()</script>")

COURSES = [{'id': 1, 'name': 'ELEC 341', 'credits': 3}, {'id': 2, 'name': 'CIVL 250', 'credits': 4}]
FEED = [{'uuid': 'u-1', 'title': 'Lab moved', 'done': False}, {'uuid': 'u-2', 'title': 'Quiz', 'done': True}]
NOTES = [{'text': 'hi', 'at': 1}, {'text': 'yo', 'at': 2}]
TOOL_NAME = re.compile(r'^[a-zA-Z0-9_-]{1,64}$')
PROPERTY = re.compile(r'^[a-zA-Z0-9_.-]{1,64}$')


class RecordsTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        cls.wrapped = cls.emptied = cls.broken = False
        srv.page('/robots.txt', 'User-agent: *\n', ctype='text/plain')
        srv.page('/app', APP)
        answer = lambda body: lambda h: h.reply(200, body() if callable(body) else body, 'application/json')
        srv.route('/api/v1/courses')(answer(lambda: json.dumps({'id': 9, 'error': 'try later'} if cls.broken else {'data': {'items': COURSES}} if cls.wrapped else COURSES)))
        srv.route('/api/v1/feed')(answer(lambda: json.dumps({'data': {'items': [] if cls.emptied else FEED}, 'meta': {'total': 2}})))
        srv.route('/api/v1/profiles/7')(answer(json.dumps({'id': 7, 'name': 'Randy', 'tags': ['a']})))
        srv.route('/api/v1/notes')(answer(json.dumps(NOTES)))
        srv.route('/api/v1/grades')(answer(")]}'\n" + json.dumps({'results': [{'grade_id': 'g1', 'score': 90}, {'grade_id': 'g2', 'score': 85}]})))
        srv.route('/api/v1/empty')(answer(json.dumps({'data': {'items': []}})))
        srv.route('/api/v1/many')(answer(json.dumps([{'id': n, 'n': n} for n in range(250)])))
        srv.route('/api/v1/scores')(answer(json.dumps([{'user_id': 1, 'score': 1}, {'user_id': 2, 'score': 2}])))
        srv.route('/api/v1/search')(lambda h: h.reply(200, json.dumps([{'id': 1, 'fields': h.req.query.get('fields')}]), 'application/json'))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        type(self).wrapped = type(self).emptied = type(self).broken = False
        self.assertExit(self.umbra('open', self.srv.url('/app'), '--tab', 'shop', '--until', 'document.title == "done"'), 0)

    def tearDown(self):
        self.umbra('stop')

    def json(self, *args, code=0):
        r = self.umbra(*args, '--json')
        self.assertExit(r, code)
        return json.loads(r.out or r.err)

    def learn(self):
        return {r['name']: r for r in self.json('learn', 'shop', '--tab', 'shop')['routes']}

    def saved(self):
        return json.loads((base.LOCKS / f'routes-{self.profile}.json').read_text())['shop']

    def test_learn_samples_each_route_once_and_stores_its_shape(self):
        seen = len(self.srv.requests('/api/v1/profiles/7'))
        learned = self.learn()
        self.assertEqual(len(self.srv.requests('/api/v1/profiles/7')), seen + 1, 'one GET with the example the page sent')
        self.assertEqual(learned['courses']['key'], 'id')
        self.assertEqual(learned['courses']['fields'], {'id': 'number', 'name': 'string', 'credits': 'number'})
        self.assertEqual(learned['feed']['key'], 'uuid')
        self.assertEqual(learned['feed']['fields'], {'uuid': 'string', 'title': 'string', 'done': 'boolean'})
        self.assertEqual(learned['profiles']['key'], 'id', 'one object with an id is one record')
        self.assertEqual(learned['profiles']['fields'], {'id': 'number', 'name': 'string', 'tags': 'array'})
        self.assertIsNone(learned['notes']['key'], 'no id: keyed by content')
        self.assertEqual(learned['grades']['key'], 'grade_id', 'past the JSON guard')
        self.assertIsNone(learned['scores']['key'], "user_id is unique in the sample, but scores' rows are not users")
        self.assertNotIn('key', learned['empty'], 'no rows seen yet, no shape')
        saved = self.saved()
        self.assertEqual(saved['feed']['records']['path'], ['data', 'items'])
        self.assertEqual(saved['grades']['records']['path'], ['results'])
        self.assertEqual(saved['profiles']['records']['path'], [])
        listed = self.umbra('routes', 'shop')
        self.assertExit(listed, 0)
        self.assertIn('records keyed by uuid at data.items: done boolean, title string, uuid string', listed.text)
        self.assertIn('records keyed by content: at number, text string', listed.text)
        routes = {r['name']: r for r in self.json('routes', 'shop')['sites'][0]['routes']}
        self.assertEqual(routes['grades']['fields'], {'grade_id': 'string', 'score': 'number'})

    def test_call_records_returns_keyed_rows(self):
        self.learn()
        courses = self.json('call', 'shop', 'courses', '--records')
        self.assertEqual({k: courses[k] for k in ('site', 'route', 'key', 'count')}, {'site': 'shop', 'route': 'courses', 'key': 'id', 'count': 2})
        self.assertEqual(courses['fields'], {'id': 'number', 'name': 'string', 'credits': 'number'})
        self.assertEqual(courses['rows'], [dict(c, _key=str(c['id'])) for c in COURSES])
        feed = self.json('call', 'shop', 'feed', '--records')
        self.assertEqual([r['_key'] for r in feed['rows']], ['u-1', 'u-2'])
        self.assertIs(feed['rows'][0]['done'], False)
        profile = self.json('call', 'shop', 'profiles', '--params', '{"profile_id": 7}', '--records')
        self.assertEqual(profile['rows'], [{'id': 7, 'name': 'Randy', 'tags': ['a'], '_key': '7'}])
        notes = self.json('call', 'shop', 'notes', '--records')
        keys = [r['_key'] for r in notes['rows']]
        self.assertTrue(all(k.startswith('sha256:') for k in keys) and len(set(keys)) == 2, keys)
        self.assertEqual(keys, [r['_key'] for r in self.json('call', 'shop', 'notes', '--records')['rows']], 'content keys are stable')
        text = self.umbra('call', 'shop', 'courses', '--records')
        self.assertExit(text, 0)
        self.assertEqual([json.loads(line) for line in text.text.splitlines()], courses['rows'], 'one compact row per line')
        raw = self.umbra('call', 'shop', 'courses')
        self.assertEqual(json.loads(raw.out), COURSES, 'without --records the JSON is unchanged')

    def test_text_shows_at_most_200_rows(self):
        self.learn()
        many = self.umbra('call', 'shop', 'many', '--records')
        self.assertExit(many, 0)
        lines = many.text.splitlines()
        self.assertEqual(len(lines), 201)
        self.assertEqual(json.loads(lines[199]), {'id': 199, 'n': 199, '_key': '199'})
        self.assertIn('50 more', lines[200])
        self.assertEqual(self.json('call', 'shop', 'many', '--records')['count'], 250)

    def test_fields_keeps_only_those(self):
        self.learn()
        named = self.json('call', 'shop', 'courses', '--fields', 'name', '--fields', 'credits')
        self.assertEqual(named['rows'], [{'name': 'ELEC 341', 'credits': 3, '_key': '1'}, {'name': 'CIVL 250', 'credits': 4, '_key': '2'}])
        self.assertEqual(named['fields'], {'name': 'string', 'credits': 'number'})
        typo = self.umbra('call', 'shop', 'courses', '--fields', 'nmae')
        self.assertExit(typo, 64)
        self.assertSays(typo, 'nmae', 'credits, id, name')

    def test_a_moved_wrapper_is_found_again(self):
        self.learn()
        type(self).wrapped = True
        wrapped = self.json('call', 'shop', 'courses', '--records')
        self.assertEqual([r['_key'] for r in wrapped['rows']], ['1', '2'], 'not one row that is the wrapper')
        self.assertEqual(self.saved()['courses']['records']['path'], ['data', 'items'])
        type(self).wrapped = False
        self.assertEqual(self.json('call', 'shop', 'courses', '--records')['count'], 2)
        self.assertEqual(self.saved()['courses']['records']['path'], [])

    def test_an_error_object_is_never_the_rows_even_for_a_shape_saved_before_kinds(self):
        self.learn()
        path = base.LOCKS / f'routes-{self.profile}.json'
        self.assertEqual((self.saved()['courses']['records']['list'], self.saved()['profiles']['records']['list']), (True, False))
        old = json.loads(path.read_text())
        for route in old['shop'].values():
            route.get('records', {}).pop('list', None)
        path.write_text(json.dumps(old))
        profile = self.json('call', 'shop', 'profiles', '--params', '{"profile_id": 7}', '--records')
        self.assertEqual([r['_key'] for r in profile['rows']], ['7'], 'one object with every field it had is still the record')
        self.assertIs(self.saved()['profiles']['records']['list'], False)
        before = self.saved()['courses']['records']
        type(self).broken = True
        broken = self.json('call', 'shop', 'courses', '--records')
        self.assertEqual(broken['count'], 0, 'an error object is not one course')
        self.assertEqual(self.saved()['courses']['records'], before)
        type(self).broken = False
        self.assertEqual(self.json('call', 'shop', 'courses', '--records')['count'], 2)

    def test_no_rows_still_succeeds(self):
        self.learn()
        empty = self.json('call', 'shop', 'empty', '--records')
        self.assertEqual((empty['count'], empty['rows'], empty['key']), (0, [], None))
        self.assertExit(self.umbra('call', 'shop', 'empty', '--fields', 'id'), 0)
        self.assertEqual(json.loads(self.umbra('call', 'shop', 'empty').out), {'data': {'items': []}})
        before = self.saved()['feed']['records']
        type(self).emptied = True
        self.assertEqual(self.json('call', 'shop', 'feed', '--records')['count'], 0)
        self.assertEqual(self.saved()['feed']['records'], before, 'a shape that found rows is kept when there are none')

    def mcp(self, client):
        mcp = base.spawn('mcp', profile=self.profile, stdin=subprocess.PIPE)

        def request(id, method, params):
            mcp.stdin.write((json.dumps({'jsonrpc': '2.0', 'id': id, 'method': method, 'params': params}) + '\n').encode())
            mcp.stdin.flush()
            return json.loads(mcp.stdout.readline())['result']
        request(1, 'initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': client, 'version': '1'}})
        return mcp, request

    def test_mcp_route_tools_offer_records_and_say_what_they_hold(self):
        self.learn()
        mcp, request = self.mcp('claude-code')
        try:
            tools = {t['name']: t for t in request(2, 'tools/list', {})['tools']}
            self.assertTrue(all(TOOL_NAME.match(name) for name in tools))
            for t in tools.values():
                self.assertTrue(all(PROPERTY.match(key) for key in t['inputSchema']['properties']), t['name'])
            courses = tools['shop_courses']
            props = courses['inputSchema']['properties']
            self.assertEqual(props['records']['type'], 'boolean')
            self.assertEqual(props['fields'], {'type': 'array', 'items': {'type': 'string'}, 'description': props['fields']['description']})
            self.assertIn('keyed by id: credits number, id number, name string', courses['description'])
            self.assertIn('records', tools['call']['inputSchema']['properties'])
            self.assertEqual(tools['call']['inputSchema']['properties']['fields']['type'], 'array')
            self.assertIn('keyed by content: at number, text string', tools['shop_notes']['description'])
            search = tools['shop_search']['inputSchema']['properties']
            self.assertEqual(search['fields']['type'], 'string', "the route's own query value keeps its name")
            self.assertEqual(search['records']['type'], 'boolean')
            result = request(3, 'tools/call', {'name': 'shop_courses', 'arguments': {'records': True, 'fields': ['name']}})
            self.assertNotIn('isError', result)
            rows = lambda r: [json.loads(line) for line in r['content'][0]['text'].splitlines() if line.startswith('{')]
            self.assertEqual(rows(result), [{'name': 'ELEC 341', '_key': '1'}, {'name': 'CIVL 250', '_key': '2'}])
            self.assertNotIn('rows', result.get('structuredContent', {}), 'the rows reach the model once, as the text')
            result = request(4, 'tools/call', {'name': 'shop_search', 'arguments': {'fields': 'x', 'records': True}})
            self.assertEqual(rows(result), [{'id': 1, 'fields': 'x', '_key': '1'}])
            raw = request(5, 'tools/call', {'name': 'shop_courses', 'arguments': {}})
            self.assertEqual(json.loads(raw['content'][0]['text']), COURSES)
        finally:
            mcp.stdin.close()
            mcp.wait(10)

    def test_mcp_rows_past_the_text_stay_reachable_for_both_clients(self):
        self.learn()
        for client in ('claude-code', 'codex-mcp-client'):
            mcp, request = self.mcp(client)
            try:
                result = request(2, 'tools/call', {'name': 'shop_many', 'arguments': {'records': True}})
                self.assertNotIn('isError', result)
                structured = result['structuredContent']
                self.assertTrue(structured['partial'], client)
                self.assertEqual(len(structured['rows']), 250, client)
                self.assertEqual(structured['rows'][249]['_key'], '249', client)
            finally:
                mcp.stdin.close()
                mcp.wait(10)

    def test_codex_reads_records_as_text_rows(self):
        self.learn()
        mcp, request = self.mcp('codex-mcp-client')
        try:
            result = request(2, 'tools/call', {'name': 'shop_feed', 'arguments': {'records': True}})
            self.assertNotIn('isError', result)
            rows = [json.loads(line) for line in result['content'][0]['text'].splitlines()]
            self.assertEqual([r['_key'] for r in rows], ['u-1', 'u-2'])
            self.assertEqual(result['structuredContent']['key'], 'uuid')
        finally:
            mcp.stdin.close()
            mcp.wait(10)


if __name__ == '__main__':
    unittest.main()
