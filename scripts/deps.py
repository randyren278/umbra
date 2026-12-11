#!/usr/bin/env python3
"""Checks which Sources files use which, from the AST of make check, against scripts/deps.txt.
  scripts/deps.py AST DEPS [--update]
A file uses another when it refers to a declaration made there. An edge missing from DEPS fails
(a new dependency: keep Engine and Store from reaching into the lanes), and so does an edge DEPS
allows that no longer occurs, so the map only shrinks. --update rewrites DEPS from the AST and keeps
the "Allowed for now" section for the back-edges that still occur."""
import collections, itertools, re, sys, time
from pathlib import Path

SECTION = '# Allowed for now'


def edges(ast):
    found = collections.defaultdict(set)
    current = None
    for m in re.finditer(r'^\(source_file "(?:[^"]*/)?(\w+)\.swift"|decl="main\.[^"@]*@(?:[^"]*/)?(\w+)\.swift:', ast, re.M):
        if m.group(1):
            current = m.group(1)
            found[current]
        elif current and m.group(2) != current:
            found[current].add(m.group(2))
    return found


def read(path):
    """({file: allowed}, {(file, used)} allowed for now) from DEPS."""
    allowed, later, tail = {}, set(), False
    for line in Path(path).read_text().split('\n'):
        if line.startswith(SECTION):
            tail = True
        if not line.strip() or line.startswith('#'):
            continue
        if tail:
            a, b = (s.strip() for s in line.split('->'))
            later.add((a, b))
        else:
            name, _, used = line.partition(':')
            allowed[name.strip()] = {u.strip() for u in used.split(',') if u.strip()}
    return allowed, later


def main():
    started = time.monotonic()
    ast, path = sys.argv[1], sys.argv[2]
    found = edges(Path(ast).read_text())
    allowed, later = read(path)
    if '--update' in sys.argv[3:]:
        lines = Path(path).read_text().split('\n')
        head = list(itertools.takewhile(lambda l: l.startswith('#'), lines))
        section = next((l for l in lines if l.startswith(SECTION)), SECTION)
        body = [f'{f}: {", ".join(sorted(u - {b for a, b in later if a == f}))}'.rstrip() for f, u in sorted(found.items())]
        kept = [f'{a} -> {b}' for a, b in sorted(later) if b in found.get(a, ())]
        Path(path).write_text('\n'.join(head + body + ['', section] + kept) + '\n')
        return
    problems = []
    for f, used in sorted(found.items()):
        if f not in allowed:
            problems.append(f'{path}: {f}.swift is new; add the line `{f}: {", ".join(sorted(used))}` if the design wants those')
            continue
        for u in sorted(used - allowed[f]):
            if (f, u) not in later:
                problems.append(f'{path}: new dependency {f} -> {u}; use something {f} may already use, or add it to {path} if the design wants it')
    for f, used in sorted(allowed.items()):
        for u in sorted(used - found.get(f, set())):
            problems.append(f'{path}: {f} -> {u} no longer occurs; delete it from {path}')
    for a, b in sorted(later):
        if b not in found.get(a, ()):
            problems.append(f'{path}: {a} -> {b} no longer occurs; delete it from {path}')
    print('\n'.join(problems), end='\n' if problems else '')
    total = sum(len(u) for u in found.values())
    print(f'deps: {len(found)} files, {total} edges, {len(later)} allowed for now, {len(problems)} problem{"" if len(problems) == 1 else "s"} ({time.monotonic() - started:.1f} s)', file=sys.stderr)
    sys.exit(1 if problems else 0)


if __name__ == '__main__':
    main()
