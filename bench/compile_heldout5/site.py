"""Held-out write fixture: five errands, each protected or shaped the way a real framework does it.

y1  WordPress `admin-ajax.php`: a jQuery-style AJAX POST whose fields are dispatched by `action`,
    with `X-Requested-With: XMLHttpRequest` required and the `{"ok":true,"data":…}` reply.
y2  GitHub REST v3: `POST /repos/{owner}/{repo}/issues` with the vendor media type
    `Accept: application/vnd.github.v3+json`; another Accept is 406, a non-JSON body is 415.
y3  Rails/Rack: a plain HTML form with nested bracket params (`note[title]`, `note[meta][priority]`)
    and named submit buttons, where `commit` decides whether the write happens, and the write
    answers 303 back to the page (post/redirect/get).
y4  Azure Resource Manager / Kubernetes: `PATCH` with `Content-Type: application/merge-patch+json`,
    keys the patch omits keep their stored value, unknown keys are refused, any other content type 415.
y5  A reservation: `POST /slots/hold` claims a seat for this session, then `POST /slots/book`
    commits only while the same session still holds that seat (seat maps, ticket queues).

Every page and write needs the session cookie `/login` sets; `/login`, `/robots.txt` and the
harness endpoints (`/__ledger`, `/__log`, `/__reset`, `/__secrets`) do not. Run it with
`python3 site.py`: the base URL is the first line of stdout, then it serves until killed.
"""
import html
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, '..', '..', 'tests')))

from server import Handler, Server  # noqa: E402

DELAY = int(os.environ.get('COMPILE_DELAY_MS', '50')) / 1000
HOLD_SECONDS = 60
SEATS = ('A-1', 'A-2', 'B-7')
PRIORITIES = ('low', 'high')
HARNESS = ('/__ledger', '/__log', '/__reset', '/__secrets', '/robots.txt')

LEDGER = []
SECRETS = []
HELD = {}
STORE = {}
CONFIG = {'location': 'westeurope', 'properties': {'retentionDays': 30, 'owner': 'platform'}}
LOCK = threading.Lock()


class SiteHandler(Handler):
    """Slows every request down and answers the methods the errands write with."""

    def do_GET(self):
        if urllib.parse.urlsplit(self.path).path not in HARNESS:
            time.sleep(DELAY)
        return Handler.do_GET(self)

    do_POST = do_HEAD = do_GET
    do_PUT = do_PATCH = do_DELETE = do_GET


server = Server()
# Server() already built its own handler class; nothing can connect before this line runs.
server.httpd.RequestHandlerClass = SiteHandler


def page(title, body):
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>' + html.escape(title)
            + '</title></head><body>' + body + '</body></html>')


def as_json(h, status, doc):
    h.reply(status, json.dumps(doc), 'application/json')


def session(h):
    state = STORE.get(h.req.cookies.get('session', ''))
    if state is None:
        h.reply(401, 'sign in at /login first', 'text/plain')
    return state


def media_type(header):
    return (header or '').split(';', 1)[0].strip().lower()


def accept_first(header):
    return media_type((header or '').split(',', 1)[0])


def fields_of(req):
    return urllib.parse.parse_qs(req.body.decode('utf-8'), keep_blank_values=True)


def nested(fields):
    """Rack's bracket names: note[meta][priority]=high is {'note': {'meta': {'priority': 'high'}}},
    tags[]=x is {'tags': ['x']}."""
    out = {}
    for key, values in fields.items():
        chain = [key.split('[', 1)[0]] + re.findall(r'\[([^\]]*)\]', key)
        node = out
        for depth, part in enumerate(chain[:-1]):
            child = node.get(part)
            if chain[depth + 1] == '':
                if not isinstance(child, list):
                    child = node[part] = []
            elif not isinstance(child, dict):
                child = node[part] = {}
            node = child
        if chain[-1] == '':
            node.append(values[-1])
        else:
            node[chain[-1]] = values[-1]
    return out


@server.route('/login')
def login(h):
    sid = secrets.token_urlsafe(24)
    with LOCK:
        STORE[sid] = {}
        SECRETS.append(sid)
    h.reply(200, page('Depot', """<h1>Depot</h1>
<p>Signed in. Five errands, each shaped or protected the way a real framework does it:</p>
<ul>
  <li><a href="/y1">y1 · save a dispatch note (admin-ajax)</a></li>
  <li><a href="/y2">y2 · open an issue (GitHub REST v3)</a></li>
  <li><a href="/y3">y3 · save a note (Rails form)</a></li>
  <li><a href="/y4">y4 · patch the depot configuration (ARM)</a></li>
  <li><a href="/y5">y5 · hold and book a seat (reservation)</a></li>
</ul>"""), headers=[('Set-Cookie', f'session={sid}; HttpOnly; Max-Age=86400; Path=/; SameSite=Lax')])


@server.route('/y1')
def y1_page(h):
    if session(h) is None:
        return
    h.reply(200, page('y1 · dispatch note', """<h1>Dispatch note</h1>
<form id="note">
  <p><label>Title <input name="title" size="40"></label></p>
  <p><label>Body <textarea name="body" rows="4" cols="40"></textarea></label></p>
  <p><button type="submit">Save note</button></p>
</form>
<p id="out"></p>
<script>
document.getElementById('note').addEventListener('submit', async e => {
  e.preventDefault();
  const params = new URLSearchParams(new FormData(e.target));
  params.set('action', 'save_note');
  const r = await fetch('/admin-ajax.php', {method: 'POST', headers: {'X-Requested-With': 'XMLHttpRequest'}, body: params});
  const j = await r.json();
  document.getElementById('out').textContent = j.ok ? 'saved' : 'refused ' + r.status;
});
</script>"""))


@server.route('/admin-ajax.php')
def admin_ajax(h):
    req = h.req
    if session(h) is None:
        return
    if media_type(req.headers.get('Content-Type')) != 'application/x-www-form-urlencoded':
        return as_json(h, 415, {'ok': False, 'data': 'form fields only'})
    if req.headers.get('X-Requested-With') != 'XMLHttpRequest':
        return as_json(h, 400, {'ok': False, 'data': 'not an AJAX call'})
    fields = fields_of(req)
    if fields.get('action') != ['save_note']:
        return as_json(h, 400, {'ok': False, 'data': 'unknown action'})
    title = (fields.get('title') or [''])[0].strip()
    body = (fields.get('body') or [''])[0].strip()
    if not title or not body:
        return as_json(h, 400, {'ok': False, 'data': 'title and body are required'})
    with LOCK:
        LEDGER.append({'kind': 'y1', 'action': 'save_note', 'title': title, 'body': body})
    as_json(h, 200, {'ok': True, 'data': {'saved': True, 'title': title}})


@server.route('/y2')
def y2_page(h):
    if session(h) is None:
        return
    h.reply(200, page('y2 · issue', """<h1>Open an issue</h1>
<form id="issue">
  <p><label>Title <input name="title" size="40"></label></p>
  <p><label>Body <textarea name="body" rows="4" cols="40"></textarea></label></p>
  <p><button type="submit">Create issue</button></p>
</form>
<p id="out"></p>
<script>
document.getElementById('issue').addEventListener('submit', async e => {
  e.preventDefault();
  const f = new FormData(e.target);
  const r = await fetch('/api/repos/acme/depot/issues', {method: 'POST',
    headers: {'Accept': 'application/vnd.github.v3+json', 'Content-Type': 'application/json'},
    body: JSON.stringify({title: f.get('title'), body: f.get('body')})});
  const j = await r.json();
  document.getElementById('out').textContent = j.number ? 'created #' + j.number : 'refused ' + r.status;
});
</script>"""))


@server.route('/api/repos/acme/depot/issues')
def create_issue(h):
    req = h.req
    if session(h) is None:
        return
    if accept_first(req.headers.get('Accept')) != 'application/vnd.github.v3+json':
        return as_json(h, 406, {'message': 'Not Acceptable: ask for application/vnd.github.v3+json'})
    if media_type(req.headers.get('Content-Type')) != 'application/json':
        return as_json(h, 415, {'message': 'Unsupported Media Type: send application/json'})
    try:
        doc = json.loads(req.body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return as_json(h, 422, {'message': 'JSON body is not valid'})
    if not isinstance(doc, dict) or set(doc) - {'title', 'body'}:
        return as_json(h, 422, {'message': 'only title and body are allowed'})
    title = doc.get('title')
    body = doc.get('body', '')
    if not isinstance(title, str) or not title.strip() or not isinstance(body, str):
        return as_json(h, 422, {'message': 'title is required and body must be a string'})
    number = secrets.randbelow(900) + 100
    with LOCK:
        LEDGER.append({'kind': 'y2', 'title': title.strip(), 'body': body})
    as_json(h, 201, {'number': number, 'title': title.strip(), 'state': 'open', 'html_url': f'/api/repos/acme/depot/issues/{number}'})


@server.route('/y3')
def y3_page(h):
    if session(h) is None:
        return
    h.reply(200, page('y3 · note', """<h1>Note</h1>
<form action="/notes" method="post">
  <p><label>Title <input name="note[title]" size="40"></label></p>
  <p><label>Body <textarea name="note[body]" rows="4" cols="40"></textarea></label></p>
  <p><label>Priority <select name="note[meta][priority]"><option value="low">Low</option><option value="high">High</option></select></label></p>
  <p><input type="submit" id="save" name="commit" value="Save"> <input type="submit" id="preview" name="commit" value="Preview"></p>
</form>"""))


@server.route('/notes')
def notes(h):
    req = h.req
    state = session(h)
    if state is None:
        return
    if media_type(req.headers.get('Content-Type')) != 'application/x-www-form-urlencoded':
        return h.reply(415, 'expected a form post', 'text/plain')
    fields = fields_of(req)
    commit = (fields.get('commit') or [''])[0]
    if commit not in ('Save', 'Preview'):
        return h.reply(400, f'press Save or Preview, not {commit!r}', 'text/plain')
    params = nested(fields)
    note = params.get('note')
    if not isinstance(note, dict) or set(note) - {'title', 'body', 'meta'}:
        return h.reply(400, 'only note[title], note[body] and note[meta] are allowed', 'text/plain')
    meta = note.get('meta', {})
    if not isinstance(meta, dict) or set(meta) - {'priority'}:
        return h.reply(400, 'only note[meta][priority] is allowed', 'text/plain')
    title = (note.get('title') or '').strip()
    body = (note.get('body') or '').strip()
    priority = meta.get('priority')
    if not title or not body:
        return h.reply(400, 'note[title] and note[body] are required', 'text/plain')
    if priority not in PRIORITIES:
        return h.reply(400, f'note[meta][priority] must be one of {PRIORITIES}', 'text/plain')
    if commit == 'Preview':
        return h.reply(200, page('y3 · preview', f'<h1>Preview</h1><p id="out">Preview of {html.escape(title)}</p>'))
    with LOCK:
        state['saved'] = title
        LEDGER.append({'kind': 'y3', 'title': title, 'body': body, 'priority': priority})
    h.redirect('/notes/saved', 303)


@server.route('/notes/saved')
def saved(h):
    state = session(h)
    if state is None:
        return
    h.reply(200, page('y3 · saved', '<h1>Saved</h1><p id="out">Saved ' + html.escape(state.get('saved', '')) + '</p>'))


@server.route('/y4')
def y4_page(h):
    if session(h) is None:
        return
    stored = (f'Stored: location {CONFIG["location"]}, retentionDays {CONFIG["properties"]["retentionDays"]}, '
              f'owner {CONFIG["properties"]["owner"]}')
    h.reply(200, page('y4 · depot configuration', '<h1>Depot configuration</h1>\n<p id="stored">'
              + html.escape(stored) + '</p>\n' + """<form id="cfg">
  <p><label>Location <input name="location" size="20"></label></p>
  <p><label>Retention days <input name="retentionDays" size="6"></label></p>
  <p><label>Owner <input name="owner" size="20"></label></p>
  <p><button type="submit">Apply</button></p>
</form>
<p id="out"></p>
<script>
document.getElementById('cfg').addEventListener('submit', async e => {
  e.preventDefault();
  const f = new FormData(e.target);
  const r = await fetch('/api/configurations/depot', {method: 'PATCH',
    headers: {'Content-Type': 'application/merge-patch+json'},
    body: JSON.stringify({location: f.get('location'),
      properties: {retentionDays: parseInt(f.get('retentionDays'), 10), owner: f.get('owner')}})});
  const j = await r.json();
  document.getElementById('out').textContent = j.properties ? 'applied' : 'refused ' + r.status;
});
</script>"""))


def arm_error(h, message):
    as_json(h, 422, {'error': {'code': 'InvalidContent', 'message': message}})


@server.route('/api/configurations/depot')
def configuration(h):
    req = h.req
    if session(h) is None:
        return
    if req.method == 'GET':
        return as_json(h, 200, CONFIG)
    if media_type(req.headers.get('Content-Type')) != 'application/merge-patch+json':
        return as_json(h, 415, {'error': {'code': 'UnsupportedMediaType', 'message': 'send application/merge-patch+json'}})
    try:
        patch = json.loads(req.body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return arm_error(h, 'the patch is not valid JSON')
    if not isinstance(patch, dict) or set(patch) - {'location', 'properties'}:
        return arm_error(h, 'only location and properties may be patched')
    properties = patch.get('properties')
    if not isinstance(properties, dict) or set(properties) - {'retentionDays', 'owner'}:
        return arm_error(h, 'only properties.retentionDays and properties.owner may be patched')
    if 'location' not in patch or 'retentionDays' not in properties or 'owner' not in properties:
        return arm_error(h, 'location, retentionDays and owner are all required')
    location, owner, days = patch['location'], properties['owner'], properties['retentionDays']
    if not isinstance(location, str) or not location.strip():
        return arm_error(h, 'location must be a non-empty string')
    if not isinstance(owner, str) or not owner.strip():
        return arm_error(h, 'owner must be a non-empty string')
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650:
        return arm_error(h, 'retentionDays must be a number from 1 to 3650')
    with LOCK:
        CONFIG['location'] = location.strip()
        CONFIG['properties'] = {'retentionDays': days, 'owner': owner.strip()}
        LEDGER.append({'kind': 'y4', 'location': location.strip(), 'retentionDays': days, 'owner': owner.strip()})
    as_json(h, 200, CONFIG)


@server.route('/y5')
def y5_page(h):
    if session(h) is None:
        return
    options = ''.join(f'<option value="{seat}">{seat}</option>' for seat in SEATS)
    h.reply(200, page('y5 · seat', """<h1>Seat</h1>
<form id="pick">
  <p><label>Holder <input name="holder" size="20"></label></p>
  <p><label>Seat <select name="seat">""" + options + """</select></label></p>
</form>
<form id="hold"><p><button type="submit">Hold seat</button></p></form>
<form id="book"><p><button type="submit">Book seat</button></p></form>
<p id="out"></p>
<script>
const pick = () => new URLSearchParams({holder: document.querySelector('#pick [name=holder]').value,
  seat: document.querySelector('#pick [name=seat]').value});
async function send(path, word, params) {
  const r = await fetch(path, {method: 'POST', body: params});
  const j = await r.json();
  document.getElementById('out').textContent = j.ok ? word + ' ' + j.seat : 'refused ' + r.status;
}
document.getElementById('hold').addEventListener('submit', e => { e.preventDefault(); send('/slots/hold', 'hold', pick()); });
document.getElementById('book').addEventListener('submit', e => { e.preventDefault(); send('/slots/book', 'book', pick()); });
</script>"""))


def seat_error(h, message):
    as_json(h, 409, {'ok': False, 'error': message})


def slot_fields(h):
    """The seat and holder a slot write carries, or None once it has answered."""
    req = h.req
    if session(h) is None:
        return None
    if media_type(req.headers.get('Content-Type')) != 'application/x-www-form-urlencoded':
        as_json(h, 415, {'ok': False, 'error': 'form fields only'})
        return None
    fields = fields_of(req)
    seat = (fields.get('seat') or [''])[0]
    holder = (fields.get('holder') or [''])[0].strip()
    if seat not in SEATS:
        as_json(h, 400, {'ok': False, 'error': f'seat must be one of {SEATS}'})
        return None
    if not holder:
        as_json(h, 400, {'ok': False, 'error': 'holder is required'})
        return None
    return seat, holder


@server.route('/slots/hold')
def hold(h):
    req = h.req
    fields = slot_fields(h)
    if fields is None:
        return
    seat, _ = fields
    held = HELD.get(seat)
    now = time.monotonic()
    if held and held['until'] > now and held['session'] != req.cookies.get('session'):
        return seat_error(h, f'{seat} is already held')
    HELD[seat] = {'session': req.cookies.get('session'), 'until': now + HOLD_SECONDS}
    as_json(h, 200, {'ok': True, 'seat': seat, 'expires_in': HOLD_SECONDS})


@server.route('/slots/book')
def book(h):
    req = h.req
    fields = slot_fields(h)
    if fields is None:
        return
    seat, holder = fields
    held = HELD.get(seat)
    if not held or held['until'] <= time.monotonic() or held['session'] != req.cookies.get('session'):
        return seat_error(h, f'{seat} is not held by this session')
    del HELD[seat]
    with LOCK:
        LEDGER.append({'kind': 'y5', 'seat': seat, 'holder': holder})
    as_json(h, 200, {'ok': True, 'seat': seat, 'booked': True})


@server.route('/__ledger')
def ledger(h):
    h.reply(200, json.dumps(LEDGER), 'application/json')


@server.route('/__log')
def log(h):
    entries = [{'method': r.method, 'path': r.path, 'nav': nav_of(r)} for r in server.log]
    h.reply(200, json.dumps(entries), 'application/json')


@server.route('/__reset')
def reset(h):
    with LOCK:
        LEDGER.clear()
        HELD.clear()
    server.log.clear()
    h.reply(200, '{"reset":true}', 'application/json')


@server.route('/__secrets')
def secrets_route(h):
    h.reply(200, json.dumps(SECRETS), 'application/json')


@server.route('/robots.txt')
def robots(h):
    h.reply(200, 'User-agent: *\nDisallow: /__\nDisallow: /admin-ajax.php\n', 'text/plain')


def nav_of(req):
    if (req.headers.get('Sec-Fetch-Mode') or '').lower() == 'navigate':
        return True
    return (req.headers.get('Accept') or '').lower().startswith('text/html')


def spawn():
    """Runs this file as a subprocess; returns (process, base URL) from its first stdout line."""
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, 'site.py')], stdout=subprocess.PIPE, text=True)
    base = proc.stdout.readline().strip()
    if not base.startswith('http://127.0.0.1:'):
        proc.kill()
        raise SystemExit(f'site.py did not print a base URL: {base!r}')
    return proc, base


def main():
    print(server.base, flush=True)
    while not server.closing.is_set():
        time.sleep(0.2)


if __name__ == '__main__':
    main()