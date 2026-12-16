#!/usr/bin/env python3
"""Which suites a change needs, from what each suite ran: a coverage map of the app per suite.

    scripts/affected.py map MAP.json [--jobs 8]    build the app with coverage into build-cov/, run every suite on
                                                    it, and write which Swift functions each suite ran
    scripts/affected.py select MAP.json [--base REF] [--head REF]
                                                    the suites the diff from REF (default origin/main) to --head
                                                    (default HEAD) needs, one per line, or ALL

A changed line in Sources/ selects the suites that ran the innermost function around it, as of the map's commit
(when REF's merge base is that commit; otherwise every suite that ran anything in the file). A line outside any
function, or in a file no suite ran, selects every suite that ran the file, or ALL. A changed suite selects
itself. A changed support file (a script, a file under tests/ or .github/) selects the suites whose source names
it, by file name or import; make check covers one that none names. The Makefile, xcode.env and tests/run.sh,
how every suite builds or runs, are ALL, as is any other path. Sources/ changes always add the suites that
compile Sources themselves (test_units, test_gate).
"""
import json, os, platform, re, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPILES_SOURCES = ('test_units', 'test_gate')
QUIET = re.compile(r'^(docs/|.*\.md$|LICENSE$|assets/docs/)')
EVERYTHING = re.compile(r'^(Makefile|xcode\.env|tests/run\.sh)$')  # how every suite builds or runs


def git(*args):
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def suites():
    return sorted(p.stem for p in ROOT.glob('tests/*.py') if re.match(r'(test_|mcp_)', p.name))


def functions(profdata, binary):
    """{file: [(start, end, ran)]} for every function the binary has, from llvm-cov."""
    out = subprocess.run(['xcrun', 'llvm-cov', 'export', '-format=text', '-skip-expansions', '-arch', platform.machine(), '-instr-profile', str(profdata), str(binary)],
                         capture_output=True, text=True, check=True).stdout
    found = {}
    for f in json.loads(out)['data'][0]['functions']:
        if not f['regions'] or not f['filenames']:
            continue
        name = os.path.relpath(f['filenames'][0], ROOT)
        if not name.startswith('Sources/'):
            continue
        lines = [r[0] for r in f['regions'] if r[5] == 0] + [r[2] for r in f['regions'] if r[5] == 0]
        found.setdefault(name, []).append((min(lines), max(lines), f['count'] > 0))
    return found


def build_map(out, jobs):
    build = ROOT / 'build-cov'
    subprocess.run(['make', '-s', 'build', f'BUILD={build.name}', 'OPT=-Onone -profile-generate -profile-coverage-mapping'], cwd=ROOT, check=True)
    binary = build / 'Umbra.app/Contents/MacOS/umbra'
    work = Path(tempfile.mkdtemp(prefix='umbra-cov-'))

    def run(suite):
        (work / suite).mkdir()
        env = {**os.environ, 'UMBRA': str(binary), 'LLVM_PROFILE_FILE': str(work / suite / '%c%p.profraw')}
        with open(work / f'{suite}.log', 'w') as log:
            code = subprocess.run(['tests/run.sh', '--only', suite], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT).returncode
        raws = sorted((work / suite).glob('*.profraw'))
        if not raws:
            return suite, code, None
        merged = work / f'{suite}.profdata'
        subprocess.run(['xcrun', 'llvm-profdata', 'merge', '-sparse', '-o', str(merged), *map(str, raws)], check=True)
        return suite, code, {f: [[s, e] for s, e, ran in fs if ran] for f, fs in functions(merged, binary).items()}

    with ThreadPoolExecutor(jobs) as pool:
        results = list(pool.map(run, suites()))
    commit = git('rev-parse', 'HEAD').strip()
    for suite, code, cover in results:
        print(f"{suite}: exit {code}, {sum(len(v) for v in (cover or {}).values())} functions ran")
    any_profile = next(work.glob('*.profdata'))
    every = {f: [[s, e] for s, e, _ in fs] for f, fs in functions(any_profile, binary).items()}
    Path(out).write_text(json.dumps({'commit': commit, 'functions': every,
                                     'suites': {s: c for s, _, c in results if c}}, separators=(',', ':')) + '\n')
    print(f'map of {len(every)} files, {sum(map(len, every.values()))} functions, {sum(1 for r in results if r[2])} suites with coverage; logs {work}')


def changed(base, head='HEAD'):
    """{path: old line numbers changed (a pure insertion names the old lines on each side of it)}."""
    merge_base = git('merge-base', base, head).strip()
    lines, path = {}, None
    for line in git('diff', '-U0', '--no-color', '--no-renames', merge_base, head).split('\n'):
        if line.startswith('diff --git '):
            path = line.split(' b/', 1)[1]
            lines.setdefault(path, set())
        m = re.match(r'@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@', line)
        if m and path:
            start, count = int(m.group(1)), int(m.group(2) or 1)
            lines[path].update(range(start, start + count) if count else (start, start + 1))
    return merge_base, lines


def naming(path):
    """The suites whose source names a support file (by file name, or a module by import), or None when it is
    neither a script nor a file under tests/ or .github/ (then nothing can say what it touches)."""
    name, stem = Path(path).name, Path(path).stem
    texts = {s: (ROOT / 'tests' / f'{s}.py').read_text(errors='replace') for s in suites()}
    imported = re.compile(rf'^\s*(?:import {re.escape(stem)}\b|from {re.escape(stem)} import)', re.M)
    named = {s for s, t in texts.items() if name in t or (path.endswith('.py') and imported.search(t))}
    return named if named or path.startswith(('scripts/', 'tests/', '.github/')) else None


def select(map_path, base, head='HEAD'):
    m = json.loads(Path(map_path).read_text())
    merge_base, diff = changed(base, head)
    exact = merge_base == m['commit']
    chosen = set()
    for path, lines in diff.items():
        if QUIET.match(path):
            continue
        if path.startswith('tests/') and re.fullmatch(r'tests/(test_|mcp_)\w+\.py', path):
            chosen.add(Path(path).stem)
            continue
        if not path.startswith('Sources/'):
            if EVERYTHING.match(path):
                return 'ALL'
            named = naming(path)
            if named is None:
                return 'ALL'
            chosen |= named
            continue
        if path not in m['functions']:
            return 'ALL'
        chosen.update(COMPILES_SOURCES)
        whole = {s for s, cover in m['suites'].items() if cover.get(path)}
        for line in lines:
            inside = [f for f in m['functions'][path] if f[0] <= line <= f[1]] if exact else []
            if not inside:
                chosen |= whole
                continue
            innermost = min(inside, key=lambda f: f[1] - f[0])
            chosen |= {s for s, cover in m['suites'].items() if innermost in cover.get(path, [])}
    return '\n'.join(sorted(chosen))


def main(argv):
    if len(argv) < 2 or argv[0] not in ('map', 'select') or argv[1].startswith('-'):  # map --help ran every suite
        sys.exit(__doc__)
    opt = lambda k, d: argv[argv.index(k) + 1] if k in argv else d
    if argv[0] == 'map':
        build_map(argv[1], int(opt('--jobs', 8)))
    else:
        print(select(argv[1], opt('--base', 'origin/main'), opt('--head', 'HEAD')))


if __name__ == '__main__':
    main(sys.argv[1:])
