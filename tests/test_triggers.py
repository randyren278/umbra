"""Triggers: a watched page or learned route that changes runs a command, or wakes Claude Code or
Codex. Fake `claude` and `codex` on PATH record how each would be started; nothing calls a model.

    python3 tests/test_triggers.py [-v] [TriggerTests.test_name ...]
"""
import json
import os
import plistlib
import time
import unittest
from pathlib import Path

import test_umbra as base
from server import Server

LABEL = 'com.randyren.umbra.triggers'
RECORD = 'echo "$UMBRA_TRIGGER|$UMBRA_TRIGGER_SOURCE" >> fired.txt; cat "$UMBRA_TRIGGER_FILE" >> fired.txt; echo >> fired.txt'


class TriggerTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        cls.feed, cls.other, cls.courses = 'one', 'a', [{'id': 1}]
        srv.page('/robots.txt', 'User-agent: *\n', ctype='text/plain')
        srv.route('/feed')(lambda h: h.reply(200, f'<div id=feed>{cls.feed}</div><div id=other>{cls.other}</div>'))
        srv.page('/login', '<title>in</title>', headers=[('Set-Cookie', 'sid=s1; Path=/')])
        srv.page('/app', "<title>loading</title><script>fetch('/api/courses').then(() => document.title = 'done')</script>")

        def courses(h):
            if h.req.cookies.get('sid') != 's1':
                return h.reply(401, '{}', 'application/json')
            h.reply(200, json.dumps(cls.courses), 'application/json')
        srv.route('/api/courses')(courses)

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        cls = type(self)
        cls.feed, cls.other, cls.courses = 'one', 'a', [{'id': 1}]
        self.label = f'{LABEL}.{self.profile}'
        self.plist = base.AGENTS / f'{self.label}.plist'

    def tearDown(self):
        base.launchctl('bootout', f'gui/{os.getuid()}/{self.label}')
        self.umbra('stop')

    def trigger(self, *args, env=None):
        return self.umbra('trigger', *args, cwd=self.tmp, env=env, timeout=120)

    def add(self, name, *args, env=None):
        r = self.trigger('add', name, *args, env=env)
        self.assertExit(r, 0)
        # The schedule is real; stop it so only the test's own checks run.
        base.launchctl('bootout', f'gui/{os.getuid()}/{self.label}')
        return r

    def fired(self, name='fired.txt', count=1):
        path = self.tmp / name
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if path.exists() and path.read_text().count('\n\n') + path.read_text().count('|') >= count:
                time.sleep(0.2)
                return path.read_text()
            time.sleep(0.05)
        return path.read_text() if path.exists() else ''

    def test_page_change_fires_once_and_only_for_the_selected_element(self):
        r = self.add('feed', '--url', self.srv.url('/feed'), '--select', '#feed', '--run', RECORD)
        self.assertIn('watching', r.text)
        agent = plistlib.loads(self.plist.read_bytes())
        self.assertEqual(agent['ProgramArguments'][1:], ['trigger', 'check'])
        self.assertEqual(Path(agent['ProgramArguments'][0]).resolve(), Path(base.UMBRA).resolve())
        self.assertTrue(agent['AbandonProcessGroup'])
        self.assertEqual((base.LOCKS / f'triggers-{self.profile}.log').stat().st_mode & 0o777, 0o600)
        self.assertEqual(agent['EnvironmentVariables'], {'UMBRA_PROFILE': self.profile, 'UMBRA_SITES': str(base.NO_SITES)})
        self.assertIn('feed: unchanged', self.trigger('check').text)
        type(self).other = 'b'
        self.assertIn('feed: unchanged', self.trigger('check').text, 'outside --select')
        self.assertFalse((self.tmp / 'fired.txt').exists())
        type(self).feed = 'two'
        self.assertIn('feed: fired: changed', self.trigger('check').text)
        self.assertEqual(self.fired(), f'feed|{self.srv.url("/feed")}\ntwo\n')
        self.assertIn('feed: unchanged', self.trigger('check').text)
        listed = self.trigger('list').text
        self.assertIn('feed: ' + self.srv.url('/feed') + ' #feed', listed)
        self.assertNotIn('fired never', listed)

    def test_contains_fires_when_the_text_appears(self):
        self.add('urgent', '--url', self.srv.url('/feed'), '--contains', 'urgent', '--run', RECORD)
        type(self).feed = 'calm'
        self.assertIn('urgent: unchanged', self.trigger('check').text)
        type(self).feed = 'urgent: lab moved'
        self.assertIn('urgent: fired: now contains "urgent"', self.trigger('check').text)
        type(self).feed = 'urgent: and more'
        self.assertIn('urgent: unchanged', self.trigger('check', 'urgent').text, 'still there is not new')
        self.assertEqual(self.fired().count('urgent|'), 1)

    def test_route_trigger_compares_json_and_reports_sign_out(self):
        self.assertExit(self.umbra('open', self.srv.url('/login'), '--tab', 'w'), 0)
        self.assertExit(self.umbra('open', self.srv.url('/app'), '--tab', 'w', '--until', 'document.title == "done"'), 0)
        self.assertExit(self.umbra('learn', 'uni', '--tab', 'w'), 0)
        self.add('grades', '--route', 'uni/courses', '--run', RECORD)
        type(self).courses = [{'id': 1}]
        self.assertIn('grades: unchanged', self.trigger('check').text)
        type(self).courses = [{'id': 1}, {'id': 2}]
        self.assertIn('grades: fired: rows 1 added', self.trigger('check').text)
        self.assertIn('"id":2', self.fired())
        self.assertExit(self.umbra('eval', 'document.cookie = "sid=; Max-Age=0; Path=/"', '--tab', 'w'), 0)
        out = self.trigger('check')
        self.assertExit(out, 3)
        self.assertIn('grades: couldn\'t check (signed out', out.text)

    def test_a_route_of_rows_fires_on_row_changes_only_and_sync_never_hides_one(self):
        type(self).courses = [{'id': 1, 'name': 'a'}, {'id': 2, 'name': 'b'}, {'id': 3, 'name': 'c'}]
        self.assertExit(self.umbra('open', self.srv.url('/login'), '--tab', 'w'), 0)
        self.assertExit(self.umbra('open', self.srv.url('/app'), '--tab', 'w', '--until', 'document.title == "done"'), 0)
        self.assertExit(self.umbra('learn', 'uni', '--tab', 'w'), 0)
        self.add('grades', '--route', 'uni/courses', '--run', RECORD)
        type(self).courses = list(reversed(self.courses))
        self.assertIn('grades: unchanged', self.trigger('check').text, 'a reordered list is not a change')
        type(self).courses = [{'id': 1, 'name': 'A'}, {'id': 3, 'name': 'c'}, {'id': 4, 'name': 'd'}]
        self.assertExit(self.umbra('sync', 'uni', 'courses'), 0)
        self.assertIn('grades: fired: rows 1 added, 1 changed, 1 removed', self.trigger('check').text, 'the sync before it hid nothing')
        changes = [json.loads(line) for line in self.fired().split('|', 1)[1].splitlines()[1:] if line.startswith('{')]
        self.assertEqual(sorted((c['kind'], c['key']) for c in changes), [('added', '4'), ('changed', '1'), ('removed', '2')])
        self.assertNotIn('"c"', self.fired(), 'only the rows that changed')
        self.assertIn('grades: unchanged', self.trigger('check').text)
        rows = json.loads(self.umbra('query', 'select _key, name from uni_courses order by _key', '--json').out)['rows']
        self.assertEqual(rows, [{'_key': '1', 'name': 'A'}, {'_key': '3', 'name': 'c'}, {'_key': '4', 'name': 'd'}])

    def learn(self):
        self.assertExit(self.umbra('open', self.srv.url('/login'), '--tab', 'w'), 0)
        self.assertExit(self.umbra('open', self.srv.url('/app'), '--tab', 'w', '--until', 'document.title == "done"'), 0)
        self.assertExit(self.umbra('learn', 'uni', '--tab', 'w'), 0)

    def test_a_list_that_starts_empty_fires_on_its_first_row(self):
        type(self).courses = []
        self.learn()
        self.add('grades', '--route', 'uni/courses', '--run', RECORD)
        type(self).courses = [{'id': 1, 'name': 'new'}]
        self.assertIn('grades: fired: rows 1 added', self.trigger('check').text)
        self.assertIn('"name":"new"', self.fired())
        self.assertIn('grades: unchanged', self.trigger('check').text)

    def test_a_trigger_saved_before_row_changes_fires_on_what_changed(self):
        self.learn()
        self.add('grades', '--route', 'uni/courses', '--run', RECORD)
        saved = base.LOCKS / f'triggers-{self.profile}.json'
        old = json.loads(saved.read_text())
        self.assertIn('hash', old['grades'], 'a route of rows keeps its hash too')
        for field in ('cursor', 'database'):
            old['grades'].pop(field, None)
        saved.write_text(json.dumps(old))
        type(self).courses = [{'id': 1}, {'id': 2}]
        self.assertIn('grades: fired: rows 1 added', self.trigger('check').text)
        self.assertIn('"id":2', self.fired())
        self.assertIn('grades: unchanged', self.trigger('check').text)

    def test_a_wrapped_list_or_an_error_answer_never_fires(self):
        type(self).courses = [{'id': 1, 'name': 'a'}, {'id': 2, 'name': 'b'}]
        self.learn()
        self.add('grades', '--route', 'uni/courses', '--run', RECORD)
        type(self).courses = {'data': [{'id': 1, 'name': 'a'}, {'id': 2, 'name': 'b'}], 'meta': {'page': 1}}
        self.assertIn('grades: unchanged', self.trigger('check').text, 'the same rows, wrapped')
        type(self).courses = {'errors': [{'message': 'try later'}]}
        out = self.trigger('check')
        self.assertIn('grades: the answer has no rows; skipped', out.text)
        type(self).courses = {'id': 9, 'error': 'try later'}
        self.assertIn('grades: the answer has no rows; skipped', self.trigger('check').text, 'one object is not the list')
        type(self).courses = [{'id': 1, 'name': 'a'}, {'id': 2, 'name': 'b'}]
        self.assertIn('grades: unchanged', self.trigger('check').text)
        self.assertFalse((self.tmp / 'fired.txt').exists())
        self.assertEqual(self.umbra('changes', 'uni/courses', '--json').text.count('"removed"'), 0, 'no row was ever removed')

    def serve_pages(self, rows):
        """Serves rows two at a time; only the Link header says there are more."""
        def paged(h):
            page = int(h.req.query.get('page', 1))
            more = [('Link', f'<?page={page + 1}>; rel="next"')] if page * 2 < len(rows) else []
            h.reply(200, json.dumps(rows[(page - 1) * 2:page * 2]), 'application/json', more)
        old = self.srv.routes['/api/courses']
        self.addCleanup(self.srv.routes.__setitem__, '/api/courses', old)
        self.srv.route('/api/courses')(paged)

    def removed(self):
        return self.umbra('changes', 'uni/courses', '--json').text.count('"removed"')

    def test_a_trigger_never_removes_rows_when_the_answer_has_a_next_page(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 6)]
        self.learn()
        self.serve_pages(rows)
        self.add('grades', '--route', 'uni/courses', '--run', RECORD)
        for new in (8, 9):
            rows.insert(0, {'id': new, 'name': 'new'})
            out = self.trigger('check').text
            self.assertIn('grades: fired: rows 1 added', out)
            self.assertNotIn('removed', out)
            self.umbra('stop')  # the next check fetches without a daemon
        self.assertEqual(self.removed(), 0)

    def test_a_trigger_alone_removes_rows_of_a_one_page_list(self):
        rows = [{'id': 1, 'name': 'a'}, {'id': 2, 'name': 'b'}]
        self.learn()
        self.serve_pages(rows)
        self.add('grades', '--route', 'uni/courses', '--run', RECORD)
        rows[1] = {'id': 9, 'name': 'new'}
        self.assertIn('grades: fired: rows 1 added, 1 removed', self.trigger('check').text, 'one for one')
        self.umbra('stop')
        del rows[0]
        self.assertIn('grades: fired: rows 1 removed', self.trigger('check').text)

    def test_a_trigger_never_removes_rows_of_a_list_on_record_as_paged(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 6)]
        self.learn()
        self.serve_pages(rows)
        self.assertExit(self.umbra('sync', 'uni', 'courses'), 0)
        self.add('grades', '--route', 'uni/courses', '--run', RECORD)
        del rows[1:]  # one row and no next page: a short answer looks the same
        for _ in range(3):
            self.assertIn('grades: unchanged', self.trigger('check').text)
        self.assertEqual(self.removed(), 0)
        self.assertExit(self.umbra('sync', 'uni', 'courses'), 0)
        self.assertExit(self.umbra('sync', 'uni', 'courses'), 0)
        self.assertIn('grades: fired: rows 4 removed', self.trigger('check').text)

    def test_an_empty_answer_never_makes_deeper_rows_new(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 7)]
        self.learn()
        self.serve_pages(rows)
        self.add('grades', '--route', 'uni/courses', '--run', RECORD)
        kept = list(rows)
        for check in (lambda: self.trigger('check'), lambda: self.umbra('sync', 'uni', 'courses')):
            del rows[:]
            self.assertExit(check(), 0)
            rows[:] = kept
        self.assertExit(self.umbra('sync', 'uni', 'courses'), 0)
        self.assertIn('grades: unchanged', self.trigger('check').text, 'pages two and three were always there')

    def test_an_error_beside_rows_only_puts_removals_off(self):
        type(self).courses = {'data': [{'id': 1, 'name': 'a'}, {'id': 2, 'name': 'b'}]}
        self.learn()
        self.add('grades', '--route', 'uni/courses', '--run', RECORD)
        type(self).courses = {'data': [{'id': 1, 'name': 'a'}], 'errors': [{'message': 'the rest failed'}]}
        self.assertIn('grades: unchanged', self.trigger('check').text)
        type(self).courses = {'data': [{'id': 1, 'name': 'a'}]}
        self.assertIn('grades: fired: rows 1 removed', self.trigger('check').text)

    def test_rows_first_seen_by_a_deeper_sync_never_fire(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 7)]
        self.learn()
        self.serve_pages(rows)
        self.add('grades', '--route', 'uni/courses', '--run', RECORD)
        self.assertExit(self.umbra('sync', 'uni', 'courses'), 0)
        self.assertIn('grades: unchanged', self.trigger('check').text, 'pages two and three were always there')
        rows.append({'id': 7, 'name': 'last'})
        self.assertExit(self.umbra('sync', 'uni', 'courses'), 0)
        self.assertIn('grades: fired: rows 1 added', self.trigger('check').text, 'the whole list was read before, so this row is new')

    def test_a_trigger_never_removes_rows_sync_read_from_later_pages(self):
        rows = [{'id': i, 'name': f'c{i}'} for i in range(1, 6)]
        self.learn()
        self.serve_pages(rows)
        self.assertExit(self.umbra('sync', 'uni', 'courses'), 0)
        self.add('grades', '--route', 'uni/courses', '--run', RECORD)
        self.assertIn('grades: unchanged', self.trigger('check').text)
        rows.insert(0, {'id': 9, 'name': 'new'})
        self.assertIn('grades: fired: rows 1 added', self.trigger('check').text)
        self.assertEqual(self.umbra('changes', 'uni/courses', '--json').text.count('"removed"'), 0)

    def test_a_new_database_never_fires_rows_already_seen(self):
        self.learn()
        self.add('grades', '--route', 'uni/courses', '--run', RECORD)
        db = base.LOCKS / f'records-{self.profile}.sqlite'
        for path in (db, db.with_name(db.name + '-wal'), db.with_name(db.name + '-shm')):
            path.unlink(missing_ok=True)
        self.assertExit(self.umbra('sync', 'uni', 'courses', '--params', '{"page": 2}'), 0)
        self.assertExit(self.umbra('sync', 'uni', 'courses'), 0)
        self.assertIn('grades: unchanged', self.trigger('check').text)
        self.assertFalse((self.tmp / 'fired.txt').exists())

    def test_agents_are_started_the_way_each_cli_runs_unattended(self):
        bin = self.tmp / 'bin'
        bin.mkdir()
        for name in ('claude', 'codex'):
            fake = bin / name
            fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{self.tmp}/{name}-args.txt"\npwd > "{self.tmp}/{name}-cwd.txt"\n')
            fake.chmod(0o755)
        env = {'PATH': f'{bin}:/usr/bin:/bin'}
        self.add('ask-claude', '--url', self.srv.url('/feed'), '--select', '#feed', '--wake', 'claude', '--prompt', 'Summarize it', env=env)
        self.add('ask-codex', '--url', self.srv.url('/feed'), '--select', '#feed', '--wake', 'codex', '--prompt', 'Summarize it', env=env)
        type(self).feed = 'news'
        # launchd's PATH has neither CLI: the one saved at add must be used.
        self.assertExit(self.trigger('check', env={'PATH': '/usr/bin:/bin'}), 0)
        args = {}
        for name in ('claude', 'codex'):
            path = self.tmp / f'{name}-args.txt'
            deadline = time.monotonic() + 10
            while not path.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            time.sleep(0.1)
            args[name] = path.read_text().rstrip('\n').split('\n')
            self.assertEqual(Path((self.tmp / f'{name}-cwd.txt').read_text().strip()).resolve(), self.tmp.resolve())
        # Locked down whatever the user's settings allow: the prompt holds page text.
        self.assertEqual(args['claude'][:6], ['-p', '--restricted', '--strict-mcp-config', '--tools', 'Read,Grep,Glob', '--'])
        codex = args['codex'][:args['codex'].index('--')]
        self.assertEqual(codex[:5], ['exec', '--ignore-user-config', '--sandbox', 'read-only', '--skip-git-repo-check'])
        for feature in ('apps', 'plugins', 'browser_use', 'computer_use', 'multi_agent'):
            self.assertIn(feature, codex)
        self.assertIn('web_search="disabled"', codex)
        prompt = '\n'.join(args['claude'][6:])
        self.assertTrue(prompt.startswith('Summarize it\n\nUmbra trigger ask-claude fired:'), prompt)
        self.assertIn('\n\nnews', prompt, 'the new content is in the prompt')

    def test_checks_at_once_fire_a_change_once(self):
        self.add('feed', '--url', self.srv.url('/feed'), '--select', '#feed', '--run', RECORD)
        type(self).feed = 'changed'
        both = [base.spawn('trigger', 'check', profile=self.profile, cwd=self.tmp) for _ in range(2)]
        for proc in both:
            proc.communicate(timeout=120)
        time.sleep(1)
        self.assertEqual(self.fired().count('feed|'), 1)

    def test_a_url_trigger_on_a_signed_out_site_reports_it_and_never_fires(self):
        sites = base.write_sites([{'name': 'Fixture', 'domain': '127.0.0.1', 'login': self.srv.url('/login'), 'cookie': 'sid'}])
        self.assertExit(self.umbra('open', self.srv.url('/login'), '--tab', 'w', sites=sites), 0)
        r = self.umbra('trigger', 'add', 'feed', '--url', self.srv.url('/feed'), '--select', '#feed', '--run', RECORD, cwd=self.tmp, sites=sites)
        self.assertExit(r, 0)
        base.launchctl('bootout', f'gui/{os.getuid()}/{self.label}')
        self.assertExit(self.umbra('eval', 'document.cookie = "sid=; Max-Age=0; Path=/"', '--tab', 'w', sites=sites), 0)
        type(self).feed = 'login page'
        out = self.umbra('trigger', 'check', cwd=self.tmp, sites=sites)
        self.assertExit(out, 3)
        self.assertEqual(out.text.partition(' ')[2],
                         "feed: couldn't check (You may be signed out of 127.0.0.1. "
                         "The required session cookie is missing. Check the requested site in Accounts "
                         "(`umbra sign-in`), then retry this read with the same guard.)\n")
        self.assertFalse((self.tmp / 'fired.txt').exists())

    def test_usage_errors_and_removal(self):
        feed = self.srv.url('/feed')
        for args in (['add', 'x'], ['add', 'x', '--url', feed], ['add', 'Bad', '--url', feed, '--run', 'true'],
                     ['add', 'x', '--url', feed, '--route', 'a/b', '--run', 'true'], ['add', 'x', '--url', feed, '--wake', 'gpt', '--prompt', 'p'],
                     ['add', 'x', '--url', feed, '--wake', 'claude'], ['add', 'x', '--url', feed, '--params', '[1]', '--run', 'true'], ['add', 'x', '--route', 'none/here', '--run', 'true'],
                     ['remove', 'nope'], ['frob']):
            with self.subTest(args):
                self.assertExit(self.trigger(*args), 64)
        self.assertExit(self.trigger('add', 'x', '--url', feed, '--wake', 'claude', '--prompt', 'p', env={'PATH': '/usr/bin:/bin'}), 64)
        self.assertNotEqual(self.trigger('add', 'gone', '--url', f'http://127.0.0.1:{base.free_port()}/', '--run', 'true').code, 0)
        self.assertIn('no triggers', self.trigger('list').text, 'a page that could not be read is not watched')
        self.add('one', '--url', feed, '--run', 'true')
        self.add('two', '--url', feed, '--run', 'true')
        self.assertExit(self.trigger('add', 'one', '--url', feed, '--run', 'true'), 64)
        self.assertExit(self.trigger('remove', 'one'), 0)
        self.assertTrue(self.plist.exists(), 'two still needs the schedule')
        self.assertExit(self.trigger('remove', 'two'), 0)
        self.assertFalse(self.plist.exists())
        self.assertNotEqual(base.launchctl('print', f'gui/{os.getuid()}/{self.label}'), 0)


if __name__ == '__main__':
    unittest.main()
