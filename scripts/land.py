#!/usr/bin/env python3
"""Lands an agent pull request that meets its class's contract (scripts/contracts.py) while the class's
auto-merge is on (scripts/trust.py), and refuses the rest.

    python3 scripts/land.py PR [--minutes N]
        exit 0 merged and main green; 1 refused, or red; 2 a wait passed its deadline

Refused, naming why: a pull request without `agent` and exactly one class: label; one that is constitution
(scripts/constitution.py: it changes what agents may do or loosens a check), in any class, which only Randy
merges; one whose change doesn't meet its class's contract (the label must match the diff; class:ci is plumbing
with a coach audit of its head and green CI); and one whose class's auto-merge is off (a send-back, revert or
not-clean merge since Randy turned it on). What land.py merges, it says so in a comment first: scripts/rung4.py
tells its merges from Randy's clicks by that. A contract that
reads CI (lint's make check, bugfix's and feature's contract job) is checked once the head's CI run is done.

A red run is run once more, and only after its failing tests are filed as an issue labeled flake: the
inspector bug in test_resource_cleanup failed 1 run in 15, so a test that passes the second time is logged
for a follow-up, never passed quietly. Every wait has a deadline (--minutes, default 60): when one passes it
is reported, and the pull request's auto-merge is turned off, so nothing merges later unwatched. Never --admin.
"""
import argparse
import importlib.util
import json
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = 'randyren278/umbra'
spec = importlib.util.spec_from_file_location('ghread', Path(__file__).resolve().parent / 'ghread.py')
ghread = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ghread)
spec = importlib.util.spec_from_file_location('trust', Path(__file__).resolve().parent / 'trust.py')
trust = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trust)
spec = importlib.util.spec_from_file_location('contracts', Path(__file__).resolve().parent / 'contracts.py')
contracts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contracts)
spec = importlib.util.spec_from_file_location('constitution', Path(__file__).resolve().parent / 'constitution.py')
constitution = importlib.util.module_from_spec(spec)
spec.loader.exec_module(constitution)
READS_CI = {'lint', 'bugfix', 'feature', 'ci'}
LANDED = 'landed by scripts/land.py at'


class Deadline(Exception):
    pass


def gh(*args, check=True):
    if any(a.startswith('--admin') for a in args):
        raise ValueError('land.py never merges with --admin')
    if args[0] == 'api' or args[:2] == ('pr', 'view'):  # reads, which a dropped connection must not end (#62)
        r = ghread.read(*args)
        if check:
            r.check_returncode()
        return r
    return subprocess.run(['gh', *args], capture_output=True, text=True, check=check)


def api(path):
    return json.loads(gh('api', '--paginate', '--slurp', path).stdout)


def label_class(labels):
    classes = contracts.classes(labels)
    return classes[0] if 'agent' in labels and len(classes) == 1 and classes[0] in trust.CLASSES else None


def decide(labels, change, table, on):
    """Why this pull request may not land without Randy, or None when it may."""
    if not (cls := label_class(labels)):
        return 'needs the agent label and exactly one class: label'
    if reasons := change.get('constitution'):
        return f'constitution, which Randy merges: {reasons[0]}'
    if why := contracts.check(cls, change):
        return why
    state, why = trust.auto_merge(cls, table[cls], on)
    return None if state == 'on' else why


def verdict(number, base, head):
    """constitution.py's reasons this change is constitution; empty for plumbing."""
    subprocess.run(['git', 'fetch', '-q', 'origin', base, f'pull/{number}/head'], check=True)
    try:
        return constitution.judge(constitution.gather(f'origin/{base}', head))
    except constitution.Unreadable as e:
        return [f"can't decide, so constitution: {e}"]


def wait(ready, what, minutes, now=time.monotonic, sleep=time.sleep):
    """ready() until it returns a value, or Deadline after `minutes`."""
    end = now() + minutes * 60
    while (value := ready()) is None:
        if now() > end:
            raise Deadline(f'{what}: not done after {minutes:g} min')
        sleep(30)
    return value


def failing_tests(log):
    """The tests a CI job log names as failed or errored, each as `suite Class.test`."""
    suite, found = '?', set()
    for line in log.splitlines():
        line = re.sub(r'^\d{4}-\d\d-\d\dT[\d:.]+Z ', '', line)  # GitHub's timestamp on each line
        if heading := re.match(r'== (\w+)\.(?:py|sh)$', line):
            suite = heading[1]
        elif failed := re.match(r'(?:FAIL|ERROR): (\w+) \(([\w.]+)\)', line):
            found.add(f'{suite} {failed[2].split(".")[-2]}.{failed[1]}')
    return sorted(found)


def ci_run(sha):
    runs = api(f'repos/{REPO}/actions/workflows/ci.yml/runs?head_sha={sha}&per_page=20')[0]['workflow_runs']
    return max(runs, key=lambda r: r['created_at'], default=None)


def main_red():
    """The head of main's newest finished CI run on a push when that run failed, else None."""
    runs = api(f'repos/{REPO}/actions/workflows/ci.yml/runs?branch=main&event=push&status=completed&per_page=10')[0]['workflow_runs']
    done = [r for r in runs if r['conclusion'] != 'cancelled']
    return done[0]['head_sha'] if done and done[0]['conclusion'] == 'failure' else None


def patch_id(*diff):
    shown = subprocess.run(['git', 'diff', *diff], capture_output=True, text=True, check=True).stdout
    found = subprocess.run(['git', 'patch-id', '--stable'], input=shown, capture_output=True, text=True, check=True).stdout.split()
    return found[0] if found else None


def undoes(red, head):
    """Whether head's change since main is exactly main's red head commit undone: the same patch as red back to its
    first parent (git patch-id, which ignores line numbers), and nothing else."""
    subprocess.run(['git', 'fetch', '-q', 'origin', 'main', red], check=True)
    base = subprocess.run(['git', 'merge-base', 'origin/main', head], capture_output=True, text=True, check=True).stdout.strip()
    inverse = patch_id(red, f'{red}^1')
    return inverse is not None and patch_id(base, head) == inverse


def file_flake(number, run):
    jobs = [j for j in api(f'repos/{REPO}/actions/runs/{run["id"]}/jobs?per_page=100')[0]['jobs'] if j['conclusion'] == 'failure']
    # A job log holds terminal escapes, and gh prints none without --allow-escape-sequences: without it the issue
    # named jobs, not tests (#19). Only test names are taken from the log.
    tests = sorted({t for j in jobs for t in failing_tests(gh('api', '--allow-escape-sequences', f'repos/{REPO}/actions/jobs/{j["id"]}/logs').stdout)})
    title = f'Red, then run again: {", ".join(tests) or "no failing test named in " + ", ".join(j["name"] for j in jobs)} (#{number})'
    body = (f'Pull request #{number}, run {run["html_url"]}: {", ".join(j["name"] for j in jobs)} failed. '
            f'land.py runs it once more; whether it passes then or not, this needs a follow-up: '
            f'a test that fails 1 run in 15 can be a real bug (test_resource_cleanup, a9ac3d9).\n\n'
            + '\n'.join(f'- {t}' for t in tests))
    return gh('issue', 'create', '-R', REPO, '--label', 'flake', '--title', title, '--body', body).stdout.strip()


def land(number, minutes):
    pr = json.loads(gh('pr', 'view', str(number), '-R', REPO, '--json', 'labels,state,isDraft,headRefOid,baseRefName,comments').stdout)
    head, labels = pr['headRefOid'], {label['name'] for label in pr['labels']}
    if pr['state'] != 'OPEN':
        print(f'#{number} is {pr["state"].lower()}')
        return 1
    # The change this head makes, not GitHub's file list for the pull request, which lags a push; and only this head merges.
    change = contracts.gather(pr['baseRefName'], head)
    change['comments'] += [c['body'] for c in pr['comments'] if contracts.owned(c)]
    change['constitution'] = verdict(number, pr['baseRefName'], head)
    # A red main is fixed first: landing on it hides whether the next merge broke anything. Only its undoing lands.
    if (red := main_red()) and not undoes(red, head):
        print(f'#{number}: main is red at {red[:7]}; nothing but its exact revert lands until a later main run is green')
        return 2
    prs, _ = trust.classed_prs()
    table, _ = trust.judge(prs, trust.main_reverts())
    on = trust.turned_on()
    if label_class(labels) in READS_CI:
        # What the diff alone settles is refused at once; then its contract reads this head's CI results.
        if why := decide(labels, {**change, 'jobs': {'check': 'success', 'contract': 'success'}}, table, on):
            print(f'#{number} refused: {why}')
            return 1
        try:
            wait(lambda: (r := ci_run(head)) and r['status'] == 'completed' or None, f'#{number} CI on {head[:7]}', minutes)
        except Deadline as late:
            print(f'DEADLINE {late}; not landed')
            return 2
        change['jobs'] = contracts.jobs(head)
    if why := decide(labels, change, table, on):
        print(f'#{number} refused: {why}')
        return 1
    if pr['isDraft']:
        gh('pr', 'ready', str(number), '-R', REPO)
    gh('pr', 'comment', str(number), '-R', REPO, '--body', f'{LANDED} {head}')
    merge = gh('pr', 'merge', str(number), '-R', REPO, '--auto', '--merge', '--match-head-commit', head, check=False)
    if 'clean status' in merge.stderr:  # GitHub won't arm auto-merge on a pull request that can merge now
        gh('pr', 'merge', str(number), '-R', REPO, '--merge', '--match-head-commit', head)
    elif merge.returncode:
        print(f'#{number}: {merge.stderr.strip()}')
        return 1
    print(f'#{number}: auto-merge on')
    reran = []

    def merged():
        state = json.loads(gh('pr', 'view', str(number), '-R', REPO, '--json', 'state,mergeCommit').stdout)
        if state['state'] == 'MERGED':
            return state['mergeCommit']['oid']
        run = ci_run(head)
        if run and run['conclusion'] == 'failure':
            if reran:
                return 'red'
            print(f'#{number}: red, filed {file_flake(number, run)}; running the failed jobs again')
            gh('run', 'rerun', str(run['id']), '-R', REPO, '--failed')
            reran.append(run['id'])
        return None

    try:
        sha = wait(merged, f'#{number} merging', minutes)
        if sha == 'red':
            gh('pr', 'merge', str(number), '-R', REPO, '--disable-auto', check=False)
            print(f'#{number}: red twice; auto-merge off, not landed')
            return 1
        print(f'#{number} merged as {sha[:7]}')
        main = wait(lambda: (r := ci_run(sha)) and r['status'] == 'completed' and r or None, f'main run on {sha[:7]}', minutes)
    except Deadline as late:
        gh('pr', 'merge', str(number), '-R', REPO, '--disable-auto', check=False)
        print(f'DEADLINE {late}; auto-merge off')
        return 2
    print(f'main run {main["id"]}: {main["conclusion"]}')
    return 0 if main['conclusion'] == 'success' else 1


def main():
    sys.stdout.reconfigure(line_buffering=True)  # a log someone reads as it runs: an empty file once looked stuck
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('pr', type=int)
    parser.add_argument('--minutes', type=float, default=60, help='deadline for each wait')
    args = parser.parse_args()
    return land(args.pr, args.minutes)


if __name__ == '__main__':
    sys.exit(main())
