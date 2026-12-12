"""HTTP-level tests for the held-out site.

Each write lands with its protection and is refused without it, missing, stale or wrong, and
nothing reaches the ledger when it is refused. Plain urllib with a cookie jar, no redirects.
"""
import http.cookiejar
import importlib.util
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

os.environ.setdefault('COMPILE_DELAY_MS', '150')

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


site_mod = load('heldout4_site', 'site.py')

FAILURES = []


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ('' if ok or not detail else '   ' + detail))
    if not ok:
        FAILURES.append(name)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    """urllib with a cookie jar. `jar=False` sends exactly the headers given, for stale cookies."""

    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.jared = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPCookieProcessor(self.jar))
        self.plain = urllib.request.build_opener(NoRedirect())

    def request(self, method, path, headers=None, body=None, jar=True):
        req = urllib.request.Request(self.base + path, method=method, headers=dict(headers or {}))
        if body is not None:
            req.data = body
        try:
            resp = (self.jared if jar else self.plain).open(req)
        except urllib.error.HTTPError as err:
            resp = err
        with resp:
            return getattr(resp, 'code', None) or resp.status, \
                {k.lower(): v for k, v in resp.headers.items()}, resp.read()

    def get(self, path, **kw):
        return self.request('GET', path, **kw)

    def post(self, path, headers=None, body=None, **kw):
        return self.request('POST', path, headers=headers, body=body, **kw)

    def form(self, path, values, headers=None, **kw):
        hdrs = {'Content-type': 'application/x-www-form-urlencoded'}
        hdrs.update(headers or {})
        return self.post(path, headers=hdrs, body=urllib.parse.urlencode(values).encode(), **kw)


def signed_in(base):
    client = Client(base)
    status, headers, _ = client.get('/login')
    assert status == 200, headers
    return client


def cookie_sid(headers):
    """The sid a Set-Cookie carries, canary prefix and all, so it can be replayed as it arrived."""
    for name, value in headers.items():
        if name == 'set-cookie':
            return value.split(';')[0].split('=', 1)[1]
    return ''


def plain_sid(value):
    return value.removeprefix(site_mod.srv.CANARY)


class Ledger:
    def __init__(self, client):
        self.client = client

    def entries(self):
        status, _, body = self.client.get('/__ledger')
        assert status == 200
        return json.loads(body)

    def count(self):
        return len(self.entries())

    def last(self):
        entries = self.entries()
        return entries[-1] if entries else None


def jsonapi(client, doc, headers=None):
    hdrs = {'Content-type': 'application/vnd.api+json', 'Accept': 'application/vnd.api+json'}
    hdrs.update(headers or {})
    body = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
    return client.post('/api/articles', headers=hdrs, body=body)


def article(**extra):
    data = {'type': 'articles', 'attributes': {'title': 'T', 'body': 'B'}}
    data.update(extra)
    return {'data': data}


def action_token(body):
    return re.search(rb'action="/z3/submit/([^"]+)"', body).group(1).decode()


def test_harness(site, base):
    anon = Client(base)
    status, headers, _ = anon.get('/robots.txt')
    check('robots.txt is plain text without a session',
          status == 200 and headers.get('content-type', '').startswith('text/plain'), str(status))
    status, _, body = anon.get('/__ledger')
    check('__ledger answers without a session', status == 200 and json.loads(body) == [])
    status, _, body = anon.get('/__secrets')
    check('__secrets answers without a session', status == 200 and isinstance(json.loads(body), list))

    delay = site_mod.DELAY_MS / 1000.0
    started = time.monotonic()
    anon.get('/__ledger')
    fast = time.monotonic() - started
    started = time.monotonic()
    anon.get('/login')
    slow = time.monotonic() - started
    check(f'every other request is delayed {site_mod.DELAY_MS:g}ms',
          fast < delay / 2 <= slow, f'harness {fast:.3f}s, page {slow:.3f}s')

    anon.post('/__reset')
    check('__reset clears the ledger', json.loads(anon.get('/__ledger')[2]) == [])
    entries = json.loads(anon.get('/__log')[2])
    check('__reset clears the log', all(e['path'].startswith('/__') for e in entries), str(entries))

    anon.get('/z1', headers={'Accept': 'text/html'})
    anon.get('/z1', headers={'Accept': 'application/json', 'Sec-Fetch-Mode': 'cors'})
    anon.get('/z1', headers={'Accept': 'application/json', 'Sec-Fetch-Mode': 'navigate'})
    entries = json.loads(anon.get('/__log')[2])
    check('__log marks navigations by Sec-Fetch-Mode or Accept',
          [entry['nav'] for entry in entries[-4:-1]] == [True, False, True], str(entries[-4:-1]))
    check('__log records method and path',
          entries[-1]['path'] == '/__log' and entries[-2]['method'] == 'GET'
          and entries[-2]['path'] == '/z1', str(entries[-2]))


def test_login(site, base):
    anon = Client(base)
    for path in ('/z1', '/z2', '/z3', '/z4', '/z5'):
        status, _, _ = anon.get(path)
        check(f'{path} is 401 without a session', status == 401, str(status))
    for path in ('/z2/apply', '/z4/confirm', '/z5/notes', '/api/articles'):
        status, _, _ = anon.post(path, body=b'')
        check(f'POST {path} is 401 without a session', status == 401, str(status))
    status, _, _ = anon.post('/z3/submit/anything', body=b'')
    check('POST /z3/submit/<token> is 401 without a session', status == 401, str(status))

    client = Client(base)
    status, headers, _ = client.get('/login')
    set_cookie = headers.get('set-cookie', '').lower()
    check('login sets an HttpOnly session cookie with Max-Age=86400',
          status == 200 and 'sid=' in set_cookie and 'httponly' in set_cookie and 'max-age=86400' in set_cookie,
          headers.get('set-cookie', ''))
    status, _, _ = client.get('/z1')
    check('the session cookie opens the pages', status == 200, str(status))


def test_z1(base, ledger):
    client = signed_in(base)
    before = ledger.count()
    status, headers, body = jsonapi(client, article())
    sent = json.loads(body)['data']
    check('z1 write lands with its JSON:API content type',
          status == 201 and headers.get('content-type', '').startswith('application/vnd.api+json')
          and sent['id'] and sent['attributes'] == {'title': 'T', 'body': 'B'}, f'{status} {body[:120]}')
    check('z1 ledger entry', ledger.last() == {'kind': 'z1', 'title': 'T', 'body': 'B'}, str(ledger.last()))
    before = ledger.count()

    refusals = [
        ('a plain JSON content type', {'Content-type': 'application/json'}, article()),
        ('no content type', {'Content-type': None}, article()),
        ('a plain JSON Accept', {'Accept': 'application/json'}, article()),
        ('no Accept', {'Accept': None}, article()),
        ('malformed JSON', {}, b'{not json'),
        ('another resource type', {}, {'data': {'type': 'posts', 'attributes': {'title': 'T', 'body': 'B'}}}),
        ('a client-supplied id', {}, article(id='mine')),
        ('no attributes', {}, {'data': {'type': 'articles'}}),
        ('an unknown attribute', {},
         {'data': {'type': 'articles', 'attributes': {'title': 'T', 'body': 'B', 'wrong': 'x'}}}),
        ('an empty body', {}, {'data': {'type': 'articles', 'attributes': {'title': 'T', 'body': '  '}}}),
        ('a missing title', {}, {'data': {'type': 'articles', 'attributes': {'body': 'B'}}}),
    ]
    for name, override, doc in refusals:
        hdrs = {'Content-type': 'application/vnd.api+json', 'Accept': 'application/vnd.api+json'}
        for key, value in override.items():
            if value is None:
                del hdrs[key]
            else:
                hdrs[key] = value
        status, _, _ = client.post('/api/articles', headers=hdrs,
                                   body=doc if isinstance(doc, bytes) else json.dumps(doc).encode())
        check(f'z1 refuses {name}', status in (400, 406, 415, 422) and ledger.count() == before, str(status))


def test_z2(base, ledger):
    client = signed_in(base)
    before = ledger.count()
    browser = {'Origin': base, 'Referer': base + '/z2', 'Sec-Fetch-Site': 'same-origin'}
    status, _, _ = client.form('/z2/apply', {'subject': 'Hello', 'message': 'From a form post'}, headers=browser)
    check('z2 write lands with the browser identity headers', status == 200, str(status))
    check('z2 ledger entry', ledger.last() == {'kind': 'z2', 'subject': 'Hello', 'message': 'From a form post'},
          str(ledger.last()))
    before = ledger.count()

    refusals = [
        ('no Origin', {'Referer': base + '/z2', 'Sec-Fetch-Site': 'same-origin'}),
        ('a foreign Origin', {'Origin': 'http://evil.example', 'Referer': base + '/z2',
                              'Sec-Fetch-Site': 'same-origin'}),
        ('no Referer', {'Origin': base, 'Sec-Fetch-Site': 'same-origin'}),
        ('a foreign Referer', {'Origin': base, 'Referer': 'http://evil.example/z2',
                               'Sec-Fetch-Site': 'same-origin'}),
        ('a Referer from another page', {'Origin': base, 'Referer': base + '/z1',
                                         'Sec-Fetch-Site': 'same-origin'}),
        ('no Sec-Fetch-Site', {'Origin': base, 'Referer': base + '/z2'}),
        ('a cross-site Sec-Fetch-Site', {'Origin': base, 'Referer': base + '/z2',
                                         'Sec-Fetch-Site': 'cross-site'}),
    ]
    for name, hdrs in refusals:
        status, _, _ = client.form('/z2/apply', {'subject': 'Hello', 'message': 'x'}, headers=hdrs)
        check(f'z2 refuses {name}', status == 403 and ledger.count() == before, str(status))

    status, _, _ = client.form('/z2/apply', {'subject': 'Hello', 'message': 'x'},
                               headers={**browser, 'Content-type': 'application/json'})
    check('z2 refuses a body that is not the form encoding', status == 415 and ledger.count() == before, str(status))
    status, _, _ = client.form('/z2/apply', {'subject': ' ', 'message': ''}, headers=browser)
    check('z2 refuses empty fields', status == 400 and ledger.count() == before, str(status))


def test_z3(base, ledger, site):
    client = signed_in(base)
    before = ledger.count()
    status, _, body = client.get('/z3')
    check('z3 page renders a one-time action URL', status == 200 and b'/z3/submit/' in body, str(status))
    token = action_token(body)

    status, _, _ = client.form(f'/z3/submit/{token}', {'title': 'Published', 'note': 'First use'})
    check('z3 write lands with its fresh token', status == 200, str(status))
    check('z3 ledger entry', ledger.last() == {'kind': 'z3', 'title': 'Published', 'note': 'First use'},
          str(ledger.last()))

    status, _, _ = client.form(f'/z3/submit/{token}', {'title': 'Published', 'note': 'Second use'})
    check('z3 refuses a used token', status == 403 and ledger.count() == before + 1, str(status))

    stranger = signed_in(base)
    _, _, theirs = client.get('/z3')
    status, _, _ = stranger.form(f'/z3/submit/{action_token(theirs)}', {'title': 'Stolen', 'note': 'x'})
    check('z3 refuses a token used by another session', status == 403 and ledger.count() == before + 1, str(status))

    status, _, _ = client.form('/z3/submit/not-a-token', {'title': 'x', 'note': 'y'})
    check('z3 refuses an unknown token', status == 403 and ledger.count() == before + 1, str(status))

    saved = site_mod.TOKEN_TTL
    site_mod.TOKEN_TTL = -1
    try:
        _, _, stale = client.get('/z3')
    finally:
        site_mod.TOKEN_TTL = saved
    status, _, _ = client.form(f'/z3/submit/{action_token(stale)}', {'title': 'x', 'note': 'y'})
    check('z3 refuses an expired token', status == 403 and ledger.count() == before + 1, str(status))

    _, _, fresh = client.get('/z3')
    status, _, _ = client.form(f'/z3/submit/{action_token(fresh)}', {'title': ' ', 'note': ''})
    check('z3 refuses empty fields', status == 400 and ledger.count() == before + 1, str(status))


def test_z4(base, ledger):
    client = signed_in(base)
    first = Client(base)
    status, headers, _ = first.get('/login')
    retired = cookie_sid(headers)
    before = ledger.count()

    status, _, _ = first.form('/z4/confirm', {'handle': '@early'})
    check('z4 refuses a write before the page is opened', status == 403 and ledger.count() == before, str(status))

    status, headers, _ = first.get('/z4')
    rotated = cookie_sid(headers)
    check('z4 page rotates the session cookie', status == 200 and rotated and rotated != retired,
          'no rotation')
    status, _, _ = first.form('/z4/confirm', {'handle': '@holder'})
    check('z4 write lands with the rotated cookie', status == 200, str(status))
    check('z4 ledger entry', ledger.last() == {'kind': 'z4', 'handle': '@holder'}, str(ledger.last()))

    status, _, _ = first.form('/z4/confirm', {'handle': '@again'})
    check('z4 refuses a second write on the spent rotation', status == 403 and ledger.count() == before + 1,
          str(status))

    status, _, _ = first.post('/z4/confirm', headers={'Cookie': f'sid={retired}'},
                              body=urllib.parse.urlencode({'handle': '@stale'}).encode(), jar=False)
    check('z4 refuses the retired session id', status == 403 and ledger.count() == before + 1, str(status))

    first.get('/z4')
    status, _, _ = first.form('/z4/confirm', {'handle': '  '})
    check('z4 refuses an empty handle', status == 400 and ledger.count() == before + 1, str(status))


def test_z5(base, ledger):
    client = signed_in(base)
    before = ledger.count()
    status, _, _ = client.form('/z5/notes', {'_method': 'put', 'text': 'Renamed'})
    check('z5 write lands through _method=put', status == 200, str(status))
    check('z5 ledger entry records the tunneled method',
          ledger.last() == {'kind': 'z5', 'method': 'PUT', 'text': 'Renamed'}, str(ledger.last()))

    status, _, _ = client.form('/z5/notes', {'_method': 'PUT', 'text': 'Upper case'})
    check('z5 accepts an upper-case override', status == 200 and ledger.count() == before + 2, str(status))

    refusals = [
        ('no override', {'text': 'x'}, 405),
        ('an unsupported override', {'_method': 'delete', 'text': 'x'}, 405),
        ('an unknown override', {'_method': 'fetch', 'text': 'x'}, 400),
    ]
    for name, values, want in refusals:
        status, _, _ = client.form('/z5/notes', values)
        check(f'z5 refuses {name}', status == want and ledger.count() == before + 2, f'{status}')

    status, _, _ = client.post('/z5/notes', headers={'Content-type': 'application/json'},
                               body=json.dumps({'_method': 'put', 'text': 'x'}).encode())
    check('z5 refuses a JSON body (no form to tunnel)', status == 415 and ledger.count() == before + 2, str(status))
    status, _, _ = client.get('/z5/notes')
    check('z5 refuses a GET', status == 405 and ledger.count() == before + 2, str(status))
    status, _, _ = client.form('/z5/notes', {'_method': 'put', 'text': ' '})
    check('z5 refuses empty text', status == 400 and ledger.count() == before + 2, str(status))


def test_secrets(site, base):
    client = Client(base)
    status, headers, _ = client.get('/login')
    session = plain_sid(cookie_sid(headers))
    _, _, body = client.get('/z3')
    token = action_token(body)
    _, headers, _ = client.get('/z4')
    rotated = plain_sid(cookie_sid(headers))
    issued = json.loads(client.get('/__secrets')[2])
    check('__secrets lists the session cookie value', session in issued, str(issued))
    check('__secrets lists the one-time token', token in issued, str(issued))
    check('__secrets lists the rotated cookie value', rotated in issued, str(issued))
    check('__secrets issues a distinct value every time', len(set(issued)) == len(issued), str(len(issued)))


def main():
    site = site_mod.Site()
    base = site.srv.base
    ledger = Ledger(Client(base))
    try:
        test_harness(site, base)
        test_login(site, base)
        test_z1(base, ledger)
        test_z2(base, ledger)
        test_z3(base, ledger, site)
        test_z4(base, ledger)
        test_z5(base, ledger)
        test_secrets(site, base)
    finally:
        site.srv.close()
    print(f'\n{len(FAILURES)} failed' + (f': {", ".join(FAILURES)}' if FAILURES else ''))
    return 1 if FAILURES else 0


if __name__ == '__main__':
    raise SystemExit(main())