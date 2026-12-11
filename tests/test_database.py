"""The web as a local database: `sync` stores a learned route's rows in SQLite with the browser's
session, `query` reads them read-only, `changes` says what moved, `tables` lists the views.

    python3 tests/test_database.py [-v] [DatabaseTests.test_name ...]
"""
import copy
import json
import re
import subprocess
import unittest

import test_umbra as base
from server import Server

APP = """<!doctype html><title>loading</title><script>
(async () => {
  await fetch('/api/courses');
  await fetch('/api/courses/123/assignments');
  document.title = 'done';
})()
</script>"""

COURSES = [{'id': 123, 'name': 'ELEC 341'}, {'id': 456, 'name': 'CIVL 250'}]
ASSIGNMENTS = {
    123: [{'id': 11, 'name': 'Lab 1', 'due_at': '2026-12-12T07:59:00Z', 'points': 10, 'submission': {'submitted': True}},
          {'id': 12, 'name': 'Lab 2', 'due_at': '2026-12-14T07:59:00Z', 'points': 10, 'submission': {'submitted': False}},
          {'id': 13, 'name': 'Quiz', 'due_at': '2026-12-20T07:59:00Z', 'points': 5, 'submission': {'submitted': False}}],
    456: [{'id': 21, 'name': 'Report', 'due_at': '2026-12-13T07:59:00Z', 'points': 20, 'submission': {'submitted': False}}],
}

TOOL_NAME = re.compile(r'^[a-zA-Z0-9_-]{1,64}$')
PROPERTY = re.compile(r'^[a-zA-Z0-9_.-]{1,64}$')


class DatabaseTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        srv.page('/robots.txt', 'User-agent: *\n', ctype='text/plain')
        srv.page('/login', '<title>in</title>', headers=[('Set-Cookie', 'sid=s1; Path=/')])
        srv.page('/app', APP)

        def signed(h, data):
            if h.req.cookies.get('sid') != 's1':
                return h.reply(401, '{"error":"unauthorized"}', 'application/json')
            h.reply(200, json.dumps(data), 'application/json')
        srv.route('/api/courses')(lambda h: signed(h, cls.courses))
        for course in (123, 456):
            srv.route(f'/api/courses/{course}/assignments')(lambda h, course=course: signed(h, cls.assignments[course]))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        type(self).assignments = copy.deepcopy(ASSIGNMENTS)
        type(self).courses = copy.deepcopy(COURSES)
        self.assertExit(self.umbra('open', self.srv.url('/login'), '--tab', 'work'), 0)
        self.assertExit(self.umbra('open', self.srv.url('/app'), '--tab', 'work', '--until', 'document.title == "done"'), 0)
        learned = self.json('learn', 'canvas', '--tab', 'work')
        self.assertEqual({r['name'] for r in learned['routes']}, {'courses', 'courses_assignments'})

    def tearDown(self):
        self.umbra('stop')

    def json(self, *args, code=0):
        r = self.umbra(*args, '--json')
        self.assertExit(r, code)
        return json.loads(r.out or r.err)

    def query(self, sql, *more):
        return self.json('query', sql, *more)

    def counts(self, synced, route):
        found = next(r for r in synced['routes'] if r['route'] == route)
        return {k: found[k] for k in ('added', 'changed', 'removed', 'unchanged')}

    def test_sync_counts_changes_and_tables(self):
        synced = self.json('sync', 'canvas')
        self.assertEqual(self.counts(synced, 'courses'), {'added': 2, 'changed': 0, 'removed': 0, 'unchanged': 0})
        self.assertEqual(synced['skipped'], [{'route': 'courses_assignments', 'needs': ['course_id']}])
        first = self.json('sync', 'canvas', 'courses_assignments', '--params', '{"course_id": 123}')
        self.assertEqual(self.counts(first, 'courses_assignments'), {'added': 3, 'changed': 0, 'removed': 0, 'unchanged': 0})
        again = self.json('sync', 'canvas', 'courses_assignments', '--params', '{"course_id": "123"}')
        self.assertEqual(self.counts(again, 'courses_assignments'), {'added': 0, 'changed': 0, 'removed': 0, 'unchanged': 3},
                         '"123" and 123 are the same fan-out')

        rows = self.assignments[123]
        rows[0]['points'] = 12
        del rows[1]
        rows.append({'id': 14, 'name': 'Lab 3', 'due_at': '2026-12-16T07:59:00Z', 'points': 10, 'submission': {'submitted': False}})
        second = self.json('sync', 'canvas', 'courses_assignments', '--params', '{"course_id": 123}')
        self.assertEqual(self.counts(second, 'courses_assignments'), {'added': 1, 'changed': 1, 'removed': 1, 'unchanged': 1})

        changes = self.json('changes', 'canvas/courses_assignments', '--since', '1h')['changes']
        self.assertEqual(len(changes), 6)
        latest = {c['kind']: c for c in changes[:3]}
        self.assertEqual(set(latest), {'added', 'changed', 'removed'}, 'newest first')
        self.assertEqual(latest['added']['row']['id'], 14)
        self.assertEqual(latest['changed']['row']['points'], 12)
        self.assertEqual(latest['removed']['row']['name'], 'Lab 2', 'a removed change carries the row it had')
        self.assertEqual(latest['removed']['params'], {'course_id': 123})
        self.assertEqual(self.json('changes', 'canvas', '--since', '2999-01-01')['changes'], [])
        self.assertEqual(len(self.json('changes', '--limit', '2')['changes']), 2)
        self.assertExit(self.umbra('changes', '--since', 'yesterday'), 64)

        present = self.query('select _key, points from canvas_courses_assignments order by _key')
        self.assertEqual(present['rows'], [{'_key': '11', 'points': 12}, {'_key': '13', 'points': 5}, {'_key': '14', 'points': 10}])
        tables = {t['view']: t for t in self.json('tables')['tables']}
        self.assertEqual(set(tables), {'canvas_courses', 'canvas_courses_assignments'})
        self.assertEqual(tables['canvas_courses_assignments']['rows'], 3)
        self.assertEqual(tables['canvas_courses_assignments']['columns'],
                         ['_key', '_updated', 'course_id', 'due_at', 'id', 'name', 'points', 'submission'])
        host = f'127.0.0.1:{self.srv.port}'
        self.assertEqual(tables['canvas_courses_assignments']['host'], host, 'ties the view to the address a request names')
        self.assertIn(f'canvas_courses_assignments  {host}  3 rows  synced just now', self.umbra('tables').text)
        said = self.umbra('query', 'select name from canvas_courses_assignments').text
        self.assertIn(f'from canvas_courses_assignments: {host}, synced just now', said, 'an answer says where its rows came from')
        self.assertNotIn('canvas_courses:', said, 'only the views it read')

        db = base.LOCKS / f'records-{self.profile}.sqlite'
        self.assertEqual(db.stat().st_mode & 0o777, 0o600)
        for extra in (db.with_name(db.name + '-wal'), db.with_name(db.name + '-shm')):
            if extra.exists():
                self.assertEqual(extra.stat().st_mode & 0o777, 0o600, extra.name)
        saved = json.loads((base.LOCKS / f'routes-{self.profile}.json').read_text())
        self.assertEqual(saved['canvas']['courses_assignments']['records']['key'], 'id', 'the inferred shape is saved')

    def test_each_fans_out_per_course_and_keeps_courses_apart(self):
        self.assertExit(self.umbra('sync', 'canvas', 'courses'), 0)
        self.assertExit(self.umbra('sync', 'canvas', '--each', 'select 1'), 64)
        synced = self.json('sync', 'canvas', 'courses_assignments', '--each', 'select id as course_id from canvas_courses')
        found = synced['routes'][0]
        self.assertEqual((found['calls'], found['added']), (2, 4))
        sent = [r.t for r in self.srv.requests() if r.path.endswith('/assignments')][-2:]
        self.assertGreaterEqual(sent[1] - sent[0], 0.2, 'human pace between calls')
        per = self.query('select course_id, count(*) as n from canvas_courses_assignments group by course_id order by course_id')
        self.assertEqual(per['rows'], [{'course_id': 123, 'n': 3}, {'course_id': 456, 'n': 1}])

        self.assignments[456] = []
        only = self.json('sync', 'canvas', 'courses_assignments', '--params', '{"course_id": 456}')
        self.assertEqual(self.counts(only, 'courses_assignments'), {'added': 0, 'changed': 0, 'removed': 1, 'unchanged': 0})
        per = self.query('select course_id, count(*) as n from canvas_courses_assignments group by course_id')
        self.assertEqual(per['rows'], [{'course_id': 123, 'n': 3}], "course 456's answer never removes course 123's rows")

    def test_query_joins_views_and_filters_by_json_fields(self):
        self.assertExit(self.umbra('sync', 'canvas', 'courses'), 0)
        self.assertExit(self.umbra('sync', 'canvas', 'courses_assignments', '--each', 'select id as course_id from canvas_courses'), 0)
        due = self.query("""
            select c.name as course, a.name as assignment, a.due_at from canvas_courses_assignments a
            join canvas_courses c on c.id = a.course_id
            where json_extract(a.submission, '$.submitted') = 0 and a.due_at < '2026-12-15'
            order by a.due_at""")
        self.assertEqual(due['columns'], ['course', 'assignment', 'due_at'])
        self.assertEqual(due['rows'], [{'course': 'CIVL 250', 'assignment': 'Report', 'due_at': '2026-12-13T07:59:00Z'},
                                       {'course': 'ELEC 341', 'assignment': 'Lab 2', 'due_at': '2026-12-14T07:59:00Z'}])
        self.assertEqual((due['count'], due['truncated']), (2, False))
        text = self.umbra('query', 'select name, points from canvas_courses_assignments where points >= 20').text
        self.assertEqual(text.strip().splitlines()[:2], ['name\tpoints', 'Report\t20'])
        self.assertTrue(text.strip().splitlines()[2].startswith('from canvas_courses_assignments: '))
        limited = self.query('select * from canvas_courses_assignments', '--limit', '1')
        self.assertEqual((limited['count'], limited['truncated']), (1, True))
        raw = self.query("select count(*) as n from records where site = 'canvas' and removed is null")
        self.assertEqual(raw['rows'], [{'n': 6}])

    def test_query_refuses_anything_but_one_read(self):
        self.assertExit(self.umbra('sync', 'canvas', 'courses'), 0)
        db = base.LOCKS / f'records-{self.profile}.sqlite'
        for sql in ["insert into changes values ('t', 's', 'r', '{}', 'k', 'added', '{}')",
                    "delete from records",
                    "with gone as (select 1) delete from records",
                    "with x as (select 1) insert into changes select 't', 's', 'r', '{}', 'k', 'added', '{}' from x",
                    f"attach database '{self.tmp}/other.sqlite' as other",
                    "detach database main",
                    "pragma journal_mode = delete",
                    "pragma writable_schema = 1",
                    "select 1; delete from records",
                    "select 1; select 2",
                    "create table t (x)",
                    "drop view canvas_courses",
                    "vacuum",
                    "begin",
                    "select * from nowhere",
                    ""]:
            r = self.umbra('query', sql)
            self.assertExit(r, 64)
            self.assertSays(r)
        self.assertIn('no such table', self.umbra('query', 'select * from nowhere').err)
        self.assertFalse((self.tmp / 'other.sqlite').exists())
        self.assertEqual(self.query('select count(*) as n from canvas_courses')['rows'], [{'n': 2}])
        self.assertEqual(self.query('select count(*) as n from changes')['rows'], [{'n': 2}])
        self.assertExit(self.umbra('query', 'pragma table_info(records)'), 0)
        self.assertExit(self.umbra('query', 'select 1;  -- trailing comment'), 0)
        self.assertEqual(db.stat().st_mode & 0o777, 0o600)

    def test_signed_out_exits_3_and_keeps_stored_rows(self):
        self.assertExit(self.umbra('sync', 'canvas', 'courses'), 0)
        self.assertExit(self.umbra('eval', 'document.cookie = "sid=; Max-Age=0; Path=/"', '--tab', 'work'), 0)
        before = len(self.srv.requests())
        r = self.umbra('sync', 'canvas', 'courses_assignments', '--each', 'select id as course_id from canvas_courses')
        self.assertExit(r, 3)
        self.assertSays(r, 'signed out')
        self.assertEqual(len([q for q in self.srv.requests()[before:] if q.path.endswith('/assignments')]), 1, 'stops at the first signed-out call')
        self.assertExit(self.umbra('sync', 'canvas'), 3)
        self.assertEqual(self.query('select count(*) as n from canvas_courses')['rows'], [{'n': 2}])
        self.assertEqual([c['kind'] for c in self.json('changes')['changes']], ['added', 'added'])

    def test_a_wrapped_list_or_an_error_answer_never_removes_rows(self):
        self.assertExit(self.umbra('sync', 'canvas', 'courses'), 0)
        type(self).courses = {'data': copy.deepcopy(COURSES), 'meta': {'page': 1}}
        for _ in range(2):
            wrapped = self.json('sync', 'canvas', 'courses')
            self.assertEqual(self.counts(wrapped, 'courses'), {'added': 0, 'changed': 0, 'removed': 0, 'unchanged': 2})
        for answer in ({'errors': [{'message': 'try later'}]}, {'id': 9, 'error': 'try later'}):
            type(self).courses = answer
            r = self.umbra('sync', 'canvas', 'courses')
            self.assertExit(r, 4)
            self.assertSays(r, 'the answer has no rows; skipped')
        self.assertEqual(self.query('select _key from canvas_courses order by _key')['rows'], [{'_key': '123'}, {'_key': '456'}])
        self.assertEqual([c['kind'] for c in self.json('changes', 'canvas/courses')['changes']], ['added', 'added'])

    def test_rows_sharing_a_key_are_all_kept(self):
        self.assignments[123] = [{'id': 11, 'name': 'Lab 1'}, {'id': 11, 'name': 'Lab 1 retake'}, {'id': 12, 'name': 'Lab 2'}]
        synced = self.json('sync', 'canvas', 'courses_assignments', '--params', '{"course_id": 123}')
        self.assertEqual(self.counts(synced, 'courses_assignments'), {'added': 3, 'changed': 0, 'removed': 0, 'unchanged': 0})
        rows = self.query('select _key, name from canvas_courses_assignments order by name')['rows']
        self.assertEqual([r['name'] for r in rows], ['Lab 1', 'Lab 1 retake', 'Lab 2'])
        self.assertEqual(len({r['_key'] for r in rows}), 3)
        self.assertEqual(rows[2]['_key'], '12', 'a key held once stays plain')
        called = self.json('call', 'canvas', 'courses_assignments', '--params', '{"course_id": 123}', '--records')['rows']
        self.assertEqual(sorted(r['_key'] for r in called), sorted(r['_key'] for r in rows), 'call keys rows as sync does')
        again = self.json('sync', 'canvas', 'courses_assignments', '--params', '{"course_id": 123}')
        self.assertEqual(self.counts(again, 'courses_assignments'), {'added': 0, 'changed': 0, 'removed': 0, 'unchanged': 3})

    def test_a_site_sync_sends_each_route_only_its_own_params(self):
        synced = self.json('sync', 'canvas', '--params', '{"course_id": 123}')
        self.assertEqual(self.counts(synced, 'courses'), {'added': 2, 'changed': 0, 'removed': 0, 'unchanged': 0})
        self.assertEqual(self.counts(synced, 'courses_assignments'), {'added': 3, 'changed': 0, 'removed': 0, 'unchanged': 0})
        self.assertNotIn('course_id', [r for r in self.srv.requests() if r.path == '/api/courses'][-1].query)
        stored = self.query("select route, params, count(*) as n from records group by route, params order by route")['rows']
        self.assertEqual(stored, [{'route': 'courses', 'params': '{}', 'n': 2},
                                  {'route': 'courses_assignments', 'params': '{"course_id":123}', 'n': 3}])

    def test_query_text_keeps_null_empty_tabs_and_newlines_apart(self):
        r = self.umbra('query', "select null as a, '' as b, 'x' || char(9) || 'y' as c, 'l1' || char(10) || 'l2' as d, '\\N' as e")
        self.assertExit(r, 0)
        self.assertEqual(r.text.splitlines(), ['\t'.join('abcde'), '\t'.join([r'\N', '', r'x\ty', r'l1\nl2', r'\\N'])])

    def test_query_answers_are_capped(self):
        for sql in ('select hex(zeroblob(40000000))',
                    'with recursive c(x) as (select 1 union all select x + 1 from c where x < 5000) select hex(zeroblob(10000)) from c'):
            r = self.umbra('query', sql, '--limit', '10000')
            self.assertExit(r, 64)
            self.assertSays(r, '16 MB')
        self.assertExit(self.umbra('query', 'select 1'), 0)

    def test_view_names_never_collide_and_odd_names_still_sync(self):
        saved = base.LOCKS / f'routes-{self.profile}.json'
        routes = json.loads(saved.read_text())
        routes['canvas-courses'] = {'assignments': routes['canvas']['courses_assignments']}
        routes['sqlite'] = {'courses': routes['canvas']['courses']}
        saved.write_text(json.dumps(routes))
        self.assertExit(self.umbra('sync', 'canvas', 'courses_assignments', '--params', '{"course_id": 123}'), 0)
        clash = self.umbra('sync', 'canvas-courses', 'assignments', '--params', '{"course_id": 123}')
        self.assertExit(clash, 64)
        self.assertSays(clash, 'canvas_courses_assignments', 'canvas/courses_assignments')
        self.assertEqual(self.query("select count(*) as n from records where site = 'canvas-courses'")['rows'], [{'n': 0}])
        self.assertExit(self.umbra('sync', 'sqlite', 'courses'), 0)
        views = {t['view'] for t in self.json('tables')['tables']}
        self.assertEqual(len(views), 2, views)
        odd = next(v for v in views if 'sqlite' in v)
        self.assertEqual(self.query(f'select count(*) as n from "{odd}"')['rows'], [{'n': 2}])
        self.assertExit(self.umbra('sync', 'canvas', 'courses', '--params', '{"a\\"b": 1}'), 0)
        self.assertEqual(self.query('select * from canvas_courses')['count'], 2)
        columns = {t['view']: t['columns'] for t in self.json('tables')['tables']}['canvas_courses']
        self.assertNotIn('a"b', columns, 'json_extract would read it as another path: always null')

    def test_mcp_offers_the_database_tools(self):
        self.assertExit(self.umbra('sync', 'canvas', 'courses'), 0)
        mcp = base.spawn('mcp', profile=self.profile, stdin=subprocess.PIPE)
        try:
            def request(id, method, params):
                mcp.stdin.write((json.dumps({'jsonrpc': '2.0', 'id': id, 'method': method, 'params': params}) + '\n').encode())
                mcp.stdin.flush()
                return json.loads(mcp.stdout.readline())['result']
            request(1, 'initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}})
            tools = {t['name']: t for t in request(2, 'tools/list', {})['tools']}
            for name in ('sync', 'query', 'changes', 'tables'):
                tool = tools[name]
                self.assertTrue(TOOL_NAME.match(name))
                schema = tool['inputSchema']
                self.assertEqual(schema['type'], 'object')
                self.assertTrue(all(PROPERTY.match(key) for key in schema['properties']), name)
                self.assertTrue(all(p.get('type') in ('string', 'number', 'boolean', 'array') for p in schema['properties'].values()), name)
                self.assertTrue(set(schema.get('required', [])) <= set(schema['properties']), name)
            self.assertEqual(tools['query']['inputSchema']['required'], ['sql'])
            self.assertEqual(tools['sync']['inputSchema']['required'], ['site'])
            result = request(3, 'tools/call', {'name': 'query', 'arguments': {'sql': 'select name from canvas_courses order by id'}})
            self.assertNotIn('isError', result)
            self.assertEqual(result['content'][0]['text'].splitlines()[:3], ['name', 'ELEC 341', 'CIVL 250'])
            self.assertRegex(result['content'][0]['text'].splitlines()[3], r'^from canvas_courses: 127\.0\.0\.1:\d+, synced just now$')
            synced = request(4, 'tools/call', {'name': 'sync', 'arguments': {'site': 'canvas', 'route': 'courses_assignments', 'params': {'course_id': 456}}})
            self.assertNotIn('isError', synced)
            refused = request(5, 'tools/call', {'name': 'query', 'arguments': {'sql': 'delete from records'}})
            self.assertTrue(refused['isError'])
        finally:
            mcp.stdin.close()
            mcp.wait(10)


if __name__ == '__main__':
    unittest.main()
