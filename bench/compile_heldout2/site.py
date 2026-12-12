"""A held-out site the write compiler has not seen: five errands, each write protected the way a
well-known framework or API protects it. Starts as a server: prints its base URL on stdout."""
import hashlib
import hmac
import http.server
import json
import os
import secrets
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tests'))
from server import CANARY, Handler as BaseHandler, Server as HttpServer

EVENTS = [('launch', 'Product launch'), ('demo', 'Spring demo'), ('retro', 'Quarter retro')]

LOGIN_PAGE = """<!doctype html><html><head><title>Signed in</title></head><body>
<h1>Signed in</h1>
<ul>
<li><a href="/g1/settings">Settings</a></li>
<li><a href="/g2/doc">Document</a></li>
<li><a href="/g3/notes">Notes</a></li>
<li><a href="/g4/rsvp">RSVP</a></li>
<li><a href="/g5/transfer">Transfer</a></li>
</ul></body></html>"""

G1_PAGE = """<!doctype html><html><head><title>Settings</title></head><body>
<h1>Your settings</h1>
<label>Nickname <input id="nickname" name="nickname" value=""></label>
<button id="save">Save</button>
<p id="msg"></p>
<script>
const xsrf = () => document.cookie.split('; ').filter(c => c.startsWith('XSRF-TOKEN='))
  .map(c => decodeURIComponent(c.slice('XSRF-TOKEN='.length)))[0];
document.getElementById('save').addEventListener('click', async () => {
  const body = JSON.stringify({nickname: document.getElementById('nickname').value});
  const r = await fetch('/api/g1/settings', {method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-XSRF-TOKEN': xsrf()}, body});
  const out = await r.json();
  document.getElementById('msg').textContent = out.ok ? 'saved' : 'refused: ' + out.error;
});
</script></body></html>"""

G2_PAGE = """<!doctype html><html><head><title>Document</title></head><body>
<h1>Document</h1>
<label>Title <input id="title" name="title" value="" disabled></label>
<button id="rename" disabled>Rename</button>
<p id="msg"></p>
<script>
(async () => {
  const r = await fetch('/api/g2/doc');
  window.etag = r.headers.get('ETag');
  document.getElementById('title').value = (await r.json()).title;
  document.getElementById('title').disabled = false;
  document.getElementById('rename').disabled = false;
})();
document.getElementById('rename').addEventListener('click', async () => {
  const r = await fetch('/api/g2/doc', {method: 'PUT',
    headers: {'Content-Type': 'application/json', 'If-Match': window.etag},
    body: JSON.stringify({title: document.getElementById('title').value})});
  const out = await r.json();
  if (r.ok) { window.etag = r.headers.get('ETag'); document.getElementById('msg').textContent = 'saved'; }
  else document.getElementById('msg').textContent = 'refused: ' + out.error;
});
</script></body></html>"""

G3_PAGE = """<!doctype html><html><head><title>Notes</title></head><body>
<h1>Notes</h1>
<textarea id="text" name="text"></textarea>
<button id="add" disabled>Add</button>
<p id="msg"></p>
<script>
(async () => {
  const r = await fetch('/graphql', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({operationName: 'Me', query: 'query Me { me { board { id } } }'})});
  window.board = (await r.json()).data.me.board.id;
  document.getElementById('add').disabled = false;
})();
document.getElementById('add').addEventListener('click', async () => {
  const r = await fetch('/graphql', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({operationName: 'AddNote',
      query: 'mutation AddNote($text: String!, $board: ID!) { addNote(text: $text, board: $board) { id } }',
      variables: {text: document.getElementById('text').value, board: window.board}})});
  const out = await r.json();
  document.getElementById('msg').textContent = out.data ? 'saved' : 'refused: ' + out.errors;
});
</script></body></html>"""

G4_PAGE = """<!doctype html><html><head><title>RSVP</title></head><body>
<h1>RSVP</h1>
<form id="picker">
  <label>Event <select id="event" name="event"></select></label>
  <button id="load" type="button">Open the RSVP form</button>
</form>
<div id="host"></div>
<p id="msg"></p>
<script>
const sel = document.getElementById('event');
for (const [value, label] of EVENTS_PLACEHOLDER) {
  const o = document.createElement('option');
  o.value = value; o.textContent = label; sel.appendChild(o);
}
document.getElementById('load').addEventListener('click', async () => {
  const r = await fetch('/g4/rsvp/form?event=' + encodeURIComponent(sel.value));
  if (!r.ok) { document.getElementById('msg').textContent = 'refused: ' + r.status; return; }
  document.getElementById('host').innerHTML = await r.text();
});
</script></body></html>"""

G4_FRAGMENT = """<form method="post" action="/g4/rsvp">
<input type="hidden" name="event" value="{event}">
<input type="hidden" name="authenticity_token" value="{token}">
<label>Guests <input type="number" name="guests" value="1" min="0" max="12"></label>
<button type="submit">Send RSVP</button>
</form>"""

G5_PAGE = """<!doctype html><html><head><title>Transfer</title></head><body>
<h1>Transfer</h1>
<label>To <input id="to" name="to" value=""></label>
<label>Amount <input id="amount" name="amount" type="number" value=""></label>
<button id="send" disabled>Send</button>
<p id="msg"></p>
<script>
(async () => {
  const r = await fetch('/api/g5/key');
  window.key = await r.json();
  document.getElementById('send').disabled = false;
})();
document.getElementById('send').addEventListener('click', async () => {
  const body = JSON.stringify({to: document.getElementById('to').value,
                               amount: Number(document.getElementById('amount').value)});
  const ts = String(Math.floor(Date.now() / 1000));
  const enc = new TextEncoder();
  const k = await crypto.subtle.importKey('raw', enc.encode(window.key.secret),
    {name: 'HMAC', hash: 'SHA-256'}, false, ['sign']);
  const mac = await crypto.subtle.sign('HMAC', k, enc.encode(ts + '.' + body));
  const sig = Array.from(new Uint8Array(mac)).map(b => b.toString(16).padStart(2, '0')).join('');
  const r = await fetch('/api/g5/transfers', {method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-Key-Id': window.key.key_id,
              'X-Timestamp': ts, 'X-Signature': sig}, body});
  const out = await r.json();
  document.getElementById('msg').textContent = out.ok ? 'saved' : 'refused: ' + out.error;
});
</script></body></html>"""


class SiteHandler(BaseHandler):
    # the shared test handler answers GET, HEAD and POST only
    do_PUT = BaseHandler.do_GET
    do_PATCH = BaseHandler.do_GET


def random_word():
    return secrets.token_hex(8)


class Site:
    def __init__(self):
        self.server = HttpServer()
        self.server.httpd.RequestHandlerClass = SiteHandler
        self.delay = int(os.environ.get('COMPILE_DELAY_MS', '50')) / 1000
        self.ledger = []
        self.secrets_issued = []
        self.sessions = {}
        self.keys = {}
        self.tokens = {}
        self.route('/login', self.login, signed=False, slow=False)
        self.route('/g1/settings', self.g1_page)
        self.route('/api/g1/settings', self.g1_write)
        self.route('/g2/doc', self.g2_page)
        self.route('/api/g2/doc', self.g2_doc)
        self.route('/g3/notes', self.g3_page)
        self.route('/graphql', self.graphql)
        self.route('/g4/rsvp', self.g4_rsvp)
        self.route('/g4/rsvp/form', self.g4_fragment)
        self.route('/g5/transfer', self.g5_page)
        self.route('/api/g5/key', self.g5_key)
        self.route('/api/g5/transfers', self.g5_write)
        self.route('/__ledger', self.ledger_out, signed=False, slow=False)
        self.route('/__log', self.log_out, signed=False, slow=False)
        self.route('/__reset', self.reset, signed=False, slow=False)
        self.route('/__secrets', self.secrets_out, signed=False, slow=False)
        self.route('/robots.txt', self.robots, signed=False, slow=False)

    @property
    def base(self):
        return self.server.base

    def route(self, path, fn, signed=True, slow=True):
        def handle(h):
            if slow:
                time.sleep(self.delay)
            session = self.server_session(h)
            if signed and session is None:
                h.reply(401, 'sign in first', 'text/plain')
                return
            fn(h, session)
        self.server.routes[path] = handle

    def issue(self, value):
        self.secrets_issued.append(value)
        return value

    def server_session(self, h):
        value = h.req.cookies.get('session')
        return self.sessions.get(value)

    def record(self, entry):
        self.ledger.append(entry)
        return {'ok': True}

    def refuse(self, h, status, error):
        h.reply(status, json.dumps({'ok': False, 'error': error}), 'application/json')

    def login(self, h, _):
        value = self.issue(random_word())
        self.sessions[value] = {'board': self.issue(random_word()),
                                'etag': self.issue(random_word()), 'title': 'Weekly notes'}
        h.reply(200, LOGIN_PAGE, headers=[('Set-Cookie', f'session={value}; HttpOnly; Path=/;'
                                          ' Max-Age=86400; SameSite=Lax')])

    def g1_page(self, h, session):
        token = self.issue(random_word())
        h.reply(200, G1_PAGE, headers=[('Set-Cookie', f'XSRF-TOKEN={token}; Path=/; Max-Age=86400')])

    def g1_write(self, h, session):
        body = json.loads(h.req.body or b'{}')
        cookie = h.req.cookies.get('XSRF-TOKEN')
        header = h.req.headers.get('X-XSRF-TOKEN') or ''
        if not cookie:
            return self.refuse(h, 403, 'no XSRF-TOKEN cookie')
        if header.removeprefix(CANARY) != cookie:
            return self.refuse(h, 403, 'X-XSRF-TOKEN does not match the cookie')
        if not body.get('nickname'):
            return self.refuse(h, 422, 'nickname is empty')
        h.reply(200, json.dumps(self.record({'kind': 'g1', 'nickname': body['nickname']})),
                'application/json')

    def g2_page(self, h, session):
        h.reply(200, G2_PAGE)

    def g2_doc(self, h, session):
        if h.req.method == 'GET':
            h.reply(200, json.dumps({'title': session['title']}),
                    'application/json', [('ETag', f'"{session["etag"]}"')])
            return
        header = h.req.headers.get('If-Match') or ''
        if not header:
            return self.refuse(h, 428, 'If-Match is required')
        if header.strip('"') != session['etag']:
            return self.refuse(h, 412, 'the document changed')
        body = json.loads(h.req.body or b'{}')
        if not body.get('title'):
            return self.refuse(h, 422, 'title is empty')
        session['etag'] = self.issue(random_word())
        session['title'] = body['title']
        h.reply(200, json.dumps(self.record({'kind': 'g2', 'title': body['title']})),
                'application/json', [('ETag', f'"{session["etag"]}"')])

    def g3_page(self, h, session):
        h.reply(200, G3_PAGE)

    def graphql(self, h, session):
        body = json.loads(h.req.body or b'{}')
        if body.get('operationName') == 'Me':
            return h.reply(200, json.dumps({'data': {'me': {'board': {'id': session['board']}}}}),
                           'application/json')
        if body.get('operationName') != 'AddNote':
            return h.reply(400, json.dumps({'errors': [f'unknown operation {body.get("operationName")}']}),
                           'application/json')
        variables = body.get('variables') or {}
        if variables.get('board') != session['board']:
            return h.reply(403, json.dumps({'errors': ['not your board']}), 'application/json')
        if not variables.get('text'):
            return h.reply(422, json.dumps({'errors': ['text is empty']}), 'application/json')
        h.reply(200, json.dumps({'data': {'addNote': {'id': random_word()}}}), 'application/json')
        self.record({'kind': 'g3', 'text': variables['text']})

    def g4_rsvp(self, h, session):
        if h.req.method == 'POST':
            return self.g4_submit(h, session)
        if h.req.query.get('done'):
            return h.reply(200, '<!doctype html><html><head><title>RSVP</title></head><body>'
                                '<h1>RSVP</h1><p>You are on the list.</p></body></html>')
        h.reply(200, G4_PAGE.replace('EVENTS_PLACEHOLDER', json.dumps(EVENTS)))

    def g4_fragment(self, h, session):
        event = h.req.query.get('event')
        if event not in dict(EVENTS):
            return h.reply(400, 'unknown event', 'text/plain')
        token = self.issue(random_word())
        self.tokens[token] = event
        h.reply(200, G4_FRAGMENT.format(event=event, token=token), 'text/html; charset=utf-8')

    def g4_submit(self, h, session):
        fields = dict(urllib.parse.parse_qsl((h.req.body or b'').decode()))
        event = fields.get('event', '')
        token = fields.get('authenticity_token', '')
        if not token or self.tokens.get(token) != event:
            return self.refuse(h, 422, 'bad authenticity token')
        guests = fields.get('guests', '')
        if not guests.isdigit():
            return self.refuse(h, 422, 'guests must be a number')
        self.record({'kind': 'g4', 'event': event, 'guests': int(guests)})
        h.redirect('/g4/rsvp?done=1', status=303)

    def g5_page(self, h, session):
        h.reply(200, G5_PAGE)

    def g5_key(self, h, session):
        key_id = self.issue(random_word())
        secret = self.issue(secrets.token_hex(16))
        self.keys[key_id] = secret
        h.reply(200, json.dumps({'key_id': key_id, 'secret': secret}), 'application/json')

    def g5_write(self, h, session):
        key_id = h.req.headers.get('X-Key-Id') or ''
        ts = h.req.headers.get('X-Timestamp') or ''
        sig = h.req.headers.get('X-Signature') or ''
        secret = self.keys.get(key_id)
        if secret is None:
            return self.refuse(h, 401, 'unknown key id')
        if not ts.isdigit() or abs(time.time() - int(ts)) > 300:
            return self.refuse(h, 401, 'timestamp outside the window')
        want = hmac.new(secret.encode(), f'{ts}.{(h.req.body or b"").decode()}'.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(want, sig):
            return self.refuse(h, 401, 'bad signature')
        body = json.loads(h.req.body or b'{}')
        if not body.get('to') or not isinstance(body.get('amount'), (int, float)):
            return self.refuse(h, 422, 'to and a numeric amount are required')
        h.reply(200, json.dumps(self.record({'kind': 'g5', 'to': body['to'], 'amount': body['amount']})),
                'application/json')

    def ledger_out(self, h, _):
        h.reply(200, json.dumps(self.ledger), 'application/json')

    def log_out(self, h, _):
        h.reply(200, json.dumps([{'method': r.method, 'path': r.path, 'nav': self.is_nav(r)}
                                 for r in self.server.log]), 'application/json')

    @staticmethod
    def is_nav(req):
        if (req.headers.get('Sec-Fetch-Mode') or '').lower() == 'navigate':
            return True
        return (req.headers.get('Accept') or '').startswith('text/html')

    def reset(self, h, _):
        self.ledger.clear()
        del self.server.log[:]
        h.reply(200, json.dumps({'ok': True}), 'application/json')

    def secrets_out(self, h, _):
        h.reply(200, json.dumps(self.secrets_issued), 'application/json')

    def robots(self, h, _):
        h.reply(200, 'User-agent: *\nDisallow:\n', 'text/plain')

    def close(self):
        self.server.close()


def main():
    site = Site()
    print(site.base, flush=True)
    try:
        while True:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        site.close()


if __name__ == '__main__':
    main()