"""Mutation testing for one Swift source: applies one textual mutant at a time (== and !=, < and <=,
> and >=, && and ||, true and false, a dropped prefix !, a deleted one-line guard), rebuilds with
`make dev`, runs the test command, and reports the mutants it survived. The file is restored after
every mutant, and when the run stops for any reason. Slow: a build and a test run per mutant. In the
gate a file's entry names what its test needs built, the app ($UMBRA) and the unit tier ($UMBRA_UNITS),
so nothing else compiles.

    python3 tests/mutate.py Sources/Records.swift --test 'python3 tests/test_units.py && python3 tests/test_records.py'
    python3 tests/mutate.py Sources/Records.swift --list
    python3 tests/mutate.py Sources/Records.swift --lines 71,105 --test 'python3 tests/test_units.py'   re-check survivors
    python3 tests/mutate.py --gate tests/mutants.json   make mutate: every file there, against its survivors
    python3 tests/mutate.py --gate tests/mutants.json --shard 1/4         share 1 of 4, for 4 machines at once
    python3 tests/mutate.py --gate tests/mutants.json --since origin/main  a pull request: its changed lines only

The gate fails on a survivor tests/mutants.json doesn't list (kill it with a test, or list it with why
no test can), and on a listed one that no longer survives (delete it from the list). --since checks only
the first: a branch can't tell a stale entry from one whose mutant it didn't run.

The test command runs in the repo with UMBRA set to the build-dev binary; exit 0 means it survived.
"""
import argparse
import collections
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
UNITS = REPO / 'build-dev/units'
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


def builds(build):
    """The commands that compile what a test runs: the app it finds at $UMBRA, the unit tier it finds at
    $UMBRA_UNITS (built once here, so the test does not compile it again)."""
    commands = {'app': ['make', '-s', 'dev'], 'units': [sys.executable, 'tests/test_units.py', '--build', str(UNITS)]}
    return [commands[name] for name in build]


def environment(build):
    env = {**os.environ, 'UMBRA': str(REPO / 'build-dev/Umbra.app/Contents/MacOS/umbra')}
    if 'units' in build:
        env['UMBRA_UNITS'] = str(UNITS)
    return env


def unmutated(test, timeout, build):
    """Why the code as it stands can't judge a mutant, or None. A build that never works makes every
    mutant "not compile", and a test that always fails kills every one: either way the gate would pass
    on nothing."""
    if not all(subprocess.run(command, cwd=REPO, capture_output=True).returncode == 0 for command in builds(build)):
        return 'the build fails with no mutant'
    if run(test, environment(build), timeout) != 0:
        return f'`{test}` fails with no mutant'
    return None


def explore(path, found, test, timeout, build=('app',)):
    """Runs test on each mutant of path in turn; returns the killed, survived and broken (line, what) pairs."""
    original = path.read_text()
    lines = original.split('\n')
    where = path.relative_to(REPO)
    env = environment(build)
    killed, survived, broken = [], [], []
    start = time.monotonic()
    try:
        for i, (n, what, mutated) in enumerate(found, 1):
            path.write_text('\n'.join(lines[:n] + ([] if mutated is None else [mutated]) + lines[n + 1:]))
            clock = time.monotonic()
            compiled = all(subprocess.run(command, cwd=REPO, capture_output=True).returncode == 0 for command in builds(build))
            built, tested = time.monotonic() - clock, 0.0
            if not compiled:
                broken.append((n, what))
                outcome = 'does not compile'
            else:
                clock = time.monotonic()
                code = run(test, env, timeout)
                tested = time.monotonic() - clock
                (survived if code == 0 else killed).append((n, what))
                outcome = 'SURVIVED' if code == 0 else f'killed ({code})'
            print(f'[{i}/{len(found)} {time.monotonic() - start:.0f}s build {built:.0f}s test {tested:.0f}s] {where}:{n + 1}: {what}: {outcome}', flush=True)
    finally:
        path.write_text(original)
        for command in builds(build):
            subprocess.run(command, cwd=REPO, capture_output=True)
    return killed, survived, broken


def owners(file, lines, found, count):
    """The shard each survivor key (a line's text and its mutation) belongs to. A file's distinct keys are
    dealt in turn, so every shard gets its share of every file; every copy of a key lands on one shard,
    so each shard can tell a listed survivor that no longer survives without the others' results. A
    listed key no mutant has any more goes by its hash."""
    dealt = {}
    for n, what, _ in found:
        dealt.setdefault((lines[n].strip(), what), len(dealt) % count)
    return lambda line, what: dealt.get((line, what), int(hashlib.sha256(f'{file}\t{line}\t{what}'.encode()).hexdigest(), 16) % count)


def changed(file, since):
    """The line numbers (from 1) that HEAD added or changed in file since its merge base with since."""
    diff = subprocess.run(['git', 'diff', '-U0', '--no-color', f'{since}...HEAD', '--', file], cwd=REPO,
                          capture_output=True, text=True, check=True).stdout
    lines = set()
    for start, count in re.findall(r'^@@ -\S+ \+(\d+)(?:,(\d+))? @@', diff, re.M):
        lines |= set(range(int(start), int(start) + int(count or 1)))
    return lines


def gate(manifest, shard=(0, 1), since=None):
    """A survivor is its line's text and its mutation, so the list holds while lines move. With since,
    only the mutants on lines a branch changed run, and only a new survivor fails: whether a listed one
    still survives is the full run's to say."""
    index, count = shard
    failed = False
    for file, entry in json.loads(manifest.read_text()).items():
        path = REPO / file
        lines = path.read_text().split('\n')
        everything = mutants(lines)
        owner = owners(file, lines, everything, count)
        found = [m for m in everything if owner(lines[m[0]].strip(), m[1]) == index]
        if since is not None:
            touched = changed(file, since)
            found = [m for m in found if m[0] + 1 in touched]
            print(f'{file}: {len(found)} mutants on lines changed since {since}', flush=True)
        build = entry.get('build', ['app'])
        if found and (why := unmutated(entry['test'], 600, build)):
            failed = True
            print(f'{file}: {why}: fix it before the gate can judge a mutant')
            continue
        _, survived, _ = explore(path, found, entry['test'], 600, build) if found else ([], [], [])
        got = collections.Counter((lines[n].strip(), what) for n, what in survived)
        listed = collections.Counter((s['line'], s['mutant']) for s in entry['survivors']
                                     if owner(s['line'], s['mutant']) == index)
        for (line, what), times in (got - listed).items():
            failed = True
            print(f'{file}: {what} survived {times}x on `{line}`: add a test that kills it, or list it in {manifest.name} with why none can')
        for (line, what), times in ({} if since is not None else listed - got).items():
            failed = True
            print(f'{file}: {what} on `{line}` is listed as a survivor but no longer survives {times}x: delete it from {manifest.name}')
    print('mutation gate:', 'FAILED' if failed else 'every survivor is listed')
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('file', nargs='?', help='a Swift source under Sources/')
    parser.add_argument('--gate', type=Path, help='a manifest of files, their tests and their known survivors')
    parser.add_argument('--shard', default='0/1', help='with --gate: run share I of N (from 0), for N machines at once')
    parser.add_argument('--since', help='with --gate: only the mutants on lines changed since this ref')
    parser.add_argument('--test', help='shell command that must fail for a mutant to count as killed')
    parser.add_argument('--timeout', type=float, default=600, help='seconds per test run; a timeout counts as killed')
    parser.add_argument('--lines', help='only mutants on these lines, comma-separated')
    parser.add_argument('--list', action='store_true', help='list the mutants and stop')
    opts = parser.parse_args()
    if opts.gate:
        index, count = map(int, opts.shard.split('/'))
        return gate(opts.gate, (index, count), opts.since)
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
    killed, survived, broken = explore(path, found, opts.test, opts.timeout)
    print(f'\n{len(killed)} killed, {len(survived)} survived, {len(broken)} did not compile')
    if killed or survived:
        print(f'score {len(killed) / (len(killed) + len(survived)):.0%} of the mutants that compile were killed')
    for n, what in survived:
        print(f'survived: {where}:{n + 1}: {what}')
    return 1 if survived else 0


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    sys.exit(main())
