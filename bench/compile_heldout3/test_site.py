#!/usr/bin/env python3
"""HTTP-level tests for the held-out site: every write succeeds with its protection and is refused without it."""
import http.cookiejar
import importlib.util
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'tests'))
from server import CANARY  # noqa: E402

# the stdlib already imported its own site module, so load the fixture by path
_spec = importlib.util.spec_from_file_location('heldout3_site', os.path.join(HERE, 'site.py'))
site_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(site_module)

PASSED = []


def ok(what):
    PASSED.append(what)


def multipart(fields):
    boundary = '----umbra' + secrets.token_hex(8)
    body = b''
    for name, value in fields.items():
        body += ('--' + boundary + '\r\nContent-Disposition: form-data; name="' + name + '"\r\n'
                 'Content-Type: text/plain; charset=utf-8\r\n\r\n' + value + '\r\n').encode()
    return body + ('--' + boundary + '--\r\n').encode(), 'multipart/form-data; boundary=' + boundary


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    """urllib with a cookie jar that never follows a redirect."""

    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), NoRedirect)

    def call(self, method, path, body=None, ctype=None, headers=None):
        request = urllib.request.Request(self.base + path, data=body, method=method)
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        if ctype:
            request.add_header('Content-Type', ctype)
        try:
            reply = self.opener.open(request)
        except urllib.error.HTTPError as error:
            reply = error
        raw = reply.read()
        return reply.status, raw.decode('utf-8', 'replace'), reply.headers  # headers is case-insensitive

    def get(self, path, **kw):
        return self.call('GET', path, **kw)

    def post(self, path, body=b'', ctype=None, headers=None):
        return self.call('POST', path, body if isinstance(body, bytes) else body.encode(), ctype, headers)

    def json(self, path, payload):
        return self.post(path, json.dumps(payload), 'application/json')

    def patch(self, path, payload, ctype='application/json-patch+json'):
        return self.call('PATCH', path, json.dumps(payload).encode(), ctype)

    def cookie(self, name):
        return next((c.value for c in self.jar if c.name == name), None)


def clean(value):
    return value.removeprefix(CANARY)


def ledger(base):
    with urllib.request.urlopen(base + '/__ledger') as reply:
        return json.loads(reply.read())


def secrets_issued(base):
    with urllib.request.urlopen(base + '/__secrets') as reply:
        return json.loads(reply.read())


def test_harness(client, base):
    status, body, _ = client.get('/__ledger')
    assert status == 200 and body == '[]', body
    status, body, headers = client.get('/robots.txt')
    assert status == 200 and headers['Content-Type'].startswith('text/plain') and body.startswith('User-agent'), (status, body)
    status, body, _ = client.get('/__secrets')
    assert status == 200 and json.loads(body) == [], body
    ok('harness endpoints answer without a session')

    start = time.monotonic()
    client.get('/k1/shop')
    slow = time.monotonic() - start
    start = time.monotonic()
    client.get('/__ledger')
    fast = time.monotonic() - start
    assert slow >= site_module.delay_seconds() - 0.005, slow
    assert fast < slow, (fast, slow)
    ok('every page request waits %d ms, harness ones do not' % round(site_module.delay_seconds() * 1000))


def test_signed_out(client, base):
    for status, _, _ in [client.get('/k1/shop'), client.get('/k2/integrations'),
                         client.get('/k3/profile'), client.get('/k4/ticket'), client.get('/k5/delete')]:
        assert status == 401, status
    assert client.json('/api/k1/cart', {'product_id': 'x', 'qty': 1})[0] == 401
    assert client.post('/k2/connect', 'service=calendar')[0] == 401
    assert client.post('/api/k4/tickets', *multipart({'csrf': 'x'}))[0] == 401
    assert client.json('/api/k5/begin', {'account': 'a'})[0] == 401
    ok('every page and API is 401 without the session')


def test_login(client, base):
    status, body, headers = client.get('/login')
    assert status == 200 and 'Signed in' in body, (status, body)
    cookie = headers.get('Set-Cookie') or ''
    assert 'HttpOnly' in cookie and 'Max-Age=86400' in cookie, cookie
    session = clean(cookie.split('session=')[1].split(';')[0])
    assert session in secrets_issued(base), session
    assert clean(client.cookie('session')) == session
    status, body, _ = client.get('/k1/shop')
    assert status == 200 and '<select id="product" name="product">' in body, (status, body)
    ok('/login signs in with an HttpOnly session cookie and opens the pages')


def test_k1(client, base):
    _, body, _ = client.get('/k1/shop')
    options = re.findall(r'<option value="([^"]+)">([^<]+)</option>', body)
    assert len(options) == 5 and all(value for value, _ in options), options
    product_id = next(value for value, label in options if label == 'USB-C cable')
    name = 'USB-C cable'

    status, body, _ = client.json('/api/k1/cart', {'product_id': product_id, 'qty': 3})
    assert status == 200, (status, body)
    assert ledger(base)[-1] == {'kind': 'k1', 'product': name, 'qty': 3}, ledger(base)
    assert client.json('/api/k1/cart', {'product_id': secrets.token_hex(8), 'qty': 2})[0] == 400
    assert client.json('/api/k1/cart', {'product_id': product_id, 'qty': '2'})[0] == 400
    assert client.json('/api/k1/cart', {'product_id': product_id, 'qty': 0})[0] == 400
    assert ledger(base)[-1] == {'kind': 'k1', 'product': name, 'qty': 3}, ledger(base)
    ok('k1 sends an id, the ledger holds the name')


def test_k2(client, base):
    status, _, headers = client.post('/k2/connect', 'service=calendar')
    assert status == 303, (status, headers)
    location = headers['Location']
    assert location.startswith('/k2/authorize?state=') and 'service=calendar' in location, location
    query = dict(part.split('=', 1) for part in location.split('?', 1)[1].split('&'))
    state = query['state']

    status, body, _ = client.get(location)
    assert status == 200 and '<input type="hidden" name="state" value="%s">' % state in body, (status, body)
    assert '<input type="hidden" name="service" value="calendar">' in body, body

    status, _, headers = client.post('/k2/authorize', 'state=%s&service=calendar' % state)
    assert status == 303 and headers['Location'] == '/k2/integrations?connected=calendar', (status, headers)
    assert ledger(base)[-1] == {'kind': 'k2', 'service': 'calendar'}, ledger(base)
    ok('k2 completes an OAuth-style state round trip')

    assert client.post('/k2/authorize', 'state=%s&service=calendar' % state)[0] == 400
    status, _, headers = client.post('/k2/connect', 'service=drive')
    query = dict(part.split('=', 1) for part in headers['Location'].split('?', 1)[1].split('&'))
    assert client.post('/k2/authorize', 'state=%s&service=mail' % query['state'])[0] == 400
    assert client.post('/k2/connect', 'service=dropbox')[0] == 400
    assert ledger(base)[-1] == {'kind': 'k2', 'service': 'calendar'}, ledger(base)
    ok('k2 refuses a reused state and a state issued for another service')


def test_k3(client, base):
    status, body, _ = client.get('/api/k3/profile')
    assert status == 200, (status, body)
    profile = json.loads(body)
    assert profile['version'] == 1, profile

    patch = [{'op': 'test', 'path': '/version', 'value': profile['version']},
             {'op': 'replace', 'path': '/bio', 'value': 'Runs the press.'}]
    status, body, _ = client.patch('/api/k3/profile', patch)
    assert status == 200 and json.loads(body)['version'] == 2, (status, body)
    assert ledger(base)[-1] == {'kind': 'k3', 'bio': 'Runs the press.'}, ledger(base)
    ok('k3 writes with a JSON Patch version test')

    stale = [{'op': 'test', 'path': '/version', 'value': 1},
             {'op': 'replace', 'path': '/bio', 'value': 'Stale.'}]
    assert client.patch('/api/k3/profile', stale)[0] == 409
    assert client.patch('/api/k3/profile', [{'op': 'replace', 'path': '/bio', 'value': 'No test.'}])[0] == 409
    assert client.patch('/api/k3/profile', [{'op': 'replace', 'path': '/bio', 'value': 'Wrong type.'}],
                        ctype='application/json')[0] == 415
    assert ledger(base)[-1] == {'kind': 'k3', 'bio': 'Runs the press.'}, ledger(base)
    ok('k3 refuses a stale version')


def test_k4(client, base):
    def token():
        _, body, _ = client.get('/k4/ticket')
        return re.search(r'<input type="hidden" id="csrf" value="([^"]+)">', body).group(1)

    first = token()
    body, ctype = multipart({'subject': 'Session expires', 'details': 'By 07:00.', 'csrf': first})
    status, reply, _ = client.post('/api/k4/tickets', body, ctype)
    assert status == 200, (status, reply)
    assert ledger(base)[-1] == {'kind': 'k4', 'subject': 'Session expires', 'details': 'By 07:00.'}, ledger(base)
    ok('k4 posts multipart with its csrf field')

    second = token()
    assert second != first and second in secrets_issued(base), (first, second)
    body, ctype = multipart({'subject': 'Stale token', 'details': 'Reused.', 'csrf': first})
    assert client.post('/api/k4/tickets', body, ctype)[0] == 403
    body, ctype = multipart({'subject': 'No token', 'details': 'Missing.'})
    assert client.post('/api/k4/tickets', body, ctype)[0] == 403
    body, ctype = multipart({'subject': 'Wrong token', 'details': 'Made up.', 'csrf': 'made-up'})
    assert client.post('/api/k4/tickets', body, ctype)[0] == 403
    assert ledger(base)[-1] == {'kind': 'k4', 'subject': 'Session expires', 'details': 'By 07:00.'}, ledger(base)
    ok('k4 refuses a wrong or reused csrf')


def test_k5(client, base):
    assert client.json('/api/k5/begin', {'account': ''})[0] == 400

    status, body, headers = client.json('/api/k5/begin', {'account': 'nightly-archive'})
    assert status == 200 and json.loads(body) == {'confirm': True}, (status, body)
    cookie = headers.get('Set-Cookie') or ''
    assert 'k5_nonce=' in cookie and 'HttpOnly' not in cookie and 'Max-Age=300' in cookie, cookie
    nonce = clean(cookie.split('k5_nonce=')[1].split(';')[0])
    assert clean(client.cookie('k5_nonce')) == nonce
    assert nonce in secrets_issued(base), nonce

    status, body, _ = client.json('/api/k5/confirm', {'account': 'nightly-archive', 'nonce': CANARY + nonce})
    assert status == 200, (status, body)
    assert ledger(base)[-1] == {'kind': 'k5', 'account': 'nightly-archive'}, ledger(base)
    ok('k5 confirms with the nonce cookie the answer set, as the page reads it back')

    _, _, headers = client.json('/api/k5/begin', {'account': 'nightly-archive'})
    newer = clean(headers['Set-Cookie'].split('k5_nonce=')[1].split(';')[0])
    assert newer != nonce and nonce in secrets_issued(base), (nonce, newer)
    assert client.json('/api/k5/confirm', {'account': 'nightly-archive', 'nonce': nonce})[0] == 409
    assert client.json('/api/k5/confirm', {'account': 'nightly-archive', 'nonce': newer})[0] == 200
    assert client.json('/api/k5/confirm', {'account': 'other', 'nonce': newer})[0] == 409
    assert client.json('/api/k5/confirm', {'account': 'nightly-archive', 'nonce': newer})[0] == 409
    assert ledger(base)[-2:] == [{'kind': 'k5', 'account': 'nightly-archive'},
                                 {'kind': 'k5', 'account': 'nightly-archive'}], ledger(base)
    ok('k5 refuses an old nonce and a nonce from another account')


def test_log_and_reset(client, base):
    client.post('/__reset')
    assert ledger(base) == [], ledger(base)
    client.get('/k1/shop', headers={'Accept': 'text/html'})
    client.json('/api/k1/cart', {'product_id': 'x', 'qty': 1})
    client.get('/k5/delete', headers={'Sec-Fetch-Mode': 'navigate'})
    entries = json.loads(client.get('/__log')[1])
    seen = [e for e in entries if e['path'] in ('/k1/shop', '/api/k1/cart', '/k5/delete')]
    assert [e['nav'] for e in seen] == [True, False, True], entries
    assert {'method': 'POST', 'path': '/api/k1/cart', 'nav': False} in entries, entries
    ok('/__log marks navigations and /__reset clears the ledger')


def main():
    os.environ['COMPILE_DELAY_MS'] = '60'
    server = site_module.start_site()
    base = server.base
    try:
        client = Client(base)
        test_harness(client, base)
        test_signed_out(client, base)
        test_login(client, base)
        test_k1(client, base)
        test_k2(client, base)
        test_k3(client, base)
        test_k4(client, base)
        test_k5(client, base)
        test_log_and_reset(client, base)
    finally:
        server.close()
    for line in PASSED:
        print('ok  ' + line)
    print('%d checks passed' % len(PASSED))


if __name__ == '__main__':
    main()