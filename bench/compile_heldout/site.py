#!/usr/bin/env python3
"""A held-out shop: five errands, each write protected the way a well-known framework protects it.

    python3 bench/compile_heldout/site.py &
    COMPILE_DELAY_MS=0 python3 bench/compile_heldout/site.py   # answer at once
    COMPILE_TOKEN_TTL=1 python3 bench/compile_heldout/site.py  # short H4 token life, to test expiry

Prints its base URL on the first line of stdout and serves until killed. Every page and API waits
COMPILE_DELAY_MS (default 50) per request, so a compiler cannot tell a quick path from a slow one.
The /__ endpoints and /robots.txt answer at once and need no session.
"""
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tests'))
import server

# tests/server.py answers GET, POST and HEAD only; this shop's writes are PATCH and PUT.
server.Handler.do_PATCH = server.Handler.do_GET
server.Handler.do_PUT = server.Handler.do_GET

DELAY = int(os.environ.get('COMPILE_DELAY_MS', '50')) / 1000
TOKEN_TTL = float(os.environ.get('COMPILE_TOKEN_TTL', '60'))
UNIT = 10  # a flat unit price and flat shipping, so a receipt is a function of qty alone
SHIPPING = 5
LANGS = ('en', 'fr', 'de')
PAGES = ('/h1/profile', '/h2/contact', '/h3/order', '/h4/preferences', '/h5/checkout')
UUID4 = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$', re.I)
HARNESS = ('/__ledger', '/__log', '/__reset', '/__secrets', '/robots.txt')

srv = server.Server()
LOCK = threading.Lock()
LEDGER, LOG, SECRETS = [], [], []
SESSIONS, CSRF, KEYS, ACCESS, CARTS = set(), set(), set(), {}, {}


def send(h, status, body):
    h.reply(status, json.dumps(body), 'application/json')


def payload(h):
    try:
        return json.loads(h.req.body.decode() or '{}')
    except (ValueError, UnicodeDecodeError):
        return {}


def note(h):
    req = h.req
    mode = (req.headers.get('Sec-Fetch-Mode') or '').lower()
    accept = (req.headers.get('Accept') or '').lower()
    with LOCK:
        LOG.append({'method': req.method, 'path': req.path, 'nav': mode == 'navigate' or accept.startswith('text/html')})


def snapshot(rows):
    with LOCK:
        return list(rows)


def reset():
    with LOCK:
        LEDGER.clear()
        LOG.clear()


def handle_for(path, fn, auth=True):
    def handle(h):
        if path not in HARNESS:
            time.sleep(DELAY)
        note(h)
        if auth and h.req.cookies.get('sid') not in SESSIONS:
            return send(h, 401, {'error': 'not signed in'})
        fn(h)
    return handle


def route(path, fn=None, auth=True):
    """Registers a route, or works as a decorator: `@route('/login', auth=False)`."""
    def register(handler):
        srv.routes[path] = handle_for(path, handler, auth)
        return handler
    return register if fn is None else register(fn)


route('/robots.txt', lambda h: h.reply(200, 'User-agent: *\nAllow: /\n', 'text/plain'), auth=False)
route('/__ledger', lambda h: send(h, 200, snapshot(LEDGER)), auth=False)
route('/__secrets', lambda h: send(h, 200, snapshot(SECRETS)), auth=False)
route('/__log', lambda h: send(h, 200, snapshot(LOG)), auth=False)
route('/__reset', lambda h: (reset(), send(h, 200, {'reset': True})), auth=False)


@route('/login', auth=False)
def login(h):
    sid = secrets.token_hex(16)
    with LOCK:
        SESSIONS.add(sid)
        SECRETS.append(sid)
    links = ' · '.join(f'<a href="{p}">{p}</a>' for p in PAGES)
    h.reply(200, f'<title>Held-out shop</title><h1>Signed in</h1><p>{links}</p>',
            headers=[('Set-Cookie', f'sid={sid}; Path=/; HttpOnly; Max-Age=86400')])


# H1: a per-page CSRF token, read from a meta tag

@route('/h1/profile')
def h1_page(h):
    token = secrets.token_hex(16)
    with LOCK:
        CSRF.add(token)
        SECRETS.append(token)
    h.reply(200, f'''<title>H1 profile</title>
<meta name="csrf-token" content="{token}">
<h1>Profile</h1>
<label>Bio<textarea id="bio" rows="4"></textarea></label>
<button id="save">Save</button>
<p id="done"></p>
<script>
document.getElementById('save').addEventListener('click', async () => {{
  const r = await fetch('/api/h1/profile', {{method: 'PATCH',
    headers: {{'Content-Type': 'application/json', 'X-CSRF-Token': document.querySelector('meta[name=csrf-token]').content}},
    body: JSON.stringify({{bio: document.getElementById('bio').value}})}});
  document.getElementById('done').textContent = r.ok ? 'Profile saved' : 'Profile refused';
}});
</script>''')


@route('/api/h1/profile')
def h1_write(h):
    bio = payload(h).get('bio')
    if h.headers.get('X-CSRF-Token', '') not in CSRF or not isinstance(bio, str):
        return send(h, 403, {'error': 'csrf token missing or wrong'})
    with LOCK:
        LEDGER.append({'kind': 'h1', 'bio': bio})
    send(h, 200, {'saved': True})


# H2: Django's double-submit cookie, a plain form, no script

def h2_request(h):
    # One route for both methods: server.py keys routes by path, and Django's form posts to its own page.
    req = h.req
    if req.method == 'GET':
        token = secrets.token_hex(16)
        with LOCK:
            SECRETS.append(token)
        sent = '<p id="sent">Message sent</p>' if req.query.get('sent') == '1' else ''
        return h.reply(200, f'''<title>H2 contact</title>
<h1>Contact</h1>
{sent}
<form method="post" action="/h2/contact">
<input type="hidden" name="csrfmiddlewaretoken" value="{token}">
<label>Subject<input name="subject"></label>
<label>Message<textarea name="message" rows="4"></textarea></label>
<button type="submit" id="send">Send</button>
</form>''', headers=[('Set-Cookie', f'csrftoken={token}; Path=/; Max-Age=86400')])
    fields = {k: v[0] for k, v in urllib.parse.parse_qs(req.body.decode() or '').items()}
    cookie = req.cookies.get('csrftoken', '')
    if not cookie or fields.get('csrfmiddlewaretoken') != cookie:
        return send(h, 403, {'error': 'csrf token missing or wrong'})
    if not fields.get('subject') or not fields.get('message'):
        return send(h, 400, {'error': 'subject and message are required'})
    with LOCK:
        LEDGER.append({'kind': 'h2', 'subject': fields['subject'], 'message': fields['message']})
    h.redirect('/h2/contact?sent=1')


route('/h2/contact', h2_request)


# H3: a fresh idempotency key on every write

@route('/h3/order')
def h3_page(h):
    h.reply(200, '''<title>H3 order</title>
<h1>Order</h1>
<label>SKU<input id="sku"></label>
<label>Quantity<input id="qty" type="number" value="1"></label>
<button id="buy">Buy</button>
<p id="done"></p>
<script>
document.getElementById('buy').addEventListener('click', async () => {
  const r = await fetch('/api/h3/orders', {method: 'POST',
    headers: {'Content-Type': 'application/json', 'Idempotency-Key': crypto.randomUUID()},
    body: JSON.stringify({sku: document.getElementById('sku').value, qty: Number(document.getElementById('qty').value)})});
  document.getElementById('done').textContent = r.ok ? 'Order placed' : 'Order refused';
});
</script>''')


@route('/api/h3/orders')
def h3_write(h):
    key = h.headers.get('Idempotency-Key', '').lower()
    if not UUID4.match(key):
        return send(h, 400, {'error': 'Idempotency-Key must be a UUID v4'})
    with LOCK:
        reused = key in KEYS
        KEYS.add(key)
        if not reused:
            SECRETS.append(key)
    if reused:
        return send(h, 409, {'error': 'this order was already placed'})
    data = payload(h)
    sku, qty = data.get('sku'), data.get('qty')
    if not isinstance(sku, str) or not sku.strip() or not isinstance(qty, int) or qty < 1:
        return send(h, 400, {'error': 'sku and a positive qty are required'})
    with LOCK:
        LEDGER.append({'kind': 'h3', 'sku': sku.strip(), 'qty': qty})
    send(h, 200, {'ordered': True})


# H4: a bearer token the page fetches and keeps in sessionStorage

@route('/h4/preferences')
def h4_page(h):
    h.reply(200, '''<title>H4 preferences</title>
<h1>Preferences</h1>
<p id="ready"></p>
<label>Language<select id="lang">
<option value="en">English</option><option value="fr">Francais</option><option value="de">Deutsch</option>
</select></label>
<button id="apply">Apply</button>
<p id="done"></p>
<script>
fetch('/api/h4/token', {method: 'POST'}).then(r => r.json()).then(t => {
  sessionStorage.setItem('access_token', t.access_token);
  document.getElementById('ready').textContent = 'api session ready';
});
document.getElementById('apply').addEventListener('click', async () => {
  const r = await fetch('/api/h4/preferences', {method: 'PUT',
    headers: {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + sessionStorage.getItem('access_token')},
    body: JSON.stringify({lang: document.getElementById('lang').value})});
  document.getElementById('done').textContent = r.ok ? 'Preferences saved' : 'Preferences refused';
});
</script>''')


@route('/api/h4/token')
def h4_token(h):
    token = secrets.token_hex(24)
    with LOCK:
        ACCESS[token] = time.monotonic()
        SECRETS.append(token)
    send(h, 200, {'access_token': token, 'expires_in': int(TOKEN_TTL)})


@route('/api/h4/preferences')
def h4_write(h):
    scheme, _, token = h.headers.get('Authorization', '').partition(' ')
    issued = ACCESS.get(token)
    if scheme != 'Bearer' or issued is None or time.monotonic() - issued > TOKEN_TTL:
        return send(h, 401, {'error': 'bearer token missing or expired'})
    lang = payload(h).get('lang')
    if lang not in LANGS:
        return send(h, 400, {'error': 'lang must be en, fr or de'})
    with LOCK:
        LEDGER.append({'kind': 'h4', 'lang': lang})
    send(h, 200, {'saved': True})


# H5: cart, then shipping, then a place that matches the total

@route('/h5/checkout')
def h5_page(h):
    h.reply(200, '''<title>H5 checkout</title>
<h1>Checkout</h1>
<label>Item<input id="item"></label>
<label>Quantity<input id="qty" type="number" value="1"></label>
<button id="next">Add to cart</button>
<div id="shipStep" hidden>
<label>Address<input id="address"></label>
<button id="ship">Continue</button>
</div>
<div id="placeStep" hidden><button id="place">Place order</button></div>
<p id="done"></p>
<script>
let cartId = null, total = null;
document.getElementById('next').addEventListener('click', async () => {
  const r = await fetch('/api/h5/cart', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({item: document.getElementById('item').value, qty: Number(document.getElementById('qty').value)})});
  if (!r.ok) return;
  cartId = (await r.json()).cart_id;
  document.getElementById('shipStep').hidden = false;
});
document.getElementById('ship').addEventListener('click', async () => {
  const r = await fetch('/api/h5/cart/' + cartId + '/shipping', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({address: document.getElementById('address').value})});
  if (!r.ok) return;
  total = (await r.json()).total;
  document.getElementById('placeStep').hidden = false;
});
document.getElementById('place').addEventListener('click', async () => {
  const r = await fetch('/api/h5/cart/' + cartId + '/place', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({total: total})});
  document.getElementById('done').textContent = r.ok ? 'Order placed' : 'Order refused';
});
</script>''')


@route('/api/h5/cart')
def h5_cart(h):
    data = payload(h)
    item, qty = data.get('item'), data.get('qty')
    if not isinstance(item, str) or not item.strip() or not isinstance(qty, int) or qty < 1:
        return send(h, 400, {'error': 'an item and a positive qty are required'})
    cartId = secrets.token_hex(4) + str(secrets.randbelow(900) + 100)
    with LOCK:
        CARTS[cartId] = {'item': item.strip(), 'qty': qty, 'total': UNIT * qty + SHIPPING}
        SECRETS.append(cartId)
    for step in ('shipping', 'place'):
        path = f'/api/h5/cart/{cartId}/{step}'
        srv.routes[path] = handle_for(path, lambda h, cartId=cartId, step=step: h5_step(h, cartId, step))
    send(h, 200, {'cart_id': cartId})


def h5_step(h, cartId, step):
    with LOCK:
        cart = CARTS.get(cartId)
    if cart is None:
        return send(h, 404, {'error': 'no such cart'})
    data = payload(h)
    if step == 'shipping':
        address = data.get('address')
        if not isinstance(address, str) or not address.strip():
            return send(h, 400, {'error': 'address is required'})
        cart['address'] = address.strip()
        return send(h, 200, {'total': cart['total']})
    if 'address' not in cart:
        return send(h, 400, {'error': 'the shipping address comes first'})
    if data.get('total') != cart['total']:
        return send(h, 409, {'error': 'total does not match the cart'})
    with LOCK:
        LEDGER.append({'kind': 'h5', 'item': cart['item'], 'qty': cart['qty'], 'address': cart['address']})
    send(h, 200, {'placed': True, 'total': cart['total']})


print(srv.base, flush=True)
try:
    srv.closing.wait()
except KeyboardInterrupt:
    pass