#!/usr/bin/env python3
"""Each class's contract: what a pull request must show before land.py may merge it without Randy (Randy,
2026-12-15: green means right).

    python3 scripts/contracts.py PR                 the pull request's contract, read from GitHub: met, or why not
    python3 scripts/contracts.py ci BASE LABEL...   the CI contract job's part, run in a checkout of the head
                                                    (CI runs the base branch's copy, not the pull request's)

Every class: the label must match the diff, and a pull request that touches what guards the merge (GUARDED)
is Randy's, whatever its label.
  tests    only tests/ changed.
  lint     a baseline (scripts/lint-, comment- or format-baseline.txt) shrank and none grew. Outside the
           baselines, only files a dropped entry names changed. Every line removed there is one a dropped
           lint or comment entry listed. Format entries name a file and a count, not a line, so a format fix
           is held to its file. make check is green (CI's check job).
  bugfix   a fix outside tests/ with a new or changed test, and CI's contract job green: with the fix undone
           the test fails, and with it the test passes (scripts/fails_without_fix.py).
  feature  a new or changed tests/features.json entry, and CI's contract job green: scripts/verify.py FEATURE
           ran its suites. A change under tests/golden/ also needs a comment on the head commit saying
           "[coach audit] approved".
  ci       plumbing only (scripts/constitution.py decides; land.py refuses constitution in every class): a
           "[coach audit] approved at SHA" comment naming the head commit, and every CI job of the head's run green.
"""
import collections
import importlib.util
import re
import json
import os
import subprocess
import sys
from pathlib import Path
_spec = importlib.util.spec_from_file_location('ghread', Path(__file__).resolve().parent / 'ghread.py')
ghread = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ghread)

REPO = 'randyren278/umbra'
# What judges a pull request: a change to one is Randy's to review, whatever the label says.
GUARDED = ('scripts/land.py', 'scripts/trust.py', 'scripts/contracts.py', 'scripts/fails_without_fix.py', 'scripts/verify.py',
           'tests/run.sh', 'Makefile', 'Sources/Gate.swift', 'AGENTS.md')
BASELINES = {'scripts/lint-baseline.txt': 'lines', 'scripts/comment-baseline.txt': 'lines', 'scripts/format-baseline.txt': 'counts'}
FEATURES = 'tests/features.json'
AUDITED = '[coach audit] approved'
AUDIT_AT = re.compile(r'\[coach audit\] approved at ([0-9a-f]{7,40})')
# How many lines the orchestrator changed in a worker's diff before opening it: hidden rework, said out loud.
FIXED = re.compile(r'^\W*Lines fixed before open:\W*\d+', re.M)
OWNER = REPO.split('/')[0]


def owned(comment):
    """Whether the repo's owner wrote this comment (REST gives user, gh pr view gives author): the repo is public,
    so anyone could post an audit line on a pull request. Every agent posts as the owner too, so this keeps
    strangers out, not an agent: the coach's audit stays apart from the agents by convention and the merge guard."""
    return ((comment.get('user') or comment.get('author') or {}).get('login')) == OWNER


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


def guarded(files):
    return sorted(f for f in files if f.startswith('.github/') or f in GUARDED)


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
    if change['jobs'].get('check') != 'success':
        return f'class:lint needs make check green; CI\'s check job is {change["jobs"].get("check") or "missing"}'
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
    golden = sorted(f for f in change['files'] if f.startswith('tests/golden/'))
    if golden and not any(AUDITED in body for body in change['comments']):
        return f'class:feature changes {", ".join(golden)}: needs a "{AUDITED}" comment on its head commit'
    return None


def plumbing(change):
    head = change.get('sha') or ''
    if not any(head and head.startswith(m) for body in change['comments'] for m in AUDIT_AT.findall(body)):
        return f'class:ci needs a "[coach audit] approved at {head[:7] or "<head sha>"}" comment for its head commit'
    jobs = change['jobs']
    if not jobs or any(c not in ('success', 'skipped') for c in jobs.values()) or 'success' not in jobs.values():
        red = sorted(f'{name}: {c or "running"}' for name, c in jobs.items() if c not in ('success', 'skipped'))
        return f'class:ci needs every CI job green; {", ".join(red) or "no CI run on its head"}'
    return None


def check(cls, change):
    """Why a pull request of this class with this change may not land without Randy, or None when it may."""
    if not FIXED.search(change.get('body') or ''):
        return 'its body states no "Lines fixed before open: N" (the lines the orchestrator changed before opening it)'
    if cls == 'ci':
        return plumbing(change)  # touching .github/ is its job; constitution.py judges what it may touch
    if touched := guarded(change['files']):
        return f'touches {", ".join(touched)}: Randy reviews that'
    return {'tests': tests, 'lint': lint, 'bugfix': bugfix, 'feature': feature}[cls](change)


def gh(*args):
    r = ghread.read(*args)
    r.check_returncode()
    return r.stdout


def api(path):
    return json.loads(gh('api', '--paginate', '--slurp', path))


def content(path, ref):
    # A dropped connection is retried, so only a 404 reads as no such file.
    shown = ghread.read('api', '-H', 'Accept: application/vnd.github.raw', f'repos/{REPO}/contents/{path}?ref={ref}')
    return shown.stdout if shown.returncode == 0 else None


def gather(base, head):
    """What the contracts read, for the change from base (a ref or a sha) to the head commit."""
    files, patches = {}, {}
    pages = api(f'repos/{REPO}/compare/{base}...{head}?per_page=100')
    base = pages[0]['merge_base_commit']['sha']  # what the head changed, not what main did since
    for page in pages:
        for f in page['files']:
            files[f['filename']] = f['status']
            patches[f['filename']] = f.get('patch')
            if f.get('previous_filename'):
                files[f['previous_filename']] = 'renamed'
    watched = [*BASELINES, FEATURES]
    return {'files': files, 'patches': patches, 'jobs': jobs(head), 'sha': head,
            'base': {p: content(p, base) for p in watched}, 'head': {p: content(p, head) for p in watched},
            'comments': [c['body'] for page in api(f'repos/{REPO}/commits/{head}/comments?per_page=100') for c in page if owned(c)]}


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
    if sys.argv[1:2] == ['ci']:
        return ci(sys.argv[2], sys.argv[3:])
    number = sys.argv[1]
    pr = api(f'repos/{REPO}/pulls/{number}')[0]
    cls = classes(label['name'] for label in pr['labels'])
    if len(cls) != 1:
        print(f'#{number}: needs exactly one class: label')
        return 1
    why = check(cls[0], {**gather(pr['base']['sha'], pr['head']['sha']), 'body': pr['body']})
    print(f'#{number} class:{cls[0]} {pr["head"]["sha"][:7]}: {"refused: " + why if why else "contract met"}')
    return 1 if why else 0


if __name__ == '__main__':
    sys.exit(main())
