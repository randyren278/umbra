#!/usr/bin/env python3
"""Real-path latency: a CLI call (process spawn, daemon round trip, print) against the same request
sent straight to the daemon's unix socket, which is what the README's benchmark panel measures.

    UMBRA=path/to/umbra python3 bench/cli_vs_socket.py [--runs 20] [--out DIR]

Local page on 127.0.0.1, throwaway profile, no real sites. Writes DIR/latency.json and a Markdown table beside it.
"""
import argparse
import json
import platform
import socket
import statistics
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tests'))
import test_umbra as base
from server import Server

OUT = ROOT / 'docs/evaluation/observation-tasks'
PAGE = '<title>Latency</title><h1>Latency page</h1>' + '<p>row</p>' * 200 + '<button id=b onclick="this.dataset.n=1">Go</button>'
READ = 'return document.title'


def socket_call(profile, command, args):
    path = base.LOCKS / f'daemon-{profile}.sock'
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(60)
    s.connect(str(path))
    start = time.perf_counter()
    s.sendall(json.dumps({'id': '1', 'command': command, 'args': args}).encode() + b'\n')
    buf = b''
    while not buf.endswith(b'\n'):
        chunk = s.recv(65536)
        if not chunk:
            break
        buf += chunk
    took = (time.perf_counter() - start) * 1000
    s.close()
    reply = json.loads(buf)
    assert reply.get('ok'), reply
    return took


def cli_call(profile, *args, stdin=None):
    start = time.perf_counter()
    r = base.umbra(*args, profile=profile, input=stdin, timeout=60)
    assert r.code == 0, (args, r.err)
    return (time.perf_counter() - start) * 1000


def stats(xs):
    xs = sorted(xs)
    return {'median': round(statistics.median(xs), 1), 'p95': round(xs[min(len(xs) - 1, int(len(xs) * 0.95))], 1), 'n': len(xs)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--runs', type=int, default=20)
    ap.add_argument('--out', default=str(OUT))
    args = ap.parse_args()
    srv = Server()
    srv.page('/p', PAGE)
    url = srv.url('/p')
    profile = base.new_profile()
    results = {}
    try:
        cold = []
        for _ in range(3):
            base.umbra('stop', profile=profile, timeout=20)
            time.sleep(0.5)
            cold.append(cli_call(profile, 'open', url))
        results['cold first command (open)'] = {'cli': stats(cold), 'socket': None}
        cli_call(profile, 'snapshot')
        ops = [
            ('open (warm)', lambda: cli_call(profile, 'open', url), lambda: socket_call(profile, 'open', {'url': url})),
            ('snapshot', lambda: cli_call(profile, 'snapshot'), lambda: socket_call(profile, 'snapshot', {})),
            ('click', lambda: cli_call(profile, 'click', 'e1'), lambda: socket_call(profile, 'click', {'target': 'e1'})),
            ('read', lambda: cli_call(profile, 'read', url, stdin=READ),
             lambda: socket_call(profile, 'read', {'url': url, 'script': READ, 'wait': 0, 'timeout': 60})),
        ]
        for name, cli, sock in ops:
            if name == 'click':  # refs belong to the page that was snapshotted
                cli_call(profile, 'open', url)
                cli_call(profile, 'snapshot')
            cli(), sock()  # warm
            c, s = [], []
            for _ in range(args.runs):  # interleaved, so drift hits both alike
                c.append(cli())
                s.append(sock())
            results[name] = {'cli': stats(c), 'socket': stats(s)}
    finally:
        base.umbra('stop', profile=profile, timeout=20)
        srv.close()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    v = subprocess.run([base.UMBRA, '--version'], capture_output=True, text=True).stdout.strip()
    meta = {'umbra': v, 'date': date.today().isoformat(), 'machine': platform.platform(), 'runs': args.runs}
    (out / 'latency.json').write_text(json.dumps({**meta, 'results': results}, indent=2) + '\n')
    rows = '| Command | CLI median ms | CLI p95 | Socket median ms | Socket p95 | CLI / socket |\n|---|---|---|---|---|---|\n'
    for name, r in results.items():
        s = r['socket']
        rows += f'| {name} | {r["cli"]["median"]} | {r["cli"]["p95"]} | ' + (
            f'{s["median"]} | {s["p95"]} | {r["cli"]["median"] / s["median"]:.0f}x |\n' if s else '- | - | - |\n')
    (out / 'latency.md').write_text(
        '# CLI latency against the socket\n\n'
        'The same request two ways on a local 127.0.0.1 page: `umbra <command>` as an agent runs it (process start, daemon round trip, '
        'print) and the JSON line sent straight to the daemon socket, which the README’s benchmark panel reports. Interleaved runs, '
        f'{meta["runs"]} per cell after one warm-up; cold is 3 runs against a stopped daemon. Build `{v}`, {meta["date"]}, {meta["machine"]}. '
        'One machine, not idle. A real site adds its own load time to every `open` and `read`, and an agent adds model time per step '
        '(seconds), so neither column is the time an agent waits. Run it with `python3 bench/cli_vs_socket.py`.\n\n' + rows)
    print(rows)


if __name__ == '__main__':
    main()
