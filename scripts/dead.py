#!/usr/bin/env python3
"""Dead code: a Swift or Python definition whose name appears nowhere else in the repo. make check runs it.

Not counted, since something calls them without naming them: AppKit and WebKit callbacks (a func taking an
NS, WK or Notification argument), overrides, @objc and @main, unittest classes and hooks, decorated Python
functions (routes, fixtures) and dunder methods."""
import ast
import collections
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORD = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
SWIFT = re.compile(r'^\s*(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:private|fileprivate|internal|public|static|final|mutating|'
                   r'nonisolated|lazy|weak|unowned|class|indirect)\s+)*(func|let|var|struct|enum|class|actor|protocol|typealias|case)\s+([A-Za-z_]\w*)(.*)')
CALLBACK = re.compile(r'\b(NS|WK)\w+|\bNotification\b')


def swift(path, text):
    lines = text.split('\n')
    for n, line in enumerate(lines, 1):
        m = SWIFT.match(line)
        if not m or 'override ' in line or '@objc' in line or '@main' in line or lines[n - 2].strip() == '@main':
            continue
        kind, name, rest = m.groups()
        if name in ('init', 'body', 'description', 'main') or (kind == 'case' and ':' in rest) or (kind == 'func' and CALLBACK.search(rest)):
            continue
        yield n, name


def python(path, text):
    tests = set()
    for node in ast.parse(text).body:
        if isinstance(node, ast.ClassDef):
            if any(isinstance(item, ast.FunctionDef) and item.name.startswith('test') for item in node.body) \
                    or any('Test' in ast.unparse(base) or ast.unparse(base) in tests for base in node.bases):
                tests.add(node.name)
                continue
            yield node.lineno, node.name
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and not item.decorator_list \
                        and not item.name.startswith(('__', 'test', 'setUp', 'tearDown', 'do_', 'log_message')):
                    yield item.lineno, item.name
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.decorator_list:
            yield node.lineno, node.name
        elif isinstance(node, ast.Assign):
            yield from ((node.lineno, t.id) for t in node.targets if isinstance(t, ast.Name))


def dead(root, files):
    texts = {f: (root / f).read_text(errors='ignore') for f in files}
    words = collections.Counter(w for text in texts.values() for w in WORD.findall(text))
    for f, text in texts.items():
        finder = swift if f.endswith('.swift') else python if f.endswith('.py') else None
        for line, name in finder(f, text) if finder else ():
            if words[name] == 1 and not name.startswith(('test', '_')) and name not in ('main', 'load_tests', 'setUpModule', 'tearDownModule'):
                yield f, line, name


def main():
    started = time.time()
    files = subprocess.run(['git', 'ls-files', '-co', '--exclude-standard'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    files = [f for f in files if (ROOT / f).is_file() and not f.startswith('tests/golden/') and (ROOT / f).stat().st_size < 3_000_000
             and not f.endswith(('.svg', '.png', '.icns', '.car', '.gz', '.sqlite', '.jar'))]
    found = list(dead(ROOT, files))
    for f, line, name in found:
        print(f'{f}:{line}: dead: {name} is defined but never used; delete it')
    print(f'dead: {len(files)} files, {len(found)} problems ({time.time() - started:.1f} s)', file=sys.stderr)
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
