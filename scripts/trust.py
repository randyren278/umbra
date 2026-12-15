#!/usr/bin/env python3
"""The trust ladder's streaks: how many agent pull requests of each class merged clean in a row.

    python3 scripts/trust.py    prints each class's streak; exit 1 if an agent pull request lacks one class

An agent pull request carries `agent` and one `class:` label. A merge is clean when the pull request was
never labeled `sent-back` and was never reverted. A send-back, or a revert on main of the merge commit
or any of its commits (git revert and GitHub's Revert button both write "This reverts commit SHA"),
sets its class back to 0 when it happens. A class that reaches QUALIFY clean merges has earned a streak.
"""
import datetime
import json
import re
import subprocess
import sys

REPO = 'randyren278/umbra'
CLASSES = ('tests', 'lint', 'bugfix', 'feature', 'ci')
QUALIFY = 5


def streaks(prs, reverts):
    """prs: {number, cls, merged_at, sent_back_at, shas}; reverts: (at, sha) on main. Times are ISO 8601 UTC."""
    by_sha = {sha: pr for pr in prs for sha in pr['shas']}
    events = [(pr['sent_back_at'], 'reset', pr['number'], 'sent back') for pr in prs if pr['sent_back_at']]
    events += [(at, 'reset', by_sha[sha]['number'], 'reverted') for at, sha in reverts if sha in by_sha]
    events += [(pr['merged_at'], 'merge', pr['number'], '') for pr in prs if pr['merged_at'] and not pr['sent_back_at']]
    cls = {pr['number']: pr['cls'] for pr in prs}
    state = {c: {'streak': 0, 'clean': 0, 'reset': None} for c in CLASSES}
    for at, kind, number, why in sorted(events):
        s = state[cls[number]]
        if kind == 'merge':
            s['streak'] += 1
            s['clean'] += 1
        else:
            s['streak'] = 0
            s['reset'] = f'#{number} {why} {at[:10]}'
    return state


def api(path):
    return json.loads(subprocess.run(['gh', 'api', '--paginate', '--slurp', path], capture_output=True, text=True, check=True).stdout)


def agent_prs():
    """Agent pull requests with their class; those without exactly one known class come back in `bad`."""
    prs, bad = [], []
    for pr in (p for page in api(f'repos/{REPO}/pulls?state=all&per_page=100') for p in page):
        names = {label['name'] for label in pr['labels']}
        if 'agent' not in names:
            continue
        classes = [n.removeprefix('class:') for n in names if n.startswith('class:')]
        if len(classes) != 1 or classes[0] not in CLASSES:
            bad.append(pr['number'])
            continue
        events = (e for page in api(f'repos/{REPO}/issues/{pr["number"]}/events?per_page=100') for e in page)
        sent = [e['created_at'] for e in events if e['event'] == 'labeled' and e['label']['name'] == 'sent-back']
        shas = set()
        if pr['merged_at']:
            shas = {pr['merge_commit_sha']} | {c['sha'] for page in api(f'repos/{REPO}/pulls/{pr["number"]}/commits?per_page=100') for c in page}
        prs.append({'number': pr['number'], 'cls': classes[0], 'merged_at': pr['merged_at'], 'sent_back_at': min(sent, default=None), 'shas': shas})
    return prs, bad


def main_reverts():
    subprocess.run(['git', 'fetch', '-q', 'origin', 'main'], check=True)
    log = subprocess.run(['git', 'log', 'origin/main', '--grep=This reverts commit', '--format=%ct%x00%B%x1e'],
                         capture_output=True, text=True, check=True).stdout
    reverts = []
    for entry in filter(str.strip, log.split('\x1e')):
        seconds, body = entry.strip().split('\x00', 1)
        at = datetime.datetime.fromtimestamp(int(seconds), datetime.UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
        reverts += [(at, sha) for sha in re.findall(r'This reverts commit ([0-9a-f]{40})', body)]
    return reverts


def main():
    prs, bad = agent_prs()
    state = streaks(prs, main_reverts())
    print(f'{"class":14} {"streak":>6} {"clean":>6}  last reset   (a streak is earned at {QUALIFY})')
    for c in CLASSES:
        s = state[c]
        print(f'{"class:" + c:14} {s["streak"]:>6} {s["clean"]:>6}  {s["reset"] or "-"}{"  earned" if s["streak"] >= QUALIFY else ""}')
    if bad:
        print(f'agent pull requests without exactly one class: label: {", ".join(f"#{n}" for n in bad)}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
