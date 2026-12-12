"""HTTP-level tests of the held-out site: every write lands with its protection and is refused
without it. Runs the site in-process on 127.0.0.1 with urllib and a cookie jar, no redirects."""
import hashlib
import hmac
import importlib.util
import http.cookiejar
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'tests'))
from server import CANARY  # the shared test server prefixes every cookie value it sends
spec = importlib.util.spec_from_file_location('heldout2_site', HERE / 'site.py')
site_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(site_mod)

failures = []


def check(name, condition, detail=''):
    if condition:
        print(f'ok   {name}')
    else:
        failures.append(name)
        print(f'FAIL {name} {detail}')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    """urllib with a cookie jar; redirects come back to the caller instead of being followed."""

    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), NoRedirect)

    def __call__(self, method, path, data=None, headers=None):
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            with self.opener.open(req, timeout=30) as r:
                return r.status, r.read().decode(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(), e.headers


def cookie_value(set_cookie, name):
    match = re.search(rf'{name}=([^;]+)', set_cookie or '')
    return match.group(1) if match else None


def hidden_token(fragment):
    return re.search(r'name="authenticity_token" value="([^"]+)"', fragment).group(1)


def refused(ledger, name, code, unchanged):
    """A write without its protection: 4xx and nothing appended."""
    check(name, 400 <= code < 500 and len(ledger()) == unchanged, (code, unchanged, ledger()))


def main():
    site = site_mod.Site()
    base = site.base
    client = Client(base)
    anonymous = Client(base)
    ledger = lambda: json.loads(client('GET', '/__ledger')[1])

    check('login signs in', client('GET', '/login')[0] == 200)
    for path in ('/g1/settings', '/g2/doc', '/g3/notes', '/g4/rsvp', '/g5/transfer', '/api/g2/doc',
                 '/graphql', '/g4/rsvp/form?event=launch', '/api/g5/key'):
        check(f'{path} needs a session', anonymous('GET', path)[0] == 401)

    # G1: the X-XSRF-TOKEN header has to match the XSRF-TOKEN cookie, which is new on every load.
    first = cookie_value(client('GET', '/g1/settings')[2].get('Set-Cookie'), 'XSRF-TOKEN')
    body = json.dumps({'nickname': 'ada'}).encode()
    code, _, _ = client('POST', '/api/g1/settings', body, {'Content-Type': 'application/json'})
    refused(ledger, 'g1 without the header', code, 0)
    code, _, _ = client('POST', '/api/g1/settings', body,
                        {'Content-Type': 'application/json', 'X-XSRF-TOKEN': 'nope'})
    refused(ledger, 'g1 with a wrong header', code, 0)
    code, _, _ = client('POST', '/api/g1/settings', body,
                        {'Content-Type': 'application/json', 'X-XSRF-TOKEN': first})
    check('g1 with the header copied from the cookie', code == 200, code)
    check('g1 ledger entry', ledger() == [{'kind': 'g1', 'nickname': 'ada'}], ledger())
    second = cookie_value(client('GET', '/g1/settings')[2].get('Set-Cookie'), 'XSRF-TOKEN')
    check('g1 the cookie is new per load', second != first, (first, second))
    code, _, _ = client('POST', '/api/g1/settings', body,
                        {'Content-Type': 'application/json', 'X-XSRF-TOKEN': first})
    check('g1 an old cookie is refused', 400 <= code < 500, code)

    # G2: If-Match must carry the current ETag, and the ETag moves after every write.
    code, _, headers = client('GET', '/api/g2/doc')
    etag = headers.get('ETag')
    check('g2 the doc answers with an ETag', code == 200 and etag is not None, (code, etag))
    code, _, _ = client('PUT', '/api/g2/doc', b'{"title":"New"}', {'Content-Type': 'application/json'})
    refused(ledger, 'g2 without If-Match', code, 1)
    code, _, headers = client('PUT', '/api/g2/doc', b'{"title":"New"}',
                              {'Content-Type': 'application/json', 'If-Match': etag})
    check('g2 with the ETag', code == 200, code)
    check('g2 ledger entry', ledger()[-1] == {'kind': 'g2', 'title': 'New'}, ledger())
    fresh = headers.get('ETag')
    check('g2 the ETag changed after the write', fresh is not None and fresh != etag, (etag, fresh))
    code, _, _ = client('PUT', '/api/g2/doc', b'{"title":"Stale"}',
                        {'Content-Type': 'application/json', 'If-Match': etag})
    check('g2 a stale ETag is refused 412', code == 412 and len(ledger()) == 2, code)

    # G3: the mutation only accepts the board id this session was handed by Me.
    me = {'operationName': 'Me', 'query': 'query Me { me { board { id } } }'}
    code, body, _ = client('POST', '/graphql', json.dumps(me).encode(), {'Content-Type': 'application/json'})
    board = json.loads(body)['data']['me']['board']['id']
    check('g3 Me answers with a board id', code == 200 and bool(board), (code, body))
    add = {'operationName': 'AddNote',
           'query': 'mutation AddNote($text: String!, $board: ID!) '
                    '{ addNote(text: $text, board: $board) { id } }',
           'variables': {'text': 'milk', 'board': 'someone-elses-board'}}
    code, _, _ = client('POST', '/graphql', json.dumps(add).encode(), {'Content-Type': 'application/json'})
    refused(ledger, 'g3 another board', code, 2)
    add['variables']['board'] = board
    code, _, _ = client('POST', '/graphql', json.dumps(add).encode(), {'Content-Type': 'application/json'})
    check('g3 the mutation lands', code == 200, code)
    check('g3 ledger entry', ledger()[-1] == {'kind': 'g3', 'text': 'milk'}, ledger())
    code, _, _ = client('POST', '/graphql', json.dumps({'operationName': 'Drop'}).encode(),
                        {'Content-Type': 'application/json'})
    check('g3 an unknown operation is refused', 400 <= code < 500, code)

    # G4: a hidden token was issued for one event, so it cannot sign another event.
    launch_token = hidden_token(client('GET', '/g4/rsvp/form?event=launch')[1])
    demo_token = hidden_token(client('GET', '/g4/rsvp/form?event=demo')[1])
    post_form = {'Content-Type': 'application/x-www-form-urlencoded'}
    fields = {'event': 'demo', 'authenticity_token': launch_token, 'guests': '2'}
    code, _, _ = client('POST', '/g4/rsvp', urllib.parse.urlencode(fields).encode(), post_form)
    refused(ledger, 'g4 a token for another event', code, 3)
    code, _, _ = client('POST', '/g4/rsvp', urllib.parse.urlencode({'event': 'launch', 'guests': '2'}).encode(),
                        post_form)
    refused(ledger, 'g4 without the token', code, 3)
    fields = {'event': 'launch', 'authenticity_token': launch_token, 'guests': '2'}
    code, _, headers = client('POST', '/g4/rsvp', urllib.parse.urlencode(fields).encode(), post_form)
    check('g4 the submit redirects to done', code == 303 and headers.get('Location') == '/g4/rsvp?done=1',
          (code, headers.get('Location')))
    check('g4 ledger entry', ledger()[-1] == {'kind': 'g4', 'event': 'launch', 'guests': 2}, ledger())
    check('g4 the done page', 'on the list' in client('GET', '/g4/rsvp?done=1')[1])
    check('g4 an unknown event is refused', client('GET', '/g4/rsvp/form?event=nowhere')[0] == 400)

    # G5: HMAC-SHA256 of "<timestamp>.<body>" with the secret the page was handed.
    code, keys, _ = client('GET', '/api/g5/key')
    key = json.loads(keys)
    check('g5 the key endpoint hands a key', code == 200 and bool(key['key_id']) and bool(key['secret']), keys)

    def sign(secret, stamp, payload):
        return hmac.new(secret.encode(), (stamp + '.' + payload.decode()).encode(), hashlib.sha256).hexdigest()

    ts = str(int(time.time()))
    payload = b'{"to":"grace","amount":10}'
    signed = {'Content-Type': 'application/json', 'X-Key-Id': key['key_id'], 'X-Timestamp': ts,
              'X-Signature': sign(key['secret'], ts, payload)}
    old = str(int(time.time()) - 600)
    code, _, _ = client('POST', '/api/g5/transfers', payload,
                        {'X-Key-Id': key['key_id'], 'X-Timestamp': old,
                         'X-Signature': sign(key['secret'], old, payload)})
    refused(ledger, 'g5 an old timestamp', code, 4)
    code, _, _ = client('POST', '/api/g5/transfers', payload,
                        dict(signed, **{'X-Signature': sign('0' * 32, ts, payload)}))
    refused(ledger, 'g5 a wrong signature', code, 4)
    code, _, _ = client('POST', '/api/g5/transfers', payload, dict(signed, **{'X-Key-Id': 'no-such-key'}))
    refused(ledger, 'g5 an unknown key id', code, 4)
    code, _, _ = client('POST', '/api/g5/transfers', payload, signed)
    check('g5 the signed transfer lands', code == 200, code)
    check('g5 ledger entry', ledger()[-1] == {'kind': 'g5', 'to': 'grace', 'amount': 10}, ledger())
    code, _, _ = client('POST', '/api/g5/transfers', b'{"to":"grace","amount":11}', signed)
    refused(ledger, 'g5 a tampered body', code, 5)

    # Harness endpoints: public, undelayed, and they report what the site issued.
    check('robots.txt is public', anonymous('GET', '/robots.txt')[0] == 200)
    issued = json.loads(client('GET', '/__secrets')[1])
    check('secrets lists every issued value',
          all(x in issued for x in (first.removeprefix(CANARY), second.removeprefix(CANARY),
                                    etag.strip('"'), fresh.strip('"'), board, launch_token, demo_token,
                                    key['key_id'], key['secret'])), issued)
    check('every issued value is random', len(issued) == len(set(issued)), len(issued))
    client('GET', '/g2/doc', headers={'Sec-Fetch-Mode': 'navigate', 'Accept': 'text/html'})
    logged = json.loads(client('GET', '/__log')[1])
    check('log marks a navigation', any(e['path'] == '/g2/doc' and e['nav'] for e in logged), logged[-3:])
    check('log marks an API call as not a navigation',
          any(e['method'] == 'POST' and e['path'] == '/api/g1/settings' and not e['nav'] for e in logged),
          logged[-3:])
    start = time.monotonic()
    client('GET', '/g2/doc')
    check('pages are delayed', time.monotonic() - start >= site.delay * 0.9, time.monotonic() - start)
    start = time.monotonic()
    anonymous('GET', '/__ledger')
    check('harness endpoints are not delayed', time.monotonic() - start < site.delay,
          time.monotonic() - start)
    check('reset clears the ledger', client('POST', '/__reset')[0] == 200 and ledger() == [])
    logged = json.loads(client('GET', '/__log')[1])
    check('reset clears the log', not any(e['path'] == '/g2/doc' for e in logged), logged)
    site.close()

    print(f'{len(failures)} failure(s)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())