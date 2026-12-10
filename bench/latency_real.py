#!/usr/bin/env python3
"""Where a CLI command spends its time end to end, on a local page, as an agent runs it (one process per command).

    python3 bench/latency_real.py [--runs 20] [--gap 0.7] [--umbra PATH] [--label NAME] [--write]

oneshot read   `read URL` with no daemon: process start, store lock, WebKit start, load, script, print
cold open      `open URL` with no daemon: the above plus spawning the daemon
open           `open URL` with the daemon running
snapshot       `snapshot --interactive` with the daemon running
read           `read URL` with the daemon running (the one-shot contract through the daemon)
tabs           `tabs` with the daemon running: process start and the socket round trip alone
--gap is the pause before each run, as between an agent's turns: the daemon makes its spare tab ready
half a second after a tab opens. Uses a throwaway UMBRA_PROFILE with UMBRA_IDLE=60 and deletes it afterwards. --write appends a
section to docs/evaluation/latency/REAL.md.
"""
import argparse
import datetime
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tests'))
import test_umbra as base  # noqa: E402
from server import Server  # noqa: E402

OUT = REPO / 'docs/evaluation/latency/REAL.md'
PAGE = ('<title>Real page</title><h1>Orders</h1>' + ''.join(
    f'<p><a href="/o{i}">Order {i}</a> <button>Refund {i}</button> <input name="n{i}"></p>' for i in range(60)))


def timed(profile, *args, input=None):
    start = time.perf_counter()
    result = base.umbra(*args, profile=profile, input=input)
    assert result.code == 0, (args, result.code, result.err[-300:])
    return (time.perf_counter() - start) * 1000


def p95(values):
    return sorted(values)[min(len(values) - 1, int(len(values) * 0.95))]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--runs', type=int, default=20)
    parser.add_argument('--gap', type=float, default=0.7)
    parser.add_argument('--umbra', default=base.UMBRA)
    parser.add_argument('--label', default='current')
    parser.add_argument('--write', action='store_true')
    options = parser.parse_args()
    base.UMBRA = options.umbra
    site = Server()
    site.page('/', PAGE)
    url = site.url('/')
    profile = base.new_profile()
    rows = {}

    def sample(name, run, setup=None, after=None):
        values = []
        for i in range(options.runs + 2):
            if setup:
                setup()
            time.sleep(options.gap)
            ms = run()
            if after:
                after()
            if i >= 2:
                values.append(ms)
        rows[name] = values

    stop = lambda: base.umbra('stop', profile=profile)  # noqa: E731
    try:
        sample('oneshot read', lambda: timed(profile, 'read', url, input='return document.title'), setup=stop)
        sample('cold open', lambda: timed(profile, 'open', url), setup=stop, after=stop)
        timed(profile, 'open', url)
        sample('open', lambda: timed(profile, 'open', url))
        sample('snapshot', lambda: timed(profile, 'snapshot', '--interactive'))
        sample('read', lambda: timed(profile, 'read', url, input='return document.title'))
        sample('tabs', lambda: timed(profile, 'tabs'))
    finally:
        stop()
        site.close()
    lines = [f'### {options.label} ({datetime.date.today()}, {platform.mac_ver()[0]}, {options.runs} runs after 2 warmups, {options.gap}s gap)', '',
             '| command | p50 ms | p95 ms | min ms |', '|---|---:|---:|---:|']
    for name, values in rows.items():
        lines.append(f'| {name} | {statistics.median(values):.0f} | {p95(values):.0f} | {min(values):.0f} |')
    text = '\n'.join(lines) + '\n'
    print(text)
    if options.write:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        with OUT.open('a') as out:
            out.write(('' if OUT.exists() and OUT.stat().st_size else '# Latency on a local page, one CLI process per command\n\n') + text + '\n')


if __name__ == '__main__':
    main()
