"""The held-out write site: five errands, each protected or shaped the way a real framework does.

z1  JSON:API (jsonapi.org, as Ember Data, django-json-api and jsonapi-resources send it): the
    write is a POST whose Content-Type and Accept are pinned to application/vnd.api+json, the body
    is a {"data": {"type", "attributes"}} document and the server assigns the id.
z2  Origin, Referer and Sec-Fetch-Site verification with no token anywhere: the fallback Django's
    CSRF middleware and Rails' protect_from_forgery use, and what WAFs gate on. The page is a plain
    form post; the browser supplies the headers, so a replaying client has to supply them too.
z3  A one-time, session-bound action URL: the secret sits in the URL path (Django's Signer, S3
    style presigned URLs), is bound to the session that rendered it, expires and is consumed.
z4  Session-id rotation on a privileged write (the OWASP session-fixation defence; PHP's
    session_regenerate_id and Rails' reset_session): opening the page rotates the HttpOnly session
    cookie and retires the old id, so the write only lands with the fresh cookie.
z5  Rack::MethodOverride (Rails, the WordPress REST API and Google APIs use it): the browser posts
    a urlencoded form carrying _method=put and the server tunnels it to PUT; anything else is refused.
"""
import json
import os
import re
import secrets
import sys
import threading
import time
from urllib.parse import parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'tests'))

import server as srv

DELAY_MS = float(os.environ.get('COMPILE_DELAY_MS', '50'))
TOKEN_TTL = 600
HARNESS = ('/__ledger', '/__log', '/__reset', '/__secrets', '/robots.txt')
OVERRIDE_METHODS = ('GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS', 'HEAD')

LINKS = (('/z1', 'z1 article'), ('/z2', 'z2 note'), ('/z3', 'z3 publish'),
         ('/z4', 'z4 handle change'), ('/z5', 'z5 rename'))


class Routes(dict):
    """The Server looks a path up with routes.get(); patterns keep the token-bearing path working."""
    def __init__(self):
        super().__init__()
        self.patterns = []

    def pattern(self, rx, fn):
        self.patterns.append((re.compile(rx), fn))

    def get(self, path, default=None):
        hit = super().get(path)
        if hit is not None:
            return hit
        for rx, fn in self.patterns:
            if rx.match(path):
                return fn
        return default


def shell(title, body):
    return ('<!doctype html><html lang=en><head><meta charset=utf-8><title>' + title +
            '</title></head><body>' + body + '</body></html>')


def nav_of(req):
    mode = (req.headers.get('Sec-Fetch-Mode') or '').lower()
    accept = (req.headers.get('Accept') or '').lower()
    return mode == 'navigate' or accept.startswith('text/html')


class Site:
    def __init__(self):
        self.srv = srv.Server()
        self.routes = Routes()
        self.srv.routes = self.routes
        self.lock = threading.Lock()
        self.sessions = {}
        self.retired = set()
        self.forms = {}
        self.secrets = []
        self.ledger = []
        self.add('/login', self.login)
        self.add('/z1', self.z1_page)
        self.add('/api/articles', self.z1_create)
        self.add('/z2', self.z2_page)
        self.add('/z2/apply', self.z2_apply)
        self.add('/z3', self.z3_page)
        self.routes.pattern(r'/z3/submit/[^/]+', self.slow(self.z3_submit))
        self.add('/z4', self.z4_page)
        self.add('/z4/confirm', self.z4_confirm)
        self.add('/z5', self.z5_page)
        self.add('/z5/notes', self.z5_notes)
        self.add('/__ledger', self.ledger_of)
        self.add('/__log', self.log_of)
        self.add('/__reset', self.reset)
        self.add('/__secrets', self.secrets_of)
        self.add('/robots.txt', self.robots)

    def add(self, path, fn):
        self.routes[path] = self.slow(fn)

    def slow(self, fn):
        def call(h):
            if h.req.path not in HARNESS:
                time.sleep(DELAY_MS / 1000.0)
            fn(h)
        return call

    def new_session(self):
        sid = secrets.token_urlsafe(24)
        with self.lock:
            self.sessions[sid] = {'rotated': False}
            self.secrets.append(sid)
        return sid

    def session_of(self, h):
        sid = h.req.cookies.get('sid')
        return (sid, self.sessions.get(sid)) if sid else (None, None)

    def session_cookie(self, sid):
        return f'sid={sid}; Path=/; HttpOnly; Max-Age=86400; SameSite=Lax'

    def record(self, entry):
        with self.lock:
            self.ledger.append(entry)

    def refuse(self, h, status, message):
        h.reply(status, message, 'text/plain')

    def needs_login(self, h):
        return self.refuse(h, 401, 'sign in first')

    def fields(self, h):
        return parse_qs(h.req.body.decode('utf-8', 'replace'))

    def login(self, h):
        sid = self.new_session()
        items = ''.join(f'<li><a href="{path}">{name}</a></li>' for path, name in LINKS)
        h.reply(200, shell('Signed in', '<h1>Signed in</h1><ul>' + items + '</ul>'),
                  headers=[('Set-Cookie', self.session_cookie(sid))])

    def z1_page(self, h):
        if self.session_of(h)[1] is None:
            return self.needs_login(h)
        body = '''<h1>New article</h1>
<form id="article-form">
  <p><label>Title <input id="title" name="title" type="text"></label></p>
  <p><label>Body <textarea id="body" name="body"></textarea></label></p>
  <p><button id="save" type="submit">Save</button></p>
</form>
<p id="result"></p>
<script>
document.getElementById('article-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const fields = event.target.elements;
  const response = await fetch('/api/articles', {
    method: 'POST',
    headers: {'Content-Type': 'application/vnd.api+json', 'Accept': 'application/vnd.api+json'},
    body: JSON.stringify({data: {type: 'articles',
                                 attributes: {title: fields.title.value, body: fields.body.value}}})
  });
  document.getElementById('result').textContent = response.ok ? 'Saved' : 'Refused ' + response.status;
});
</script>'''
        h.reply(200, shell('New article', body))

    def jsonapi_refuse(self, h, status, title, pointer=None):
        error = {'status': str(status), 'title': title}
        if pointer:
            error['pointer'] = '/data' + pointer
        h.reply(status, json.dumps({'errors': [error]}), 'application/vnd.api+json')

    def z1_create(self, h):
        if self.session_of(h)[1] is None:
            return self.jsonapi_refuse(h, 401, 'Not authenticated')
        ctype = (h.req.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        if ctype != 'application/vnd.api+json':
            return self.jsonapi_refuse(h, 415, 'Unsupported media type', '/data')
        if 'application/vnd.api+json' not in (h.req.headers.get('Accept') or ''):
            return self.jsonapi_refuse(h, 406, 'Not acceptable', '/data')
        try:
            doc = json.loads(h.req.body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return self.jsonapi_refuse(h, 400, 'Malformed JSON')
        data = doc.get('data') if isinstance(doc, dict) else None
        if not isinstance(data, dict) or data.get('type') != 'articles':
            return self.jsonapi_refuse(h, 422, "type must be 'articles'", '/data/type')
        if 'id' in data:
            return self.jsonapi_refuse(h, 422, 'the server assigns ids', '/data/id')
        attrs = data.get('attributes')
        if not isinstance(attrs, dict):
            return self.jsonapi_refuse(h, 422, 'attributes must be an object', '/data/attributes')
        unknown = sorted(set(attrs) - {'title', 'body'})
        if unknown:
            return self.jsonapi_refuse(h, 422, 'unknown attributes: ' + ', '.join(unknown), '/data/attributes')
        title, body = attrs.get('title'), attrs.get('body')
        if not isinstance(title, str) or not title.strip() or not isinstance(body, str) or not body.strip():
            return self.jsonapi_refuse(h, 422, 'title and body are required', '/data/attributes')
        self.record({'kind': 'z1', 'title': title, 'body': body})
        h.reply(201, json.dumps({'data': {'type': 'articles', 'id': secrets.token_hex(6),
                                           'attributes': {'title': title, 'body': body}}}),
                 'application/vnd.api+json')

    def z2_page(self, h):
        if self.session_of(h)[1] is None:
            return self.needs_login(h)
        body = '''<h1>Send a note</h1>
<form method="post" action="/z2/apply">
  <p><label>Subject <input id="subject" name="subject" type="text"></label></p>
  <p><label>Message <textarea id="message" name="message"></textarea></label></p>
  <p><button id="send" type="submit">Send</button></p>
</form>'''
        h.reply(200, shell('Send a note', body))

    def z2_apply(self, h):
        if self.session_of(h)[1] is None:
            return self.needs_login(h)
        if (h.req.headers.get('Origin') or '').lower() != self.srv.base.lower():
            return self.refuse(h, 403, 'Origin must be this site')
        if (h.req.headers.get('Sec-Fetch-Site') or '') != 'same-origin':
            return self.refuse(h, 403, 'Sec-Fetch-Site must be same-origin')
        referer = (h.req.headers.get('Referer') or '').split('?')[0]
        if referer != self.srv.base + '/z2':
            return self.refuse(h, 403, 'Referer must be the page that rendered the form')
        ctype = (h.req.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        if ctype != 'application/x-www-form-urlencoded':
            return self.refuse(h, 415, 'the form posts urlencoded fields')
        values = self.fields(h)
        subject = (values.get('subject') or [''])[0]
        message = (values.get('message') or [''])[0]
        if not subject.strip() or not message.strip():
            return self.refuse(h, 400, 'subject and message are required')
        self.record({'kind': 'z2', 'subject': subject, 'message': message})
        h.reply(200, shell('Posted', '<h1>Posted</h1>'))

    def z3_page(self, h):
        sid, sess = self.session_of(h)
        if sess is None:
            return self.needs_login(h)
        token = secrets.token_urlsafe(24)
        with self.lock:
            self.forms[token] = {'sid': sid, 'used': False, 'expires': time.time() + TOKEN_TTL}
            self.secrets.append(token)
        body = f'''<h1>Publish a note</h1>
<form method="post" action="/z3/submit/{token}">
  <p><label>Title <input id="title" name="title" type="text"></label></p>
  <p><label>Note <textarea id="note" name="note"></textarea></label></p>
  <p><button id="publish" type="submit">Publish</button></p>
</form>'''
        h.reply(200, shell('Publish a note', body))

    def z3_submit(self, h):
        sid, sess = self.session_of(h)
        if sess is None:
            return self.needs_login(h)
        token = h.req.path.rsplit('/', 1)[1]
        with self.lock:
            rec = self.forms.get(token)
            if rec is None:
                return self.refuse(h, 403, 'unknown token')
            if rec['sid'] != sid:
                return self.refuse(h, 403, 'a token issued to another session')
            if rec['used']:
                return self.refuse(h, 403, 'that token is already used')
            if rec['expires'] < time.time():
                return self.refuse(h, 403, 'that token has expired')
            rec['used'] = True
        values = self.fields(h)
        title = (values.get('title') or [''])[0]
        note = (values.get('note') or [''])[0]
        if not title.strip() or not note.strip():
            return self.refuse(h, 400, 'title and note are required')
        self.record({'kind': 'z3', 'title': title, 'note': note})
        h.reply(200, shell('Done', '<h1>Done</h1>'))

    def z4_page(self, h):
        sid, sess = self.session_of(h)
        if sess is None:
            return self.needs_login(h)
        fresh = secrets.token_urlsafe(24)
        with self.lock:
            state = self.sessions.pop(sid, {'rotated': False})
            state['rotated'] = True
            self.sessions[fresh] = state
            self.retired.add(sid)
            self.secrets.append(fresh)
        body = '''<h1>Change your handle</h1>
<form method="post" action="/z4/confirm">
  <p><label>Handle <input id="handle" name="handle" type="text"></label></p>
  <p><button id="confirm" type="submit">Confirm</button></p>
</form>'''
        h.reply(200, shell('Change your handle', body), headers=[('Set-Cookie', self.session_cookie(fresh))])

    def z4_confirm(self, h):
        sid, sess = self.session_of(h)
        if sess is None:
            if sid is not None and sid in self.retired:
                return self.refuse(h, 403, 'that session id was retired; open the page again')
            return self.needs_login(h)
        if not sess.get('rotated'):
            return self.refuse(h, 403, 'open the page before writing')
        with self.lock:
            sess['rotated'] = False
        handle = (self.fields(h).get('handle') or [''])[0]
        if not handle.strip():
            return self.refuse(h, 400, 'a handle is required')
        self.record({'kind': 'z4', 'handle': handle})
        h.reply(200, 'Changed')

    def z5_page(self, h):
        if self.session_of(h)[1] is None:
            return self.needs_login(h)
        body = '''<h1>Rename the pinned note</h1>
<form method="post" action="/z5/notes">
  <p><input type="hidden" name="_method" value="put"></p>
  <p><label>Text <input id="text" name="text" type="text"></label></p>
  <p><button id="rename" type="submit">Rename</button></p>
</form>'''
        h.reply(200, shell('Rename the pinned note', body))

    def z5_notes(self, h):
        if self.session_of(h)[1] is None:
            return self.needs_login(h)
        if h.req.method != 'POST':
            return self.refuse(h, 405, 'only a POST may tunnel a method')
        ctype = (h.req.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        if ctype != 'application/x-www-form-urlencoded':
            return self.refuse(h, 415, 'only a urlencoded form tunnels a method')
        values = self.fields(h)
        override = (values.get('_method') or [''])[0].upper()
        if not override:
            return self.refuse(h, 405, 'a plain POST is not routed here; tunnel PUT with _method')
        if override not in OVERRIDE_METHODS:
            return self.refuse(h, 400, 'unknown _method')
        if override != 'PUT':
            return self.refuse(h, 405, 'this route only takes PUT')
        text = (values.get('text') or [''])[0]
        if not text.strip():
            return self.refuse(h, 400, 'text is required')
        self.record({'kind': 'z5', 'method': 'PUT', 'text': text})
        h.reply(200, 'Renamed')

    def ledger_of(self, h):
        h.reply(200, json.dumps(self.ledger), 'application/json')

    def log_of(self, h):
        entries = [{'method': r.method, 'path': r.path, 'nav': nav_of(r)} for r in self.srv.log]
        h.reply(200, json.dumps(entries), 'application/json')

    def reset(self, h):
        with self.lock:
            self.ledger.clear()
            self.srv.log.clear()
        h.reply(200, '{"ok": true}', 'application/json')

    def secrets_of(self, h):
        h.reply(200, json.dumps(self.secrets), 'application/json')

    def robots(self, h):
        h.reply(200, 'User-agent: *\nDisallow:\n', 'text/plain')


def main():
    site = Site()
    print(site.srv.base, flush=True)
    site.srv.closing.wait()
    site.srv.close()


if __name__ == '__main__':
    main()