#!/usr/bin/env python3
"""The bugfix contract's check (scripts/contracts.py), run by CI's contract job in a checkout of the pull
request. Its new or changed tests must pass with the fix. With the fix undone (every file outside tests/
as BASE has it), at least one must fail. A test that passes either way doesn't show the fix fixes anything.

    python3 scripts/fails_without_fix.py BASE [--keep]

exit 0  every changed test passes with the fix, and at least one fails without it
     1  every one passes without the fix too, or one fails with it
     2  no new or changed test (a def test_... in tests/test_*.py)
     3  the revert isn't clean: without the fix the tree doesn't build, or a test can't load or isn't found,
        or a run fails without naming the test (a crash or a hang of the suite, not the test's own failure),
        or the test skips (here, say, without the Accessibility permission)
A failure counts only when unittest names the test FAIL or ERROR, and its assertion or exception line is
printed. A test that raises TimeoutError itself is such a failure; a suite that hangs or dies is not.
CI's contract job runs the base branch's copy of this script against the pull request's tree (FWF_REPO).
The tree is put back as it was after (--keep leaves the reverted tree, for a person to look at). It must
start clean: the revert and the restore would lose uncommitted changes.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(os.environ.get('FWF_REPO') or Path(__file__).resolve().parent.parent)


def git(*args):
    return subprocess.run(['git', '-C', str(REPO), *args], capture_output=True, text=True, check=True).stdout


def changed_tests(base):
    """(suite, test) for each test method the diff adds or changes, in tests/test_*.py."""
    found = []
    for path in git('diff', '--name-only', '--diff-filter=AM', base, '--', 'tests/test_*.py').split():
        lines = (REPO / path).read_text().split('\n')
        touched = set()
        for start, count in re.findall(r'^@@ -\S+ \+(\d+)(?:,(\d+))? @@', git('diff', '-U0', base, '--', path), re.M):
            touched.update(range(int(start), int(start) + int(count or 1)))
        for number in sorted(touched):
            if not lines[number - 1].strip():
                continue  # a blank line belongs to no test; read as one, it named the test above it (#131)
            for line in reversed(lines[:number]):
                if method := re.match(r'    def (\w+)\(', line):
                    if method[1].startswith('test_') and (Path(path).stem, method[1]) not in found:
                        found.append((Path(path).stem, method[1]))
                    break
                if re.match(r'\S', line):
                    break
    return found


def run(suite, test):
    """'pass', 'fail', or 'unclean' when it can't load, isn't found or skips; and the output's last lines."""
    out = subprocess.run([str(REPO / 'tests/run.sh'), '--only', suite, '-k', test], capture_output=True, text=True, cwd=REPO)
    text = out.stdout + out.stderr
    ran = re.search(r'^Ran (\d+) tests?', text, re.M)
    tail = [l for l in text.split('\n') if re.match(r'(FAIL|ERROR):|\w*Error:|Ran \d|OK|FAILED', l)][-4:]
    if not ran or ran[1] == '0' or re.search(r'skipped=\d', text):  # a skipped test shows nothing either way (#1)
        return 'unclean', tail
    if out.returncode == 0:
        return 'pass', tail
    return ('fail' if re.search(rf'^(FAIL|ERROR): {test} \(', text, re.M) else 'unclean'), tail


def undo_fix(base):
    """Every changed file outside tests/ as base has it."""
    for line in git('diff', '--name-status', base).strip().split('\n'):
        status, *paths = line.split('\t')
        for i, path in enumerate(paths):
            if path.startswith('tests/'):
                continue
            renamed_to = status.startswith('R') and i == 1
            if status == 'A' or renamed_to:
                git('rm', '-q', '-f', path)
            else:
                git('checkout', base, '--', path)


def main():
    base, keep = sys.argv[1], '--keep' in sys.argv[2:]
    if git('status', '--porcelain', '--untracked-files=no').strip():
        print('fails_without_fix: the tree has uncommitted changes; commit or stash them first')
        return 3
    tests = changed_tests(base)
    if not tests:
        print('no new or changed test (def test_... in tests/test_*.py)')
        return 2
    for suite, test in tests:
        result, tail = run(suite, test)
        print(f'with the fix:    {suite} {test}: {result}', *tail, sep='\n  ', flush=True)
        if result != 'pass':
            return 3 if result == 'unclean' else 1
    undo_fix(base)
    try:
        build = subprocess.run(['make', '-C', str(REPO), '-s', 'build'], capture_output=True, text=True)
        if build.returncode:
            print('without the fix: the tree does not build; the revert is not clean', *build.stderr.split('\n')[-5:], sep='\n  ')
            return 3
        results = []
        for suite, test in tests:
            result, tail = run(suite, test)
            results.append(result)
            print(f'without the fix: {suite} {test}: {result}', *tail, sep='\n  ', flush=True)
        if 'unclean' in results:
            return 3
        if 'fail' not in results:
            print('every changed test passes without the fix too: it does not show the fix')
            return 1
        print('the fix is what makes its test pass')
        return 0
    finally:
        if not keep:
            git('reset', '-q', '--hard', 'HEAD')


if __name__ == '__main__':
    sys.exit(main())
