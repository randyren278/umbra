#!/usr/bin/env python3
"""The day's outcomes in a few lines, for the owner, who files ideas and reads this instead of pull requests.

    python3 scripts/outcomes.py [--hours 24] [--post]    print the report; --post adds it to the open issue
                                                          labelled outcomes (opened once, then commented on)

It says what merged, what was reverted, what the gate holds for the owner (a change that loosens a check:
scripts/merge_gate.py hold), whether auto-merge is paused, and where each idea (an issue labelled idea) stands.
Exit 2 when GitHub can't be read.
"""
import argparse
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import merge_gate

REPO = merge_gate.REPO
SHOWN = ('feature', 'bugfix', 'ci', 'unlabelled')


def report(since, merged, open_prs, ideas, paused):
    """The report's lines, from GitHub's records as gh returns them."""
    done = [p for p in merged if p['mergedAt'] >= since]
    reverts = [p for p in done if p['title'].startswith('Revert ')]
    held = [p for p in open_prs if any(l['name'] == 'held' for l in p['labels'])]
    classes = {}
    for p in done:
        kind = next((l['name'][6:] for l in p['labels'] if l['name'].startswith('class:')), 'unlabelled')
        classes.setdefault(kind, []).append(p)
    counts = ', '.join(f'{len(ps)} {kind}' for kind, ps in sorted(classes.items(), key=lambda kv: -len(kv[1])))
    lines = [f"Merged {len(done)} pull request{'s' if len(done) != 1 else ''}" + (f' ({counts})' if done else '')
             + (f", {len(reverts)} of them revert{'s' if len(reverts) != 1 else ''}" if reverts else '') + '.']
    # Tests and lint rules don't change what Umbra does or how it is checked: they are counted, not named.
    lines += [f"- #{p['number']} {p['title']}" for kind in SHOWN for p in classes.get(kind, [])]
    lines.append('Auto-merge is paused: ' + '; '.join(paused) + '.' if paused else 'Auto-merge is on.')
    lines += [f"Held for you: #{p['number']} {p['title']} (it loosens a check; merge it or close it)" for p in held]
    for i in ideas:
        prs = [r['number'] for r in i.get('closedByPullRequestsReferences', [])]
        if i['state'] == 'OPEN':
            where = f"in progress in #{', #'.join(map(str, prs))}" if prs else 'not started'
        else:
            where = f"done in #{', #'.join(map(str, prs))}" if prs else 'closed'
        if i['state'] == 'OPEN' or (i.get('closedAt') or '') >= since:
            lines.append(f"Idea #{i['number']} {i['title']}: {where}.")
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--hours', type=int, default=24)
    parser.add_argument('--post', action='store_true')
    args = parser.parse_args()
    since = (datetime.now(timezone.utc) - timedelta(hours=args.hours)).strftime('%Y-%m-%dT%H:%M:%SZ')
    try:
        merged = merge_gate.gh_json('pr', 'list', '-R', REPO, '--state', 'merged', '--limit', '100', '--json', 'number,title,mergedAt,labels')
        open_prs = merge_gate.gh_json('pr', 'list', '-R', REPO, '--state', 'open', '--limit', '100', '--json', 'number,title,labels')
        ideas = merge_gate.gh_json('issue', 'list', '-R', REPO, '--label', 'idea', '--state', 'all', '--limit', '100',
                                   '--json', 'number,title,state,closedAt,closedByPullRequestsReferences')
        paused = merge_gate.pause(*merge_gate.recent(), json.loads(Path(merge_gate.CORPUS).read_text()) if Path(merge_gate.CORPUS).exists() else [])
    except RuntimeError as e:
        print(f'outcomes: could not read GitHub: {e}', file=sys.stderr)
        return 2
    text = '\n'.join(report(since, merged, open_prs, ideas, paused))
    print(text)
    if args.post:
        issues = merge_gate.gh_json('issue', 'list', '-R', REPO, '--label', 'outcomes', '--state', 'open', '--json', 'number')
        if issues:
            subprocess.run(['gh', 'issue', 'comment', str(issues[0]['number']), '-R', REPO, '--body', text], check=True)
        else:
            subprocess.run(['gh', 'issue', 'create', '-R', REPO, '--title', 'Outcomes', '--label', 'outcomes', '--body', text], check=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
