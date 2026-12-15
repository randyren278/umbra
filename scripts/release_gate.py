#!/usr/bin/env python3
"""Whether main may become a release candidate: one line per check, with its evidence. A prototype.

    python3 scripts/release_gate.py [--head SHA] [--since TAG]   judge origin/main (or SHA) since the last v tag
    python3 scripts/release_gate.py ... --record FILE            and write what it read to FILE, as JSON
    python3 scripts/release_gate.py --facts FILE                 judge facts written by --record (no git, no GitHub)

  features  scripts/verify.py's map holds, and CI's run of the head passed every test share, so every feature's suites;
            a run that skipped them for files already tested green (#12) counts the run that tested them (scripts/tested.py).
  mutation  the newest full mutation gate run on main (scheduled or dispatched, not a pull request's) is green.
  audits    every class:feature pull request merged since the tag and since feature's auto-merge went on (.github/auto-merge.json)
            has a "[coach audit] approved" comment and none sending it back. Before that, Randy's click merged them.
  main      CI's newest push run of the head is green.
  version   the next version: minor when a class:feature pull request merged since the tag, else patch.
  notes     every pull request since the tag has exactly one class: label; the notes list them by class.
Exits 1 when any check fails."""
import argparse
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = 'randyren278/umbra'
ORDER = ('feature', 'bugfix', 'tests', 'lint', 'ci')
HEADINGS = {'feature': 'Features', 'bugfix': 'Fixes', 'tests': 'Tests', 'lint': 'Lint', 'ci': 'CI'}
APPROVED, SENT_BACK = '[coach audit] approved', '[coach audit] sent back'


def classes(labels):
    return [label.removeprefix('class:') for label in labels if label.startswith('class:')]


def next_version(tag, prs):
    major, minor, patch = (int(n) for n in re.match(r'v?(\d+)\.(\d+)\.(\d+)', tag).groups())
    features = [pr for pr in prs if classes(pr['labels']) == ['feature']]
    return (f'{major}.{minor + 1}.0' if features else f'{major}.{minor}.{patch + 1}'), features


def judge(facts):
    """Each check as (passed, name, evidence)."""
    found, head, run = [], facts['head'][:7], facts['main_run']
    tests = {name: c for name, c in (run or {}).get('jobs', {}).items() if name.startswith('test')}
    map_problems = facts['features']['problems']
    if map_problems:
        found.append((False, 'features', f'tests/features.json: {map_problems[0]} ({len(map_problems)} problems)'))
    elif tests and all(c == 'skipped' for c in tests.values()):
        # #12: a push of files a run already tested green skips its tests; that run is the evidence.
        found.append((bool(run.get('tested_by')), 'features',
                      f'run {run["id"]} of {head} skipped its tests: tree {run.get("tree", "?")[:7]} '
                      + (f'tested green by run {run["tested_by"]} (scripts/tested.py)' if run.get('tested_by') else 'has no green run that tested it')))
    elif not tests or any(c != 'success' for c in tests.values()):
        found.append((False, 'features', f'CI\'s run of {head} did not pass every test share: {tests or "none ran"}'))
    else:
        found.append((True, 'features', f'{facts["features"]["count"]} features, map holds; their suites passed in run {run["id"]} '
                                        f'({len(tests)} test shares) of {head}'))
    mutation = facts['mutation']
    if not mutation:
        found.append((False, 'mutation', 'no full mutation gate run on main yet, only pull requests\'; '
                                         'it runs Mondays 06:17 UTC, or: gh workflow run mutate.yml --ref main'))
    else:
        found.append((mutation['conclusion'] == 'success', 'mutation',
                      f'run {mutation["id"]} ({mutation["event"]}, {mutation["created_at"]}, {mutation["head_sha"][:7]}): {mutation["conclusion"]}'))
    on = facts['feature_on']
    features = [p for p in facts['prs'] if classes(p['labels']) == ['feature']]
    owed = [p for p in features if on and p['merged_at'] >= on]
    unaudited = []
    for pr in owed:
        if any(SENT_BACK in c for c in pr['comments']):
            unaudited.append(f'#{pr["number"]} was sent back by the coach')
        elif not any(APPROVED in c for c in pr['comments']):
            unaudited.append(f'#{pr["number"]} has no "{APPROVED}" comment')
    clicked = ', '.join(f'#{p["number"]}' for p in features if p not in owed)
    found.append((not unaudited, 'audits', '; '.join(unaudited) if unaudited else
                  f'{len(owed)} class:feature pull requests merged since feature auto-merge went on ({on or "never"}), each approved'
                  + (f'; Randy\'s click merged {clicked}' if clicked else '')))
    if not run:
        found.append((False, 'main', f'CI has no push run of {head}'))
    else:
        bad = {name: c for name, c in run['jobs'].items() if c not in ('success', 'skipped')}
        found.append((run['conclusion'] == 'success' and not bad, 'main',
                      f'run {run["id"]} of {head}: {run["conclusion"]}' + (f', {bad}' if bad else f', {len(run["jobs"])} jobs')))
    if not facts['prs']:
        found.append((False, 'version', f'nothing merged since {facts["tag"]}'))
    else:
        version, features = next_version(facts['tag'], facts['prs'])
        why = f'class:feature {", ".join("#" + str(p["number"]) for p in features)}' if features else 'no class:feature'
        found.append((True, 'version', f'{facts["tag"]} -> v{version} ({why})'))
    unclassed = [f'#{p["number"]} ({", ".join(classes(p["labels"])) or "no class"})' for p in facts['prs'] if len(classes(p['labels'])) != 1]
    found.append((not unclassed, 'notes', f'needs one class: label: {", ".join(unclassed)}' if unclassed
                  else f'{len(facts["prs"])} pull requests since {facts["tag"]}'))
    return found


def notes(prs):
    lines = []
    for cls in sorted({c for p in prs for c in classes(p['labels'])}, key=lambda c: (ORDER + (c,)).index(c)):
        lines += [f'### {HEADINGS.get(cls, cls)}', *(f'- {p["title"]} (#{p["number"]})' for p in prs if classes(p['labels']) == [cls]), '']
    return '\n'.join(lines)


def git(*args, cwd=ROOT):
    return subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def api(path):
    return json.loads(subprocess.run(['gh', 'api', path], capture_output=True, text=True, check=True).stdout)


def module(name):
    """A sibling script, so the gate asks CI's own logic (scripts/tested.py, scripts/verify.py) instead of a copy."""
    spec = importlib.util.spec_from_file_location(name, ROOT / f'scripts/{name}.py')
    found = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(found)
    return found


def gather(head, since):
    git('fetch', '-q', '--tags', 'origin', 'main')
    head = git('rev-parse', head or 'origin/main')
    tag = since or git('describe', '--tags', '--abbrev=0', '--match', 'v[0-9]*', head)
    merged = git('log', '--first-parent', '--merges', '--format=%s', f'{tag}..{head}').split('\n')
    prs = []
    for number in [int(m.group(1)) for s in merged if (m := re.match(r'Merge pull request #(\d+)', s))]:
        pr = api(f'repos/{REPO}/pulls/{number}')
        entry = {'number': number, 'title': pr['title'], 'labels': [label['name'] for label in pr['labels']], 'merged_at': pr['merged_at'],
                 'comments': []}
        if classes(entry['labels']) == ['feature']:
            entry['comments'] = [c['body'] for c in api(f'repos/{REPO}/issues/{number}/comments?per_page=100')]
            entry['comments'] += [c['body'] for c in api(f'repos/{REPO}/commits/{pr["head"]["sha"]}/comments?per_page=100')]
        prs.append(entry)
    # branch=main: a tag of the same commit gets a push run of its own, which is not main's.
    runs = api(f'repos/{REPO}/actions/workflows/ci.yml/runs?head_sha={head}&event=push&branch=main&per_page=20')['workflow_runs']
    run = max(runs, key=lambda r: r['created_at'], default=None)
    main_run = run and {'id': run['id'], 'conclusion': run['conclusion'],
                        'jobs': {j['name']: j['conclusion'] for j in api(f'repos/{REPO}/actions/runs/{run["id"]}/jobs?per_page=100')['jobs']}}
    if main_run and (tests := [c for n, c in main_run['jobs'].items() if n.startswith('test')]) and all(c == 'skipped' for c in tests):
        main_run['tree'] = git('rev-parse', f'{head}^{{tree}}')
        main_run['tested_by'] = module('tested').green_run(main_run['tree'])
    full = [r for r in api(f'repos/{REPO}/actions/workflows/mutate.yml/runs?branch=main&status=completed&per_page=50')['workflow_runs']
            if r['event'] != 'pull_request']
    mutation = full and {k: max(full, key=lambda r: r['created_at'])[k] for k in ('id', 'event', 'created_at', 'head_sha', 'conclusion')}
    switch = subprocess.run(['git', 'show', f'{head}:.github/auto-merge.json'], cwd=ROOT, capture_output=True, text=True)
    feature_on = json.loads(switch.stdout).get('feature') if switch.returncode == 0 else None  # before #22 there was no switch
    # The head's own tests/, not this checkout's: the gate judges the commit it names.
    with tempfile.TemporaryDirectory() as tree:
        archive = subprocess.run(['git', 'archive', head, 'tests'], cwd=ROOT, capture_output=True, check=True).stdout
        subprocess.run(['tar', '-x', '-C', tree], input=archive, check=True)
        mapped = Path(tree) / 'tests/features.json'
        features = json.loads(mapped.read_text()) if mapped.exists() else {}
        problems = module('verify').problems(Path(tree), features) if features else [f'{head[:7]} has no tests/features.json']
    return {'head': head, 'tag': tag, 'prs': prs, 'main_run': main_run, 'mutation': mutation or None, 'feature_on': feature_on,
            'features': {'count': len(features), 'problems': problems, 'tree': git('rev-parse', f'{head}^{{tree}}')}}


def main():
    parser = argparse.ArgumentParser(description='Whether main may become a release candidate.')
    parser.add_argument('--head')
    parser.add_argument('--since')
    parser.add_argument('--record')
    parser.add_argument('--facts')
    args = parser.parse_args()
    facts = json.loads(Path(args.facts).read_text()) if args.facts else gather(args.head, args.since)
    if args.record:
        Path(args.record).write_text(json.dumps(facts, indent=1) + '\n')
    found = judge(facts)
    for passed, name, evidence in found:
        print(f'{"ok  " if passed else "FAIL"}  {name:<9} {evidence}')
    failed = sum(not passed for passed, _, _ in found)
    print(f'\nrelease gate: {failed} of {len(found)} checks fail' if failed else f'\nrelease gate: all {len(found)} checks hold')
    if facts['prs']:
        print(f'\nNotes for v{next_version(facts["tag"], facts["prs"])[0]}:\n\n{notes(facts["prs"])}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
