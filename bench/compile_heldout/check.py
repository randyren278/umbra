#!/usr/bin/env python3
"""Drives the held-out shop in Umbra: every errand once with its defaults and once with its RERUN
values, each checked against the ledger the shop keeps. One line per errand, non-zero exit on failure.

    python3 bench/compile_heldout/check.py            (uses build/Umbra.app and the shell's profile)
"""
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from errands import ERRANDS, EXPECTED, RERUN  # noqa: E402

UMBRA = os.environ.get('UMBRA') or str(HERE.parents[1] / 'build/Umbra.app/Contents/MacOS/umbra')
if os.environ.get('UMBRA_PROFILE', 'default') == 'default':
    sys.exit('set UMBRA_PROFILE to a throwaway profile: the default one is the owner\'s (AGENTS.md rule 1)')


def start_site():
    proc = subprocess.Popen([sys.executable, str(HERE / 'site.py')], stdout=subprocess.PIPE, text=True)
    return proc, proc.stdout.readline().strip()


def harness(base, path, data=None):
    request = urllib.request.Request(base + path, data=json.dumps(data).encode() if data else None)
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read())


def umbra(*args):
    result = subprocess.run([UMBRA, *args], capture_output=True, text=True, timeout=180)
    if result.returncode:
        raise RuntimeError(f'umbra {" ".join(args)}: {result.stderr.strip() or result.stdout.strip()}')
    return result.stdout


def errand(base, name, values):
    """Runs one errand in tab w and returns the ledger it left."""
    harness(base, '/__reset', {})
    ERRANDS[name](lambda *args: umbra(*args, '--tab', 'w'), base, values)
    return harness(base, '/__ledger')


def main():
    site, base = start_site()
    failed = []
    try:
        print(base, flush=True)
        umbra('open', f'{base}/login', '--tab', 'w')
        for name in sorted(ERRANDS):
            for label, values, expected in (('default', None, EXPECTED[name]), ('rerun', *RERUN[name])):
                try:
                    ledger = errand(base, name, values)
                    if ledger != [expected]:
                        raise RuntimeError(f'ledger {ledger}, expected [{json.dumps(expected)}]')
                    print(f'{name} {label}: ok', flush=True)
                except Exception as error:
                    failed.append(f'{name} {label}')
                    print(f'{name} {label}: FAIL {error}', flush=True)
    finally:
        subprocess.run([UMBRA, 'stop'], capture_output=True, text=True)
        site.terminate()
        site.wait(10)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())