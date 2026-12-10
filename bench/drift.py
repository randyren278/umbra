"""A proxy in front of Northwind Ops that simulates a site redesign, for bench/muscle_memory.py.

Level 0 passes pages through. 1 renames element ids, 2 also changes button labels, 3 also renames
the Teal theme swatch to Lagoon, 4 also rewords the "Settings saved." confirmation. POST /__drift
{"level": n} sets the level.
"""
import http.client
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

L1 = [('id="username"', 'id="login-user"'), ('for="username"', 'for="login-user"'),
      ('id="password"', 'id="login-pass"'), ('for="password"', 'for="login-pass"'),
      ('display-name', 'profile-display'), ('id="save"', 'id="commit"'), ("getElementById('save')", "getElementById('commit')"),
      ('id="refund"', 'id="issue-refund"'), ("getElementById('refund')", "getElementById('issue-refund')")]
L2 = [('type="submit">Sign in</button>', 'type="submit">Log in</button>'), ('Save changes</button>', 'Save</button>'),
      ('Refund order</button>', 'Issue refund</button>')]
L3 = [('["Teal", "#0d9488"]', '["Lagoon", "#0d9488"]')]
L4 = [("'Settings saved.'", "'Saved.'")]  # a confirmation reworded: a replay can't tell the save worked
LEVELS = [L1, L2, L3, L4]


def start(origin):
    """Starts the proxy for `origin` (http://127.0.0.1:port) on a free port; returns (server, base URL)."""
    up = urllib.parse.urlparse(origin)
    level = [0]

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):
            pass

        def forward(self):
            body = self.rfile.read(int(self.headers.get('Content-Length') or 0)) or None
            if self.path == '/__drift':
                level[0] = json.loads(body)['level']
                self.send_response(204)
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            conn = http.client.HTTPConnection(up.hostname, up.port)
            headers = {k: v for k, v in self.headers.items() if k.lower() not in ('host', 'accept-encoding')}
            conn.request(self.command, self.path, body, headers)
            reply = conn.getresponse()
            data = reply.read()
            conn.close()
            if 'text/html' in (reply.getheader('Content-Type') or '') and level[0]:
                page = data.decode()
                for subs in LEVELS[:level[0]]:
                    for a, b in subs:
                        page = page.replace(a, b)
                data = page.encode()
            self.send_response(reply.status)
            for k, v in reply.getheaders():
                if k.lower() not in ('content-length', 'transfer-encoding', 'connection'):
                    self.send_header(k, v)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = forward

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f'http://127.0.0.1:{server.server_address[1]}'
