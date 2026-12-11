#!/usr/bin/env python3
"""Static checks for the Python in tests/, sdk/python, bench/ and scripts/ (make check runs it), stdlib only:
every file compiles, no import goes unused, and no test method is shadowed by a later one of the same name
(unittest would silently run only the last)."""
import ast, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIRS = ('tests', 'sdk/python', 'bench', 'scripts')


def problems(path):
    text = path.read_text()
    try:
        compile(text, str(path), 'exec', dont_inherit=True)
    except SyntaxError as error:
        return [f'{path.relative_to(ROOT)}:{error.lineno}: does not compile: {error.msg}']
    tree = ast.parse(text)
    found = []
    imported = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)) and not (isinstance(node, ast.ImportFrom) and node.module == '__future__'):
            for alias in node.names:
                imported.setdefault(alias.asname or alias.name.split('.')[0], node.lineno)
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    exported = {e.value for n in ast.walk(tree) if isinstance(n, ast.Assign) and any(getattr(t, 'id', '') == '__all__' for t in n.targets)
                for e in getattr(n.value, 'elts', []) if isinstance(e, ast.Constant)}
    for name, line in sorted(imported.items(), key=lambda x: x[1]):
        if name not in used and name not in exported and name != '*':
            found.append(f'{path.relative_to(ROOT)}:{line}: unused import {name}')
    for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
        seen = {}
        for node in cls.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith('test'):
                if node.name in seen:
                    found.append(f'{path.relative_to(ROOT)}:{node.lineno}: {cls.name}.{node.name} shadows the one at line {seen[node.name]}')
                seen[node.name] = node.lineno
    return found


def main():
    started = time.monotonic()
    files = sorted(p for d in DIRS for p in (ROOT / d).rglob('*.py') if '__pycache__' not in p.parts)
    found = [p for f in files for p in problems(f)]
    print('\n'.join(found), end='\n' if found else '')
    print(f'pycheck: {len(files)} files, {len(found)} problems ({time.monotonic() - started:.1f} s)', file=sys.stderr)
    sys.exit(1 if found else 0)


if __name__ == '__main__':
    main()
