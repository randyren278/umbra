#!/usr/bin/env python3
"""Which suites a script-only pull request needs, so CI can skip the Swift build and the four test shares.

    git diff --name-only BASE HEAD | python3 scripts/pick_suites.py

stdout: the suites to run (tests/run.sh --only), one per line (none: make check alone covers it), or ALL when
the change is not script-only. Script-only: every path is under scripts/, is tests/features.json, or is a
tests/test_*.py that loads no Umbra binary. A suite names a script by its file or module, or names a script
that imports it, however many hops away; a changed file that calls gh also needs test_offline, which scans
every suite for loading such a script without tests/offline.py. A suite that needs the binary and names
the script cannot run without the build: ALL."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# What a suite that drives the built app does: imports the harness around it, names the bundle or build folder, reads the binary's path.
BINARY = re.compile(r"""(?:import|from)\s+(?:test_umbra|server|hybrid_site|semantic_site)\b|Umbra\.app|\bbuild(?:-dev)?/|os\.environ(?:\[|\.get\()\s*['"]UMBRA(?:_SDK_BINARY)?['"]""")
CALLS_GH = re.compile(r"""\[?['"]gh['"],|ghread|exec_module\(""")


def read(path):
    return path.read_text(errors='ignore')


def suites():
    return sorted(ROOT.glob('tests/test_*.py'))


def eligible(path):
    if path == 'tests/features.json' or path.startswith('scripts/'):
        return True
    return re.fullmatch(r'tests/test_\w+\.py', path) is not None and (ROOT / path).is_file() and not BINARY.search(read(ROOT / path))


def naming(path):
    """How a file names another: imports its module or writes its file name."""
    stem = Path(path).stem
    name = re.escape(Path(path).name)
    return re.compile(r'\b(?:import|from)\s+' + stem + r'\b|' + name)


def closure(path):
    """The file and every script, bench or helper file that imports or names it, transitively."""
    others = [p for d in ('scripts', 'bench', 'tests') for p in (ROOT / d).glob('*.py') if not p.name.startswith('test_')]
    seen = {path}
    todo = [path]
    while todo:
        current = todo.pop()
        pattern = naming(current)
        for other in others:
            relative = str(other.relative_to(ROOT))
            if relative not in seen and pattern.search(read(other)):
                seen.add(relative)
                todo.append(relative)
    return seen


def select(paths):
    if not paths or not all(eligible(p) for p in paths):
        return 'ALL'
    chosen = set()
    for path in paths:
        for suite in suites():
            relative = str(suite.relative_to(ROOT))
            if relative == path or any(naming(f).search(read(suite)) for f in closure(path)):
                if BINARY.search(read(suite)):
                    return 'ALL'
                chosen.add(suite.stem)
        full = ROOT / path
        if full.is_file() and path.endswith('.py') and CALLS_GH.search(read(full)):
            chosen.add('test_offline')
    return '\n'.join(sorted(chosen))


if __name__ == '__main__':
    print(select([line.strip() for line in sys.stdin if line.strip()]))
