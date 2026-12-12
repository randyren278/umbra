#!/usr/bin/env python3
"""Drive the held-out site through Umbra: every errand, then every rerun, checking the ledger.

Each errand runs in tab w, exactly as a person would: open, fill, select or click. The ledger entry
the site appended must match what the errand says it should be.
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
UMBRA = os.path.abspath(os.path.join(HERE, '..', '..', 'build', 'Umbra.app', 'Contents', 'MacOS', 'umbra'))
TAB = 'w'


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def harness(base, path):
    with urllib.request.urlopen(base + path, timeout=10) as response:
        return json.loads(response.read())


def wait_for_site(base):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            harness(base, '/__ledger')
            return True
        except (OSError, urllib.error.URLError):
            time.sleep(0.05)
    return False


def main():
    profile = os.environ.get('UMBRA_PROFILE', '')
    if not profile or profile == 'default':
        print("refusing to run: UMBRA_PROFILE is unset or 'default', which is the owner's profile")
        return 1
    if not os.path.exists(UMBRA):
        print(f'refusing to run: no umbra at {UMBRA}; run make build')
        return 1

    errs = load('heldout4_errands', 'errands.py')
    env = dict(os.environ)
    env.setdefault('UMBRA_IDLE', '60')
    site = subprocess.Popen([sys.executable, os.path.join(HERE, 'site.py')],
                            stdout=subprocess.PIPE, text=True, env=env)
    base = site.stdout.readline().strip()
    failed = []
    try:
        if not base.startswith('http://127.0.0.1:'):
            print(f'refusing to run: the site did not print a base URL (got {base!r})')
            return 1
        if not wait_for_site(base):
            print('refusing to run: the site never answered /__ledger')
            return 1

        def run(*args):
            done = subprocess.run([UMBRA, *args, '--tab', TAB], capture_output=True, text=True,
                                  timeout=180, env=env)
            if done.returncode != 0:
                raise RuntimeError(f'umbra {" ".join(args)} exited {done.returncode}: '
                                   f'{(done.stderr or done.stdout).strip()}')
            return done.stdout

        def one(name, expected):
            entries = harness(base, '/__ledger')
            ok = bool(entries) and entries[-1] == expected
            print(f'{name} {"ok" if ok else "FAILED"}: {json.dumps(expected)}'
                  + ('' if ok else f'  ledger ends {json.dumps(entries[-1:])}'))
            if not ok:
                failed.append(name)

        run('open', base + '/login')
        for name in sorted(errs.ERRANDS):
            try:
                one(name, errs.ERRANDS[name](run, base))
            except Exception as err:
                print(f'{name} FAILED: {err}')
                failed.append(name)
        for name in sorted(errs.RERUN):
            values, expected = errs.RERUN[name]
            try:
                one(name + ' rerun', errs.ERRANDS[name](run, base, values))
            except Exception as err:
                print(f'{name} rerun FAILED: {err}')
                failed.append(name)
    finally:
        subprocess.run([UMBRA, 'stop'], capture_output=True, text=True, env=env, timeout=60)
        site.terminate()
        try:
            site.wait(timeout=10)
        except subprocess.TimeoutExpired:
            site.kill()

    total = len(errs.ERRANDS) + len(errs.RERUN)
    print(f'{total - len(failed)}/{total} ok' + ('' if not failed else f'; failed: {", ".join(failed)}'))
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())