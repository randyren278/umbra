"""Runs every errand through Umbra against the held-out site and checks what the ledger recorded,
then runs each again with other values. Refuses to start on the default profile, the owner's real store."""
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
UMBRA = str(ROOT / 'build/Umbra.app/Contents/MacOS/umbra')
TAB = 'w'
TIMEOUT = 90

sys.path.insert(0, str(HERE))
from errands import DEFAULT, ERRANDS, RERUN


def start_site():
    proc = subprocess.Popen([sys.executable, str(HERE / 'site.py')], stdout=subprocess.PIPE,
                            text=True, env=os.environ)
    base = proc.stdout.readline().strip()
    if not base:
        proc.kill()
        raise RuntimeError('the site did not print a base URL')
    return proc, base


def get(base, path):
    with urllib.request.urlopen(base + path, timeout=30) as r:
        return json.loads(r.read().decode())


def ledger(base, expected, deadline):
    """True once the ledger holds the entry the errand should have recorded."""
    while time.monotonic() < deadline:
        if expected in get(base, '/__ledger'):
            return True
        time.sleep(0.2)
    return False


def umbra(*args):
    done = subprocess.run([UMBRA, *args, '--tab', TAB], capture_output=True, text=True,
                          timeout=TIMEOUT, env=os.environ)
    if done.returncode:
        raise RuntimeError(f'umbra {" ".join(args)} exited {done.returncode}: '
                           f'{(done.stdout or done.stderr).strip()}')


def run(name, errand, base, values, expected, failures):
    try:
        errand(umbra, base, values)
        ok = ledger(base, expected, time.monotonic() + TIMEOUT)
        if not ok:
            failures.append(name)
        print(f'{name} {values or "default"} {"ok" if ok else f"FAIL: nothing like {expected}"}')
    except Exception as e:
        failures.append(name)
        print(f'{name} {values or "default"} FAIL: {e}')


def main():
    profile = os.environ.get('UMBRA_PROFILE', '')
    if not profile or profile == 'default':
        print('refusing to start: set UMBRA_PROFILE to a throwaway profile; '
              'the default profile belongs to the owner', file=sys.stderr)
        return 1
    if not Path(UMBRA).exists():
        print(f'refusing to start: {UMBRA} is not built', file=sys.stderr)
        return 1

    site, base = start_site()
    failures = []
    try:
        umbra('open', base + '/login')
        for name, errand in ERRANDS.items():
            run(name, errand, base, {}, DEFAULT[name], failures)
        for name, (values, expected) in RERUN.items():
            run(name, ERRANDS[name], base, values, expected, failures)
    finally:
        subprocess.run([UMBRA, 'stop'], capture_output=True, text=True, env=os.environ, timeout=60)
        site.kill()
        site.wait(timeout=30)

    print(f'{len(failures)} errand(s) failed')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())