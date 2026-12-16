#!/usr/bin/env python3
"""Whether a pull request is constitution, Randy's to merge, or plumbing, which agents may merge.

    python3 scripts/constitution.py PR                 read the pull request from GitHub
    python3 scripts/constitution.py --base B --head H  the change from B's merge base to H, in this checkout (CI's job)

It prints `constitution` or `plumbing`, then one line per reason. It always exits 0 once it has decided, so CI
records the verdict without going red; land.py refuses constitution itself. It exits 2 when it can't read the change.

Constitution is a change to what agents may do or how strict the checks are:
  (a) it touches a path in CONSTITUTION: what decides merges, releases and the rules themselves;
  (b) it loosens a check, in a file that holds checks (CHECKS): it removes a test, or an assertion from tests/;
      it adds a skip; it removes a CI job or step, or renames a job (a required check goes missing); it adds
      continue-on-error, `|| true`, or an `if:` (a skipped required job counts as passed); it raises a number
      on a line about a timeout, budget, cap, limit or threshold; or it grows a baseline, an allow or keep list,
      or tests/mutants.json's accepted survivors.
Anything it can't read is constitution. Everything else, tightening included, is plumbing.

Not decidable from a diff: the coach's release charter, which is untracked notes (the prose lint keeps prose
files out of the repository), and branch protection, a GitHub setting and not a file. The merge guard keeps agents off
that setting, and the guard and its wiring are tracked paths here.
"""
import argparse
import ast
import collections
import json
import re
import subprocess
import sys

REPO = 'randyren278/umbra'
CONSTITUTION = {
    '.github/auto-merge.json': 'which classes agents merge themselves',
    'scripts/land.py': 'how an agent pull request merges',
    'scripts/trust.py': 'when a class loses its auto-merge',
    'scripts/contracts.py': 'what each class must show to merge',
    'scripts/ghread.py': 'how the merge rules read GitHub',
    'scripts/fails_without_fix.py': "how a bugfix's test is judged",
    'scripts/release_gate.py': 'when main may be released',
    'scripts/constitution.py': 'what counts as constitution',
    'scripts/rung4.py': 'how rung 4 is measured',
    'scripts/tested.py': "whether a tree's tests run, and whether the release gate counts them",
    'scripts/verify.py': 'which suites each feature needs to pass',
    'scripts/ci_time.py': 'how slow a CI run may be before it fails',
    '.claude/hooks/merge-guard.sh': 'which merge, push and settings commands agents may run',
    '.claude/settings.json': 'which hooks guard every clone',
    'AGENTS.md': 'what agents may do',
}
CHECKS = ('tests/', 'scripts/', '.github/', 'Makefile')
TEST = re.compile(r'^\s*def (test_\w+)', re.M)
SKIP = re.compile(r'@unittest\.skip|\.skipTest\(|\bskipIf\(|\bskipUnless\(|expectedFailure|pytest\.mark\.(skip|xfail)')
ASSERT = re.compile(r'\bassert[A-Z]\w*\(|^\s*assert\s|\bself\.fail\(', re.M)
LOOSER_HIGHER = re.compile(r'timeout|wait_for|sleep|budget|\bcap\b|"cap"|ceiling|limit|threshold|deadline|tolerance|slack|retr(y|ies)|attempts|\bmax', re.I)
NUMBER = re.compile(r'\d+(?:\.\d+)?')
LISTS = re.compile(r'KEEP|ALLOW|EXEMPT|IGNORE|ACCEPT|SKIP|NO_HUMAN')
BASELINES = ('scripts/lint-baseline.txt', 'scripts/comment-baseline.txt', 'scripts/prose-allow.txt')
COUNTS = 'scripts/format-baseline.txt'
MUTANTS = 'tests/mutants.json'


class Unreadable(Exception):
    pass


def entries(text):
    return [line for line in (text or '').split('\n') if line.strip() and not line.startswith('#')]


def workflow(text):
    """{job id: {'name', 'steps', 'if'}} by indentation: jobs at 2 spaces, their keys at 4, steps at 6."""
    jobs, job, inside = {}, None, False
    for line in (text or '').split('\n'):
        if re.match(r'^jobs:\s*$', line):
            inside = True
        elif inside and (m := re.match(r'^  ([\w-]+):\s*$', line)):
            job = jobs.setdefault(m[1], {'name': m[1], 'steps': 0})
        elif inside and re.match(r'^\S', line):
            inside, job = False, None
        elif job is not None and (m := re.match(r'^    name:\s*(.+?)\s*$', line)):
            job['name'] = m[1].strip('\'"')
        elif job is not None and re.match(r'^      - ', line):
            job['steps'] += 1
    return jobs


def ifs(text):
    """`if:` lines that can skip something: `if: always()` only ever runs more."""
    return sum(1 for m in re.finditer(r'^\s*(?:- )?if:\s*(.*)$', text or '', re.M) if m[1].strip() not in ('always()', '${{ always() }}'))


def lists(text, path):
    """Each module-level KEEP/ALLOW-like literal's length."""
    try:
        tree = ast.parse(text or '')
    except SyntaxError as e:
        raise Unreadable(f'{path} does not parse ({e.msg}), so its allow and keep lists can\'t be compared')
    found = {}
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                if isinstance(target, ast.Name) and LISTS.search(target.id):
                    found[target.id] = len(node.value.keys if isinstance(node.value, ast.Dict) else node.value.elts)
    return found


def survivors(text):
    try:
        return sum(len(entry.get('survivors', [])) for entry in json.loads(text or '{}').values())
    except (ValueError, AttributeError):
        raise Unreadable(f'{MUTANTS} does not parse, so its accepted survivors can\'t be counted')


def shape(line):
    """A line without its trailing comment, numbers as #, and closing brackets and commas: what a number change leaves alone."""
    return NUMBER.sub('#', re.sub(r'\s+#.*$', '', line)).rstrip(' ,)]}')


def raised(path, old, new):
    """Lines where only numbers changed (a trailing comment, an added argument or a moved line doesn't matter), on a line
    about a limit or a wait, and one went up. Each removed line pairs with the most alike added line in its block."""
    import difflib
    a, b = (old or '').split('\n'), (new or '').split('\n')
    found = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != 'replace':
            continue
        free = list(b[j1:j2])
        for before in a[i1:i2]:
            fits = [x for x in free if shape(x).startswith(shape(before)) and shape(before)]
            if not fits:
                continue
            after = max(fits, key=lambda x: difflib.SequenceMatcher(None, shape(before), shape(x)).ratio())
            free.remove(after)
            if not LOOSER_HIGHER.search(after):
                continue
            pairs = zip(map(float, NUMBER.findall(re.sub(r'\s+#.*$', '', before))), map(float, NUMBER.findall(re.sub(r'\s+#.*$', '', after))))
            if any(y > x for x, y in pairs):
                found.append(f'raises a limit in {path}: {before.strip()[:70]!r} -> {after.strip()[:70]!r}')
    return found


def judge(change):
    """change: {path: (old text or None, new text or None)}. The reasons it is constitution; empty for plumbing."""
    why = []
    for path in sorted(change):
        if path in CONSTITUTION:
            why.append(f'lets agents change {CONSTITUTION[path]}: touches {path}')
    checks = {p: t for p, t in change.items() if p.startswith(CHECKS) or p == 'Makefile'}
    for path, (old, new) in checks.items():
        if old is False or new is False:
            raise Unreadable(f'{path} is not text')
    py = {p: t for p, t in checks.items() if p.endswith('.py')}
    tests = {p: t for p, t in py.items() if p.startswith('tests/')}
    total = lambda pattern, side, files: sum(len(pattern.findall(t[side] or '')) for t in files.values())
    gone = collections.Counter(n for t in tests.values() for n in TEST.findall(t[0] or '')) - \
        collections.Counter(n for t in tests.values() for n in TEST.findall(t[1] or ''))
    why += [f'makes the tests less strict: removes {name}' for name in sorted(gone)]
    if total(SKIP, 1, py) > total(SKIP, 0, py):
        why.append('makes the tests less strict: adds a skip')
    if (before := total(ASSERT, 0, tests)) > (after := total(ASSERT, 1, tests)):
        why.append(f'makes the tests less strict: removes {before - after} assertion(s) from tests/')
    for path, (old, new) in checks.items():
        if path.startswith('.github/workflows/'):
            was, now = workflow(old), workflow(new)
            why += [f'makes CI less strict: removes job {job} from {path}' for job in sorted(set(was) - set(now))]
            names = {j['name'] for j in was.values()} - {j['name'] for j in now.values()}
            why += [f'makes CI less strict: job {name!r} is gone or renamed, so a required check can go missing' for name in sorted(names)
                    if name not in set(was) - set(now)]
            why += [f'makes CI less strict: job {job} loses {was[job]["steps"] - now[job]["steps"]} step(s)'
                    for job in sorted(set(was) & set(now)) if now[job]['steps'] < was[job]['steps']]
            if (new or '').count('continue-on-error') > (old or '').count('continue-on-error'):
                why.append(f'makes CI less strict: adds continue-on-error in {path}')
            if ifs(new) > ifs(old):
                why.append(f'makes CI less strict: adds an if: in {path}, which can skip a job or step (a skipped required job passes)')
        if (new or '').count('|| true') > (old or '').count('|| true') and not path.endswith('.py'):
            why.append(f'makes a check less strict: adds `|| true` in {path}')
        why += raised(path, old, new)
        if path in BASELINES and len(entries(new)) > len(entries(old)):
            why.append(f'makes lint less strict: {path} grows by {len(entries(new)) - len(entries(old))}')
        if path == COUNTS:
            count = lambda t: sum(int(line.split('\t')[2]) for line in entries(t) if len(line.split('\t')) > 2)
            if count(new) > count(old):
                why.append(f'makes lint less strict: {path} allows {count(new) - count(old)} more')
        if path == MUTANTS and survivors(new) > survivors(old):
            why.append(f'makes the mutation gate less strict: {path} accepts {survivors(new) - survivors(old)} more survivor(s)')
        if path.endswith('.py') and new is not None:
            was, now = lists(old, path) if old is not None else {}, lists(new, path)
            why += [f'makes a check less strict: {path} {name} grows from {was.get(name, 0)} to {n}'
                    for name, n in sorted(now.items()) if n > was.get(name, 0)]
    return why


def git(*args):
    return subprocess.run(['git', *args], capture_output=True, text=True, check=True).stdout


def show(sha, path):
    shown = subprocess.run(['git', 'show', f'{sha}:{path}'], capture_output=True)
    if shown.returncode:
        return None
    try:
        return shown.stdout.decode()
    except UnicodeDecodeError:
        return False


def gather(base, head):
    """{path: (old, new)} for what head changed since its merge base with base."""
    base = git('merge-base', base, head).strip()
    change = {}
    for line in git('diff', '--name-status', '--no-renames', base, head).splitlines():
        status, path = line.split('\t', 1)
        change[path] = (show(base, path), show(head, path))
    return change


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('pr', type=int, nargs='?')
    parser.add_argument('--base')
    parser.add_argument('--head')
    args = parser.parse_args()
    try:
        if args.pr:
            pr = json.loads(subprocess.run(['gh', 'api', f'repos/{REPO}/pulls/{args.pr}'], capture_output=True, text=True, check=True).stdout)
            subprocess.run(['git', 'fetch', '-q', 'origin', f'pull/{args.pr}/head', pr['base']['sha']], check=True)
            change = gather(pr['base']['sha'], pr['head']['sha'])
        elif args.base and args.head:
            change = gather(args.base, args.head)
        else:
            parser.error('give a PR, or --base and --head')
        why = judge(change)
    except Unreadable as e:
        why = [f"can't decide, so constitution: {e}"]
    except subprocess.CalledProcessError as e:
        print(f'constitution: could not read the change: {e}', file=sys.stderr)
        return 2
    print('constitution' if why else 'plumbing')
    for line in why or [f'no constitution path, and no loosening in {len(change)} changed file(s)']:
        print(f'- {line}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
