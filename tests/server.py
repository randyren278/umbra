"""Threaded HTTP servers on 127.0.0.1 for the Umbra end-to-end tests.

Each Server listens on a free port, maps paths to handlers and logs every request with a
monotonic timestamp, so tests can assert what Umbra sent and in what order.

Every cookie value a Server sends starts with CANARY, so the harness can tell a printed or logged
cookie value from anything else: a cookie value must never leave Umbra. Request.cookies strips it again, so a route
sees the values it set.
"""
import errno
import http.server
import secrets
import socket
import threading
import time
import urllib.parse
from http.cookies import SimpleCookie

CANARY = 'canary-' + secrets.token_hex(6) + '-'


class Request:
    def __init__(self, handler, body):
        url = urllib.parse.urlsplit(handler.path)
        self.t = time.monotonic()
        self.method = handler.command
        self.path = url.path
        self.query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        self.headers = handler.headers
        self.body = body
        jar = SimpleCookie(handler.headers.get('Cookie', ''))
        self.cookies = {name: morsel.value.removeprefix(CANARY) for name, morsel in jar.items()}

    def __repr__(self):
        return f'<{self.method} {self.path} {self.query or ""}>'


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        length = int(self.headers.get('Content-Length') or 0)
        self.req = Request(self, self.rfile.read(length) if length else b'')
        owner = self.server.owner
        time.sleep(owner.delays.get(self.req.path, 0))  # a test's slow arrival, e.g. a slow runner's window load
        owner.log.append(self.req)
        route = owner.routes.get(self.req.path)
        try:
            if route is None:
                self.reply(404, 'not found', 'text/plain')
            else:
                route(self)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Umbra hung up first, e.g. at its timeout

    do_POST = do_HEAD = do_GET

    def reply(self, status=200, body=b'', ctype='text/html; charset=utf-8', headers=()):
        """Sends a whole response; headers is a list of pairs so Set-Cookie can repeat."""
        if isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        for name, value in headers:
            if name.lower() == 'set-cookie':
                pair, sep, rest = value.partition(';')
                key, _, val = pair.partition('=')
                value = f'{key}={CANARY}{val}{sep}{rest}' if val else value  # an empty value clears a cookie: keep it empty
            self.send_header(name, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def send_all(self, data, chunk=1 << 16):
        """Writes data to the connection, waiting out ENOBUFS: a loaded runner's loopback ran out of buffers
        mid-download once, the write raised, and the dropped connection failed the download (#127). send() says how
        much went out, so a retry never sends a byte twice, as one after a failed sendall() could."""
        view, sent = memoryview(data), 0
        while sent < len(view):
            try:
                sent += self.connection.send(view[sent:sent + chunk])
            except OSError as e:
                if e.errno != errno.ENOBUFS:
                    raise
                time.sleep(.01)

    def redirect(self, location, status=302, headers=()):
        self.reply(status, '', 'text/plain', [('Location', location), *headers])

    def stall(self):
        """Never answers (until the server closes)."""
        self.server.owner.closing.wait(120)


class Local(http.server.ThreadingHTTPServer):
    def server_bind(self):
        # HTTPServer's own looks up 127.0.0.1's name, which takes 30 s and more on CI's runners: long
        # enough for the daemon to drop a test's idle connection (Server.swift reads with a 30 s timeout).
        http.server.socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Server:
    def __init__(self):
        self.routes = {}
        self.log = []
        self.delays = {}  # path -> seconds the request is held before it is logged and answered
        self.closing = threading.Event()
        self.httpd = Local(('127.0.0.1', 0), Handler)
        self.httpd.daemon_threads = True
        self.httpd.owner = self
        self.port = self.httpd.server_address[1]
        self.base = f'http://127.0.0.1:{self.port}'
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, path, host='127.0.0.1'):
        return f'http://{host}:{self.port}{path}'

    def route(self, path):
        def register(fn):
            self.routes[path] = fn
            return fn
        return register

    def page(self, path, body, status=200, ctype='text/html; charset=utf-8', headers=()):
        self.routes[path] = lambda h: h.reply(status, body, ctype, headers)

    def requests(self, path=None):
        return [r for r in list(self.log) if path is None or r.path == path]

    def wait_for(self, path, timeout=20, count=1):
        """The count-th request for path, once it arrives."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if len(self.requests(path)) >= count:
                return self.requests(path)[count - 1]
            time.sleep(0.02)
        raise AssertionError(f'{len(self.requests(path))} of {count} requests for {path} within {timeout}s')

    def close(self):
        self.closing.set()
        self.httpd.shutdown()
        self.httpd.server_close()


def free_port():
    """A port with nothing listening on it, for unreachable-server cases."""
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]
