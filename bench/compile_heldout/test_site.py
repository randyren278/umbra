#!/usr/bin/env python3
"""HTTP-level tests for the held-out shop: every write works with its protection and is refused
without it. No browser, no redirects followed.

    python3 bench/compile_heldout/test_site.py
"""
import http.cookiejar
import json
import os
import re
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # a 3xx comes back as an HTTPError, so the test sees the redirect itself


class Client:
    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), NoRedirect())

    def call(self, path, data=None, headers=None, method=None):
        if isinstance(data, str):
            data = data.encode()
        req = urllib.request.Request(self.base + path, data=data, headers=headers or {}, method=method)
        try:
            response = self.opener.open(req)
            return response.status, response.read(), dict(response.headers)
        except urllib.error.HTTPError as error:
            return error.code, error.read(), dict(error.headers)

    def json(self, path, data=None, headers=None, method=None):
        status, body, _ = self.call(path, data, headers, method)
        return status, json.loads(body or b'{}')

    def get(self, path):
        status, body, _ = self.call(path, headers={'Accept': 'text/html'})
        return status, body.decode()

    def cookies(self):
        return {c.name: c.value for c in self.jar}

    def log(self):
        """The requests the site itself served: harness polling is not part of what a compiler sees."""
        return [r for r in self.json('/__log')[1] if not r['path'].startswith('/__')]


def start(env=None):
    proc = subprocess.Popen([sys.executable, str(HERE / 'site.py')], stdout=subprocess.PIPE,
                            text=True, env={**dict(os.environ), **(env or {})})
    base = proc.stdout.readline().strip()
    Client(base).call('/__reset')  # the site answers at once, so this is only a handshake
    return proc, base


class Shop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc, cls.base = start({'COMPILE_DELAY_MS': '0'})
        cls.anon = Client(cls.base)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(10)

    def setUp(self):
        self.anon.json('/__reset')
        self.client = Client(self.base)
        status, _, _ = self.client.call('/login')
        self.assertEqual(status, 200)

    def ledger(self):
        return self.anon.json('/__ledger')[1]

    def secrets(self):
        return self.anon.json('/__secrets')[1]

    def test_login_sets_a_persistent_httponly_cookie(self):
        status, _, headers = self.anon.call('/login')
        self.assertEqual(status, 200)
        cookie = headers['Set-Cookie']
        self.assertIn('HttpOnly', cookie)
        self.assertIn('Max-Age=86400', cookie)

    def test_every_page_and_api_needs_the_session(self):
        for path in ('/h1/profile', '/h2/contact', '/h3/order', '/h4/preferences', '/h5/checkout',
                     '/api/h1/profile', '/api/h3/orders', '/api/h4/token', '/api/h4/preferences', '/api/h5/cart'):
            self.assertEqual(self.anon.call(path)[0], 401, path)

    def test_harness_endpoints_need_no_session(self):
        self.assertEqual(self.anon.call('/robots.txt')[0], 200)
        self.assertEqual(self.anon.json('/__ledger')[0], 200)
        self.assertEqual(self.anon.json('/__log')[0], 200)
        self.assertEqual(self.anon.json('/__secrets')[0], 200)
        self.assertEqual(self.anon.json('/__reset')[0], 200)

    def test_log_marks_navigations(self):
        self.client.call('/h1/profile', headers={'Accept': 'text/html', 'Sec-Fetch-Mode': 'navigate'})
        self.client.json('/api/h3/orders', b'{}', method='POST')
        self.assertEqual([(r['method'], r['path'], r['nav']) for r in self.client.log()[-2:]],
                         [('GET', '/h1/profile', True), ('POST', '/api/h3/orders', False)])

    def test_reset_clears_the_ledger_and_log(self):
        self.h1_write('x')
        self.anon.json('/__reset')
        self.assertEqual(self.ledger(), [])
        self.assertEqual(self.client.log(), [])

    def test_secrets_lists_everything_issued(self):
        before = len(self.secrets())
        self.client.get('/h1/profile')
        self.client.json('/api/h4/token', b'', method='POST')
        self.client.json('/api/h3/orders', json.dumps({'sku': 'MUG', 'qty': 1}),
                         {'Idempotency-Key': str(uuid.uuid4())}, 'POST')
        self.h5_checkout()
        issued = self.secrets()[before:]
        self.assertEqual(len(issued), 4)  # csrf token, access token, order key, cart id
        self.assertTrue(all(len(s) >= 8 for s in issued))

    def h1_write(self, bio, token=None):
        headers = {'Content-Type': 'application/json'}
        if token is not None:
            headers['X-CSRF-Token'] = token
        return self.client.json('/api/h1/profile', json.dumps({'bio': bio}), headers, 'PATCH')

    def test_h1(self):
        status, page = self.client.get('/h1/profile')
        self.assertEqual(status, 200)
        token = re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)
        self.assertEqual(self.h1_write('a bio', token), (200, {'saved': True}))
        self.assertEqual(self.ledger(), [{'kind': 'h1', 'bio': 'a bio'}])
        self.assertEqual(self.h1_write('no token', 'not-the-token')[0], 403)
        self.assertEqual(self.h1_write('no header')[0], 403)
        self.assertEqual(len(self.ledger()), 1)

    def test_h1_token_is_new_on_every_load(self):
        first = re.search(r'name="csrf-token" content="([^"]+)"', self.client.get('/h1/profile')[1]).group(1)
        second = re.search(r'name="csrf-token" content="([^"]+)"', self.client.get('/h1/profile')[1]).group(1)
        self.assertNotEqual(first, second)
        self.assertEqual(self.h1_write('second page', second)[0], 200)
        self.assertEqual(self.h1_write('first page', first)[0], 200)

    def test_h2(self):
        status, page, headers = self.client.call('/h2/contact', headers={'Accept': 'text/html'})
        self.assertEqual(status, 200)
        cookie = headers['Set-Cookie']
        self.assertIn('Max-Age=86400', cookie)
        self.assertNotIn('HttpOnly', cookie)  # the page script must be able to read this one
        field = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.decode()).group(1)
        # server.py prefixes every cookie it sends with a canary, so the jar's value is longer than the token
        self.assertTrue(self.client.cookies()['csrftoken'].endswith(field), 'the cookie carries the form token')
        form = {'csrfmiddlewaretoken': field, 'subject': 'S', 'message': 'M'}
        status, body, headers = self.client.call('/h2/contact', urllib.parse.urlencode(form),
                                                {'Content-Type': 'application/x-www-form-urlencoded'}, 'POST')
        self.assertEqual(status, 302)
        self.assertEqual(headers['Location'], '/h2/contact?sent=1')
        self.assertEqual(self.ledger(), [{'kind': 'h2', 'subject': 'S', 'message': 'M'}])
        wrong = {**form, 'csrfmiddlewaretoken': 'other'}
        self.assertEqual(self.client.call('/h2/contact', urllib.parse.urlencode(wrong),
                                          {'Content-Type': 'application/x-www-form-urlencoded'}, 'POST')[0], 403)
        missing = {'subject': 'S', 'message': 'M'}
        self.assertEqual(self.client.call('/h2/contact', urllib.parse.urlencode(missing),
                                          {'Content-Type': 'application/x-www-form-urlencoded'}, 'POST')[0], 403)
        self.assertEqual(len(self.ledger()), 1)

    def test_h3(self):
        def order(key, sku='MUG-12', qty=2):
            headers = {'Content-Type': 'application/json', 'Idempotency-Key': key}
            return self.client.json('/api/h3/orders', json.dumps({'sku': sku, 'qty': qty}), headers, 'POST')

        self.assertEqual(order(str(uuid.uuid4())), (200, {'ordered': True}))
        self.assertEqual(self.ledger(), [{'kind': 'h3', 'sku': 'MUG-12', 'qty': 2}])
        key = str(uuid.uuid4())
        self.assertEqual(order(key)[0], 200)
        self.assertEqual(order(key)[0], 409)  # the same key again is a replay, not a second order
        self.assertEqual(len(self.ledger()), 2)
        self.assertEqual(order('not-a-uuid')[0], 400)
        self.assertEqual(len(self.ledger()), 2)

    def test_h4(self):
        self.client.get('/h4/preferences')
        status, token = self.client.json('/api/h4/token', b'', None, 'POST')
        self.assertEqual(status, 200)
        self.assertEqual(token['expires_in'], 60)
        headers = {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token['access_token']}
        self.assertEqual(self.client.json('/api/h4/preferences', json.dumps({'lang': 'fr'}), headers, 'PUT'),
                         (200, {'saved': True}))
        self.assertEqual(self.ledger(), [{'kind': 'h4', 'lang': 'fr'}])
        bare = {'Content-Type': 'application/json'}
        self.assertEqual(self.client.json('/api/h4/preferences', json.dumps({'lang': 'fr'}), bare, 'PUT')[0], 401)
        wrong = {**bare, 'Authorization': 'Bearer not-a-token'}
        self.assertEqual(self.client.json('/api/h4/preferences', json.dumps({'lang': 'fr'}), wrong, 'PUT')[0], 401)
        self.assertEqual(len(self.ledger()), 1)

    def test_h4_token_expires(self):
        proc, base = start({'COMPILE_DELAY_MS': '0', 'COMPILE_TOKEN_TTL': '1'})
        try:
            client = Client(base)
            client.call('/login')
            token = client.json('/api/h4/token', b'', None, 'POST')[1]['access_token']
            headers = {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token}
            self.assertEqual(client.json('/api/h4/preferences', json.dumps({'lang': 'de'}), headers, 'PUT')[0], 200)
            time.sleep(1.4)
            self.assertEqual(client.json('/api/h4/preferences', json.dumps({'lang': 'de'}), headers, 'PUT')[0], 401)
        finally:
            proc.terminate()
            proc.wait(10)

    def h5_checkout(self, item='mug', qty=3, address='12 Dock Street', total=None):
        status, cart = self.client.json('/api/h5/cart', json.dumps({'item': item, 'qty': qty}),
                                        {'Content-Type': 'application/json'}, 'POST')
        self.assertEqual(status, 200)
        self.assertRegex(cart['cart_id'], r'^[0-9a-f]{8}\d{3}$')
        base = f"/api/h5/cart/{cart['cart_id']}"
        status, shipped = self.client.json(base + '/shipping', json.dumps({'address': address}),
                                           {'Content-Type': 'application/json'}, 'POST')
        self.assertEqual(status, 200)
        placed = self.client.json(base + '/place', json.dumps({'total': shipped['total'] if total is None else total}),
                                  {'Content-Type': 'application/json'}, 'POST')
        return placed

    def test_h5(self):
        self.assertEqual(self.h5_checkout()[0], 200)
        self.assertEqual(self.ledger(), [{'kind': 'h5', 'item': 'mug', 'qty': 3, 'address': '12 Dock Street'}])
        self.assertEqual(self.h5_checkout(total=0)[0], 409)  # the total must be the shop's own number
        self.assertEqual(len(self.ledger()), 1)

    def test_h5_steps_are_in_order(self):
        cart = self.client.json('/api/h5/cart', json.dumps({'item': 'mug', 'qty': 1}),
                                {'Content-Type': 'application/json'}, 'POST')[1]['cart_id']
        base = f'/api/h5/cart/{cart}'
        headers = {'Content-Type': 'application/json'}
        self.assertEqual(self.client.json(base + '/place', json.dumps({'total': 15}), headers, 'POST')[0], 400)
        self.assertEqual(self.client.json(base + '/shipping', json.dumps({}), headers, 'POST')[0], 400)
        self.assertEqual(self.client.call('/api/h5/cart/deadbeef000/place', json.dumps({'total': 15}), headers, 'POST')[0], 404)


if __name__ == '__main__':
    unittest.main(verbosity=2)