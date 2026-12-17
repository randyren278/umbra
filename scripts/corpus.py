#!/usr/bin/env python3
"""The bug corpus: real bugs that once reached CI, each kept as a patch that puts it back on today's code.

    scripts/corpus.py list
    scripts/corpus.py check ID...                 the patch applies to HEAD; its tests fail with it, pass without
    scripts/corpus.py replay [--ids A,B] [--jobs N] [--json OUT] -- CMD...
                                                  each bug in its own worktree at HEAD, patch committed; CMD runs
                                                  there; caught = CMD exits nonzero, except 125: the tree with the
                                                  bug didn't build, so no catch. CMD runs once on HEAD first and
                                                  must pass, so a red tier can't look like a catch.

tests/corpus/bugs.json lists the bugs: {id, fix (the commit that fixed it), tests (suite.Class.test ids, or
check:COMMAND, that fail on it every run), note}; tests/corpus/ID.patch is the bug against today's main. Every tier must catch every bug, and
every post-merge failure or revert adds one. Worktrees go to $CORPUS_WORK (default: a new folder under $TMPDIR).
"""
import json, os, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / 'tests/corpus'
UNBUILDABLE = 125  # a tier command's exit when the tree does not build (git bisect's "can't test")


def bugs():
    """The bugs a tier must catch; one marked masked (why it can't show on today's code) is listed only."""
    return [b for b in json.loads((CORPUS / 'bugs.json').read_text()) if not b.get('masked')]


def git(*args, cwd=ROOT, check=True):
    return subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True, check=check).stdout.strip()


def worktree(base, name, patch):
    """A detached worktree at HEAD under base, with the patch (if any) applied and committed."""
    path = base / name
    git('worktree', 'add', '-q', '--detach', str(path), 'HEAD')
    if patch:
        r = subprocess.run(['git', 'apply', '--index', str(patch)], cwd=path, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f'{patch.name} does not apply to HEAD: {r.stderr.strip()}')
        git('-c', 'user.name=corpus', '-c', 'user.email=corpus@localhost', 'commit', '-q', '-m', f'corpus: {name}', cwd=path)
    return path


def remove(path):
    git('worktree', 'remove', '--force', str(path), check=False)
    shutil.rmtree(path, ignore_errors=True)


def run(cmds, cwd, log):
    """Runs each command until one fails: (that exit or 0, seconds)."""
    start, code = time.monotonic(), 0
    with open(log, 'w') as out:
        for cmd in cmds:
            code = subprocess.run(cmd, cwd=cwd, stdout=out, stderr=subprocess.STDOUT).returncode
            if code:
                break
    return code, round(time.monotonic() - start, 1)


def tests_cmds(ids):
    """tests/run.sh for the named tests, one run per suite (a -k that matches nothing in a suite exits 5); an id
    `check:COMMAND` is a static check run as is."""
    checks = [t[len('check:'):].split() for t in ids if t.startswith('check:')]
    ids = [t for t in ids if not t.startswith('check:')]
    suites = sorted({t.split('.')[0] for t in ids})
    return checks + [['tests/run.sh', '--only', s, *[a for t in ids if t.startswith(s + '.') for a in ('-k', t.split('.')[-1])]] for s in suites]


def check(ids, base):
    table = {b['id']: b for b in bugs()}
    failed = 0
    for id in ids:
        bug = table[id]
        cmds = tests_cmds(bug['tests'])
        results = {}
        for name, patch in (('clean', None), ('bug', CORPUS / f'{id}.patch')):
            path = worktree(base, f'{id}-{name}', patch)
            try:
                results[name] = run(cmds, path, base / f'{id}-{name}.log')
            finally:
                remove(path)
        ok = results['clean'][0] == 0 and results['bug'][0] != 0
        failed += not ok
        print(f"{id}: {'ok' if ok else 'BROKEN'} (clean exit {results['clean'][0]}, with the bug exit {results['bug'][0]}; "
              f"{results['clean'][1]} s, {results['bug'][1]} s) logs {base}/{id}-*.log")
    return 1 if failed else 0


def replay(ids, jobs, cmd, base, out):
    path = worktree(base, 'head', None)
    try:
        code, seconds = run([cmd], path, base / 'head.log')
    finally:
        remove(path)
    if code:
        print(f'replay: the tier fails on HEAD (exit {code}, log {base}/head.log): fix that first', file=sys.stderr)
        return 2

    def one(id):
        path = worktree(base, id, CORPUS / f'{id}.patch')
        try:
            code, s = run([cmd], path, base / f'{id}.log')
        finally:
            remove(path)
        # 125, as for git bisect: the tree with the bug doesn't build, so the tier can't say whether it catches it
        return {'id': id, 'caught': code not in (0, UNBUILDABLE), 'unbuildable': code == UNBUILDABLE, 'exit': code, 'seconds': s}

    with ThreadPoolExecutor(jobs) as pool:
        results = list(pool.map(one, ids))
    caught = sum(r['caught'] for r in results)
    for r in results:
        print(f"{r['id']}: {'caught' if r['caught'] else 'UNBUILDABLE' if r['unbuildable'] else 'MISSED'} (exit {r['exit']}, {r['seconds']} s)")
    print(f'caught {caught} of {len(results)}; HEAD passed in {seconds} s; logs in {base}')
    if out:
        Path(out).write_text(json.dumps({'head': git('rev-parse', 'HEAD'), 'cmd': cmd, 'head_seconds': seconds, 'results': results}, indent=1) + '\n')
    return 0 if caught == len(results) else 1


def main(argv):
    if not argv or argv[0] not in ('list', 'check', 'replay'):
        sys.exit(__doc__)
    base = Path(os.environ.get('CORPUS_WORK') or tempfile.mkdtemp(prefix='umbra-corpus-'))
    base.mkdir(parents=True, exist_ok=True)
    if argv[0] == 'list':
        for b in json.loads((CORPUS / 'bugs.json').read_text()):
            print(f"{b['id']}  fix {b['fix'][:9]}  {'MASKED: ' + b['masked'] if b.get('masked') else ', '.join(b['tests'])}  {b.get('note', '')}")
        return 0
    if argv[0] == 'check':
        return check(argv[1:] or [b['id'] for b in bugs()], base)
    opts, cmd = argv[1:argv.index('--')], argv[argv.index('--') + 1:]
    opt = lambda k, d: opts[opts.index(k) + 1] if k in opts else d
    ids = opt('--ids', ','.join(b['id'] for b in bugs())).split(',')
    return replay(ids, int(opt('--jobs', 1)), cmd, base, opt('--json', None))


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
