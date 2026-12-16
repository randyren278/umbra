#!/usr/bin/env python3
"""The merge gate's judgements that are not tests: whether a change loosens a check, and whether auto-merge pauses.

    python3 scripts/merge_gate.py hold --base B --head H    `held` and why, or `clear`
    python3 scripts/merge_gate.py pause                      `paused` and why, or `clear`, from main's record
    python3 scripts/merge_gate.py shadow N [--map MAP]       hold and the selected suites for the last N merged PRs
    python3 scripts/merge_gate.py verdict --base B --head H [--map MAP] [--json OUT]
                                                             all three for one change: what the gate would do

hold: a change is held, not merged, when it loosens a check: constitution.py's rules (a removed test or
assertion, an added skip, a raised limit, a grown baseline or allow list, a CI job or step removed or made
skippable), a bug taken out of tests/corpus/bugs.json or newly marked masked, or any change to what the gate
itself decides with (GATE). A held change is one line in the daily outcome report.

pause: auto-merge stops at 2 events in the last 50 merged pull requests. An event is a merged revert, or a push
to main whose run fails again after its one re-run. At the target rate (0.5%, one in 200) one event in 50 happens
22% of the time and says nothing; two happen 2.6% of the time, so they mean a rate several times the target.
December's record (87 pull requests, 7 real failures on main between 9 and 12 Dec, 15 flaky jobs a re-run
cleared) would have paused on 10 Dec. An event stops counting once tests/corpus/bugs.json has a bug whose
`event` names it (the run id or the revert's number): the corpus replay then shows the tier catches it.
Exit 0 once decided; 2 when the change or GitHub can't be read.
"""
import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import constitution  # its loosening rules; the deletion pull request moves them here
import ghread

REPO = constitution.REPO
GATE = {
    'scripts/merge_gate.py': 'what the gate holds and when it pauses',
    'scripts/affected.py': 'which tests a change runs',
    'scripts/corpus.py': 'how the bug corpus is replayed',
}
CORPUS = 'tests/corpus/bugs.json'
WINDOW, EVENTS, TARGET = 50, 2, 0.005


def corpus_loosened(old, new):
    try:
        was = {b['id']: b for b in json.loads(old or '[]')}
        now = {b['id']: b for b in json.loads(new or '[]')}
    except (ValueError, TypeError, KeyError):
        raise constitution.Unreadable(f'{CORPUS} does not parse')
    why = [f'takes bug {i} out of the corpus' for i in sorted(set(was) - set(now))]
    return why + [f'marks bug {i} masked, so no tier has to catch it' for i in sorted(set(was) & set(now))
                  if now[i].get('masked') and not was[i].get('masked')]


def hold(change):
    """change: {path: (old, new)}. The reasons the change is held; empty when clear."""
    why = [line for line in constitution.judge(change) if not line.startswith('lets agents change')]
    why += [f'changes {GATE[path]}: touches {path}' for path in sorted(change) if path in GATE]
    if CORPUS in change:
        why += corpus_loosened(*change[CORPUS])
    return why


def chance_of_at_least(k, n, p):
    return 1 - sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k))


def gh_json(*args):
    r = ghread.read(*args)
    if r.returncode:
        raise RuntimeError(f'gh {" ".join(args[:3])}: {r.stderr.strip()[:200]}')
    return json.loads(r.stdout)


def events(merged, runs, resolved):
    """The events among the last WINDOW merged pull requests not yet in the corpus."""
    window = merged[:WINDOW]
    since = window[-1]['mergedAt'] if window else ''
    found = [f"revert #{p['number']}" for p in window if p['title'].startswith('Revert ') and str(p['number']) not in resolved]
    found += [f"main run {r['databaseId']} failed after its re-run" for r in runs
              if r['createdAt'] >= since and r['conclusion'] == 'failure' and r['attempt'] >= 2 and str(r['databaseId']) not in resolved]
    return found


def pause(merged, runs, corpus):
    resolved = {str(b['event']) for b in corpus if b.get('event')}
    found = events(merged, runs, resolved)
    return found if len(found) >= EVENTS else []


def recent():
    """The last WINDOW merged pull requests, newest first, and main's recent push runs, from GitHub."""
    merged = gh_json('pr', 'list', '-R', REPO, '--state', 'merged', '--limit', str(WINDOW), '--json', 'number,title,mergedAt')
    merged.sort(key=lambda p: p['mergedAt'], reverse=True)
    runs = gh_json('run', 'list', '-R', REPO, '--branch', 'main', '--event', 'push', '--limit', '200',
                   '--json', 'databaseId,conclusion,attempt,createdAt')
    return merged, runs


def select(map_path, base, head):
    """scripts/affected.py's suites for the change, or ALL (with no map, every suite runs)."""
    if not map_path or not Path(map_path).exists():
        return 'ALL'
    out = subprocess.run([sys.executable, str(Path(__file__).parent / 'affected.py'), 'select', map_path, '--base', base, '--head', head],
                         capture_output=True, text=True, check=True).stdout.split()
    return 'ALL' if out == ['ALL'] else out


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = parser.add_subparsers(dest='what', required=True)
    h = sub.add_parser('hold')
    h.add_argument('--base', required=True)
    h.add_argument('--head', required=True)
    sub.add_parser('pause')
    v = sub.add_parser('verdict')
    v.add_argument('--base', required=True)
    v.add_argument('--head', required=True)
    v.add_argument('--map')
    v.add_argument('--json')
    s = sub.add_parser('shadow')
    s.add_argument('n', type=int)
    s.add_argument('--map')
    args = parser.parse_args()
    try:
        if args.what == 'hold':
            why = hold(constitution.gather(args.base, args.head))
            print('held' if why else 'clear')
            for line in why:
                print(f'- {line}')
        elif args.what == 'pause':
            why = pause(*recent(), json.loads(Path(CORPUS).read_text()) if Path(CORPUS).exists() else [])
            print('paused' if why else 'clear')
            for line in why:
                print(f'- {line}')
            print(f'({EVENTS} events in the last {WINDOW} merged pull requests pause; at the {TARGET:.1%} target that '
                  f'happens {chance_of_at_least(EVENTS, WINDOW, TARGET):.1%} of the time)')
        elif args.what == 'verdict':
            held = hold(constitution.gather(args.base, args.head))
            paused = pause(*recent(), json.loads(Path(CORPUS).read_text()) if Path(CORPUS).exists() else [])
            suites = select(args.map, args.base, args.head)
            decision = 'hold' if held else 'pause' if paused else 'merge once the selected suites pass'
            record = {'base': args.base, 'head': args.head, 'decision': decision, 'held': held, 'paused': paused, 'suites': suites}
            if args.json:
                Path(args.json).write_text(json.dumps(record, indent=1) + '\n')
            print(f"gate: {decision}; {'ALL' if suites == 'ALL' else f'{len(suites)} suites'}")
            for line in held + paused:
                print(f'- {line}')
        else:
            merged = gh_json('pr', 'list', '-R', REPO, '--state', 'merged', '--limit', str(args.n),
                             '--json', 'number,title,mergeCommit,baseRefOid,headRefOid')
            for p in merged:
                sha = p['mergeCommit']['oid']
                base = subprocess.run(['git', 'rev-parse', f'{sha}^1'], capture_output=True, text=True).stdout.strip()
                try:
                    why = hold(constitution.gather(base, sha))
                except constitution.Unreadable as e:
                    why = [f"can't read the change: {e}"]
                picked = select(args.map, base, sha)
                suites = 'ALL' if picked == 'ALL' else f'{len(picked)} suites'
                print(f"#{p['number']}\t{'held' if why else 'clear'}\t{suites}\t{why[0] if why else ''}\t{p['title'][:60]}")
    except constitution.Unreadable as e:
        print(f"held\n- can't decide, so held: {e}")
    except (subprocess.CalledProcessError, RuntimeError) as e:
        print(f'merge_gate: could not read the change or GitHub: {e}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
