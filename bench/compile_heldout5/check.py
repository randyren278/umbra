#!/usr/bin/env python3
"""Runs the five errands against a live site with the real Umbra binary, then checks the ledger.

    python3 bench/compile_heldout5/check.py

It refuses to start unless UMBRA_PROFILE names a throwaway profile (the default profile belongs to
the owner), stops the daemon and the site at the end, and exits non-zero when any errand or rerun
does not leave the ledger entry it should.
"""
import importlib.util
import json
import os
import subprocess
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
UMBRA = os.path.join(ROOT, 'build', 'Umbra.app', 'Contents', 'MacOS', 'umbra')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


site = load('heldout5_site', os.path.join(HERE, 'site.py'))
errands = load('heldout5_errands', os.path.join(HERE, 'errands.py'))


class Failure(Exception):
    pass


def run(site, errands):
    proc, base = site.spawn()
    print(f'site at {base}')
    try:
        def ledger():
            with urllib.request.urlopen(base + '/__ledger', timeout=10) as reply:
                return json.loads(reply.read())

        def umbra(*args):
            done = subprocess.run([UMBRA, *args, '--tab', 'w'], capture_output=True, text=True, timeout=180)
            if done.returncode:
                raise Failure(f'umbra {" ".join(args)} exited {done.returncode}: '
                              f'{(done.stderr or done.stdout).strip()}')
            return done.stdout

        umbra('open', base + '/login')
        failed = []
        for kind in sorted(errands.ERRANDS):
            for label, values, expected in (('default', None, errands.EXPECTED[kind]),
                                            ('rerun', *errands.RERUN[kind])):
                try:
                    before = len(ledger())
                    errands.ERRANDS[kind](umbra, base, values)
                    entries = ledger()
                    if len(entries) != before + 1:
                        raise Failure(f'{len(entries) - before} ledger entries instead of 1')
                    if entries[-1] != expected:
                        raise Failure(f'ledger {json.dumps(entries[-1])} != {json.dumps(expected)}')
                except Failure as error:
                    failed.append(f'{kind} {label}')
                    print(f'{kind} {label} FAIL: {error}')
                else:
                    print(f'{kind} {label} ok: {json.dumps(expected)}')
        if failed:
            print(f'failed: {", ".join(failed)}', file=sys.stderr)
            return 1
        return 0
    finally:
        subprocess.run([UMBRA, 'stop'], capture_output=True, text=True, timeout=60)
        proc.terminate()
        proc.wait(10)


def main():
    profile = os.environ.get('UMBRA_PROFILE', '')
    if not profile or profile == 'default':
        print('check.py refuses to run: UMBRA_PROFILE must name a throwaway profile, not the '
              "owner's default one. Set UMBRA_PROFILE=heldout5-$RANDOM and run again.", file=sys.stderr)
        return 1
    if not os.path.exists(UMBRA):
        print(f'check.py refuses to run: no Umbra binary at {UMBRA}. Run `make build` first.', file=sys.stderr)
        return 1
    return run(site, errands)


if __name__ == '__main__':
    sys.exit(main())