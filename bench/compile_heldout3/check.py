#!/usr/bin/env python3
"""Drives every errand on the held-out site through Umbra and checks what landed in the ledger."""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from errands import DEFAULTS, ERRANDS, EXPECTED, RERUN

UMBRA = os.path.abspath(os.path.join(HERE, '..', '..', 'build', 'Umbra.app', 'Contents', 'MacOS', 'umbra'))
TAB = 'w'


class Fail(Exception):
    pass


def tab(*args):
    done = subprocess.run([UMBRA, *args, '--tab', TAB], capture_output=True, text=True, timeout=120)
    if done.returncode != 0:
        raise Fail('umbra %s: %s' % (' '.join(args), (done.stderr or done.stdout).strip()))
    return done.stdout


def harness(base, method, path):
    request = urllib.request.Request(base + path, data=b'' if method == 'POST' else None, method=method)
    try:
        return json.loads(urllib.request.urlopen(request).read())
    except urllib.error.HTTPError as error:
        raise Fail('%s %s: %s' % (method, path, error.code))


def ledger_entry(base, count):
    """The entry the errand appended, once it lands."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        entries = harness(base, 'GET', '/__ledger')
        if len(entries) > count:
            return entries[count:]
        time.sleep(0.1)
    return []


def run(kind, base, values):
    before = len(harness(base, 'GET', '/__ledger'))
    ERRANDS[kind](tab, base, values)
    return ledger_entry(base, before)


def main():
    profile = os.environ.get('UMBRA_PROFILE')
    if not profile or profile == 'default':
        raise Fail('set UMBRA_PROFILE to a throwaway lane profile: the default one is the owner\'s')
    site = subprocess.Popen([sys.executable, os.path.join(HERE, 'site.py')],
                            stdout=subprocess.PIPE, text=True)
    failures = []
    try:
        base = site.stdout.readline().strip()
        if not base:
            raise Fail('site.py printed no base URL')
        harness(base, 'POST', '/__reset')
        tab('open', base + '/login')
        for kind in ERRANDS:
            notes, failed = [], False
            for label, values, expected in [('default', DEFAULTS[kind], EXPECTED[kind]),
                                            ('rerun', RERUN[kind][0], RERUN[kind][1])]:
                try:
                    entries = run(kind, base, values)
                    if entries != [expected]:
                        raise Fail('%s wrote %s, expected %s' % (label, entries, [expected]))
                    notes.append('%s %s' % (label, json.dumps(entries[0], sort_keys=True)))
                except Fail as error:
                    failed = True
                    notes.append('%s FAILED: %s' % (label, error))
            print('%s %s: %s' % (kind, 'FAILED' if failed else 'ok', '; '.join(notes)))
            if failed:
                failures.append(kind)
    except Fail as error:
        print('FAILED: %s' % error)
        failures.append('site')
    finally:
        subprocess.run([UMBRA, 'stop'], capture_output=True, text=True)
        site.terminate()
        site.wait(timeout=30)
    return 1 if failures else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Fail as error:
        print('FAILED: %s' % error, file=sys.stderr)
        sys.exit(1)