"""explore: from one visited page, walk the site's own links in a scratch tab and learn every
page's JSON reads, without ever loading an action link, a file or another site.

    python3 tests/test_explore.py [-v] [ExploreTests.test_name ...]
"""
import json
import re
import subprocess
import time
import unittest

import test_umbra as base
from server import Server

PROPERTY = re.compile(r'^[a-zA-Z0-9_.-]{1,64}$')
# The deadline tests run explore's waits at a tenth (UMBRA_TIME_SCALE): a 3 s load cap, a 6 s margin, and
# give it a deadline (75 * SCALE, 7.5 s) scaled to match.
SCALE = 0.1
FAST = {'UMBRA_TIME_SCALE': str(SCALE)}


def page(title, links=(), fetches=()):
    anchors = ''.join(f'<a href="{href}">{href}</a> ' for href in links)
    calls = ''.join(f"await fetch('{url}');" for url in fetches)
    return f"<!doctype html><title>{title}</title>{anchors}<script>(async () => {{ {calls} }})()</script>"


class ExploreTests(base.UmbraCase):
    # GETs that act, each carrying an anti-forgery token (WordPress, Moodle)
    TOKENED = ['/wp-admin/post.php?post=1&action=trash&_wpnonce=abc', '/wp-admin/plugins.php?action=activate&plugin=x&_wpnonce=y',
               '/wp-admin/update.php?action=upgrade-plugin&plugin=x&_wpnonce=y', '/course/mod.php?duplicate=5&sesskey=x',
               '/course/view.php?id=2&sesskey=a&edit=on', '/comments/spam?c=1&_wpnonce=z', '/notes?id=3&csrf_token=q']

    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        off = srv.url('/offsite', host='localhost')
        srv.page('/home', page('home', ['/courses/1', '/courses/2', '/courses/1#syllabus', '#top', '/about', '/logout',
                                        '/items/5/delete', '/files/notes.pdf', off, 'mailto:someone@example.com',
                                        'javascript:void(0)', '/search?q=lab', '/login'],
                               ['/api/v1/user']))
        srv.page('/courses/1', page('course', ['/courses/1/grades', '/home'], ['/api/v1/courses/1/assignments']))
        srv.page('/courses/2', page('course', [], ['/api/v1/courses/2/assignments']))
        srv.page('/courses/1/grades', page('grades', ['/courses/1'], ['/api/v1/courses/1/grades?per_page=10']))
        srv.page('/about', page('about', ['/team', '/home', '/export']))
        srv.page('/export', 'a,b\n', ctype='text/plain', headers=[('Content-Disposition', 'attachment; filename="explore-export.txt"')])
        srv.page('/team', page('team', [], ['/api/v1/team']))
        srv.page('/search', page('search', [], ['/api/v1/search?q=lab']))
        for path in ('/logout', '/items/5/delete', '/files/notes.pdf', '/offsite', '/login', '/later'):
            srv.page(path, page('never'))
        for path in ('/api/v1/user', '/api/v1/courses/1/assignments', '/api/v1/courses/2/assignments',
                     '/api/v1/courses/1/grades', '/api/v1/team', '/api/v1/search'):
            srv.page(path, '{"ok": true}', ctype='application/json')
        names = [f'stop{chr(97 + i)}' for i in range(10)]
        for here, there in zip(names, names[1:] + ['home']):
            srv.page(f'/{here}', page(here, [f'/{there}']))
        srv.page('/start', page('start', ['/private', '/later']))
        srv.route('/private')(lambda h: h.redirect('/gate?next=/private'))
        srv.page('/gate', '<!doctype html><title>Sign in</title><form><input name=u><input type=password name=p></form>')
        srv.page('/admin', page('admin', [*cls.TOKENED, '/connect/endsession', '/ok']))
        for path in {a.split('?')[0] for a in cls.TOKENED} | {'/connect/endsession', '/ok', '/fine', '/logout2', '/sign_out_now', '/normal', '/svgtarget'}:
            srv.page(path, page('page'))
        srv.page('/hops', page('hops', ['/hop', '/refresher', '/away', '/fine']))
        srv.route('/hop')(lambda h: h.redirect('/logout2'))
        srv.route('/away')(lambda h: h.redirect(srv.url('/fine', host='localhost')))
        srv.page('/refresher', '<!doctype html><title>r</title><meta http-equiv=refresh content="0;url=/sign_out_now">')
        srv.page('/svg', page('svg', ['/normal']).replace('<script>', '<svg width=10 height=10><a href="/svgtarget"><text y=8>x</text></a></svg><script>'))
        srv.page('/shop', page('shop', ['/shop/orders'], ['/api/v1/items']))
        srv.page('/shop/orders', page('orders', [], ['/api/v1/orders']))
        for path in ('/api/v1/items', '/api/v1/orders'):
            srv.page(path, '[{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]', ctype='application/json')
        srv.page('/slow', page('slow', ['/stall', '/fine']))
        srv.route('/stall')(lambda h: h.stall())
        srv.page('/lag', page('lag', ['/lagging']))
        srv.route('/lagging')(lambda h: (time.sleep(20 * SCALE), h.reply(200, page('lagging', [], ['/api/v1/flaky']))))
        srv.route('/api/v1/flaky')(lambda h: h.stall() if len(srv.requests('/api/v1/flaky')) > 1 else h.reply(200, '[{"id": 1}]', 'application/json'))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        self.srv.log.clear()

    def tearDown(self):
        self.umbra('stop')

    def json(self, *args, code=0, **kwargs):
        r = self.umbra(*args, '--json', **kwargs)
        self.assertExit(r, code)
        return json.loads(r.out or r.err)

    def visit(self, path, env=None):
        """Opens path in tab work; the first command starts the daemon, so env here is the daemon's."""
        self.assertExit(self.umbra('open', self.srv.url(path), '--tab', 'work', env=env), 0)
        self.assertExit(self.umbra('wait', '--idle', '--tab', 'work'), 0)

    def requested(self, path):
        return self.srv.requests(path)

    def tabs(self):
        return self.json('tabs')['tabs']

    def test_explore_learns_every_page_once_and_never_loads_actions_files_or_other_sites(self):
        self.visit('/home')
        done = self.json('explore', 'school', '--tab', 'work', timeout=120)
        paths = [p['url'].removeprefix(self.srv.base) for p in done['pages']]
        self.assertEqual(paths[0], '/home')
        self.assertEqual(set(paths), {'/home', '/courses/1', '/about', '/search?q=lab', '/courses/1/grades', '/team', '/export'})
        self.assertEqual([p['url'] for p in done['pages'] if p.get('download')], [self.srv.url('/export')])
        self.assertEqual(done['stopped'], 'done')
        routes = {name for p in done['pages'] for name in p['routes']}
        self.assertEqual(routes, {'user', 'courses_assignments', 'courses_grades', 'team', 'search'})
        self.assertEqual((done['routes'], done['new']), (5, 5))
        course = next(p for p in done['pages'] if p['url'].endswith('/courses/1'))
        self.assertEqual(course['pattern'], self.srv.url('/courses/{course_id}'))
        self.assertEqual(done['skipped'], {'duplicate': 1, 'same-page': 1, 'action': 2, 'file': 1, 'off-site': 1,
                                           'not-http': 2, 'sign-in': 1})
        for path in ('/courses/2', '/api/v1/courses/2/assignments', '/logout', '/items/5/delete', '/files/notes.pdf', '/offsite', '/login'):
            self.assertEqual(self.requested(path), [], f'{path} must never be requested')
        loads = sorted(r.t for path in ('/courses/1', '/about', '/search', '/courses/1/grades', '/team') for r in self.requested(path))
        self.assertTrue(all(b - a >= 0.45 for a, b in zip(loads, loads[1:])), "a person's pace between page loads")
        tabs = self.tabs()
        self.assertEqual([t['tab'] for t in tabs], ['work'], 'the scratch tab is closed')
        self.assertEqual(tabs[0]['url'], self.srv.url('/home'), "the caller's tab never moves")
        self.assertIn('school courses_grades  GET', self.umbra('routes', 'school').text)
        again = self.umbra('explore', 'school', '--tab', 'work', '--pages', '2', timeout=120)
        self.assertExit(again, 0)
        (base.DOWNLOADS / self.profile / 'explore-export.txt').unlink(missing_ok=True)
        self.assertTrue(again.text.startswith('explored 2 pages of school: 5 routes (0 new)\nskipped links: '), again.text)

    def test_filter_stays_under_a_section(self):
        self.visit('/home')
        done = self.json('explore', 'school', '--tab', 'work', '--filter', '/courses/', timeout=120)
        paths = [p['url'].removeprefix(self.srv.base) for p in done['pages']]
        self.assertEqual(paths, ['/home', '/courses/1', '/courses/1/grades'])
        self.assertEqual(self.requested('/about'), [])

    def test_a_sign_in_wall_stops_with_exit_3_and_keeps_what_was_learned(self):
        self.visit('/start')
        r = self.umbra('explore', 'school', '--tab', 'work', '--json', timeout=120)
        self.assertExit(r, 3)
        error = json.loads(r.out or r.err)['error']
        self.assertIn('sign', error['message'])
        self.assertEqual(error['stopped'], 'signed out')
        self.assertTrue(error['pages'][-1]['signInWall'])
        self.assertEqual(self.requested('/later'), [], 'nothing after the wall')
        self.assertEqual([t['tab'] for t in self.tabs()], ['work'])
        self.assertSays(self.umbra('explore', 'school', '--tab', 'work'), 'sign')

    def test_cancel_stops_between_pages_and_closes_the_scratch_tab(self):
        self.visit('/stopa')
        walk = base.spawn('explore', 'chain', '--tab', 'work', '--request', 'walk', profile=self.profile)
        self.srv.wait_for('/stopc')
        self.assertExit(self.umbra('cancel', 'walk'), 0)
        self.assertEqual(walk.wait(30), 2)
        self.assertEqual([t['tab'] for t in self.tabs()], ['work'])
        seen = len(self.srv.requests())
        self.assertExit(self.umbra('wait', '--ms', '1500', '--tab', 'work'), 0)
        self.assertEqual(len(self.srv.requests()), seen, 'nothing loads after cancel')
        self.assertEqual(self.requested('/stoph'), [])

    def test_get_links_carrying_anti_forgery_tokens_are_actions(self):
        self.visit('/admin')
        done = self.json('explore', 'site', '--tab', 'work', timeout=120)
        self.assertEqual(done['skipped'], {'action': 8})
        for path in {a.split('?')[0] for a in self.TOKENED} | {'/connect/endsession'}:
            self.assertEqual(self.requested(path), [], f'{path} must never be requested')
        self.assertEqual(len(self.requested('/ok')), 1)

    def test_redirects_and_refreshes_into_actions_or_other_sites_are_refused(self):
        self.visit('/hops')
        done = self.json('explore', 'site', '--tab', 'work', timeout=120)
        for path in ('/logout2', '/sign_out_now'):
            self.assertEqual(self.requested(path), [], f'{path} must never be requested')
        self.assertEqual([r.headers['Host'] for r in self.requested('/fine')], [f'127.0.0.1:{self.srv.port}'], 'never the other host')
        paths = [p['url'].removeprefix(self.srv.base) for p in done['pages']]
        self.assertEqual(set(paths) - {'/refresher'}, {'/hops', '/fine'}, 'a refused load is not a page')
        self.assertEqual(done['stopped'], 'done')
        self.assertEqual((done['skipped']['redirect-action'], done['skipped']['redirect-off-site']), (2, 1))
        self.assertEqual([t['tab'] for t in self.tabs()], ['work'])

    def test_svg_links_do_not_hide_a_pages_links(self):
        self.visit('/svg')
        done = self.json('explore', 'site', '--tab', 'work', timeout=120)
        self.assertEqual({p['url'].removeprefix(self.srv.base) for p in done['pages']}, {'/svg', '/normal', '/svgtarget'})

    def test_explored_routes_learn_their_records(self):
        self.visit('/shop')
        self.json('explore', 'shop', '--tab', 'work', timeout=120)
        routes = {r['name']: r for r in self.json('routes', 'shop')['sites'][0]['routes']}
        self.assertEqual(set(routes), {'items', 'orders'})
        for name, route in routes.items():
            self.assertEqual((route.get('key'), set(route.get('fields') or ())), ('id', {'id', 'name'}), name)

    def test_a_slow_page_still_answers_with_what_was_learned_before_the_deadline(self):
        # The deadline leaves room for one page (more than the margin) but not a second after a stall of the load cap.
        self.visit('/slow', env=FAST)
        r = self.umbra('explore', 'site', '--tab', 'work', '--timeout', f'{75 * SCALE:g}', '--json', timeout=120)
        self.assertExit(r, 0)
        done = json.loads(r.out)
        self.assertEqual(done['stopped'], 'time')
        self.assertEqual(done['pages'][-1]['error'], f'the page did not load within {30 * SCALE:g} seconds')
        self.assertLess(r.elapsed, 60 * SCALE, 'stopped once no page could fit, not at the deadline')
        self.assertEqual([t['tab'] for t in self.tabs()], ['work'])

    def test_a_page_whose_learning_runs_past_the_deadline_still_answers(self):
        self.visit('/lag', env=FAST)
        r = self.umbra('explore', 'site', '--tab', 'work', '--timeout', f'{75 * SCALE:g}', '--json', timeout=120)
        self.assertExit(r, 0)
        self.assertEqual(json.loads(r.out)['stopped'], 'time')
        self.assertEqual(len(self.requested('/api/v1/flaky')), 2, 'learn was still sampling')
        self.assertEqual([t['tab'] for t in self.tabs()], ['work'])

    def test_bad_arguments(self):
        self.visit('/home')
        self.assertExit(self.umbra('explore', 'Bad_Name', '--tab', 'work'), 64)
        self.assertExit(self.umbra('explore', 'school', '--tab', 'work', '--pages', '101'), 64)
        self.assertExit(self.umbra('explore', 'school', '--tab', 'work', '--pages', '0'), 64)
        self.assertEqual([t['tab'] for t in self.tabs()], ['work'])

    def test_mcp_lists_explore_with_a_valid_schema(self):
        mcp = base.spawn('mcp', profile=self.profile, stdin=subprocess.PIPE)
        try:
            def request(id, method, params):
                mcp.stdin.write((json.dumps({'jsonrpc': '2.0', 'id': id, 'method': method, 'params': params}) + '\n').encode())
                mcp.stdin.flush()
                return json.loads(mcp.stdout.readline())['result']
            request(1, 'initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}})
            tool = next(t for t in request(2, 'tools/list', {})['tools'] if t['name'] == 'explore')
            schema = tool['inputSchema']
            self.assertEqual(schema['required'], ['site'])
            self.assertEqual(schema['properties']['pages']['type'], 'number')
            self.assertIn('tab', schema['properties'])
            self.assertTrue(all(PROPERTY.match(key) for key in schema['properties']))
            self.assertFalse(tool['annotations']['readOnlyHint'])
        finally:
            mcp.stdin.close()
            mcp.wait(10)


if __name__ == '__main__':
    unittest.main()
