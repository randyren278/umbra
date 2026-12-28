"""The web as a local database: `sync` stores a learned route's rows in SQLite with the browser's
session, `query` reads them read-only, `changes` says what moved, `tables` lists the views.

    python3 tests/test_database.py [-v] [DatabaseTests.test_name ...]
"""
import contextlib
import copy
import json
import re
import sqlite3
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

    def pages(self, rows, size=100, link=None, body=None, before=None):
        """Serves rows from /api/courses a page at a time. link(page, last) gives the page's Link header;
        body(page, last, rows) its JSON; before(h, page) may answer instead, by returning True."""
        def answer(h):
            if h.req.cookies.get('sid') != 's1':
                return h.reply(401, '{"error":"unauthorized"}', 'application/json')
            page = int(h.req.query.get('page', 1))
            if before and before(h, page):
                return
            found, last = rows[(page - 1) * size:page * size], page * size >= len(rows)
            sent = link(page, last) if link else None
            h.reply(200, json.dumps(body(page, last, found) if body else found), 'application/json', [('Link', sent)] if sent else [])
        old = self.srv.routes['/api/courses']
        self.addCleanup(self.srv.routes.__setitem__, '/api/courses', old)
        self.srv.route('/api/courses')(answer)

    def linked(self, page, last):
        first = '</api/courses?page=1&cursor=hush>; rel="first"'
        return first if last else f'{first}, <{self.srv.url("/api/courses")}?page={page + 1}&cursor=hush>; rel="next"'

    def sync_courses(self, *more):
        """One sync of courses: its route's reply and the pages it asked for."""
        before = len(self.srv.requests('/api/courses'))
        r = self.umbra('sync', 'canvas', 'courses', *more, '--json')
        self.assertExit(r, 0)
        self.assertNotIn('hush', r.text + r.err, "a next URL's query is never printed")
        asked = [q.query.get('page', '1') for q in self.srv.requests('/api/courses')[before:]]
        return json.loads(r.out)['routes'][0], asked

    def kinds(self):
        return [c['kind'] for c in self.json('changes', 'canvas/courses', '--limit', '1000')['changes']]

    def assertCounts(self, found, added=0, changed=0, removed=0, unchanged=0):
        self.assertEqual({k: found[k] for k in ('added', 'changed', 'removed', 'unchanged')},
                         {'added': added, 'changed': changed, 'removed': removed, 'unchanged': unchanged})

    def test_sync_reads_every_page_and_removes_only_deleted_rows(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 231)]
        self.pages(rows, link=self.linked)
        found, asked = self.sync_courses()
        self.assertCounts(found, added=230)
        self.assertEqual((asked, found['calls']), (['1', '2', '3'], 1))
        self.assertNotIn('incomplete', found)
        self.assertEqual(self.umbra('sync', 'canvas', 'courses').text, 'canvas_courses: 0 added, 0 changed, 0 removed, 230 unchanged\n')
        self.assertEqual(self.query('select count(*) as n from canvas_courses')['rows'], [{'n': 230}])
        sent = [q.t for q in self.srv.requests('/api/courses')][-3:]
        self.assertGreaterEqual(min(sent[1] - sent[0], sent[2] - sent[1]), 0.2, 'human pace between pages')

        rows.insert(0, {'id': 999, 'name': 'new'})
        found, _ = self.sync_courses()
        self.assertCounts(found, added=1, unchanged=230)
        self.assertNotIn('removed', self.kinds(), 'a row pushed to page two was not removed')

        rows.remove({'id': 150, 'name': 'c150'})
        found, _ = self.sync_courses()
        self.assertCounts(found, unchanged=230)
        self.assertNotIn('removed', self.kinds(), 'one read that missed it is not enough on a paged list')
        found, _ = self.sync_courses()
        self.assertCounts(found, removed=1, unchanged=230)
        self.assertEqual([c['key'] for c in self.json('changes', 'canvas/courses', '--limit', '1000')['changes'] if c['kind'] == 'removed'], ['150'])

    def test_sync_follows_a_next_url_in_the_body(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 6)]
        self.pages(rows, size=2, body=lambda page, last, found: {
            'data': found, 'meta': {'total': 5}, 'links': {'next': None if last else f'/api/courses?page={page + 1}&cursor=hush'}})
        found, asked = self.sync_courses()
        self.assertCounts(found, added=5)
        self.assertEqual(asked, ['1', '2', '3'])
        self.assertNotIn('incomplete', found)
        del rows[3]
        self.pages(rows, size=2, body=lambda page, last, found: {'data': found, 'next': None if last else f'?page={page + 1}'})
        self.assertCounts(self.sync_courses()[0], unchanged=4)
        found, asked = self.sync_courses()
        self.assertCounts(found, removed=1, unchanged=4)
        self.assertEqual(asked, ['1', '2'])

    def test_a_page_that_fails_stores_the_ones_before_it_and_removes_nothing(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 231)]
        self.pages(rows, link=self.linked)
        self.sync_courses()
        rows.insert(0, {'id': 999, 'name': 'new'})
        for status, why in ((500, 'page 2 answered HTTP 500'), (None, 'page 2 could not be read')):
            def fail(h, page, status=status):
                if page == 2:
                    h.reply(status or 200, '{"error":"later"}' if status else '<p>later</p>', 'application/json')
                    return True
            self.pages(rows, link=self.linked, before=fail)
            found, asked = self.sync_courses()
            self.assertCounts(found, added=1 if status else 0, unchanged=99 if status else 100)
            self.assertEqual((asked, found['incomplete']), (['1', '2'], why))
            self.assertEqual(self.umbra('sync', 'canvas', 'courses').text.splitlines(),
                             ['canvas_courses: 0 added, 0 changed, 0 removed, 100 unchanged', f'incomplete canvas_courses: {why}; rows not seen were kept'])
        self.assertEqual(self.query('select count(*) as n from canvas_courses')['rows'], [{'n': 231}])

        def signed_out(h, page):
            if page == 2:
                h.reply(401, '{}', 'application/json')
                return True
        rows.insert(0, {'id': 1000, 'name': 'newer'})
        self.pages(rows, link=self.linked, before=signed_out)
        r = self.umbra('sync', 'canvas', 'courses')
        self.assertExit(r, 3)
        self.assertSays(r, 'signed out')
        self.assertNotIn('hush', r.text + r.err)
        self.assertEqual(self.query('select count(*) as n from canvas_courses')['rows'], [{'n': 232}], 'page one was stored')
        self.assertNotIn('removed', self.kinds())

    def test_a_page_that_never_answers_keeps_the_ones_before_it(self):
        def stall(h, page):
            if page == 2:
                h.stall()
                return True
        self.pages([{'id': i, 'name': f'c{i}'} for i in range(1, 6)], size=2, link=self.linked, before=stall)
        found, asked = self.sync_courses('--timeout', '8')
        self.assertCounts(found, added=2)
        self.assertEqual((asked, found['incomplete']), (['1', '2'], 'out of time after page 1'))

    def test_a_next_page_that_cannot_be_trusted_is_not_requested(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 7)]
        self.pages(rows, size=6)
        self.sync_courses()
        other = Server()
        self.addCleanup(other.close)
        other.page('/robots.txt', 'User-agent: *\n', ctype='text/plain')
        other.page('/api/courses', '[]', ctype='application/json')
        elsewhere, many = 'its next page is at another address', 'the site names more than one next page'
        for sent, why in ((f'<{other.url("/api/courses")}?page=2&cursor=hush>; rel="next"', elsewhere),
                          ('</api/other?page=2&cursor=hush>; rel=next', elsewhere),
                          ('<?page=2&cursor=hush>; rel="next", <?page=3&cursor=hush>; rel="next"', many)):
            self.pages(rows, size=2, link=lambda page, last, sent=sent: sent)
            found, asked = self.sync_courses()
            self.assertCounts(found, unchanged=2)
            self.assertEqual((asked, found['incomplete']), (['1'], why), sent)
        self.assertEqual(other.requests(), [], 'the other origin was never asked')
        self.assertEqual(self.srv.requests('/api/other'), [])

        self.pages(rows, size=2, link=self.linked)
        found, asked = self.sync_courses('--params', '{"page": 2}')
        self.assertCounts(found, added=2)
        self.assertEqual((asked, found['incomplete']), (['2'], 'the params given choose the page'))
        self.assertNotIn('removed', self.kinds())

    def test_a_looping_or_repeated_page_stops(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 7)]
        self.pages(rows, size=6)
        self.sync_courses()
        self.pages(rows, size=2, link=lambda page, last: f'<?page={page % 2 + 1}>; rel="next"')
        found, asked = self.sync_courses()
        self.assertCounts(found, unchanged=4)
        self.assertEqual((asked, found['incomplete']), (['1', '2', '1'], 'page 3 repeats earlier rows'), 'page 1 under another URL')
        self.pages(rows, size=2, link=lambda page, last: f'<?page={min(page + 1, 2)}>; rel="next"')
        found, asked = self.sync_courses()
        self.assertCounts(found, unchanged=4)
        self.assertEqual((asked, found['incomplete']), (['1', '2'], 'its next page loops back'))
        self.assertNotIn('removed', self.kinds())

    def test_signs_of_unread_rows_remove_nothing(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 7)]
        self.pages(rows, size=6)
        self.sync_courses()
        no_url = 'the site has more rows but gives no URL for them'
        for beside, why in (({'total': 6}, 'the site counts 6 rows and gave 2'), ({'meta': {'total_pages': 3}}, 'the site counts 3 pages and gave 1'),
                            ({'has_more': True}, no_url), ({'truncated': True}, no_url), ({'hasMoreItems': True}, no_url), ({'next_offset': 2}, no_url), ({'next_cursor': 'hush'}, no_url), ({'meta': {'next_page': 2}}, no_url),
                            ({'response_metadata': {'next_cursor': 'hush'}}, no_url), ({'result_meta': {'cursors': {'next_cursor': 'hush'}}}, no_url),
                            ({'links': {'prev': '/api/courses?page=1&cursor=hush', 'next': None}}, "it starts after the list's first page")):
            self.pages(rows, size=2, body=lambda page, last, found, beside=beside: {'data': found, **beside})
            found, asked = self.sync_courses()
            self.assertCounts(found, unchanged=2)
            self.assertEqual((asked, found['incomplete']), (['1'], why), beside)
        self.assertNotIn('removed', self.kinds())
        # The same names on a list that is all there: a real removal still counts, once two reads agree.
        self.pages(rows[:2], body=lambda page, last, found: {'data': found, 'total': 2, 'has_more': False, 'next_cursor': None, 'meta': {'total_pages': 1}})
        self.assertCounts(self.sync_courses()[0], unchanged=2)
        found, asked = self.sync_courses()
        self.assertCounts(found, removed=4, unchanged=2)
        self.assertEqual(asked, ['1'])
        self.assertNotIn('incomplete', found)

    def test_a_long_list_stops_at_the_row_cap(self):
        self.pages([{'id': i} for i in range(18000)], size=6000, link=self.linked)
        found, asked = self.sync_courses()
        self.assertCounts(found, added=12000)
        self.assertEqual((asked, found['incomplete']), (['1', '2'], 'stopped at 2 pages, 12000 rows'))

    def test_a_list_stops_at_the_page_cap(self):
        rows = [{'id': i} for i in range(1, 103)]
        self.pages(rows, size=102)
        self.sync_courses()
        self.pages(rows, size=1, link=self.linked)
        before = len(self.srv.requests('/api/courses'))
        r = self.umbra('sync', 'canvas', 'courses', '--json', timeout=300)
        self.assertExit(r, 0)
        found = json.loads(r.out)['routes'][0]
        self.assertCounts(found, unchanged=100)
        self.assertEqual(found['incomplete'], 'stopped at 100 pages, 100 rows')
        self.assertEqual(len(self.srv.requests('/api/courses')) - before, 100)
        self.assertNotIn('removed', self.kinds())

    def test_an_empty_later_page_is_not_the_end_of_the_list(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 7)]
        self.pages(rows, size=2, link=self.linked)
        self.sync_courses()
        for body in ('[]', '{"data": [], "error": "later"}'):
            def empty(h, page, body=body):
                if page == 2:
                    h.reply(200, body, 'application/json')
                    return True
            self.pages(rows, size=2, link=self.linked, before=empty)
            for _ in range(3):
                found, asked = self.sync_courses()
                self.assertCounts(found, unchanged=2)
                self.assertEqual(asked, ['1', '2'])
                self.assertIn(found['incomplete'], ('page 2 is empty', "page 2 has no rows like the first page's"))
        self.assertNotIn('removed', self.kinds())

    def test_an_error_answered_with_status_200_removes_nothing(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 4)]
        self.pages(rows)
        self.sync_courses()
        why = 'the site answered with an error or something other than rows'

        def answers(data):
            self.pages(rows, body=lambda page, last, found: data)
            found, _ = self.sync_courses()
            self.assertEqual((found['removed'], found['incomplete']), (0, why), data)
        answers(['session expired'])
        self.pages(rows, body=lambda page, last, found: {'data': found, 'error': None, 'errors': [], 'success': True})
        self.assertNotIn('incomplete', self.sync_courses()[0], 'an empty error field is no error')
        for beside in ({'error': 'expired'}, {'errors': [{'message': 'expired'}]}, {'ok': False}, {'success': False}):
            answers({'data': [], **beside})
        answers({'data': rows[:1], 'errors': [{'message': 'the rest failed'}]})
        self.assertNotIn('removed', self.kinds())
        self.assertEqual(self.query('select count(*) as n from canvas_courses')['rows'], [{'n': 3}])

    def test_a_row_deleted_while_pages_are_read_hides_no_other_row(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 7)]
        self.pages(rows, size=2, link=self.linked)
        self.sync_courses()

        def delete(h, page):
            if page == 2 and rows[0]['id'] == 1:
                del rows[0]  # row 3 moves to page one, which was already read
        self.pages(rows, size=2, link=self.linked, before=delete)
        found, asked = self.sync_courses()
        self.assertCounts(found, unchanged=5)
        self.assertEqual(asked, ['1', '2', '3'])
        self.assertNotIn('incomplete', found, 'nothing in the answers shows the missed row')
        self.assertCounts(self.sync_courses()[0], unchanged=5)
        self.assertNotIn('removed', self.kinds())
        self.assertCounts(self.sync_courses()[0], removed=1, unchanged=5)
        self.assertEqual([c['key'] for c in self.json('changes', 'canvas/courses')['changes'] if c['kind'] == 'removed'], ['1'])

    def test_rows_that_move_while_pages_are_read_leave_the_list_incomplete(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 6)]
        self.pages(rows, size=5)
        self.sync_courses()

        def insert(h, page):
            if page == 2 and len(rows) == 5:
                rows.insert(0, {'id': 9, 'name': 'new'})
        self.pages(rows, size=2, link=self.linked, before=insert)
        found, asked = self.sync_courses()
        self.assertCounts(found, unchanged=5)
        self.assertEqual((asked, found['incomplete']), (['1', '2', '3'], 'rows moved between pages while they were read'))

    def overlapped(self, rows, when, reply, before=None):
        """A sync during which, before `when`(page) is answered with reply(), another one runs: both routes' replies."""
        inner = []

        def overlap(h, page):
            if when(page) and not inner:
                inner.append(None)
                inner[0] = self.umbra('sync', 'canvas', 'courses', '--json')
                h.reply(200, json.dumps(reply()), 'application/json')
                return True
            return before(h, page) if before and inner == [None] else None
        self.pages(rows, size=2, link=self.linked, before=overlap)
        outer = self.umbra('sync', 'canvas', 'courses', '--json')
        for r in (outer, inner[0]):
            self.assertExit(r, 0)
        return [json.loads(r.out)['routes'][0] for r in (outer, inner[0])]

    def test_a_read_begun_before_a_row_was_stored_never_counts_against_it(self):
        old = [{'id': i, 'name': f'c{i}'} for i in range(1, 5)]
        rows = list(old)
        self.pages(rows, size=2, link=self.linked)
        self.sync_courses()

        def fail(h, page):  # so the inner sync stores the new row without a read of the whole list
            if page == 1:
                rows.insert(0, {'id': 999, 'name': 'new'})
            else:
                h.reply(500, '{}', 'application/json')
                return True
        outer, inner = self.overlapped(rows, lambda page: page == 2, lambda: old[2:], fail)
        self.assertCounts(inner, added=1, unchanged=1)
        self.assertEqual(inner['incomplete'], 'page 2 answered HTTP 500')
        self.assertCounts(outer, unchanged=4)
        self.assertNotIn('incomplete', outer)
        del rows[0]
        self.assertCounts(self.sync_courses()[0], unchanged=4)
        self.assertCounts(self.sync_courses()[0], removed=1, unchanged=4)

    def test_two_overlapping_reads_count_as_one(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 5)]
        self.pages(rows, size=2, link=self.linked)
        self.sync_courses()
        del rows[:]
        for found in self.overlapped(rows, lambda page: page == 1, lambda: []):
            self.assertCounts(found)
        self.assertCounts(self.sync_courses()[0], removed=4)

    def test_a_paged_list_answered_as_one_page_needs_two_reads_too(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 7)]
        self.pages(rows, size=2, link=self.linked)
        self.sync_courses()
        self.pages(rows, size=2)
        self.assertCounts(self.sync_courses()[0], unchanged=2)
        self.pages([])
        self.assertCounts(self.sync_courses()[0], removed=4)
        self.assertEqual([r['id'] for r in self.query('select id from canvas_courses order by id')['rows']], [1, 2])
        self.assertCounts(self.sync_courses()[0], removed=2)

    def test_an_old_store_answered_with_no_rows_is_kept_until_a_second_read(self):
        rows = [{'id': 1}, {'id': 2}]
        self.pages(rows)
        self.sync_courses()
        with contextlib.closing(sqlite3.connect(base.LOCKS / f'records-{self.profile}.sqlite')) as db, db:
            self.assertEqual(db.execute("delete from meta where name like 'list %'").rowcount, 1)
        del rows[:]
        self.assertCounts(self.sync_courses()[0])
        self.assertCounts(self.sync_courses()[0], removed=2)

    def test_fetch_says_a_next_page_exists_without_its_address(self):
        rows = [{'id': i} for i in range(1, 5)]
        self.pages(rows, size=2, link=self.linked)
        url, note = self.srv.url('/api/courses'), 'more of this list on another page'
        r = self.umbra('fetch', url)
        self.assertExit(r, 0)
        self.assertEqual(r.text, json.dumps(rows[:2]))
        self.assertIn(note, r.err)
        self.assertNotIn('hush', r.err)
        self.assertNotIn(note, self.umbra('fetch', url + '?page=2').err)
        self.pages(rows, size=2, body=lambda page, last, found: {'data': found, 'next_cursor': 'hush'})
        self.assertIn(note, self.umbra('fetch', url).err)
        self.srv.route('/api/courses')(lambda h: h.reply(200, 'while(1);{"data": [{"id": 1}], "next_cursor": "hush"}', 'application/json'))
        self.assertIn(note, self.umbra('fetch', url).err, 'past a prefix against JSON hijacking')

    def test_a_next_page_that_drops_a_filter_is_not_requested(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 7)]
        for given in ('{"status": "open"}', '{"per_page": 2}'):
            self.pages(rows, size=2, link=lambda page, last: f'<?page={page + 1}&cursor=hush>; rel="next"')
            found, asked = self.sync_courses('--params', given)
            self.assertCounts(found, added=2)
            self.assertEqual((asked, found['incomplete']), (['1'], 'its next page drops a value this one was asked with'))
        self.pages(rows, size=2, link=lambda page, last: None if last else f'<?status=open&page={page + 1}>; rel="next"')
        found, asked = self.sync_courses('--params', '{"status": "open"}')
        self.assertEqual((found['added'], asked), (4, ['1', '2', '3']))
        self.assertNotIn('incomplete', found)

    def test_a_full_page_or_a_later_page_may_not_be_the_whole_list(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 7)]
        full, later = 'the site was asked for one page and does not say it is the last', "it starts after the list's first page"
        for given, why in (({'limit': 2}, full), ({'per_page': 2}, full), ({'limit': 3}, None),
                           ({'page': 1}, full), ({'page': 2, 'limit': 5}, later), ({'offset': 20, 'limit': 5}, later)):
            self.pages(rows, size=2)
            found, _ = self.sync_courses('--params', json.dumps(given))
            self.assertEqual(found.get('incomplete'), why, given)
        self.pages(rows, size=2, body=lambda page, last, found: {'data': found, 'has_more': False})
        found, _ = self.sync_courses('--params', '{"limit": 2}')
        self.assertNotIn('incomplete', found, 'the site says it is all')
        self.pages(rows, size=2, body=lambda page, last, found: {'data': found, 'incomplete_results': False})
        found, _ = self.sync_courses('--params', '{"limit": 2}')
        self.assertEqual(found['incomplete'], full, 'a search that ran to its end still has pages')

    def test_a_single_page_list_answers_as_before(self):
        reply = self.json('sync', 'canvas', 'courses')
        reply.pop('request')
        self.assertEqual(reply, {'site': 'canvas', 'skipped': [], 'errors': [],
                                 'routes': [{'route': 'courses', 'view': 'canvas_courses', 'added': 2, 'changed': 0, 'removed': 0, 'unchanged': 0, 'calls': 1}]})
        self.assertEqual(self.umbra('sync', 'canvas', 'courses').text, 'canvas_courses: 0 added, 0 changed, 0 removed, 2 unchanged\n')
        del self.courses[0]
        before = len(self.srv.requests('/api/courses'))
        self.assertCounts(self.json('sync', 'canvas', 'courses')['routes'][0], removed=1, unchanged=1)
        self.assertEqual(len(self.srv.requests('/api/courses')) - before, 1)
        fetched = self.umbra('fetch', self.srv.url('/api/courses'))
        self.assertExit(fetched, 0)
        self.assertEqual(fetched.text, json.dumps(self.courses), 'fetch prints the body alone')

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
