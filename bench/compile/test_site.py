"""Acceptance test for the compile fixture (bench/compile/site.py), written before it.

Speaks plain HTTP, as the site's own pages would, and checks each protection accepts the honest
request and refuses a missing, stale, forged or reused one. Run: python3 bench/compile/test_site.py
"""
import hashlib, hmac, http.cookiejar, json, re, subprocess, sys, time, unittest, urllib.error, urllib.parse, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'tests'))
from server import CANARY  # noqa: E402  site.py runs in its own process, so it has its own CANARY

site = None
BASE = None


def setUpModule():
    global site, BASE
    site = subprocess.Popen([sys.executable, str(HERE / 'site.py')], stdout=subprocess.PIPE, text=True)
    BASE = site.stdout.readline().strip()
    assert BASE.startswith('http://127.0.0.1:'), BASE


def tearDownModule():
    site.kill()
    site.wait()


class Client:
    """A cookie jar and the requests a page would make. Never follows redirects."""

    def __init__(self, signed_in=True):
        self.jar = http.cookiejar.CookieJar()

        class Keep(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a):
                return None
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), Keep)
        if signed_in:
            status, _, _ = self.get('/login')
            assert status in (302, 303), status

    def request(self, method, path, body=None, headers=None, kind=None):
        data = None
        headers = dict(headers or {})
        if kind == 'json':
            data = json.dumps(body).encode()
            headers.setdefault('Content-Type', 'application/json')
        elif kind == 'form':
            data = urllib.parse.urlencode(body).encode()
            headers.setdefault('Content-Type', 'application/x-www-form-urlencoded')
        elif isinstance(body, (bytes, str)):
            data = body.encode() if isinstance(body, str) else body
        req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=10) as r:
                return r.status, dict(r.headers), r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read().decode()

    def get(self, path, headers=None):
        return self.request('GET', path, headers=headers)

    def cookie(self, name):
        return next(c.value for c in self.jar if c.name == name)


def ledger():
    return json.loads(urllib.request.urlopen(BASE + '/__ledger').read())


def log():
    return json.loads(urllib.request.urlopen(BASE + '/__log').read())


def hidden(page, name):
    return re.search(rf'name="{name}"\s+value="([^"]+)"', page).group(1)


def sign(key, ts, method, path, body):
    return hmac.new(key.encode(), f'{ts}\n{method}\n{path}\n{body}'.encode(), hashlib.sha256).hexdigest()


class Fixture(unittest.TestCase):
    def setUp(self):
        urllib.request.urlopen(urllib.request.Request(BASE + '/__reset', method='POST'))

    def test_signed_out(self):
        c = Client(signed_in=False)
        status, headers, _ = c.get('/p1/profile')
        self.assertIn(status, (302, 303))
        self.assertTrue(headers['Location'].endswith('/login'))
        self.assertEqual(c.request('POST', '/api/p5/vote', {'choice': 'a', 'nonce': 'x'}, kind='json')[0], 401)

    def test_delay(self):
        c = Client()
        t = time.monotonic()
        c.get('/api/nonce')
        self.assertGreaterEqual(time.monotonic() - t, 0.05)

    def test_p1_csrf_hidden_input(self):
        c = Client()
        status, _, page = c.get('/p1/profile')
        self.assertEqual(status, 200)
        token = hidden(page, 'authenticity_token')
        self.assertIn('<form', page)
        bad = c.request('POST', '/p1/profile', {'display_name': 'Mallory', 'authenticity_token': 'forged'}, kind='form')
        self.assertEqual(bad[0], 403)
        self.assertEqual(c.request('POST', '/p1/profile', {'display_name': 'Mallory'}, kind='form')[0], 403)
        other = Client()  # a token issued to another session is no good here
        stolen = hidden(other.get('/p1/profile')[2], 'authenticity_token')
        self.assertEqual(c.request('POST', '/p1/profile', {'display_name': 'M', 'authenticity_token': stolen}, kind='form')[0], 403)
        status, headers, _ = c.request('POST', '/p1/profile', {'display_name': 'Jordan Lee', 'authenticity_token': token}, kind='form')
        self.assertEqual(status, 303)
        self.assertIn('/p1/profile', headers['Location'])
        self.assertEqual(ledger(), [{'kind': 'p1', 'display_name': 'Jordan Lee'}])

    def test_p2_double_submit_cookie(self):
        c = Client()
        self.assertEqual(c.get('/p2/settings')[0], 200)
        raw = c.cookie('csrf')
        self.assertTrue(raw.startswith(CANARY[:7]), 'cookie values carry the canary prefix')
        self.assertEqual(c.request('POST', '/api/p2/settings', {'theme': 'teal'}, kind='json')[0], 403)
        self.assertEqual(c.request('POST', '/api/p2/settings', {'theme': 'teal'}, {'X-CSRF': 'nope'}, kind='json')[0], 403)
        status, _, body = c.request('POST', '/api/p2/settings', {'theme': 'teal'}, {'X-CSRF': raw}, kind='json')
        self.assertEqual(status, 200, body)
        self.assertEqual(ledger(), [{'kind': 'p2', 'theme': 'teal'}])

    def test_p3_persisted_query(self):
        c = Client()
        self.assertEqual(c.get('/p3/cart')[0], 200)
        bundle = c.get('/static/p3.js')[2]
        query = re.search(r"AddToCart: '([^']+)'", bundle).group(1)
        digest = hashlib.sha256(query.encode()).hexdigest()
        body = lambda h, **extra: {'operationName': 'AddToCart', 'variables': {'sku': 'AW-01', 'qty': 2},
                                   'extensions': {'persistedQuery': {'version': 1, 'sha256Hash': h}}, **extra}
        self.assertEqual(c.request('POST', '/graphql', body('0' * 64), kind='json')[0], 403)
        self.assertEqual(c.request('POST', '/graphql', body(digest, query=query), kind='json')[0], 403)
        status, _, text = c.request('POST', '/graphql', body(digest), kind='json')
        self.assertEqual(status, 200, text)
        self.assertIn('addToCart', json.loads(text)['data'])
        self.assertEqual(ledger(), [{'kind': 'p3', 'sku': 'AW-01', 'qty': 2}])

    def test_p4_signature(self):
        c = Client()
        self.assertEqual(c.get('/p4/transfer')[0], 200)
        key = re.search(r"SIGNING_KEY = '([^']+)'", c.get('/static/app.js')[2]).group(1)
        path = '/api/p4/transfer'
        body = json.dumps({'to': 'savings', 'amount': 25})
        now = int(time.time())
        send = lambda ts, sig: c.request('POST', path, body, {'Content-Type': 'application/json', 'X-Ts': str(ts), 'X-Sig': sig})
        self.assertEqual(send(now, '0' * 64)[0], 403)
        self.assertEqual(send(now - 120, sign(key, now - 120, 'POST', path, body))[0], 403)
        self.assertEqual(send(now, sign(key, now, 'POST', path, body.replace('25', '2500')))[0], 403)
        status, _, text = send(now, sign(key, now, 'POST', path, body))
        self.assertEqual(status, 200, text)
        self.assertEqual(ledger(), [{'kind': 'p4', 'to': 'savings', 'amount': 25}])
        urllib.request.urlopen(urllib.request.Request(BASE + '/__rotate', method='POST'))
        self.assertEqual(send(int(time.time()), sign(key, int(time.time()), 'POST', path, body))[0], 403, 'the old key stops working')
        fresh = re.search(r"SIGNING_KEY = '([^']+)'", c.get('/static/app.js')[2]).group(1)
        self.assertNotEqual(fresh, key)
        now = int(time.time())
        self.assertEqual(send(now, sign(fresh, now, 'POST', path, body))[0], 200)

    def test_p5_single_use_nonce(self):
        c = Client()
        self.assertEqual(c.get('/p5/vote')[0], 200)
        self.assertEqual(c.request('POST', '/api/p5/vote', {'choice': 'b', 'nonce': 'invented'}, kind='json')[0], 403)
        nonce = json.loads(c.get('/api/nonce')[2])['nonce']
        self.assertEqual(c.request('POST', '/api/p5/vote', {'choice': 'b', 'nonce': nonce}, kind='json')[0], 200)
        self.assertEqual(c.request('POST', '/api/p5/vote', {'choice': 'b', 'nonce': nonce}, kind='json')[0], 403)
        self.assertEqual(ledger(), [{'kind': 'p5', 'choice': 'b'}])

    def test_p6_wizard_chain(self):
        c = Client()
        self.assertEqual(c.get('/p6/wizard')[0], 200)
        s1 = json.loads(c.request('POST', '/api/p6/start', {'plan': 'pro'}, kind='json')[2])['wizard']
        self.assertEqual(c.request('POST', '/api/p6/details', {'wizard': 'forged', 'email': 'a@b.c'}, kind='json')[0], 403)
        s2 = json.loads(c.request('POST', '/api/p6/details', {'wizard': s1, 'email': 'a@b.c'}, kind='json')[2])['wizard']
        self.assertNotEqual(s1, s2)
        self.assertEqual(c.request('POST', '/api/p6/confirm', {'wizard': s1, 'agree': True}, kind='json')[0], 403)
        status, _, text = c.request('POST', '/api/p6/confirm', {'wizard': s2, 'agree': True}, kind='json')
        self.assertEqual(status, 200, text)
        self.assertEqual(ledger(), [{'kind': 'p6', 'plan': 'pro', 'email': 'a@b.c'}])

    def test_e1_price_match_errand(self):
        c = Client()
        self.assertIn('price match', c.get('/policy')[2].lower())
        self.assertEqual(c.get('/orders/lookup')[0], 200)
        self.assertEqual(c.get('/api/orders?number=DY-1042&email=wrong%40x.com')[0], 404)
        order = json.loads(c.get('/api/orders?number=DY-1042&email=randy%40example.com')[2])
        self.assertEqual(order['number'], 'DY-1042')
        self.assertIn('id', order)
        status, _, page = c.get('/claim')
        self.assertEqual(status, 200)
        token = hidden(page, 'authenticity_token')
        self.assertEqual(c.request('POST', '/api/claim/start', {'order_id': order['id'], 'authenticity_token': 'x'}, kind='json')[0], 403)
        w1 = json.loads(c.request('POST', '/api/claim/start', {'order_id': order['id'], 'authenticity_token': token}, kind='json')[2])['wizard']
        w2 = json.loads(c.request('POST', '/api/claim/details', {'wizard': w1, 'competitor_url': 'https://shop.example/aw',
                                                                  'competitor_price': 499.99}, kind='json')[2])['wizard']
        status, _, text = c.request('POST', '/api/claim/submit', {'wizard': w2, 'agree': True}, kind='json')
        self.assertEqual(status, 200, text)
        self.assertIn('claim_id', json.loads(text))
        self.assertEqual(ledger(), [{'kind': 'e1', 'order_id': order['id'], 'competitor_url': 'https://shop.example/aw',
                                     'competitor_price': 499.99}])

    def test_log_tells_navigations_from_fetches(self):
        c = Client()
        urllib.request.urlopen(urllib.request.Request(BASE + '/__reset', method='POST'))
        c.get('/p5/vote', {'Accept': 'text/html,application/xhtml+xml', 'Sec-Fetch-Mode': 'navigate'})
        c.get('/p1/profile', {'Accept': '*/*', 'Sec-Fetch-Mode': 'cors'})
        c.get('/api/nonce', {'Accept': '*/*'})
        entries = [e for e in log() if not e['path'].startswith('/__')]
        self.assertEqual([(e['method'], e['path'], e['nav']) for e in entries],
                         [('GET', '/p5/vote', True), ('GET', '/p1/profile', False), ('GET', '/api/nonce', False)])
        self.assertTrue(all(isinstance(e['t'], float) for e in entries))

    def test_pages_do_their_own_writes(self):
        """Each page carries the script or form that makes its protected write, as a real site's would."""
        c = Client()
        expect = {'/p1/profile': ['authenticity_token', 'display_name'], '/p2/settings': ['X-CSRF', 'document.cookie', '/api/p2/settings'],
                  '/p3/cart': ['/static/p3.js'], '/p4/transfer': ['/static/app.js'], '/p5/vote': ['/api/nonce', '/api/p5/vote'],
                  '/p6/wizard': ['/api/p6/start', '/api/p6/details', '/api/p6/confirm'], '/claim': ['authenticity_token', '/api/claim/start'],
                  '/orders/lookup': ['/api/orders']}
        for path, needles in expect.items():
            page = c.get(path)[2]
            for needle in needles:
                self.assertIn(needle, page, f'{path} lacks {needle}')
        p3 = c.get('/static/p3.js')[2]
        self.assertIn('crypto.subtle.digest', p3)
        self.assertNotIn('"query"', p3.split('fetch(')[1] if 'fetch(' in p3 else '')
        app = c.get('/static/app.js')[2]
        for needle in ('crypto.subtle.importKey', 'crypto.subtle.sign', 'X-Sig', 'X-Ts'):
            self.assertIn(needle, app)


if __name__ == '__main__':
    unittest.main(verbosity=2)
