#!/usr/bin/env python3
"""The trust ladder's numbers: per class, merged pull requests, how many were first-try clean, the change
fail rate, the streak, and whether its auto-merge is on.

    python3 scripts/trust.py    each pull request's verdict, then the table; exit 1 if an agent pull
                                request lacks exactly one class: label

A pull request counts under its one `class:` label. Its merge is first-try clean when it was never
labeled `sent-back`, nothing on main reverts it (git revert and GitHub's Revert button both write
"This reverts commit SHA"), and no human committed to its branch. Every commit here has the same author,
so an agent's commit says so with a trailer, `Agent: NAME`; a commit without one is a human's. Commits
made before TRAILERS without one leave that check unknown (marked ?), and the merge counts as clean,
unless Randy said no human committed (NO_HUMAN).

First run green is a separate column, not part of clean: whether the CI workflow's first run on one of
the pull request's commits passed (a run cancelled by a newer push is skipped). A red run the agent fixed
itself still leaves the merge clean.

Change fail rate: merges not clean / merges. Streak: clean merges since the class last failed, by a merge that
was not clean (when it merged), a send-back (when labeled) or a revert (when it landed).

Auto-merge (Randy, 2026-12-15): an error budget, not a streak to earn. A class's pull request lands when it
meets its contract (scripts/contracts.py), while the class's auto-merge is on. It is on from the time
main's .github/auto-merge.json gives for it, until the class's first failure since: a send-back, a revert,
or a merge that was not clean. Then it stays off until Randy moves that time past the failure, in a
pull request that is constitution (scripts/constitution.py), which only his click merges. ci is CI plumbing:
the same rule, and a revert of one turns it off too.

Shadow mode (Randy, 2026-12-16), lint only: while lint's auto-merge is off, land.py still judges each lint pull
request and, where only that keeps it out, says so on it ("would have merged ... at SHA") and leaves the merge to
Randy. After SHADOW_CLEAN such pull requests merge clean in a row since lint's last failure, lint's auto-merge is
on again without a change to the record. A send-back Randy ruled was not one (NOT_SENT_BACK) is not counted.
"""
import datetime
import importlib.util
import json
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path
_spec = importlib.util.spec_from_file_location('ghread', Path(__file__).resolve().parent / 'ghread.py')
ghread = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ghread)

REPO = 'randyren278/umbra'
CLASSES = ('tests', 'lint', 'bugfix', 'feature', 'ci')
TRAILERS = '2026-12-15T02:00:00Z'
AGENT = re.compile(r'^Agent: \S', re.M)
ON = '.github/auto-merge.json'
NO_HUMAN = {11, 15}  # Randy, 2026-12-15: he made no commits on these
NOT_SENT_BACK = {75}  # Randy, 2026-12-16: a CI red caught before any human review is the system working, not a send-back
SHADOW = 'would have merged by scripts/land.py at'
SHADOW_CLEAN = 5


def verdict(pr, reverted):
    """Why this merge is not first-try clean (empty when clean), and whether the human check is unknown."""
    why = []
    if pr['sent_back_at']:
        why.append('sent back')
    if pr['number'] in reverted:
        why.append('reverted')
    humans = [c['sha'][:7] for c in pr['commits'] if c['at'] >= TRAILERS and not AGENT.search(c['message'])]
    if humans:
        why.append('human commit ' + ', '.join(humans))
    return why, pr['number'] not in NO_HUMAN and any(c['at'] < TRAILERS and not AGENT.search(c['message']) for c in pr['commits'])


def auto_merge(cls, row, on):
    """('on' | 'off' | 'never', why): whether land.py may merge a pull request of this class that meets its
    contract. on: each class's time its auto-merge was turned on; the class's first failure since turns it off."""
    if cls not in on:
        return 'off', f'class:{cls} is off: Randy has not turned it on in {ON}'
    since = [why for at, why in row['failures'] if at >= on[cls]]
    if since and cls == 'lint' and row.get('shadow', 0) >= SHADOW_CLEAN:
        return 'on', None
    return ('off', f'class:{cls} auto-merge is off since {since[0]} (Randy turns it back on in {ON})') if since else ('on', None)


def turned_on():
    """Main's record of when Randy turned each class's auto-merge on, not a branch's."""
    subprocess.run(['git', 'fetch', '-q', 'origin', 'main'], check=True)
    shown = subprocess.run(['git', 'show', f'origin/main:{ON}'], capture_output=True, text=True)
    return {c: at for c, at in json.loads(shown.stdout).items() if c in CLASSES and at} if shown.returncode == 0 else {}


def first_run_green(runs, shas):
    """Whether the first CI run on one of these commits passed; None when no run finished."""
    done = sorted((r for r in runs if r['head_sha'] in shas and r['conclusion'] not in (None, 'cancelled')), key=lambda r: r['created_at'])
    return done[0]['conclusion'] == 'success' if done else None


def judge(prs, reverts):
    """prs: {number, cls, merged_at, sent_back_at, shas, commits: [{sha, at, message}]}; reverts: (at, sha) on main.
    Times are ISO 8601 UTC. Returns each class's numbers and each merged pull request's verdict."""
    prs = [{**pr, 'sent_back_at': None} if pr['number'] in NOT_SENT_BACK else pr for pr in prs]
    shadowed = {pr['number'] for pr in prs if pr.get('shadow')}
    by_sha = {sha: pr['number'] for pr in prs for sha in pr['shas']}
    reverts = [(at, by_sha[sha]) for at, sha in reverts if sha in by_sha]
    reverted = {number for _, number in reverts}
    verdicts = {pr['number']: verdict(pr, reverted) for pr in prs if pr['merged_at']}
    table = {c: {'merged': 0, 'clean': 0, 'fail rate': None, 'streak': 0, 'reset': None, 'failures': [], 'shadow': 0} for c in CLASSES}
    cls = {pr['number']: pr['cls'] for pr in prs}
    events = [(pr['sent_back_at'], pr['cls'], pr['number'], 'sent back') for pr in prs if pr['sent_back_at']]
    events += [(at, cls[number], number, 'reverted') for at, number in reverts]
    for pr in prs:
        if pr['merged_at']:
            why = verdicts[pr['number']][0]
            row = table[pr['cls']]
            row['merged'] += 1
            row['clean'] += not why
            events.append((pr['merged_at'], pr['cls'], pr['number'], '; '.join(why) or None))
    for at, cls, number, failed in sorted(events, key=lambda e: (e[0], e[3] is not None)):  # at a tie, the failure last
        row = table[cls]
        if failed:
            row['streak'], row['reset'], row['shadow'] = 0, f'#{number} {failed} {at[:10]}', 0
            row['failures'].append((at, row['reset']))
        else:
            row['streak'] += 1
            row['shadow'] += number in shadowed
    for row in table.values():
        if row['merged']:
            row['fail rate'] = (row['merged'] - row['clean']) / row['merged']
    return table, verdicts


def api(path):
    r = ghread.read('api', '--paginate', '--slurp', path)
    r.check_returncode()
    return json.loads(r.stdout)


def classed_prs():
    """Pull requests with a class: label, merged or sent back; agent pull requests without exactly one known
    class come back in `bad`."""
    prs, bad = [], []
    for pr in (p for page in api(f'repos/{REPO}/pulls?state=all&per_page=100') for p in page):
        names = {label['name'] for label in pr['labels']}
        classes = [n.removeprefix('class:') for n in names if n.startswith('class:')]
        if len(classes) != 1 or classes[0] not in CLASSES:
            if 'agent' in names or classes:
                bad.append(pr['number'])
            continue
        events = (e for page in api(f'repos/{REPO}/issues/{pr["number"]}/events?per_page=100') for e in page)
        sent = [e['created_at'] for e in events if e['event'] == 'labeled' and e['label']['name'] == 'sent-back']
        if not pr['merged_at'] and not sent:
            continue
        commits = [c for page in api(f'repos/{REPO}/pulls/{pr["number"]}/commits?per_page=100') for c in page]
        branch = urllib.parse.quote(pr['head']['ref'])
        runs = [r for page in api(f'repos/{REPO}/actions/workflows/ci.yml/runs?event=pull_request&branch={branch}&per_page=100') for r in page['workflow_runs']]
        said = [c for page in api(f'repos/{REPO}/issues/{pr["number"]}/comments?per_page=100') for c in page] if classes[0] == 'lint' else []
        prs.append({'number': pr['number'], 'cls': classes[0], 'merged_at': pr['merged_at'], 'sent_back_at': min(sent, default=None),
                    'shadow': any(c['user']['login'] == REPO.split('/')[0] and c['body'].startswith(SHADOW) for c in said),
                    'shas': {pr['merge_commit_sha']} - {None} | {c['sha'] for c in commits},
                    'first_run_green': first_run_green(runs, {c['sha'] for c in commits}),
                    'commits': [{'sha': c['sha'], 'at': c['commit']['committer']['date'], 'message': c['commit']['message']} for c in commits]})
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
    prs, bad = classed_prs()
    table, verdicts = judge(prs, main_reverts())
    on = turned_on()
    for pr in sorted(prs, key=lambda p: p['merged_at'] or p['sent_back_at']):
        why, unknown = verdicts.get(pr['number'], (['sent back, not merged'], False))
        first = {True: 'yes', False: 'no', None: '-'}[pr['first_run_green']]
        print(f'#{pr["number"]:<4} class:{pr["cls"]:8} {(pr["merged_at"] or "")[:10]:10}  first run green {first:3}  '
              f'{"; ".join(why) or "clean"}{" (human commits ?)" if unknown else ""}')
    print(f'\n{"class":14} {"merged":>6} {"clean":>6} {"change fail rate":>16} {"streak":>6}  {"auto-merge":10} {"on since":20} last failure')
    for c in CLASSES:
        row = table[c]
        rate = '-' if row['fail rate'] is None else f'{row["fail rate"]:.0%}'
        state, _ = auto_merge(c, row, on)
        print(f'{"class:" + c:14} {row["merged"]:>6} {row["clean"]:>6} {rate:>16} {row["streak"]:>6}  {state:10} {on.get(c, "-"):20} {row["reset"] or "-"}')
    if bad:
        print(f'pull requests without exactly one known class: label: {", ".join(f"#{n}" for n in bad)}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
