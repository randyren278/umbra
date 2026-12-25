"""The shop the call-count bench runs on: 127.0.0.1 only, 50 ms per request, every write kept in a ledger.
Prints its address, then serves until killed. `python3 bench/calls/shop.py`"""
import html, http.server, json, sys, threading, time, urllib.parse

P = {  # id: name, category, price, shipping, stock, rating, warranty
    'k1': ('Aero Kettle', 'kitchen', 64.50, 5.00, 7, 4.1, '3 years'), 'k2': ('Boil Kettle', 'kitchen', 31.00, 9.00, 3, 3.2, '1 year'),
    'l1': ('Nova Lamp', 'desk', 42.00, 4.00, 0, 4.6, '2 years'), 'l2': ('Halo Lamp', 'desk', 39.00, 12.50, 5, 4.4, '18 months'),
    'l3': ('Dune Lamp', 'desk', 44.00, 3.00, 9, 4.0, '2 years'), 'a1': ('Pulse Speaker', 'audio', 89.00, 6.00, 4, 4.2, '1 year'),
    'a2': ('Reed Headphones', 'audio', 79.00, 0.00, 2, 4.8, '2 years'), 'a3': ('Mono Radio', 'audio', 55.00, 7.00, 6, 3.9, '1 year'),
    'a4': ('Grand Speaker', 'audio', 240.00, 0.00, 8, 4.9, '5 years'), 'd1': ('Oak Tray', 'desk', 18.00, 4.00, 11, 4.3, 'none')}
ORDERS = [(5000 + i, ['shipped', 'refunded', 'delivered', 'delivered', 'processing'][(i * 7 + i // 4) % 5], 20 + (i * 37) % 90) for i in range(32)]
REVIEWS = {k: [(i * 3 + ord(k[0]) + int(k[1])) % 5 + 1 for i in range(14)] for k in P}
LEDGER, LOCK = [], threading.Lock()
SETTINGS = {'display': 'Sam Reyes', 'language': 'en', 'digest': 'weekly', 'marketing': 'on', 'timezone': 'UTC'}


def page(title, body):
    return f'''<!doctype html><title>{title} - Tern Shop</title><nav><a href="/">Home</a> <a href="/orders">Orders</a> <a href="/support">Support</a>
<a href="/returns">Returns</a> <a href="/settings">Settings</a> <a href="/match">Price match</a></nav>
<form action="/search" aria-label="Search"><label>Search products <input name="q" required></label><button>Search</button></form><main><h1>{title}</h1>{body}</main>'''


def field(label, name, more=''):
    return f'<p><label>{label} <input name="{name}" {more}></label></p>'


def select(label, name, options, chosen=''):
    return f'<p><label>{label} <select name="{name}">' + ''.join(f'<option value="{v}"{" selected" if v == chosen else ""}>{t}</option>' for v, t in options) + '</select></label></p>'


def listing(items):
    return '<ul>' + ''.join(f'<li><a href="/p/{k}">{P[k][0]}</a> ${P[k][2]:.2f}</li>' for k in items) + '</ul>' if items else '<p>No products found.</p>'


def get(path, q):
    if path == '/':
        return page('Welcome', '<h2>Browse</h2><form action="/browse" aria-label="Filter">' + select('Category', 'category', [('', 'All'), ('kitchen', 'Kitchen'), ('desk', 'Desk'), ('audio', 'Audio')])
                    + field('Max price', 'max', 'type=number') + '<button>Show</button></form>')
    if path == '/search':
        return page('Results', listing([k for k in P if q.get('q', '').lower().strip() in P[k][0].lower()]))
    if path == '/browse':
        top = float(q.get('max') or 1e9)
        return page('Browse', listing([k for k in P if q.get('category', '') in ('', P[k][1]) and P[k][2] <= top]))
    if path.startswith('/p/') and path[3:] in P:
        k = path[3:]
        name, _, price, ship, stock, rating, warranty = P[k]
        buy = (f'<p>In stock: {stock}</p><form method="post" action="/cart" aria-label="Add to cart"><input type="hidden" name="id" value="{k}">' + field('Quantity', 'qty', 'type=number value=1') + '<button>Add to cart</button></form>'
               if stock else f'<p>Out of stock</p><form method="post" action="/notify" aria-label="Notify me"><input type="hidden" name="id" value="{k}">' + field('Email', 'email', 'type=email required') + '<button>Notify me</button></form>')
        return page(name, f'<p>Price: ${price:.2f}</p><p>Shipping: ${ship:.2f}</p><p>Rating: {rating} / 5</p><p>Warranty: {warranty}</p>{buy}<h2>Reviews</h2><div id="reviews">Loading reviews…</div>'
                    f'<script>setTimeout(async () => {{ const r = await (await fetch("/reviews/{k}")).json(); document.getElementById("reviews").innerHTML = "<ol>" + r.map(n => `<li>${{n}} star${{n > 1 ? "s" : ""}}</li>`).join("") + "</ol>"; }}, 700)</script>')
    if path == '/orders':
        n = int(q.get('page') or 1)
        rows = ''.join(f'<tr><td>{o}</td><td>{s}</td><td>${t}.00</td></tr>' for o, s, t in ORDERS[(n - 1) * 8:n * 8])
        return page('Orders', f'<p>Page {n} of 4</p><table><tr><th>Order</th><th>Status</th><th>Total</th></tr>{rows}</table>' + (f'<a href="/orders?page={n + 1}">Next page</a>' if n < 4 else ''))
    if path == '/support':
        return page('Contact support', '<form method="post" action="/support" aria-label="New ticket">' + field('Order number', 'order', 'required') + select('Topic', 'topic', [('', 'Choose one'), ('damage', 'Damaged item'), ('late', 'Late delivery'), ('bill', 'Billing')])
                    + select('Priority', 'priority', [('normal', 'Normal'), ('high', 'High')]) + '<p><label>Message <textarea name="message" required></textarea></label></p><p><label><input type="checkbox" name="callback" value="yes"> Call me back</label></p><button>Send ticket</button></form>')
    if path == '/returns':
        return page('Start a return', '<form method="post" action="/returns/items" aria-label="Find order">' + field('Order number', 'order', 'required') + '<button>Continue</button></form>')
    if path == '/settings':
        s = SETTINGS
        return page('Settings', '<form method="post" action="/settings" aria-label="Settings">' + field('Display name', 'display', f'value="{s["display"]}"') + select('Language', 'language', [('en', 'English'), ('fr', 'French'), ('de', 'German')], s['language'])
                    + select('Email digest', 'digest', [('daily', 'Daily'), ('weekly', 'Weekly'), ('never', 'Never')], s['digest']) + select('Time zone', 'timezone', [('UTC', 'UTC'), ('PST', 'Pacific'), ('EST', 'Eastern')], s['timezone'])
                    + '<p><label><input type="checkbox" name="marketing"' + (' checked' if s["marketing"] else '') + '> Marketing emails</label></p><button>Save settings</button></form>')
    if path == '/match':
        return page('Price match', '<form method="post" action="/match" aria-label="Price match">' + field('Order number', 'order', 'required') + field('Competitor URL', 'url', 'required') + field('Their price', 'price', 'required') + '<button>Check claim</button></form>')
    return None


def post(path, f):
    """The answer to a form, and what it adds to the ledger (None for a step that only leads on)."""
    e = {k: html.escape(v, quote=True) for k, v in f.items()}
    if path == '/cart':
        return page('Cart', f'<p role="status">Added {e["qty"]} × {P[f["id"]][0]} to your cart. Reference C-{f["id"]}-{e["qty"]}</p>'), {'kind': 'cart', **f}
    if path == '/notify':
        return page('Noted', '<p role="status">We will email you when it is back. Reference N-318</p>'), {'kind': 'notify', **f}
    if path == '/support':
        return page('Ticket sent', '<p role="status">Your ticket is T-7741.</p>'), {'kind': 'ticket', **f}
    if path == '/settings':
        SETTINGS.update({'marketing': '', **f})
        return page('Settings', '<p role="status">Settings saved.</p>'), {'kind': 'settings', **f}
    keep = ''.join(f'<input type="hidden" name="{k}" value="{v}">' for k, v in e.items())
    if path == '/returns/items':
        return page('Choose item', f'<form method="post" action="/returns/reason" aria-label="Choose item">{keep}' + select('Item', 'item', [('', 'Choose'), ('i1', 'Oak Tray'), ('i2', 'Halo Lamp')]) + '<button>Continue</button></form>'), None
    if path == '/returns/reason':
        return page('Reason and refund', f'<form method="post" action="/returns/done" aria-label="Reason">{keep}' + select('Reason', 'reason', [('', 'Choose'), ('broken', 'Arrived broken'), ('wrong', 'Wrong item')]) + select('Refund to', 'refund', [('card', 'Original card'), ('credit', 'Store credit')]) + '<button>Submit return</button></form>'), None
    if path == '/returns/done':
        return page('Return booked', '<p role="status">Return R-2093 is booked.</p>'), {'kind': 'return', **f}
    if path == '/match':
        return page('Confirm claim', f'<form method="post" action="/match/confirm" aria-label="Confirm claim">{keep}<p><label><input type="checkbox" name="agree" value="yes" required> I agree to the terms</label></p><button>File claim</button></form>'), None
    if path == '/match/confirm':
        return page('Claim filed', '<p role="status">Claim M-5520 is filed.</p>'), {'kind': 'match', **f}
    return None, None


class Shop(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_):
        pass

    def send(self, status, body, kind='text/html; charset=utf-8'):
        data = body.encode()
        self.send_response(status)
        for k, v in (('Content-Type', kind), ('Content-Length', str(len(data))), ('Cache-Control', 'no-store')):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == '/__ledger':
            return self.send(200, json.dumps(LEDGER), 'application/json')
        time.sleep(0.05)
        if url.path.startswith('/reviews/') and url.path[9:] in P:
            return self.send(200, json.dumps(REVIEWS[url.path[9:]]), 'application/json')
        body = get(url.path, dict(urllib.parse.parse_qsl(url.query)))
        self.send(200 if body else 404, body or 'not found')

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('Content-Length') or 0)).decode()
        if self.path == '/__reset':
            LEDGER.clear()
            return self.send(200, '{}', 'application/json')
        time.sleep(0.05)
        body, entry = post(self.path, dict(urllib.parse.parse_qsl(raw)))
        if entry:
            with LOCK:
                LEDGER.append(entry)
        self.send(200 if body else 404, body or 'not found')


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):  # HTTPServer's own looks the host name up, which can take seconds
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = '127.0.0.1', self.server_address[1]


if __name__ == '__main__':
    server = Server(('127.0.0.1', 0), Shop)
    print(f'http://127.0.0.1:{server.server_port}', flush=True)
    server.serve_forever()
