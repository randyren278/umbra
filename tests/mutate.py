"""Mutation testing for one Swift source: applies one textual mutant at a time (== and !=, < and <=,
> and >=, && and ||, true and false, a dropped prefix !, a deleted one-line guard), rebuilds with
`make dev`, runs the test command, and reports the mutants it survived. The file is restored after
every mutant, and when the run stops for any reason. Slow (a build and a test run per mutant), so
run it by hand on a file before trusting its tests, not in CI.

    python3 tests/mutate.py Sources/Records.swift --test 'python3 tests/test_units.py && python3 tests/test_records.py'
    python3 tests/mutate.py Sources/Records.swift --list
    python3 tests/mutate.py Sources/Records.swift --lines 71,105 --test 'python3 tests/test_units.py'   re-check survivors

The test command runs in the repo with UMBRA set to the build-dev binary; exit 0 means it survived.
"""
import argparse
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SWAPS = [(r' == ', ' != '), (r' != ', ' == '), (r' < ', ' <= '), (r' <= ', ' < '), (r' > ', ' >= '), (r' >= ', ' > '),
         (r' && ', ' || '), (r' \|\| ', ' && '), (r'\btrue\b', 'false'), (r'\bfalse\b', 'true'),
         (r'(?<=[\s(\[{,])!(?=[\w(.$])', '')]


def code_spans(line):
    """The parts of a line outside string literals and a trailing // comment, as (start, end)."""
    spans, start, quoted, i = [], 0, False, 0
    while i < len(line):
        if line[i] == '\\' and quoted:
            i += 2
            continue
        if line[i] == '"':
            if not quoted:
                spans.append((start, i))
            else:
                start = i + 1
            quoted = not quoted
        elif not quoted and line.startswith('//', i):
            spans.append((start, i))
            return spans
        i += 1
    if not quoted:
        spans.append((start, len(line)))
    return spans


def mutants(lines):
    """Every (line index, description, mutated line or None to delete it), outside multi-line strings."""
    found, literal = [], False
    for n, line in enumerate(lines):
        if line.count('"""') % 2:
            literal = not literal
            continue
        if literal or line.lstrip().startswith('//'):
            continue
        for start, end in code_spans(line):
            for pattern, swap in SWAPS:
                for m in re.finditer(pattern, line[start:end]):
                    a, b = start + m.start(), start + m.end()
                    found.append((n, f'{m.group().strip() or "!"} -> {swap.strip() or "(dropped)"}', line[:a] + swap + line[b:]))
        stripped = line.strip()
        if stripped.startswith('guard ') and ' else {' in stripped and stripped.endswith('}') and stripped.count('{') == stripped.count('}'):
            found.append((n, 'delete guard', None))
    return found


def run(command, env, timeout):
    try:
        return subprocess.run(command, shell=True, cwd=REPO, env=env, capture_output=True, timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        return 'timeout'


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('file', help='a Swift source under Sources/')
    parser.add_argument('--test', help='shell command that must fail for a mutant to count as killed')
    parser.add_argument('--timeout', type=float, default=600, help='seconds per test run; a timeout counts as killed')
    parser.add_argument('--lines', help='only mutants on these lines, comma-separated')
    parser.add_argument('--list', action='store_true', help='list the mutants and stop')
    opts = parser.parse_args()
    path = (REPO / opts.file).resolve()
    original = path.read_text()
    lines = original.split('\n')
    found = mutants(lines)
    if opts.lines:
        found = [m for m in found if str(m[0] + 1) in opts.lines.split(',')]
    where = path.relative_to(REPO)
    if opts.list or not opts.test:
        for n, what, _ in found:
            print(f'{where}:{n + 1}: {what}: {lines[n].strip()}')
        print(f'{len(found)} mutants')
        return 0
    env = {**os.environ, 'UMBRA': str(REPO / 'build-dev/Umbra.app/Contents/MacOS/umbra')}
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    killed, survived, broken = [], [], []
    start = time.monotonic()
    try:
        for i, (n, what, mutated) in enumerate(found, 1):
            path.write_text('\n'.join(lines[:n] + ([] if mutated is None else [mutated]) + lines[n + 1:]))
            label = f'{where}:{n + 1}: {what}'
            if subprocess.run(['make', '-s', 'dev'], cwd=REPO, capture_output=True).returncode:
                broken.append(label)
                outcome = 'does not compile'
            else:
                code = run(opts.test, env, opts.timeout)
                (survived if code == 0 else killed).append(label)
                outcome = 'SURVIVED' if code == 0 else f'killed ({code})'
            print(f'[{i}/{len(found)} {time.monotonic() - start:.0f}s] {label}: {outcome}', flush=True)
    finally:
        path.write_text(original)
        subprocess.run(['make', '-s', 'dev'], cwd=REPO, capture_output=True)
    print(f'\n{len(killed)} killed, {len(survived)} survived, {len(broken)} did not compile')
    if killed or survived:
        print(f'score {len(killed) / (len(killed) + len(survived)):.0%} of the mutants that compile were killed')
    for label in survived:
        print(f'survived: {label}')
    return 1 if survived else 0


if __name__ == '__main__':
    sys.exit(main())
