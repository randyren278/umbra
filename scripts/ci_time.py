#!/usr/bin/env python3
"""CI's time to green, as a ratchet: a run fails when it took longer than the slowest of the last 20 green
runs on main plus the noise (SLACK), and never longer than the cap in .github/time-to-green.json. As runs get
faster the ceiling drops with them; the cap only drops, by a commit.

    python3 scripts/ci_time.py check RUN_ID    fail if that run (its tests done) is over the ceiling
    python3 scripts/ci_time.py cap             fail if the cap is above main's (make check runs this)
"""
import datetime
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIMITS = ROOT / '.github/time-to-green.json'
REPO = os.environ.get('GITHUB_REPOSITORY', 'randyren278/umbra')
WINDOW = 20
spec = importlib.util.spec_from_file_location('ghread', Path(__file__).resolve().parent / 'ghread.py')
ghread = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ghread)
# The noise: the widest spread measured on one commit. 9519bf3 ran green 10 times in 857 to 1050 s, and
# 6af39db 15 times in 14.53 to 16.83 min. The cap began as the slowest of those runs plus this: 1050 + 193 = 1243 s.
SLACK = 193


def seconds(stamp):
    return datetime.datetime.fromisoformat(stamp.replace('Z', '+00:00')).timestamp()


def to_green(jobs):
    """Seconds of work on the way to green: the jobs the tests wait for (check), then the slowest test job,
    each from its own start to its end; None unless every test job passed. No wait for a runner counts,
    the first or any after it: they measure the queue, which other pull requests share, not the code. A
    run whose shards waited 12 minutes behind another pull request's took 25.8 minutes to green, for
    about 15 of work (#22's run 49485704877)."""
    tests = [j for j in jobs if j['name'] == 'test' or j['name'].startswith('test (')]
    if not tests or any(j['conclusion'] != 'success' or not j['completed_at'] for j in tests):
        return None
    own = lambda j: seconds(j['completed_at']) - seconds(j['started_at'])
    start = min(seconds(j['started_at']) for j in tests)
    before = [j for j in jobs if j not in tests and j['conclusion'] == 'success' and j['started_at'] and j['completed_at']
              and seconds(j['completed_at']) <= start]
    return max(map(own, before), default=0) + max(map(own, tests))


def ceiling(cap, recent):
    """The slowest recent green run plus the slack, never above the cap."""
    return min(cap, max(recent) + SLACK) if recent else cap


def api(path):
    r = ghread.read('api', path)  # a dropped connection or a 5xx is tried again, as the gate's reads are (#62)
    r.check_returncode()
    return json.loads(r.stdout)


def jobs(run_id):
    return api(f'repos/{REPO}/actions/runs/{run_id}/jobs?per_page=100')['jobs']


def recent_main():
    """Times to green of the last WINDOW runs on main whose tests all ran and passed."""
    found = []
    page = 1
    while len(found) < WINDOW and page <= 5:
        runs = api(f'repos/{REPO}/actions/workflows/ci.yml/runs?branch=main&status=success&per_page=50&page={page}')['workflow_runs']
        for run in runs:
            took = to_green(jobs(run['id']))
            if took is not None:
                found.append(took)
            if len(found) == WINDOW:
                break
        if len(runs) < 50:
            break
        page += 1
    return found


def check(run_id):
    limits = json.loads(LIMITS.read_text())
    took = to_green(jobs(run_id))
    if took is None:
        print('ci_time: this run has no passing test jobs to time', file=sys.stderr)
        return 1
    recent = recent_main()
    limit = ceiling(limits['cap'], recent)
    report = (f'time to green {took / 60:.1f} min; ceiling {limit / 60:.1f} min (slowest of the last {len(recent)} green '
              f'main runs {max(recent, default=0) / 60:.1f} + {SLACK / 60:.1f}, cap {limits["cap"] / 60:.1f})')
    print(report)
    if summary := os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(summary, 'a') as f:
            f.write(report + '\n')
    if took > limit:
        print(f'ci_time: {took / 60:.1f} min is over the ceiling of {limit / 60:.1f}: find what got slower', file=sys.stderr)
        return 1
    return 0


def cap():
    here = json.loads(LIMITS.read_text())['cap']
    main = subprocess.run(['git', '-C', str(ROOT), 'show', f'origin/main:{LIMITS.relative_to(ROOT)}'], capture_output=True, text=True)
    if main.returncode:
        return 0  # no main to compare with (a shallow checkout), or main has no cap yet
    if here > (was := json.loads(main.stdout)['cap']):
        print(f'{LIMITS.relative_to(ROOT)}: the cap rose from {was} to {here} s; it only drops', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    if sys.argv[1:2] == ['check'] and len(sys.argv) == 3:
        sys.exit(check(sys.argv[2]))
    if sys.argv[1:] == ['cap']:
        sys.exit(cap())
    print(__doc__, file=sys.stderr)
    sys.exit(64)
