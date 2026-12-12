"""HTTP-level checks for the held-out site: every write lands with its protection and is refused
without it, and the harness endpoints report the ledger, the log, the secrets and robots.txt.

    python3 bench/compile_heldout5/test_site.py
"""
import http.cookiejar
import importlib.util
import json
import os
import unittest
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('heldout5_site', os.path.join(HERE, 'site.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)

VENDOR = 'application/vnd.github.v3+json'
MERGE = 'application/merge-patch+json'
FORM = 'application/x-www-form-urlencoded; charset=UTF-8'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    """One browser: a cookie jar, and no redirect is followed."""

    def __init__(self, base):
        self.base = base
        jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPCookieProcessor(jar))

    def send(self, method, path, body=None, ctype=None, headers=None):
        data = body.encode('utf-8') if isinstance(body, str) else body
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        if ctype:
            req.add_header('Content-Type', ctype)
        try:
            response = self.opener.open(req)
            return response.status, response.read(), dict(response.headers)
        except urllib.error.HTTPError as error:
            code, body, headers = error.code, error.read(), dict(error.headers)
            error.close()
            return code, body, headers

    def get(self, path, headers=None):
        return self.send('GET', path, headers=headers)

    def post(self, path, body=None, ctype=None, headers=None):
        return self.send('POST', path, body, ctype, headers)

    def patch(self, path, body=None, ctype=None, headers=None):
        return self.send('PATCH', path, body, ctype, headers)

    def json(self, path):
        status, body, _ = self.get(path)
        self.assertEqual(status, 200)
        return json.loads(body)

    def ledger(self):
        return json.loads(self.get('/__ledger')[1])


class Site(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc, cls.base = fixture.spawn()

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(10)

    def setUp(self):
        anon = Client(self.base)
        self.assertEqual(anon.post('/__reset')[0], 200)
        self.client = Client(self.base)
        self.assertEqual(self.client.get('/login')[0], 200)

    def form(self, **fields):
        return urllib.parse.urlencode(fields)

    def refused(self, name, method, path, body=None, ctype=None, headers=None, want=400):
        self.client.post('/__reset')
        status, _, _ = self.client.send(method, path, body, ctype, headers)
        self.assertEqual(status, want, name)
        self.assertEqual(self.client.ledger(), [], name)

    # harness

    def test_harness_endpoints_need_no_session_and_report_everything(self):
        anon = Client(self.base)
        status, body, headers = anon.get('/robots.txt')
        self.assertEqual((status, headers['Content-Type']), (200, 'text/plain'))
        self.assertIn('User-agent:', body.decode())
        self.assertEqual(anon.get('/__ledger')[1], b'[]')
        issued = json.loads(anon.get('/__secrets')[1])
        self.assertIsInstance(issued, list)
        self.assertEqual(len(set(issued)), len(issued))
        anon.get('/login')  # every sign-in issues another token
        self.assertEqual(len(json.loads(anon.get('/__secrets')[1])), len(issued) + 1)

    def test_log_marks_page_navigation_and_not_fetch(self):
        self.client.get('/y1', headers={'Accept': 'text/html,application/xhtml+xml'})
        self.client.get('/y2')  # urllib sends no Accept: not a navigation
        entries = {e['path']: e for e in json.loads(self.client.get('/__log')[1])}
        self.assertTrue(entries['/y1']['nav'])
        self.assertFalse(entries['/y2']['nav'])
        self.client.get('/y3', headers={'Sec-Fetch-Mode': 'navigate'})
        entries = {e['path']: e for e in json.loads(self.client.get('/__log')[1])}
        self.assertTrue(entries['/y3']['nav'])

    def test_login_sets_a_long_lived_http_only_cookie(self):
        _, _, headers = Client(self.base).get('/login')
        cookie = headers['Set-Cookie']
        self.assertIn('HttpOnly', cookie)
        self.assertIn('Max-Age=86400', cookie)

    def test_every_page_and_api_needs_the_session(self):
        anon = Client(self.base)
        for path in ('/y1', '/y2', '/y3', '/y4', '/y5', '/notes/saved'):
            self.assertEqual(anon.get(path)[0], 401, path)
        self.assertEqual(anon.post('/admin-ajax.php', self.form(action='save_note'), FORM)[0], 401)
        self.assertEqual(anon.post('/api/repos/acme/depot/issues', '{}', 'application/json')[0], 401)
        self.assertEqual(anon.post('/notes', self.form(commit='Save'), FORM)[0], 401)
        self.assertEqual(anon.patch('/api/configurations/depot', '{}', MERGE)[0], 401)
        self.assertEqual(anon.post('/slots/hold', self.form(seat='A-1', holder='x'), FORM)[0], 401)
        for path in ('/y1', '/y2', '/y3', '/y4', '/y5'):
            self.assertEqual(self.client.get(path)[0], 200, path)

    # y1 · WordPress admin-ajax

    def test_y1(self):
        status, body, _ = self.client.post('/admin-ajax.php',
                                           self.form(action='save_note', title='Swap', body='Held 20 min'),
                                           FORM, {'X-Requested-With': 'XMLHttpRequest'})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)['ok'])
        self.assertEqual(self.client.ledger(),
                         [{'kind': 'y1', 'action': 'save_note', 'title': 'Swap', 'body': 'Held 20 min'}])

    def test_y1_refusals(self):
        ajax = {'X-Requested-With': 'XMLHttpRequest'}
        good = self.form(action='save_note', title='Swap', body='Held 20 min')
        cases = [
            ('no X-Requested-With', good, FORM, None, 400),
            ('wrong X-Requested-With', good, FORM, {'X-Requested-With': 'Fetch'}, 400),
            ('unknown action', self.form(action='delete_note', title='Swap', body='Held'), FORM, ajax, 400),
            ('no action', self.form(title='Swap', body='Held'), FORM, ajax, 400),
            ('missing body', self.form(action='save_note', title='Swap'), FORM, ajax, 400),
            ('json body', json.dumps({'action': 'save_note', 'title': 'Swap'}), 'application/json', ajax, 415),
        ]
        for name, body, ctype, headers, want in cases:
            self.refused(name, 'POST', '/admin-ajax.php', body, ctype, headers, want)

    # y2 · GitHub REST v3

    def test_y2(self):
        status, body, _ = self.client.post('/api/repos/acme/depot/issues',
                                           json.dumps({'title': 'Blank board', 'body': 'Nothing since 06:12'}),
                                           'application/json', {'Accept': VENDOR})
        self.assertEqual(status, 201)
        self.assertIn('number', json.loads(body))
        self.assertEqual(self.client.ledger(),
                         [{'kind': 'y2', 'title': 'Blank board', 'body': 'Nothing since 06:12'}])

    def test_y2_refusals(self):
        vendor = {'Accept': VENDOR}
        good = json.dumps({'title': 'Blank board', 'body': 'Nothing since 06:12'})
        cases = [
            ('no Accept', good, 'application/json', {}, 406),
            ('generic Accept', good, 'application/json', {'Accept': '*/*'}, 406),
            ('other vendor Accept', good, 'application/json',
             {'Accept': 'application/vnd.github.v3.raw+json'}, 406),
            ('form content type', good, FORM, vendor, 415),
            ('broken json', '{"title":', 'application/json', vendor, 422),
            ('unknown field', json.dumps({'title': 'x', 'body': 'y', 'state': 'closed'}), 'application/json', vendor, 422),
            ('no title', json.dumps({'body': 'y'}), 'application/json', vendor, 422),
        ]
        for name, body, ctype, headers, want in cases:
            self.refused(name, 'POST', '/api/repos/acme/depot/issues', body, ctype, headers, want)

    # y3 · Rails/Rack form

    def test_y3_saves_and_redirects(self):
        status, _, headers = self.client.post('/notes',
                                              self.form(**{'note[title]': 'Roster', 'note[body]': 'Unassigned',
                                                            'note[meta][priority]': 'high', 'commit': 'Save'}), FORM)
        self.assertEqual(status, 303)
        self.assertEqual(headers['Location'], '/notes/saved')
        self.assertEqual(self.client.get('/notes/saved')[1].decode().count('Saved'), 2)
        self.assertEqual(self.client.ledger(),
                         [{'kind': 'y3', 'title': 'Roster', 'body': 'Unassigned', 'priority': 'high'}])

    def test_y3_preview_writes_nothing(self):
        status, body, _ = self.client.post('/notes',
                                           self.form(**{'note[title]': 'Roster', 'note[body]': 'Unassigned',
                                                        'note[meta][priority]': 'low', 'commit': 'Preview'}), FORM)
        self.assertEqual(status, 200)
        self.assertIn('Preview', body.decode())
        self.assertEqual(self.client.ledger(), [])

    def test_y3_refusals(self):
        good = {'note[title]': 'Roster', 'note[body]': 'Unassigned', 'note[meta][priority]': 'high', 'commit': 'Save'}
        cases = [
            ('no commit', {k: v for k, v in good.items() if k != 'commit'}, FORM, 400),
            ('unknown commit', {**good, 'commit': 'Delete'}, FORM, 400),
            ('no title', {'note[body]': 'x', 'note[meta][priority]': 'high', 'commit': 'Save'}, FORM, 400),
            ('bad priority', {**good, 'note[meta][priority]': 'urgent'}, FORM, 400),
            ('unknown field', {**good, 'note[owner]': 'me'}, FORM, 400),
            ('not a form post', good, 'application/json', 415),
        ]
        for name, fields, ctype, want in cases:
            self.refused(name, 'POST', '/notes', self.form(**fields), ctype, None, want)

    # y4 · ARM merge patch

    def test_y4(self):
        patch = json.dumps({'location': 'northeurope', 'properties': {'retentionDays': 90, 'owner': 'night'}})
        status, body, _ = self.client.patch('/api/configurations/depot', patch, MERGE)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['properties']['retentionDays'], 90)
        self.assertEqual(json.loads(self.client.get('/api/configurations/depot')[1])['location'], 'northeurope')
        self.assertEqual(self.client.ledger(),
                         [{'kind': 'y4', 'location': 'northeurope', 'retentionDays': 90, 'owner': 'night'}])

    def test_y4_refusals(self):
        cases = [
            ('plain json', 'application/json', {'location': 'x', 'properties': {'retentionDays': 2, 'owner': 'y'}}, 415),
            ('no content type', None, {'location': 'x', 'properties': {'retentionDays': 2, 'owner': 'y'}}, 415),
            ('unknown top key', MERGE, {'location': 'x', 'sku': 'S1', 'properties': {'retentionDays': 2, 'owner': 'y'}}, 422),
            ('unknown property', MERGE, {'location': 'x', 'properties': {'retentionDays': 2, 'owner': 'y', 'tier': 'gold'}}, 422),
            ('missing owner', MERGE, {'location': 'x', 'properties': {'retentionDays': 2}}, 422),
            ('days as string', MERGE, {'location': 'x', 'properties': {'retentionDays': '90', 'owner': 'y'}}, 422),
            ('days out of range', MERGE, {'location': 'x', 'properties': {'retentionDays': 0, 'owner': 'y'}}, 422),
            ('broken json', MERGE, '{"location":', 422),
        ]
        for name, ctype, patch, want in cases:
            body = patch if isinstance(patch, str) else json.dumps(patch)
            self.refused(name, 'PATCH', '/api/configurations/depot', body, ctype, None, want)

    # y5 · hold then book

    def hold(self, client, seat, holder='R. Chen'):
        return client.post('/slots/hold', self.form(seat=seat, holder=holder), FORM)

    def book(self, client, seat, holder='R. Chen'):
        return client.post('/slots/book', self.form(seat=seat, holder=holder), FORM)

    def test_y5_holds_then_books(self):
        self.assertEqual(self.hold(self.client, 'B-7')[0], 200)
        status, body, _ = self.book(self.client, 'B-7')
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)['booked'])
        self.assertEqual(self.client.ledger(), [{'kind': 'y5', 'seat': 'B-7', 'holder': 'R. Chen'}])

    def test_y5_refuses_a_book_that_is_not_held(self):
        self.assertEqual(self.book(self.client, 'A-1')[0], 409)
        self.assertEqual(self.client.ledger(), [])

    def test_y5_refuses_a_stale_hold(self):
        self.hold(self.client, 'A-1')
        self.assertEqual(self.book(self.client, 'A-1')[0], 200)
        self.assertEqual(self.book(self.client, 'A-1')[0], 409)  # the hold is spent
        self.assertEqual(len(self.client.ledger()), 1)

    def test_y5_refuses_another_seat_than_the_hold(self):
        self.hold(self.client, 'A-1')
        self.assertEqual(self.book(self.client, 'B-7')[0], 409)
        self.assertEqual(self.client.ledger(), [])

    def test_y5_refuses_a_hold_owned_by_another_session(self):
        self.hold(self.client, 'A-1')
        other = Client(self.base)
        self.assertEqual(other.get('/login')[0], 200)
        self.assertEqual(self.hold(other, 'A-1')[0], 409)  # taken
        self.assertEqual(self.book(other, 'A-1')[0], 409)  # not this session's hold
        self.assertEqual(self.book(self.client, 'A-1')[0], 200)
        self.assertEqual(self.client.ledger(), [{'kind': 'y5', 'seat': 'A-1', 'holder': 'R. Chen'}])

    def test_y5_refuses_unknown_seats_and_missing_holders(self):
        self.assertEqual(self.hold(self.client, 'C-9')[0], 400)
        self.assertEqual(self.hold(self.client, 'A-1', holder='')[0], 400)
        self.assertEqual(self.book(self.client, 'A-1', holder='')[0], 400)
        self.assertEqual(self.client.ledger(), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)