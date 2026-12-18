#!/usr/bin/env python3
"""Each class's contract: what a pull request's label promises about its diff. The merge gate's verdict
(scripts/merge_gate.py verdict --pr) stays red until the contract is met.

    python3 scripts/contracts.py ci BASE LABEL...   the CI contract job's part, run in a checkout of the head
                                                    (CI runs the base branch's copy, not the pull request's)

  tests    only tests/ changed.
  lint     a baseline (scripts/lint-, comment- or format-baseline.txt) shrank and none grew. Outside the
           baselines, only files a dropped entry names changed. Every line removed there is one a dropped
           lint or comment entry listed. Format entries name a file and a count, not a line, so a format fix
           is held to its file.
  bugfix   a fix outside tests/ with a new or changed test, and CI's contract job green: with the fix undone
           the test fails, and with it the test passes (scripts/fails_without_fix.py).
  feature  a new or changed tests/features.json entry, and CI's contract job green: scripts/verify.py FEATURE
           ran its suites. (The verifier's clearance is the gate's own check.)
  ci       nothing beyond the gate's: what it may not loosen, the gate holds.
"""
import collections
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
_spec = importlib.util.spec_from_file_location('ghread', Path(__file__).resolve().parent / 'ghread.py')
ghread = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ghread)

REPO = 'randyren278/umbra'
BASELINES = {'scripts/lint-baseline.txt': 'lines', 'scripts/comment-baseline.txt': 'lines', 'scripts/format-baseline.txt': 'counts'}
FEATURES = 'tests/features.json'
CLASSES = ('tests', 'lint', 'bugfix', 'feature', 'ci')


def collapse(text):
    return ' '.join(text.split())


def entries(text):
    return [line for line in (text or '').split('\n') if line.strip() and not line.startswith('#')]


def named(baseline, entry):
    """The file a baseline entry names: lint and format entries name a Swift file in Sources/."""
    name = entry.split('\t')[0]
    return name if baseline == 'scripts/comment-baseline.txt' else f'Sources/{name}'


def hunks(patch):
    """Each hunk of a unified diff as (removed, added) lines, without their - and +."""
    found, removed, added, inside = [], [], [], False
    for line in patch.split('\n'):
        if line.startswith('@@'):
            if inside:
                found.append((removed, added))
            removed, added, inside = [], [], True
        elif inside and line.startswith('-'):
            removed.append(line[1:])
        elif inside and line.startswith('+'):
            added.append(line[1:])
    if inside:
        found.append((removed, added))
    return found


def tests(change):
    if outside := sorted(f for f in change['files'] if not f.startswith('tests/')):
        return f'class:tests changes {", ".join(outside)}, outside tests/'
    return None


def lint(change):
    dropped, texts, whole = False, collections.defaultdict(list), set()
    for baseline, kind in BASELINES.items():
        before, after = entries(change['base'].get(baseline)), entries(change['head'].get(baseline))
        if kind == 'lines':
            gone, grew = collections.Counter(before) - collections.Counter(after), collections.Counter(after) - collections.Counter(before)
            if grew:
                return f'{baseline} grew: {next(iter(grew))!r}'
            for entry in gone.elements():
                dropped = True
                texts[named(baseline, entry)].append(collapse(entry.split('\t', 2)[2]))
        else:
            counts = lambda lines: {tuple(l.split('\t')[:2]): int(l.split('\t')[2]) for l in lines}
            old, new = counts(before), counts(after)
            if grew := [k for k, n in new.items() if n > old.get(k, 0)]:
                return f'{baseline} grew: {"/".join(grew[0])}'
            for key in [k for k, n in old.items() if new.get(k, 0) < n]:
                dropped = True
                whole.add(named(baseline, key[0]))
    if not dropped:
        return f'class:lint shrinks no baseline ({", ".join(BASELINES)})'
    for path in sorted(set(change['files']) - set(BASELINES)):
        if path in whole:
            continue
        if path not in texts:
            return f'class:lint changes {path}, which no dropped baseline entry names'
        patch = change['patches'].get(path)
        if patch is None:
            return f'class:lint: no diff of {path} to check its lines against the baseline'
        for removed, _ in hunks(patch):
            if not removed:
                return f'class:lint adds lines to {path} without fixing a listed one'
            for line in map(collapse, removed):
                if line and not any(text and text in line for text in texts[path]):
                    return f'class:lint changes a line of {path} no dropped entry lists: {line[:100]!r}'
    return None


def bugfix(change):
    if not [f for f in change['files'] if not f.startswith('tests/')]:
        return 'class:bugfix fixes nothing outside tests/'
    if not [f for f in change['files'] if f.startswith('tests/test_') and f.endswith('.py')]:
        return 'class:bugfix adds or changes no test (tests/test_*.py)'
    if (job := change['jobs'].get('contract')) != 'success':
        return f'class:bugfix needs CI\'s contract job green (with the fix undone, its test must fail); it is {job or "missing"}'
    return None


def changed_features(base, head):
    before, after = json.loads(base or '{}'), json.loads(head or '{}')
    return sorted(name for name, entry in after.items() if name != 'tests' and before.get(name) != entry)


def feature(change):
    if not changed_features(change['base'].get(FEATURES), change['head'].get(FEATURES)):
        return f'class:feature adds or changes no {FEATURES} entry'
    if (job := change['jobs'].get('contract')) != 'success':
        return f'class:feature needs CI\'s contract job green (scripts/verify.py FEATURE); it is {job or "missing"}'
    return None


def check(cls, change):
    """Why this change doesn't meet its class's contract, or None when it does. change: files (path: status),
    patches (path: unified diff), base and head (path: text, for the baselines and FEATURES), jobs (CI's
    job: conclusion)."""
    return {'tests': tests, 'lint': lint, 'bugfix': bugfix, 'feature': feature}.get(cls, lambda _c: None)(change)


def gh(*args):
    r = ghread.read(*args)
    r.check_returncode()
    return r.stdout


def api(path):
    return json.loads(gh('api', '--paginate', '--slurp', path))


def jobs(head):
    """Each job of the newest CI run on this head commit, and its conclusion (None while it runs)."""
    runs = api(f'repos/{REPO}/actions/workflows/ci.yml/runs?head_sha={head}&per_page=20')[0]['workflow_runs']
    run = max(runs, key=lambda r: r['created_at'], default=None)
    return {j['name']: j['conclusion'] for page in api(f'repos/{REPO}/actions/runs/{run["id"]}/jobs?per_page=100') for j in page['jobs']} if run else {}


def classes(labels):
    return [n.removeprefix('class:') for n in labels if n.startswith('class:')]


def ci(base, labels):
    """CI's contract job: the part of a contract that needs a build."""
    cls = classes(labels)
    if cls == ['bugfix']:  # this copy's sibling (the base branch's, in CI) judges the tree in the working directory
        judge = Path(__file__).resolve().parent / 'fails_without_fix.py'
        return subprocess.run([sys.executable, str(judge), base], env={**os.environ, 'FWF_REPO': os.getcwd()}).returncode
    if cls == ['feature']:
        old = subprocess.run(['git', 'show', f'{base}:{FEATURES}'], capture_output=True, text=True).stdout
        names = changed_features(old, open(FEATURES).read())
        if not names:
            print(f'no new or changed {FEATURES} entry')
            return 1
        print(f'scripts/verify.py {" ".join(names)}', flush=True)
        return subprocess.run([sys.executable, 'scripts/verify.py', *names]).returncode
    print(f'no contract job part for {", ".join("class:" + c for c in cls) or "no class"}')
    return 0


def main():
    return ci(sys.argv[2], sys.argv[3:]) if sys.argv[1:2] == ['ci'] else print(__doc__) or 2


if __name__ == '__main__':
    sys.exit(main())
