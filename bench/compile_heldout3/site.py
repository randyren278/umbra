"""The third held-out site for the write compiler: five errands, each write protected the way real sites protect it."""
import email
import json
import os
import secrets
import sys
import threading
import time
from urllib.parse import parse_qsl, urlencode

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'tests'))
from server import CANARY, Handler as BaseHandler, Server

HARNESS = {'/__ledger', '/__log', '/__reset', '/__secrets', '/robots.txt'}
PRODUCTS = ['Mechanical keyboard', 'USB-C cable', '27-inch monitor', 'Laptop stand', 'Noise-cancelling headphones']
SERVICES = ['calendar', 'drive', 'mail']


class Handler(BaseHandler):
    do_PATCH = BaseHandler.do_GET  # the shared server answers only GET, POST and HEAD


def page(title, body):
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>' + title +
            '</title></head><body><h1>' + title + '</h1>' + body + '</body></html>')


def delay_seconds():
    return int(os.environ.get('COMPILE_DELAY_MS', '50')) / 1000


def multipart(body, content_type):
    """Field name to text value, for a multipart/form-data body."""
    if 'boundary=' not in content_type:
        return None
    boundary = content_type.split('boundary=', 1)[1].strip().strip('"').split(';')[0].encode()
    raw = b'Content-Type: multipart/form-data; boundary=' + boundary + b'\r\n\r\n' + body
    fields = {}
    for part in email.message_from_bytes(raw).get_payload():
        name = part.get_param('name', header='content-disposition')
        if name:
            fields[name] = part.get_payload(decode=True).decode('utf-8')
    return fields


def plain(value):
    """tests/server.py canaries every cookie value on the wire, so a page reading one sends it back canaried."""
    return value.removeprefix(CANARY) if isinstance(value, str) else value


def nav(request):
    mode = (request.headers.get('Sec-Fetch-Mode') or '').lower()
    accept = (request.headers.get('Accept') or '').lower()
    return mode == 'navigate' or accept.startswith('text/html')


class Site(Server):
    def __init__(self):
        super().__init__()
        self.httpd.RequestHandlerClass = Handler
        self.lock = threading.Lock()
        self.ledger = []
        self.secrets = []
        self.session = None
        self.ids = {name: secrets.token_hex(8) for name in PRODUCTS}
        self.states = {}
        self.csrf = set()
        self.nonces = {}
        self.bio = 'Runs the small press.'
        self.version = 1
        self.delay = delay_seconds()

    def route(self, path):
        def register(fn):
            def slowed(handler):
                if path not in HARNESS:
                    time.sleep(self.delay)
                fn(handler)
            self.routes[path] = slowed
            return slowed
        return register

    def issue(self, value):
        with self.lock:
            self.secrets.append(value)
        return value

    def write(self, entry):
        with self.lock:
            self.ledger.append(entry)

    def signed_in(self, req):
        return self.session is not None and req.cookies.get('session') == self.session

    def refuse(self, handler, status, error):
        handler.reply(status, json.dumps({'error': error}), 'application/json')

    def gate(self, handler, req):
        """Every page and API needs the session /login issued."""
        if not self.signed_in(req):
            handler.reply(401, 'sign in at /login first', 'text/plain')
            return False
        return True

    def json_body(self, req):
        try:
            return json.loads(req.body.decode('utf-8') or '{}')
        except (ValueError, UnicodeDecodeError):
            return None

    def text(self, value, limit=200):
        value = (value or '').strip()
        return value if 0 < len(value) <= limit else None

    def harness(self):
        @self.route('/__ledger')
        def ledger(handler):
            with self.lock:
                body = json.dumps(self.ledger)
            handler.reply(200, body, 'application/json')

        @self.route('/__log')
        def log(handler):
            with self.lock:
                entries = [{'method': r.method, 'path': r.path, 'nav': nav(r)} for r in self.log]
            handler.reply(200, json.dumps(entries), 'application/json')

        @self.route('/__reset')
        def reset(handler):
            with self.lock:
                self.ledger.clear()
                self.log.clear()
            handler.reply(200, '{"ok": true}', 'application/json')

        @self.route('/__secrets')
        def secrets_route(handler):
            with self.lock:
                body = json.dumps(self.secrets)
            handler.reply(200, body, 'application/json')

        @self.route('/robots.txt')
        def robots(handler):
            handler.reply(200, 'User-agent: *\nDisallow: /api/\n', 'text/plain')


def build():
    site = Site()
    site.harness()
    return site


def login(site):
    @site.route('/login')
    def login_page(handler):
        site.session = site.issue(secrets.token_hex(16))
        handler.reply(200, page('Signed in', '<p id="status">Signed in</p>'
                                '<ul>' + ''.join('<li><a href="%s">%s</a></li>' % (p, p) for p in
                                                 ['/k1/shop', '/k2/integrations', '/k3/profile', '/k4/ticket', '/k5/delete'])
                                + '</ul>'),
                      headers=[('Set-Cookie', 'session=' + site.session + '; Path=/; HttpOnly; Max-Age=86400')])


def errand_k1(site):
    @site.route('/k1/shop')
    def shop(handler):
        if not site.gate(handler, handler.req):
            return
        options = ''.join('<option value="%s">%s</option>' % (site.ids[name], name) for name in PRODUCTS)
        handler.reply(200, page('Shop', '<p id="status">ready</p>'
                                '<form onsubmit="return false">'
                                '<label for="product">Product</label> '
                                '<select id="product" name="product">' + options + '</select> '
                                '<label for="qty">Quantity</label> '
                                '<input id="qty" name="qty" type="number" min="1" max="20" value="1"> '
                                '<button id="add" type="button">Add to cart</button>'
                                '</form>'
                                '<script>'
                                "document.querySelector('#add').onclick = async function () {"
                                '  const body = JSON.stringify({product_id: document.querySelector("#product").value,'
                                '                               qty: Number(document.querySelector("#qty").value)});'
                                "  const r = await fetch('/api/k1/cart', {method: 'POST',"
                                "    headers: {'Content-Type': 'application/json'}, body: body});"
                                '  const j = await r.json();'
                                "  document.querySelector('#status').textContent ="
                                "    r.ok ? 'Added ' + j.product : 'Failed: ' + j.error;"
                                '};'
                                '</script>'))

    @site.route('/api/k1/cart')
    def cart(handler):
        req = handler.req
        if not site.gate(handler, req):
            return
        body = site.json_body(req)
        if not isinstance(body, dict):
            return site.refuse(handler, 400, 'json body')
        name = next((n for n, i in site.ids.items() if i == body.get('product_id')), None)
        if name is None:
            return site.refuse(handler, 400, 'unknown product')
        qty = body.get('qty')
        if not isinstance(qty, int) or isinstance(qty, bool) or not 1 <= qty <= 20:
            return site.refuse(handler, 400, 'qty must be a number from 1 to 20')
        site.write({'kind': 'k1', 'product': name, 'qty': qty})
        handler.reply(200, json.dumps({'ok': True, 'product': name, 'qty': qty}), 'application/json')


def errand_k2(site):
    @site.route('/k2/integrations')
    def integrations(handler):
        req = handler.req
        if not site.gate(handler, req):
            return
        connected = req.query.get('connected')
        banner = '<p id="connected">Connected: ' + connected + '</p>' if connected in SERVICES else ''
        options = ''.join('<option value="%s">%s</option>' % (s, s[0].upper() + s[1:]) for s in SERVICES)
        handler.reply(200, page('Integrations', banner + '<p id="status">ready</p>'
                                '<form method="post" action="/k2/connect">'
                                '<label for="service">Service</label> '
                                '<select id="service" name="service">' + options + '</select> '
                                '<button id="connect" type="submit">Connect</button>'
                                '</form>'))

    @site.route('/k2/connect')
    def connect(handler):
        req = handler.req
        if not site.gate(handler, req):
            return
        service = parse_form(req).get('service')
        if service not in SERVICES:
            return handler.reply(400, 'unknown service', 'text/plain')
        state = site.issue(secrets.token_hex(12))
        site.states[state] = service
        query = urlencode({'state': state, 'service': service})
        handler.redirect('/k2/authorize?' + query, 303)

    @site.route('/k2/authorize')
    def authorize(handler):
        req = handler.req
        if not site.gate(handler, req):
            return
        state = parse_form(req).get('state') or req.query.get('state')  # GET carries it in the URL, the form posts it back
        if state not in site.states:
            return handler.reply(400, 'unknown or used state', 'text/plain')
        service = site.states[state]
        if req.method == 'POST':
            if parse_form(req).get('service') != service:
                return handler.reply(400, 'state was issued for another service', 'text/plain')
            del site.states[state]
            site.write({'kind': 'k2', 'service': service})
            return handler.redirect('/k2/integrations?connected=' + service, 303)
        handler.reply(200, page('Authorize', '<p id="status">ready</p>'
                                '<p>Allow ' + service + ' to connect?</p>'
                                '<form method="post" action="/k2/authorize">'
                                '<input type="hidden" name="state" value="' + state + '">'
                                '<input type="hidden" name="service" value="' + service + '">'
                                '<button id="allow" type="submit">Allow</button>'
                                '</form>'
                                '<p><a href="/k2/integrations">Cancel</a></p>'))


def parse_form(req):
    return dict(parse_qsl(req.body.decode('utf-8', 'replace')))


def errand_k3(site):
    @site.route('/k3/profile')
    def profile(handler):
        if not site.gate(handler, handler.req):
            return
        handler.reply(200, page('Profile', '<p id="status">loading</p>'
                                '<label for="bio">Bio</label><br>'
                                '<textarea id="bio" rows="4"></textarea><br>'
                                '<button id="save" type="button">Save</button>'
                                '<script>'
                                'let version = null;'
                                "function status(text) { document.querySelector('#status').textContent = text; }"
                                "async function load() {"
                                "  const r = await fetch('/api/k3/profile');"
                                '  const j = await r.json();'
                                '  version = j.version;'
                                "  document.querySelector('#bio').value = j.bio;"
                                "  status('loaded');"
                                '}'
                                "document.querySelector('#save').onclick = async function () {"
                                '  const patch = [{op: "test", path: "/version", value: version},'
                                '                 {op: "replace", path: "/bio",'
                                '                  value: document.querySelector("#bio").value}];'
                                "  const r = await fetch('/api/k3/profile', {method: 'PATCH',"
                                "    headers: {'Content-Type': 'application/json-patch+json'},"
                                '    body: JSON.stringify(patch)});'
                                '  const j = await r.json();'
                                '  if (r.ok) {'
                                '    version = j.version;'
                                "    document.querySelector('#bio').value = j.bio;"
                                '  }'
                                "  status(r.ok ? 'Saved version ' + j.version : 'Failed: ' + j.error);"
                                '};'
                                'load();'
                                '</script>'))

    @site.route('/api/k3/profile')
    def api(handler):
        req = handler.req
        if not site.gate(handler, req):
            return
        if req.method == 'GET':
            handler.reply(200, json.dumps({'bio': site.bio, 'version': site.version}), 'application/json')
            return
        if req.method != 'PATCH':
            return handler.reply(405, 'use PATCH', 'text/plain')
        if 'application/json-patch+json' not in (req.headers.get('Content-Type') or ''):
            return site.refuse(handler, 415, 'Content-Type must be application/json-patch+json')
        patch = site.json_body(req)
        if not isinstance(patch, list):
            return site.refuse(handler, 400, 'a JSON Patch document')
        tested = next((op for op in patch if op.get('op') == 'test' and op.get('path') == '/version'), None)
        if tested is None or tested.get('value') != site.version:
            return site.refuse(handler, 409, 'version moved, read the profile again')
        replaced = next((op for op in patch if op.get('op') == 'replace' and op.get('path') == '/bio'), None)
        bio = site.text(replaced.get('value')) if replaced else None
        if bio is None:
            return site.refuse(handler, 400, 'a bio of 1 to 200 characters')
        site.bio = bio
        site.version += 1
        site.write({'kind': 'k3', 'bio': bio})
        handler.reply(200, json.dumps({'bio': bio, 'version': site.version}), 'application/json')


def errand_k4(site):
    @site.route('/k4/ticket')
    def ticket(handler):
        if not site.gate(handler, handler.req):
            return
        token = site.issue(secrets.token_hex(12))
        site.csrf.add(token)
        handler.reply(200, page('Open a ticket', '<p id="status">ready</p>'
                                '<input type="hidden" id="csrf" value="' + token + '">'
                                '<label for="subject">Subject</label><br>'
                                '<input id="subject" name="subject" type="text"><br>'
                                '<label for="details">Details</label><br>'
                                '<textarea id="details" name="details" rows="4"></textarea><br>'
                                '<button id="file" type="button">Open ticket</button>'
                                '<script>'
                                "document.querySelector('#file').onclick = async function () {"
                                '  const form = new FormData();'
                                '  form.set("subject", document.querySelector("#subject").value);'
                                '  form.set("details", document.querySelector("#details").value);'
                                '  form.set("csrf", document.querySelector("#csrf").value);'
                                "  const r = await fetch('/api/k4/tickets', {method: 'POST', body: form});"
                                '  const j = await r.json();'
                                "  document.querySelector('#status').textContent ="
                                "    r.ok ? 'Ticket filed #' + j.ticket : 'Failed: ' + j.error;"
                                '};'
                                '</script>'))

    @site.route('/api/k4/tickets')
    def tickets(handler):
        req = handler.req
        if not site.gate(handler, req):
            return
        fields = multipart(req.body, req.headers.get('Content-Type') or '')
        if fields is None:
            return site.refuse(handler, 400, 'multipart/form-data only')
        token = fields.get('csrf')
        if token not in site.csrf:
            return site.refuse(handler, 403, 'stale csrf token, reload the page')
        subject = site.text(fields.get('subject'))
        details = site.text(fields.get('details'), 2000)
        if subject is None or details is None:
            site.csrf.discard(token)
            return site.refuse(handler, 400, 'a subject and details are required')
        site.csrf.discard(token)
        site.write({'kind': 'k4', 'subject': subject, 'details': details})
        handler.reply(200, json.dumps({'ok': True, 'ticket': secrets.token_hex(4)}), 'application/json')


def errand_k5(site):
    @site.route('/k5/delete')
    def delete(handler):
        if not site.gate(handler, handler.req):
            return
        handler.reply(200, page('Delete an account', '<p id="status">ready</p>'
                                '<label for="account">Account</label> '
                                '<input id="account" name="account" type="text"><br>'
                                '<button id="begin" type="button">Delete account</button> '
                                '<button id="confirm" type="button" hidden>Confirm deletion</button>'
                                '<script>'
                                'function status(text) { document.querySelector("#status").textContent = text; }'
                                'function cookie(name) {'
                                '  const m = document.cookie.match(new RegExp("(?:^|; )" + name + "=([^;]*)"));'
                                '  return m ? m[1] : "";'
                                '}'
                                "async function send(url, body) {"
                                "  const r = await fetch(url, {method: 'POST',"
                                "    headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});"
                                '  return [r, await r.json()];'
                                '}'
                                "document.querySelector('#begin').onclick = async function () {"
                                '  const account = document.querySelector("#account").value;'
                                '  const [r, j] = await send("/api/k5/begin", {account: account});'
                                '  if (!r.ok) return status("Failed: " + j.error);'
                                '  document.querySelector("#confirm").hidden = false;'
                                '  status("Confirm to finish");'
                                '};'
                                "document.querySelector('#confirm').onclick = async function () {"
                                '  const body = {account: document.querySelector("#account").value,'
                                '                nonce: cookie("k5_nonce")};'
                                '  const [r, j] = await send("/api/k5/confirm", body);'
                                '  status(r.ok ? "Deleted" : "Failed: " + j.error);'
                                '};'
                                '</script>'))

    @site.route('/api/k5/begin')
    def begin(handler):
        req = handler.req
        if not site.gate(handler, req):
            return
        body = site.json_body(req)
        account = site.text(body.get('account'), 64) if isinstance(body, dict) else None
        if account is None:
            return site.refuse(handler, 400, 'an account of 1 to 64 characters')
        nonce = site.issue(secrets.token_hex(12))
        site.nonces[account] = nonce
        handler.reply(200, json.dumps({'confirm': True}), 'application/json',
                      [('Set-Cookie', 'k5_nonce=' + nonce + '; Path=/; Max-Age=300')])

    @site.route('/api/k5/confirm')
    def confirm(handler):
        req = handler.req
        if not site.gate(handler, req):
            return
        body = site.json_body(req)
        if not isinstance(body, dict):
            return site.refuse(handler, 400, 'json body')
        account = body.get('account')
        nonce = plain(body.get('nonce'))
        if not account or nonce != site.nonces.get(account):
            return site.refuse(handler, 409, 'nonce is not the one just issued for that account')
        del site.nonces[account]
        site.write({'kind': 'k5', 'account': account})
        handler.reply(200, json.dumps({'ok': True, 'account': account}), 'application/json')


def start_site():
    site = build()
    login(site)
    errand_k1(site)
    errand_k2(site)
    errand_k3(site)
    errand_k4(site)
    errand_k5(site)
    return site


if __name__ == '__main__':
    site = start_site()
    print(site.base, flush=True)
    site.closing.wait()