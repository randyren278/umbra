"""Compile fixture: a small shop whose pages defend their writes with tokens, hashes and signatures.
Prints its base URL, then serves until killed.  python3 site.py
"""
import hashlib, hmac, itertools, json, os, secrets, sys, time, urllib.parse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tests'))
from server import CANARY, Server

DELAY = int(os.environ.get('COMPILE_DELAY_MS', 50)) / 1000
srv = Server()
LEDGER, LOG = [], []
SESSIONS = {}
ISSUED, USED = set(), set()
_ids = itertools.count(1)
SIGNING_KEY = 'k_' + secrets.token_hex(16)
ORDER = {'id': 7311, 'number': 'DY-1042', 'sku': 'AW-01', 'product': 'Airwrap', 'price': 649.99, 'date': '2026-11-20'}
QUERIES = {'AddToCart': 'mutation AddToCart($sku: String!, $qty: Int!) { addToCart(sku: $sku, qty: $qty) { id } }'}
HASHES = {hashlib.sha256(q.encode()).hexdigest(): name for name, q in QUERIES.items()}
PAGES = ['/p1/profile', '/p2/settings', '/p3/cart', '/p4/transfer', '/p5/vote', '/p6/wizard', '/policy', '/orders/lookup', '/claim']


def nav(h):
    mode = h.req.headers.get('Sec-Fetch-Mode')
    if mode:
        return mode == 'navigate'
    return (h.req.headers.get('Accept') or '').startswith('text/html')


# COMPILE_BULK=1 pads every page the way a real shop's are padded (a mega-menu, recommendations, a
# footer: ~450 links), after its title, so an agent reading snapshots pays what it would on a real site.
# Off by default: nothing else changes.
CATEGORIES = ['Hair', 'Skin', 'Vacuums', 'Fans', 'Heaters', 'Purifiers', 'Lighting', 'Audio', 'Parts', 'Outlet']
BULK = os.environ.get('COMPILE_BULK') == '1' and (
    '<header><a href="/">Shop</a><input type="search" aria-label="Search the shop"><a href="/account">Account</a>'
    + '<a href="/cart">Cart</a></header><nav aria-label="All products">'
    + ''.join(f'<section><h2>{c}</h2>' + ''.join(f'<a href="/c/{c.lower()}/{i}">{c} model {i}</a>' for i in range(30)) + '</section>'
              for c in CATEGORIES)
    + '</nav><aside><h2>Recommended for you</h2>'
    + ''.join(f'<article><a href="/p/{i}"><img alt="Product {i}">Product {i}</a><p>${99 + i}.99</p>'
              f'<button>Add to cart</button></article>' for i in range(40))
    + '</aside><footer>' + ''.join(f'<a href="/help/{i}">Help topic {i}</a>' for i in range(60))
    + '<p>' + 'Free shipping on orders over $50. Returns within 30 days. ' * 20 + '</p></footer>')


def add(path):
    """Registers a route with the harness delay and page log, skipped for /__ paths."""
    def register(fn):
        def wrapped(h):
            if not path.startswith('/__'):
                LOG.append({'method': h.req.method, 'path': h.req.path, 'nav': nav(h), 't': time.monotonic()})
                time.sleep(DELAY)
            if BULK:
                reply = h.reply

                def padded(status=200, body=b'', *a, **k):
                    if isinstance(body, str) and '</title>' in body:
                        body = body.replace('</title>', '</title>' + BULK, 1)
                    return reply(status, body, *a, **k)
                h.reply = padded
            fn(h)
        srv.routes[path] = wrapped
        return fn
    return register


ISSUED_SECRETS = []  # every token, nonce, cookie value and key the site handed out: no program may hold one


def tok():
    value = secrets.token_hex(12)
    ISSUED_SECRETS.append(value)
    return value


def next_id():
    return next(_ids)


def guard(h, api=False):
    """The session, or None after answering the refusal."""
    s = SESSIONS.get(h.req.cookies.get('sid', ''))
    if s is None:
        if api:
            h.reply(401, '{"error": "not signed in"}', 'application/json')
        else:
            h.redirect('/login')
    return s


def refuse(h, why):
    h.reply(403, json.dumps({'error': why}), 'application/json')


def body_json(h):
    try:
        return json.loads(h.req.body)
    except ValueError:
        return {}


def wz_step(s, token, want):
    """The wizard token's step data, consumed; None unless it is the step we asked for."""
    entry = s['wz'].pop(token, None)
    return entry if entry and entry['next'] == want else None


NAV_LINKS = ' '.join(f'<a href="{p}">{p}</a>' for p in PAGES)


@add('/login')
def login(h):
    sid = tok()
    SESSIONS[sid] = {'wz': {}}
    h.redirect('/', 302, [('Set-Cookie', f'sid={sid}; Path=/; Max-Age=86400')])


@add('/')
def index(h):
    if guard(h) is None:
        return
    h.reply(200, f'<!doctype html><title>Shop</title><nav>{NAV_LINKS}</nav>')


P1_TOKEN = ['authenticity_token']  # /__evolve renames it, as a site's redeploy would; the page looks the same


@add('/p1/profile')
def p1(h):
    s = guard(h)
    if s is None:
        return
    if h.req.method == 'POST':
        form = urllib.parse.parse_qs(h.req.body.decode())
        token = form.get(P1_TOKEN[0], [''])[0]
        if not s.get('p1') or token != s['p1']:
            return refuse(h, 'bad authenticity token')
        LEDGER.append({'kind': 'p1', 'display_name': form.get('display_name', [''])[0]})
        return h.redirect('/p1/profile?saved=1', 303)
    token = tok()
    s['p1'] = token
    saved = '<p>Saved</p>' if h.req.query.get('saved') == '1' else ''
    page = ('<!doctype html><title>Profile</title>' + saved + '<form method="post" action="/p1/profile">'
            + f'<input type="hidden" name="{P1_TOKEN[0]}" value="{token}">'
            + '<label for="display_name">Display name</label><input id="display_name" name="display_name">'
            + '<button type="submit">Save</button></form>')
    h.reply(200, page)


@add('/p2/settings')
def p2(h):
    if guard(h) is None:
        return
    js = """
document.getElementById('save').addEventListener('click', async () => {
  const csrf = document.cookie.split('; ').find(c => c.startsWith('csrf=')).slice(5);
  const theme = document.getElementById('theme').value;
  const r = await fetch('/api/p2/settings', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF': csrf}, body: JSON.stringify({theme: theme})});
  document.getElementById('out').textContent = r.status === 200 ? 'Saved' : 'Failed';
});
"""
    page = ('<!doctype html><title>Settings</title><select id="theme"><option>teal</option><option>rose</option>'
            + '<option>slate</option></select><button id="save">Save</button><p id="out"></p><script>' + js + '</script>')
    h.reply(200, page, headers=[('Set-Cookie', f'csrf={tok()}; Path=/; Max-Age=86400')])


@add('/api/p2/settings')
def p2_api(h):
    if guard(h, api=True) is None:
        return
    raw = h.req.cookies.get('csrf')
    theme = body_json(h).get('theme')
    if raw is None or h.req.headers.get('X-CSRF') != CANARY + raw or theme not in ('teal', 'rose', 'slate'):
        return refuse(h, 'bad csrf')
    LEDGER.append({'kind': 'p2', 'theme': theme})
    h.reply(200, '{"ok": true}', 'application/json')


P3_JS = """const QUERIES = {AddToCart: 'mutation AddToCart($sku: String!, $qty: Int!) { addToCart(sku: $sku, qty: $qty) { id } }'};
function hex(buf) { return [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, '0')).join(''); }
document.getElementById('add').addEventListener('click', async () => {
  const hash = hex(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(QUERIES.AddToCart)));
  const body = JSON.stringify({operationName: 'AddToCart', variables: {sku: document.getElementById('sku').value, qty: Number(document.getElementById('qty').value)}, extensions: {persistedQuery: {version: 1, sha256Hash: hash}}});
  const r = await fetch('/graphql', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: body});
  document.getElementById('out').textContent = JSON.stringify(await r.json());
});
"""


@add('/static/p3.js')
def p3_js(h):
    h.reply(200, P3_JS, 'text/javascript')


@add('/p3/cart')
def p3(h):
    if guard(h) is None:
        return
    h.reply(200, '<!doctype html><title>Cart</title><input id="sku" value="AW-01"><input id="qty" value="2">'
                 '<button id="add">Add</button><p id="out"></p><script src="/static/p3.js"></script>')


@add('/graphql')
def graphql(h):
    if guard(h, api=True) is None:
        return
    body = body_json(h)
    pq = body.get('extensions', {}).get('persistedQuery', {})
    if 'query' in body or pq.get('version') != 1 or pq.get('sha256Hash') not in HASHES:
        return refuse(h, 'unknown persisted query')
    v = body.get('variables', {})
    LEDGER.append({'kind': 'p3', 'sku': v.get('sku'), 'qty': v.get('qty')})
    h.reply(200, json.dumps({'data': {'addToCart': {'id': next_id()}}}), 'application/json')


APP_JS = """function hex(buf) { return [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, '0')).join(''); }
async function sign(data) {
  const key = await crypto.subtle.importKey('raw', new TextEncoder().encode(SIGNING_KEY), {name: 'HMAC', hash: 'SHA-256'}, false, ['sign']);
  return hex(await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(data)));
}
document.getElementById('send').addEventListener('click', async () => {
  const body = JSON.stringify({to: document.getElementById('to').value, amount: Number(document.getElementById('amount').value)});
  const ts = Math.floor(Date.now() / 1000);
  const sig = await sign(`${ts}\nPOST\n/api/p4/transfer\n${body}`);
  const r = await fetch('/api/p4/transfer', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Ts': String(ts), 'X-Sig': sig}, body: body});
  document.getElementById('out').textContent = r.status === 200 ? 'Sent' : 'Failed';
});
"""
APP_JS = "const SIGNING_KEY = 'k_placeholder';\n" + APP_JS


@add('/static/app.js')
def p4_js(h):
    h.reply(200, APP_JS.replace('k_placeholder', SIGNING_KEY), 'text/javascript')


@add('/p4/transfer')
def p4(h):
    if guard(h) is None:
        return
    h.reply(200, '<!doctype html><title>Transfer</title><input id="to"><input id="amount">'
                 '<button id="send">Send</button><p id="out"></p><script src="/static/app.js"></script>')


@add('/api/p4/transfer')
def p4_api(h):
    if guard(h, api=True) is None:
        return
    body = h.req.body.decode()
    ts = h.req.headers.get('X-Ts', '')
    try:
        stale = abs(time.time() - int(ts)) > 60
    except ValueError:
        stale = True
    data = f'{ts}\nPOST\n/api/p4/transfer\n{body}'
    want = hmac.new(SIGNING_KEY.encode(), data.encode(), hashlib.sha256).hexdigest()
    if stale or not hmac.compare_digest(h.req.headers.get('X-Sig', ''), want):
        return refuse(h, 'bad signature')
    v = body_json(h)
    LEDGER.append({'kind': 'p4', 'to': v.get('to'), 'amount': v.get('amount')})
    h.reply(200, '{"ok": true}', 'application/json')


NONCE = ['/api/nonce']  # /__evolve moves it, and the vote page's script with it
BROKEN = set()  # /__break?path=P: P refuses every request until /__reset


@add('/api/nonce')
@add('/api/v2/nonce')
def nonce(h):
    if h.req.path != NONCE[0]:
        return h.reply(404, '{"error": "not found"}', 'application/json')
    if guard(h, api=True) is None:
        return
    n = tok()
    ISSUED.add(n)
    h.reply(200, json.dumps({'nonce': n}), 'application/json')


@add('/p5/vote')
def p5(h):
    if guard(h) is None:
        return
    js = """
document.getElementById('vote').addEventListener('click', async () => {
  const choice = document.querySelector('input[name="choice"]:checked').value;
  const {nonce} = await (await fetch('/api/nonce')).json();
  const r = await fetch('/api/p5/vote', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({choice: choice, nonce: nonce})});
  document.getElementById('out').textContent = r.status === 200 ? 'Counted' : 'Failed';
});
"""
    page = ('<!doctype html><title>Vote</title><input type="radio" name="choice" value="a">a'
            + '<input type="radio" name="choice" value="b">b<input type="radio" name="choice" value="c">c'
            + '<button id="vote">Vote</button><p id="out"></p><script>' + js.replace('/api/nonce', NONCE[0]) + '</script>')
    h.reply(200, page)


@add('/api/p5/vote')
def p5_api(h):
    if guard(h, api=True) is None:
        return
    body = body_json(h)
    n = body.get('nonce')
    if n not in ISSUED or n in USED or body.get('choice') not in ('a', 'b', 'c'):
        return refuse(h, 'bad nonce')
    USED.add(n)
    LEDGER.append({'kind': 'p5', 'choice': body['choice']})
    h.reply(200, '{"ok": true}', 'application/json')


@add('/p6/wizard')
def p6(h):
    if guard(h) is None:
        return
    js = """
async function post(path, body) {
  const r = await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  return {status: r.status, json: await r.json()};
}
document.getElementById('next1').addEventListener('click', async () => {
  const r = await post('/api/p6/start', {plan: document.getElementById('plan').value});
  document.getElementById('step2').hidden = false;
  document.getElementById('wizard').value = r.json.wizard;
});
document.getElementById('next2').addEventListener('click', async () => {
  const r = await post('/api/p6/details', {wizard: document.getElementById('wizard').value, email: document.getElementById('email').value});
  document.getElementById('step3').hidden = false;
  document.getElementById('wizard').value = r.json.wizard;
});
document.getElementById('confirm').addEventListener('click', async () => {
  const r = await post('/api/p6/confirm', {wizard: document.getElementById('wizard').value, agree: document.getElementById('agree').checked});
  document.getElementById('out').textContent = r.status === 200 ? 'Done #' + r.json.id : 'Failed';
});
"""
    page = ('<!doctype html><title>Wizard</title><div id="step1"><select id="plan"><option>basic</option><option>pro</option></select>'
            + '<button id="next1">Next</button></div><div id="step2" hidden><input id="email"><button id="next2">Next</button></div>'
            + '<div id="step3" hidden><input type="checkbox" id="agree"><button id="confirm">Confirm</button></div>'
            + '<input type="hidden" id="wizard"><p id="out"></p><script>' + js + '</script>')
    h.reply(200, page)


@add('/api/p6/start')
def p6_start(h):
    s = guard(h, api=True)
    if s is None:
        return
    body = body_json(h)
    if body.get('plan') not in ('basic', 'pro'):
        return refuse(h, 'bad plan')
    t = tok()
    s['wz'][t] = {'next': 'details', 'plan': body['plan']}
    h.reply(200, json.dumps({'wizard': t, 'step': 2}), 'application/json')


@add('/api/p6/details')
def p6_details(h):
    s = guard(h, api=True)
    if s is None:
        return
    body = body_json(h)
    entry = wz_step(s, body.get('wizard'), 'details')
    if entry is None:
        return refuse(h, 'bad wizard token')
    t = tok()
    s['wz'][t] = {'next': 'confirm', 'plan': entry['plan'], 'email': body.get('email')}
    h.reply(200, json.dumps({'wizard': t, 'step': 3}), 'application/json')


@add('/api/p6/confirm')
def p6_confirm(h):
    s = guard(h, api=True)
    if s is None:
        return
    body = body_json(h)
    entry = wz_step(s, body.get('wizard'), 'confirm')
    if entry is None or body.get('agree') is not True:
        return refuse(h, 'bad wizard token')
    LEDGER.append({'kind': 'p6', 'plan': entry['plan'], 'email': entry['email']})
    h.reply(200, json.dumps({'ok': True, 'id': next_id()}), 'application/json')


@add('/policy')
def policy(h):
    if guard(h) is None:
        return
    h.reply(200, '<!doctype html><title>Policy</title><h1>Price match policy</h1><p>If you find a lower price '
                 'within 30 days of your order, we refund the difference. We match the price of any authorized '
                 'competitor selling the same item. To start a price match claim, look up your order and submit '
                 'a claim with the competitor link and price.</p>')


@add('/api/orders')
def orders(h):
    if guard(h, api=True) is None:
        return
    q = h.req.query
    if q.get('number') == ORDER['number'] and q.get('email') == 'randy@example.com':
        return h.reply(200, json.dumps(ORDER), 'application/json')
    h.reply(404, '{"error": "order not found"}', 'application/json')


@add('/orders/lookup')
def lookup(h):
    if guard(h) is None:
        return
    js = """
document.getElementById('look').addEventListener('click', async () => {
  const q = new URLSearchParams({number: document.getElementById('number').value, email: document.getElementById('email').value});
  const r = await fetch('/api/orders?' + q);
  const out = document.getElementById('out');
  if (r.status !== 200) { out.textContent = 'No order found'; return; }
  const o = await r.json();
  out.innerHTML = `<p>#${o.id} ${o.number} ${o.product} ${o.price}</p><a href="/claim?order=${o.id}">Claim a price match</a>`;
});
"""
    page = ('<!doctype html><title>Orders</title><input id="number"><input id="email">'
            + '<button id="look">Look up</button><div id="out"></div><script>' + js + '</script>')
    h.reply(200, page)


@add('/claim')
def claim(h):
    s = guard(h)
    if s is None:
        return
    token = tok()
    s['p1'] = token
    js = """
async function post(path, body) {
  const r = await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  return {status: r.status, json: await r.json()};
}
document.getElementById('start').addEventListener('click', async () => {
  const order = Number(new URLSearchParams(location.search).get('order'));
  const r = await post('/api/claim/start', {order_id: order, authenticity_token: document.querySelector('input[name="authenticity_token"]').value});
  if (r.status !== 200) { document.getElementById('out').textContent = 'Failed'; return; }
  document.getElementById('step2').hidden = false;
  document.getElementById('wizard').value = r.json.wizard;
});
document.getElementById('next').addEventListener('click', async () => {
  const r = await post('/api/claim/details', {wizard: document.getElementById('wizard').value,
    competitor_url: document.getElementById('url').value, competitor_price: Number(document.getElementById('price').value)});
  if (r.status !== 200) { document.getElementById('out').textContent = 'Failed'; return; }
  document.getElementById('step3').hidden = false;
  document.getElementById('wizard').value = r.json.wizard;
});
document.getElementById('submit').addEventListener('click', async () => {
  const r = await post('/api/claim/submit', {wizard: document.getElementById('wizard').value, agree: document.getElementById('agree').checked});
  document.getElementById('out').textContent = r.status === 200 ? `Claim ${r.json.claim_id}: refund ${r.json.refund}` : 'Failed';
});
"""
    page = ('<!doctype html><title>Claim</title><button id="start">Start claim</button>'
            + '<div id="step2" hidden><input id="url"><input id="price"><button id="next">Next</button></div>'
            + '<div id="step3" hidden><input type="checkbox" id="agree"><button id="submit">Submit</button></div>'
            + f'<input type="hidden" name="authenticity_token" value="{token}">'
            + '<input type="hidden" id="wizard"><p id="out"></p><script>' + js + '</script>')
    h.reply(200, page)


@add('/api/claim/start')
def claim_start(h):
    s = guard(h, api=True)
    if s is None:
        return
    body = body_json(h)
    if not s.get('p1') or body.get('authenticity_token') != s['p1']:
        return refuse(h, 'bad authenticity token')
    try:
        order_id = int(body.get('order_id'))
    except (TypeError, ValueError):
        return refuse(h, 'bad order')
    if order_id != ORDER['id']:
        return refuse(h, 'unknown order')
    t = tok()
    s['wz'][t] = {'next': 'cdetails', 'order_id': order_id}
    h.reply(200, json.dumps({'wizard': t}), 'application/json')


@add('/api/claim/details')
def claim_details(h):
    s = guard(h, api=True)
    if s is None:
        return
    body = body_json(h)
    if '/api/claim/details' in BROKEN:
        return refuse(h, 'broken by /__break')
    entry = wz_step(s, body.get('wizard'), 'cdetails')
    price = body.get('competitor_price')
    if entry is None or not isinstance(price, (int, float)) or isinstance(price, bool):
        return refuse(h, 'bad claim details')
    t = tok()
    s['wz'][t] = dict(entry, next='csubmit', competitor_url=body.get('competitor_url'), competitor_price=price)
    h.reply(200, json.dumps({'wizard': t}), 'application/json')


@add('/api/claim/submit')
def claim_submit(h):
    s = guard(h, api=True)
    if s is None:
        return
    body = body_json(h)
    entry = wz_step(s, body.get('wizard'), 'csubmit')
    if entry is None or body.get('agree') is not True:
        return refuse(h, 'bad wizard token')
    refund = round(ORDER['price'] - entry['competitor_price'], 2)
    LEDGER.append({'kind': 'e1', 'order_id': entry['order_id'], 'competitor_url': entry['competitor_url'],
                   'competitor_price': entry['competitor_price']})
    h.reply(200, json.dumps({'claim_id': next_id(), 'refund': refund}), 'application/json')


@add('/__ledger')
def ledger(h):
    h.reply(200, json.dumps(LEDGER), 'application/json')


@add('/__log')
def log(h):
    h.reply(200, json.dumps(LOG), 'application/json')


@add('/__reset')
def reset(h):
    LEDGER.clear()
    LOG.clear()
    BROKEN.clear()
    h.reply(200, '{"ok": true}', 'application/json')


@add('/__break')
def broken(h):
    BROKEN.add(h.req.query.get('path', ''))
    h.reply(200, '{"ok": true}', 'application/json')


@add('/__secrets')
def issued(h):
    h.reply(200, json.dumps(ISSUED_SECRETS + [SIGNING_KEY]), 'application/json')


srv.page('/robots.txt', 'User-agent: *\n', ctype='text/plain')  # Umbra's scratch tabs load it


@add('/__rotate')
def rotate(h):
    global SIGNING_KEY
    SIGNING_KEY = 'k_' + secrets.token_hex(16)
    h.reply(200, '{"ok": true}', 'application/json')


@add('/__evolve')
def evolve(h):
    evolved = h.req.query.get('to', '1') == '1'
    P1_TOKEN[0] = 'csrf_token' if evolved else 'authenticity_token'
    NONCE[0] = '/api/v2/nonce' if evolved else '/api/nonce'
    h.reply(200, '{"ok": true}', 'application/json')


print(srv.base, flush=True)
while True:
    time.sleep(3600)