#!/usr/bin/env python3
"""Umbra's own rules over Sources/*.swift, each one a bug this codebase has had (make check runs it).
  scripts/lint.py [--ast FILE] [--update-baseline]    the rules; cookie-value needs the AST of make check
  scripts/lint.py [--since REF]                        silent-default reads only lines added since REF
  scripts/lint.py --format [--update-baseline]        the swift-format ratchet (force unwrap, try!, T!)
  scripts/lint.py --prose [--update-baseline]         the prose allowlist and the comment baseline
  scripts/lint.py --safety                             no code drives AppleScript, Safari or the installed umbra
Prints `file:line: rule: message` for each finding that is not in scripts/lint-baseline.txt, and each
baseline entry that no longer occurs, so the baseline only shrinks. Exits 1 if there are any.
A line opts out with `// lint:allow RULE WHY`; sites kept on purpose for good are in ALLOW below."""
import argparse, ast, collections, io, os, re, subprocess, sys, tempfile, time, tokenize
from pathlib import Path

RULES = {
    'unguarded-remove': 'removeFirst()/removeLast() traps on an empty collection; check it on this line or the 3 before (the SiteLock crash)',
    'cold-cookie-read': "getAllCookies outside withCookiesLoaded { } reads a fresh process's store before it has loaded",
    'swallowed-result': 'try? on a Result drops its failure; handle .failure on this line or the 3 before (Explore once lost every link this way)',
    'runtime-bypass': "lookup(...)!.run skips the runtime's reply-once and deadline; go through the runtime",
    'bare-return-in-run': "returns from a command's run closure without calling reply, so the caller waits for the deadline",
    'page-world': "runs in the page's world, where the page can see and break it; use umbraWorld",
    'cookie-value': "reads a cookie's value; never print, log or return one (only the comparisons in ALLOW may read it)",
    'lookup-literal': 'names no registered command, so the ! crashes the daemon',
    'background-hop': 'leaves the main thread, where handlers run; allowlist it in ALLOW with the reason',
    'shout': 'user-visible text never shouts: no exclamation mark ends a sentence, and no emoji',
    'silent-default': "`?? <literal>` hides a failure behind a value no input reaches; handle the nil, or say why the default is real: // lint:allow silent-default WHY",
    'hand-rolled-race': "checks a flag this file never clears and sets it there: a hand-rolled first-caller-wins; use Race (Gate.swift), where the check and the claim are one call",
    'direct-time': 'reads or waits on time directly, so a test has to wait for it; use Clock.swift: clock.now, clock.after, wallClock for outside progress, pause to poll',
}

# Sites kept on purpose: (rule, file, text the line contains, why). Each entry covers one line; an entry
# that matches nothing fails too.
ALLOW = [
    ('page-world', 'CaptureObserve.swift', 'forName: "umbraObserve", contentWorld: .page', 'observe instruments the page'),
    ('page-world', 'CaptureObserve.swift', 'contentWorld: .page, name: "umbraObserve"', 'observe instruments the page'),
    ('page-world', 'Engine.swift', 'source: conditionWaitScript', "wait evaluates the caller's condition in the page"),
    ('page-world', 'Frames.swift', 'frame.run(tab, script, world: .page)', "a frame's eval is the user's script"),
    ('page-world', 'Interact.swift', 'source: navigateJS', "instruments the page's navigations"),
    ('page-world', 'Interact.swift', 'source: listenJS', "instruments the page's listeners"),
    ('page-world', 'OneShot.swift', 'callAsyncJavaScript(body,', "read --script is the user's script"),
    ('page-world', 'OneShot.swift', 'callAsyncJavaScript(fetchScript,', "fetch uses the page's own fetch and cookies"),
    ('page-world', 'Sessions.swift', 'contentWorld: .page, name: "umbraRequests"', "counts the page's requests"),
    ('page-world', 'SignIn.swift', 'contentWorld: .page, name: "umbraRequests"', "counts the page's requests"),
    ('page-world', 'SignIn.swift', 'callAsyncJavaScript(script,', "a site's probe script runs as the page"),
    ('cookie-value', 'API.swift', '$1.value.utf8.count', 'sums sizes for the cookie budget'),
    ('cookie-value', 'API.swift', 'cookies.map(\\.value)', 'collects secrets to redact'),
    ('cookie-value', 'API.swift', 'cookies.map(\\.value)', 'collects secrets to redact from the response'),
    ('cookie-value', 'SignIn.swift', '!$0.value.isEmpty', 'a fresh cookie must have a value'),
    ('cookie-value', 'SignIn.swift', 'self.stale = cookies.first', 'kept to compare after sign-in'),
    ('cookie-value', 'SignIn.swift', 'let value = cookies.first', 'compared with the stale value'),
    ('background-hop', 'Database.swift', 'DispatchQueue.global().async', 'query runs SQLite off main'),
    ('background-hop', 'Habits.swift', 'DispatchQueue.global(qos: .userInitiated).async', 'launchctl blocks'),
    ('background-hop', 'MCP.swift', 'signal: SIGCHLD, queue: .global()', 'the MCP process, not the daemon'),
    ('background-hop', 'MCP.swift', 'DispatchQueue.global().async', 'the MCP process, not the daemon'),
    ('background-hop', 'MCP.swift', 'makeTimerSource(queue: .global())', 'the MCP process, not the daemon'),
    ('background-hop', 'MCP.swift', 'Thread.detachNewThread', 'the MCP process, not the daemon'),
    ('background-hop', 'Server.swift', 'Thread.detachNewThread {', 'the accept loop blocks'),
    ('background-hop', 'Server.swift', 'Thread.detachNewThread {', 'a connection reads its socket, then hands each request to main'),
    ('background-hop', 'SignIn.swift', 'DispatchQueue.global().async', 'the update download blocks'),
    ('background-hop', 'Triggers.swift', 'Thread { output =', 'drains a child process pipe'),
    ('background-hop', 'Update.swift', 'DispatchQueue.global().async', 'staging an update blocks'),
]

COMMENT_KEEP = []

ROOT = Path(__file__).resolve().parent.parent
UPDATE = 'python3 scripts/lint.py --ast build/check/ast.txt --update-baseline'
TOP = re.compile(r'//|/\*|(#*)("""|")|(#+)/')
INNER = re.compile(r'//|/\*|(#*)("""|")|(#+)/|[()]')
ENDS = {}


def strip(s, spans=None):
    """The source with comments, string and regex literal contents blanked: same length and lines, quotes kept.
    With a list, appends the (start, end) offsets of every comment it blanks."""
    out, i, n = [], 0, len(s)
    stack = []  # (string to resume, open parens) per interpolation we are inside
    string = None  # (closing delimiter, raw) while inside a literal

    def blank(a, b):
        out.append(re.sub(r'[^\n]', ' ', s[a:b]))

    while i < n:
        if string:
            close, raw = string
            if string not in ENDS:
                ENDS[string] = re.compile(re.escape(close) + ('' if raw else r'|\\\(|\\.') + ('' if close.startswith('"""') else r'|\n'))
            m = ENDS[string].search(s, i)
            if not m:
                blank(i, n)
                break
            t = m.group(0)
            if t == close or t == '\n':
                blank(i, m.start())
                out.append(t)
                i, string = m.end(), None
            elif t == '\\(':
                blank(i, m.end())
                stack.append((string, 0))
                i, string = m.end(), None
            else:
                blank(i, m.end())
                i = m.end()
            continue
        m = (INNER if stack else TOP).search(s, i)
        if not m:
            out.append(s[i:])
            break
        out.append(s[i:m.start()])
        t = m.group(0)
        if t == '//':
            e = s.find('\n', m.start())
            e = n if e < 0 else e
            if spans is not None:
                spans.append((m.start(), e))
            blank(m.start(), e)
            i = e
        elif t == '/*':
            e = s.find('*/', m.end())
            e = n if e < 0 else e + 2
            if spans is not None:
                spans.append((m.start(), e))
            blank(m.start(), e)
            i = e
        elif t == '(':
            stack[-1] = (stack[-1][0], stack[-1][1] + 1)
            out.append(t)
            i = m.end()
        elif t == ')':
            resume, depth = stack.pop()
            if depth:
                stack.append((resume, depth - 1))
                out.append(t)
            else:
                out.append(' ')
                string = resume
            i = m.end()
        else:
            out.append(t)
            string = ('/' + m.group(3), True) if m.group(3) else (m.group(2) + m.group(1), bool(m.group(1)))
            i = m.end()
    return ''.join(out)


def closing(code, start, opener):
    """Index of the bracket that closes the one at start."""
    pair = {'{': '}', '(': ')'}[opener]
    depth = 0
    for m in re.compile('[' + re.escape(opener + pair) + ']').finditer(code, start):
        depth += 1 if m.group(0) == opener else -1
        if not depth:
            return m.start()
    return len(code)


def line_of(text, offset):
    return text.count('\n', 0, offset) + 1


REMOVE = re.compile(r'\.(removeFirst|removeLast)\(\)')
GUARDED = re.compile(r'isEmpty|\.first\b|\.last\b|\bcount\b|!= *nil|hasPrefix|hasSuffix')
SWALLOW = re.compile(r'try\?\s*[\w$]+(\.[\w$]+)*\.get\(\)')
HANDLED = re.compile(r'\.failure\b|\.success\b')
BYPASS = re.compile(r'(?<![.\w])lookup\([^)]*\)!\.run\(')
PAGE = re.compile(r'\b(in|world|contentWorld):\s*\.page\b')
HOP = re.compile(r'\bThread\s*[{(]|\bThread\.detachNewThread|\.global\(|\bDispatchQueue\(|\bOperationQueue\(|\bTask\.detached')
TIME = re.compile(r'\bDate\(\)|\bDate\(timeIntervalSinceNow|\.asyncAfter\(|\bTimer\.scheduledTimer|\busleep\(|\bThread\.sleep\(|\.now\(\)\s*\+')
# The files moved onto the clock so far: each one moved joins, and once every file has, the rule covers Sources/.
ON_CLOCK = ('Activity.swift', 'Doctor.swift', 'Execution.swift', 'Habits.swift', 'KeepSignedIn.swift', 'Notify.swift',
            'Routes.swift', 'Sessions.swift', 'Store.swift', 'Triggers.swift', 'Welcome.swift')
LOOKUP = re.compile(r'(?<![.\w])lookup\("([^"\\]*)"\)')
COOKIE = re.compile(r'decl="Foundation\.\(file\)\.HTTPCookie\.value@')
WHERE = re.compile(r'(?:location=|range=\[)([^\s:\]]+\.swift):(\d+):')


SHOUT = re.compile(r'[A-Za-z0-9)]!(?=\s|$)|[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]')


def literals(raw, code):
    """(offset, text) of each string literal's contents: what strip blanked outside a comment."""
    comments = []
    strip(raw, comments)
    inside = [False] * len(raw)
    for a, b in comments:
        inside[a:b] = [True] * (b - a)
    start = None
    for i, (r, c) in enumerate(zip(raw + '\0', code + '\0')):
        blanked = r != c and not inside[i] if i < len(raw) else False
        if blanked or (start is not None and r in ' \t'):
            start = i if start is None else start
        elif start is not None:
            yield start, raw[start:i]
            start = None


def source_findings(files):
    """(file, line, rule) for every rule that reads the source text."""
    found = []
    commands = set()
    for raw, code in files.values():
        commands.update(re.findall(r'Command\(name:\s*"([^"]+)"', raw))
        for group in re.findall(r'aliases:\s*\[([^\]]*)\]', raw):
            commands.update(re.findall(r'"([^"]+)"', group))
    for name, (raw, code) in files.items():
        lines = code.split('\n')
        for i, line in enumerate(lines):
            if REMOVE.search(line) and not any(GUARDED.search(l) for l in lines[max(0, i - 3):i + 1]):
                found.append((name, i + 1, 'unguarded-remove'))
            if SWALLOW.search(line) and not any(HANDLED.search(l) for l in lines[max(0, i - 3):i + 1]):
                found.append((name, i + 1, 'swallowed-result'))
            if BYPASS.search(line) and not name.endswith('Runtime.swift'):
                found.append((name, i + 1, 'runtime-bypass'))
            if PAGE.search(line):
                found.append((name, i + 1, 'page-world'))
            if HOP.search(line):
                found.append((name, i + 1, 'background-hop'))
            if TIME.search(line) and Path(name).name in ON_CLOCK:
                found.append((name, i + 1, 'direct-time'))
        loaded = [(m.end(), closing(code, code.index('{', m.end()), '{'))
                  for m in re.finditer(r'\bwithCookiesLoaded\b', code) if '{' in code[m.end():]]
        for m in re.finditer(r'\bgetAllCookies\b', code):
            if not any(a <= m.start() <= b for a, b in loaded):
                found.append((name, line_of(code, m.start()), 'cold-cookie-read'))
        for m in LOOKUP.finditer(raw):
            if code[m.start():m.start() + 7] == 'lookup(' and m.group(1) not in commands:
                found.append((name, line_of(raw, m.start()), 'lookup-literal'))
        found += [(name, line, 'bare-return-in-run') for line in bare_returns(code)]
        if not name.endswith('Gate.swift'):  # Race itself is the one sanctioned check-and-set
            found += [(name, line, 'hand-rolled-race') for line in races(code)]
        found += [(name, line_of(raw, at), 'shout') for at, text in literals(raw, code) if SHOUT.search(text)]
    return found


SILENT = re.compile(r'\?\?\s*(?:false|true|0|""|\[\]|\[:\]|nil|Data\(\))(?![\w.])')


def added_lines(root, since):
    """{file: line numbers (from 1)} that HEAD added or changed under Sources since its merge base with since.
    None when since is not a commit here."""
    git = lambda *a: subprocess.run(['git', *a], cwd=root, capture_output=True, text=True)
    if git('rev-parse', '--verify', '-q', since + '^{commit}').returncode:
        return None
    added, name = {}, None
    for line in git('diff', '-U0', '--no-color', f'{since}...HEAD', '--', 'Sources').stdout.split('\n'):
        if line.startswith('+++ '):
            name = line[6:] if line.startswith('+++ b/') else None
        elif name and (m := re.match(r'@@ -\S+ \+(\d+)(?:,(\d+))? @@', line)):
            added.setdefault(name, set()).update(range(int(m.group(1)), int(m.group(1)) + int(m.group(2) or 1)))
    return added


def default_base():
    """origin/$GITHUB_BASE_REF on a pull request's run, else origin/main when this clone has it."""
    ref = os.environ.get('GITHUB_BASE_REF')
    return f'origin/{ref}' if ref else 'origin/main'


def silent_defaults(files, added):
    return [(name, i + 1, 'silent-default') for name, (raw, code) in files.items()
            for i, line in enumerate(code.split('\n')) if i + 1 in added.get(name, ()) and SILENT.search(line)]


FLAG = re.compile(r'\bvar\s+(\w+)\s*(?::\s*Bool\s*)?=\s*false\b')


def races(code):
    """Lines that check a Bool the file never clears and set it on that line or the next: a hand-rolled Race.
    A flag assigned anything but true is a busy or state flag, not a race."""
    lines = code.split('\n')
    for name in set(FLAG.findall(code)):
        ref = r'(?<![\w.])(?:\w+\.)?' + name + r'\b'
        if any(not m.group(1) for m in re.finditer(r'(\b(?:let|var)\s+)?' + ref + r'\s*=(?!=)(?!\s*true\b)', code)):
            continue
        check = re.compile(r'(?<![\w)\]])!(?:\w+\.)?' + name + r'\b')
        claim = re.compile(ref + r'\s*=\s*true\b')
        for i, line in enumerate(lines):
            m = check.search(line)
            if m and (claim.search(line, m.end()) or claim.match(next((l for l in lines[i + 1:] if l.strip()), '').strip())):
                yield i + 1


def bare_returns(code):
    """Lines of a top-level bare `return` in a Command's trailing run closure that never mentions reply."""
    for m in re.finditer(r'(?<![.\w])Command\(', code):
        after = closing(code, m.end() - 1, '(') + 1
        head = re.compile(r'\s*\{\s*(?:\w+),\s*(?:\w+),\s*(\w+)\s+in\b').match(code, after)
        if not head:
            continue
        reply, start = head.group(1), head.end()
        body = code[start:closing(code, code.index('{', after), '{')]
        depth, offset = 0, start
        for line in body.split('\n'):
            depth += line.count('{') - line.count('}')
            if depth <= 0 and re.search(r'\breturn\s*(\}|$)', line) and not re.search(r'\b' + reply + r'\b', line):
                yield line_of(code, offset)
            offset += len(line) + 1


def ast_findings(ast):
    """(file, line, 'cookie-value') for each HTTPCookie.value the compiler resolved, key paths included."""
    found = set()
    for m in COOKIE.finditer(ast):
        start = ast.rfind('\n', 0, m.start()) + 1
        indent = None
        while start > 0:
            line = ast[start:ast.find('\n', start)]
            depth = len(line) - len(line.lstrip())
            if indent is None or depth < indent:
                indent = depth
                where = WHERE.search(line)
                if where:
                    found.add((where.group(1), int(where.group(2)), 'cookie-value'))
                    break
            start = ast.rfind('\n', 0, start - 1) + 1
    return sorted(found)


def norm(text):
    return ' '.join(text.split())


def ratchet(current, baseline_path, update, header):
    """Compares a multiset of keys with the baseline: returns (new, stale) and rewrites it on --update-baseline."""
    old = collections.Counter()
    if baseline_path.exists():
        old.update(l for l in baseline_path.read_text().split('\n') if l and not l.startswith('#'))
    now = collections.Counter(current)
    if update:
        baseline_path.write_text(header + ''.join(k + '\n' for k in sorted(now.elements())))
        return [], []
    return list((now - old).elements()), sorted((old - now).elements())


def lint(args):
    root = Path(args.root)
    files = {}
    for path in sorted((root / 'Sources').glob('*.swift')):
        raw = path.read_text()
        files[str(path.relative_to(root))] = (raw, strip(raw))
    found = source_findings(files)
    if args.ast:
        found += ast_findings(Path(args.ast).read_text())
    base = args.since or default_base()
    added = added_lines(root, base)
    # a base named on purpose (--since, or a pull request's run) must be here, or the rule would pass unread
    no_base = added is None and bool(args.since or os.environ.get('GITHUB_BASE_REF'))
    found += silent_defaults(files, added or {})
    allowed = collections.Counter((rule, file, text) for rule, file, text, _ in ALLOW)
    keyed, fresh = [], []
    for name, line, rule in sorted(set(found)):
        if name not in files:
            continue
        text = files[name][0].split('\n')[line - 1]
        if re.search(r'//.*\blint:allow\s+' + re.escape(rule) + r'\s+\S', text):
            continue
        hit = next((a for a in allowed if allowed[a] and a[0] == rule and name.endswith('/' + a[1]) and a[2] in text), None)
        if hit:
            allowed[hit] -= 1
            continue
        if rule == 'silent-default':  # never baselined: only lines added since the base reach here
            fresh.append((name, line, rule, text))
            continue
        keyed.append(('\t'.join((Path(name).name, rule, norm(text))), name, line, rule, text))
    problems = 0
    if args.root == str(ROOT):
        for (rule, file, text), left in allowed.items():
            if left and (rule != 'cookie-value' or args.ast):
                print(f'scripts/lint.py: ALLOW entry ({rule}, {file}, {text!r}) no longer matches a line; delete it')
                problems += 1
    header = ('# scripts/lint.py findings that predate their rule, as file<TAB>rule<TAB>line with spaces collapsed.\n'
              f'# Fix one, then run make check and {UPDATE}: the list only shrinks.\n')
    current = [k[0] for k in keyed]
    if args.update_baseline and not args.ast and Path(args.baseline).exists():
        current += [l for l in Path(args.baseline).read_text().split('\n') if '\tcookie-value\t' in l]
    new, stale = ratchet(current, Path(args.baseline), args.update_baseline, header)
    if not args.ast:
        stale = [s for s in stale if s.split('\t')[1] != 'cookie-value']
    pending = collections.Counter(new)
    for key, name, line, rule, text in keyed:
        if pending[key]:
            pending[key] -= 1
            print(f'{name}:{line}: {rule}: {RULES[rule]}\n    {text.strip()}')
            problems += 1
    for name, line, rule, text in fresh:
        print(f'{name}:{line}: {rule}: {RULES[rule]}\n    {text.strip()}')
        problems += 1
    if no_base:
        print(f'scripts/lint.py: silent-default has no {base} to compare with; fetch it (CI checks out with fetch-depth: 0)')
        problems += 1
    for key in stale:
        file, rule, text = key.split('\t', 2)
        print(f'{args.baseline}: {file} {rule} no longer occurs ({text}); run {UPDATE}')
        problems += 1
    return problems, len(keyed) + len(fresh)


CONFIG = ('scripts/prose-allow.txt', 'scripts/comment-baseline.txt', 'scripts/lint-baseline.txt',
          'scripts/format-baseline.txt', 'scripts/deps.txt', 'bench/external/requirements.txt')
PROSE = ('.md', '.mdx', '.txt')
ALLOWLIST = 'scripts/prose-allow.txt'
# The Claude Code plugin's two agents were English pretending to be programs; spelled in pieces so
# this file never names them itself.
PLUGIN = re.compile('|'.join(('umbra-' + 'doctor', 'umbra-' + 'site-setup', '@agent-' + 'umbra')))
PLUGIN_GONE = 'the plugin was replaced by umbra doctor and sign-in --save; add a doctor finding or a sign-in check instead'
COMMENT_BASELINE = 'scripts/comment-baseline.txt'
COMMENT_SUFFIXES = ('.swift', '.py', '.sh', '.js', '.mjs', '.ts', '.yml', '.yaml')
STALE = re.compile(r'\bTODO\b|\bFIXME\b|\bXXX\b|\bIMPORTANT\b')
EXCUSE = re.compile(r"\bworkaround\b|\bfor now\b|\btemporary\b|\btemporarily\b|\bhack\b|\bhacky\b|\bdo not remove\b"
                    r"|\bdon't remove\b|\btoo risky\b|\bfine for now\b"
                    r"|\bstop-?gap\b|\binterim\b|\bband-?aid\b|\bquick fix\b|\bkludge\b|\bfor the time being\b", re.I)
DOCS = re.compile(r'see docs/|\w+\.md\b', re.I)
MESSAGE = 'fix the cause, or reshape the code so the comment is unnecessary; keep-list in scripts/lint.py'
SUPPRESS = re.compile(r'\blint:allow\s+\S+\s*$'
                      r'|\bnoqa(?:\s*:\s*\S+)?\s*$'
                      r'|\btype:\s*ignore(?:\[\w+\])?\s*$'
                      r'|\b(?:swiftlint:disable|swift-format-ignore|eslint-disable)[\w:.-]*(?:\s+\S+)?\s*$')


def line_comments(line, mark):
    """The whole stripped line or its inline part that starts a comment, for a hash or slash comment language."""
    text = line.strip()
    if text.startswith(mark):
        if mark == '#' and text.startswith('#!'):
            return
        yield text
        return
    for m in re.finditer(' ' + mark, line):
        before = line[:m.start()]
        if before.count("'") % 2 == 0 and before.count('"') % 2 == 0:
            yield line[m.start() + 1:]
            break


def comments_in(name, raw):
    """(line, comment text, (whole line, docstring, language)) for every comment in a file; a multi-line
    block comment gives one per line."""
    suffix = Path(name).suffix.lower()
    if suffix == '.swift':
        spans = []
        strip(raw, spans)
        for start, end in spans:
            part = raw[start:end]
            whole = ('\n' not in part and part.startswith('//') and not part.startswith('///')
                     and not raw[raw.rfind('\n', 0, start) + 1:start].strip())
            doc = part.startswith('///')
            for i, line in enumerate(part.split('\n')):
                yield line_of(raw, start) + i, line, (whole, doc, 'swift')
    elif suffix == '.py':
        lines = raw.split('\n')
        for tok in tokenize.generate_tokens(io.StringIO(raw).readline):
            if tok.type == tokenize.COMMENT:
                yield tok.start[0], tok.string, (not lines[tok.start[0] - 1][:tok.start[1]].strip(), False, 'py')
        for node in ast.walk(ast.parse(raw)):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                doc = ast.get_docstring(node)
                if doc:
                    for i, part in enumerate(doc.split('\n')):
                        yield node.body[0].lineno + i, part, (False, True, 'py')
    else:
        mark = '//' if suffix in ('.js', '.mjs', '.ts') else '#'
        for i, line in enumerate(raw.split('\n')):
            for text in line_comments(line, mark):
                yield i + 1, text, (line.strip() == text, False, 'other')


def rules_for(text, whole, doc, lang):
    if STALE.search(text) or EXCUSE.search(text):
        yield 'stale-comment'
    if DOCS.search(text):
        yield 'doc-reference'
    if doc:
        return
    if lang == 'py' and whole:
        body = text.lstrip('#').strip()
        if ('(' in body or '=' in body) and not body.startswith(('noqa', 'type:')):
            try:
                ast.parse(body)
            except SyntaxError:
                pass
            else:
                yield 'commented-code'
    if SUPPRESS.search(text):
        yield 'suppression'


def swift_code(cands):
    """The indices of the candidate texts that parse as Swift, decided in one compiler run."""
    if not cands:
        return set()
    with tempfile.TemporaryDirectory() as d:
        paths = []
        for i, text in enumerate(cands):
            path = Path(d) / f'c{i}.swift'
            path.write_text(f'func _c{i}() {{\n{text}\n}}\n')
            paths.append(path)
        run = subprocess.run(['xcrun', 'swiftc', '-wmo', '-parse', *map(str, paths)], capture_output=True, text=True)
    bad = {i for i, p in enumerate(paths) if any(f'{p}:' in ln and 'error' in ln for ln in (run.stdout + run.stderr).split('\n'))}
    return set(range(len(cands))) - bad


def note(keep, keyed, name, rule, text, line):
    """Match one finding against the keep list, or record it for the ratchet."""
    hit = next((a for a in keep if keep[a] and a[0] == rule
                and (name == a[1] or name.endswith('/' + a[1])) and a[2] in text), None)
    if hit:
        keep[hit] -= 1
        return
    keyed.append(('\t'.join((name, rule, norm(text))), name, line, rule, text))


LINK = re.compile(r'\]\(([^)\s#?]+)[^)]*\)')


def dead_references(root, names):
    """A deleted file takes its references with it: Markdown links, repo paths in shipped
    code and text, and in prose an all-caps doc name no file has any more (tests build their own fixture paths; .gitignore and .jsonl name outputs, not files)."""
    tops = sorted({n.split('/')[0] for n in names if '/' in n})
    quoted = re.compile(r'(?<![\w./~$-])((?:' + '|'.join(map(re.escape, tops)) + r')/[\w./-]*\w\.(?:md|txt|svg|png|json))')
    capital = re.compile(r'(?<![\w./~$-])([A-Z][A-Z0-9_-]*\.md)\b')
    basenames = {Path(n).name for n in names}
    for name in names:
        path = root / name
        markdown = path.suffix.lower() == '.md'
        if not markdown and (name.startswith('tests/') or path.name == '.gitignore' or path.suffix in ('.json', '.jsonl')):
            continue
        try:
            text = path.read_text()
        except UnicodeDecodeError:
            continue
        for i, line in enumerate(text.split('\n'), 1):
            bare = [t for t in capital.findall(line) if t not in basenames] if markdown else []
            for target in (LINK.findall(line) if markdown else []) + quoted.findall(line) + bare:
                if re.match(r'[a-z]+:', target) or target.startswith(('/', '~', '$')):
                    continue
                if not (path.parent / target).exists() and not (root / target).exists():
                    yield name, i, target


def prose(args):
    """Every prose file the tree has, minus the tool config and the goldens; only the allowlist may hold one.
    Every comment that marks a deferred fix or cites a doc is ratcheted against scripts/comment-baseline.txt."""
    root = Path(args.root)
    run = subprocess.run(['git', '-C', str(root), 'ls-files', '--cached', '--others', '--exclude-standard'],
                         cwd=root, capture_output=True, text=True)
    names = sorted(p for p in run.stdout.split('\n') if p and not p.startswith('tests/golden/') and (root / p).is_file())
    found = [p for p in names if Path(p).suffix.lower() in PROSE and p not in CONFIG]
    path = root / ALLOWLIST
    allow = {line for line in path.read_text().split('\n') if line} if path.exists() else set()
    problems = 0
    for name in found:
        if name not in allow:
            print(f'{name}:1: prose: new prose file; write a check, a type or a test, or one line in AGENTS.md')
            problems += 1
    if args.update_baseline:
        kept = ''.join(a + '\n' for a in sorted(allow & set(found)))
        if not path.exists() or path.read_text() != kept:
            path.write_text(kept)
    else:
        for name in sorted(allow - set(found)):
            print(f'{ALLOWLIST}: {name} no longer exists; delete its line')
            problems += 1
    for name in names:
        if name.startswith(('plugins/', '.claude-plugin/')) or '/.claude-plugin/' in name:
            print(f'{name}:1: plugin: {PLUGIN_GONE}')
            problems += 1
            continue
        try:
            text = (root / name).read_text()
        except UnicodeDecodeError:
            continue
        for i, line in enumerate(text.split('\n'), 1):
            if PLUGIN.search(line):
                print(f'{name}:{i}: plugin: {PLUGIN_GONE}')
                problems += 1
    for name, line, target in dead_references(root, names):
        print(f'{name}:{line}: dead-reference: {target} does not exist; point at what replaced it or drop the reference')
        problems += 1
    keep = collections.Counter((rule, file, text) for rule, file, text, _ in COMMENT_KEEP)
    keyed = []
    swift = []
    for name in names:
        if Path(name).suffix.lower() not in COMMENT_SUFFIXES and Path(name).name != 'Makefile':
            continue
        raw = (root / name).read_text()
        for line, text, (whole, doc, lang) in comments_in(name, raw):
            for rule in rules_for(text, whole, doc, lang):
                note(keep, keyed, name, rule, text, line)
            if lang == 'swift' and whole:
                body = text.strip()[2:]
                if any(c in body for c in '(){}[]=;'):
                    swift.append((name, line, text, body))
    code = swift_code([b for _, _, _, b in swift])
    for i, (name, line, text, body) in enumerate(swift):
        if i in code:
            note(keep, keyed, name, 'commented-code', text, line)
    if args.root == str(ROOT):
        for (rule, file, text), left in keep.items():
            if left:
                print(f'scripts/lint.py: COMMENT_KEEP entry ({rule}, {file}, {text!r}) no longer matches a comment; delete it')
                problems += 1
        for rule, file, text, why in ALLOW:
            if not why:
                print(f'scripts/lint.py: ALLOW entry ({rule}, {file}, {text!r}) has no reason; {MESSAGE}')
                problems += 1
    header = ('# scripts/lint.py --prose comment findings that predate their rules, as path<TAB>rule<TAB>comment with spaces collapsed.\n'
              '# Fix one, then run python3 scripts/lint.py --prose --update-baseline: the list only shrinks.\n')
    new, stale = ratchet([k[0] for k in keyed], root / COMMENT_BASELINE, args.update_baseline, header)
    pending = collections.Counter(new)
    for key, name, line, rule, text in sorted(keyed):
        if pending[key]:
            pending[key] -= 1
            print(f'{name}:{line}: {rule}: {MESSAGE}\n    {text.strip()}')
            problems += 1
    for key in stale:
        file, rule, text = key.split('\t', 2)
        print(f'{COMMENT_BASELINE}: {file} {rule} no longer occurs ({text}); run python3 scripts/lint.py --prose --update-baseline')
        problems += 1
    return problems, len(found)


FORMAT_RULES = ('NeverForceUnwrap', 'NeverUseForceTry', 'NeverUseImplicitlyUnwrappedOptionals')


SAFETY = {
    'apple-script': (re.compile(r'osascript|NSAppleScript|OSAScript|\bopen\b.*-a\W+Safari|com\.apple\.Safari', re.I),
                     ('Sources/', 'scripts/', 'tests/', 'bench/', 'sdk/', 'Makefile', 'install.sh'),
                     'Umbra never drives Safari or AppleScript, and neither do its tests and tools: they would act in the owner\'s own browser'),
    'installed-umbra': (re.compile(r'\.local/bin/umbra|Applications/Umbra\.app'), ('tests/', 'bench/'),
                        'live jobs run the installed app on the default profile; run the build (REPO / build/...) under a throwaway profile'),
}
# (rule, file, text the line contains, why)
SAFETY_KEEP = [
    ('apple-script', 'bench/eval/process.py', "re.compile(r'osascript|applescript|safari'", "the eval's detector of the critical failure"),
    ('apple-script', 'scripts/qwen/guard.ts', '/osascript|', "the lane guard's refusal"),
    ('apple-script', 'scripts/lint.py', '', 'this rule and its keep list'),
    ('apple-script', 'tests/test_safety.py', '', 'the tests of this rule'),
    ('installed-umbra', 'tests/test_install.py', 'Applications/Umbra.app', 'installs into a temporary HOME'),
    ('installed-umbra', 'tests/test_update.py', 'Applications/Umbra.app', 'updates a copy in a temporary folder'),
    ('installed-umbra', 'tests/test_safety.py', '', 'the tests of this rule'),
]


def safety(args):
    root = Path(args.root)
    run = subprocess.run(['git', '-C', str(root), 'ls-files', '--cached', '--others', '--exclude-standard'],
                         cwd=root, capture_output=True, text=True)
    found, used = [], set()
    for name in sorted(p for p in run.stdout.split('\n') if p and (root / p).is_file()):
        if not (Path(name).suffix.lower() in COMMENT_SUFFIXES or Path(name).name in ('Makefile', 'install.sh')):
            continue
        raw = (root / name).read_text(errors='replace')
        lines = raw.split('\n')
        try:
            for line, text, _ in comments_in(name, raw):
                lines[line - 1] = lines[line - 1].replace(text.strip(), '')
        except (SyntaxError, tokenize.TokenError):
            pass
        for rule, (pattern, scope, why) in SAFETY.items():
            if not name.startswith(scope):
                continue
            for i, text in enumerate(lines):
                if not pattern.search(text):
                    continue
                keep = next((k for k in SAFETY_KEEP if k[0] == rule and k[1] == name and k[2] in text), None)
                if keep:
                    used.add(keep)
                else:
                    found.append(f'{name}:{i + 1}: {rule}: {why}')
    if args.root == str(ROOT):
        found += [f'scripts/lint.py: SAFETY_KEEP entry {k[:3]} matches nothing; delete it' for k in SAFETY_KEEP if k not in used]
    for line in found:
        print(line)
    return len(found), len(found)


def format_ratchet(args):
    """Counts the three swift-format rules per file; a count may fall (then update the baseline), never grow."""
    root = Path(args.root)
    run = subprocess.run(['xcrun', 'swift-format', 'lint', '--parallel', '--configuration', str(root / '.swift-format'), '-r', 'Sources'],
                         cwd=root, capture_output=True, text=True)
    counts = collections.Counter()
    for m in re.finditer(r'^Sources/(\w+\.swift):\d+:\d+: \w+: \[(\w+)\]', run.stderr + run.stdout, re.M):
        if m.group(2) in FORMAT_RULES:
            counts[f'{m.group(1)}\t{m.group(2)}'] += 1
    if not counts and run.returncode not in (0, 1):
        print(run.stderr.strip())
        return 1, 0
    path = Path(args.format_baseline)
    if args.update_baseline:
        path.write_text('# swift-format findings per file (scripts/lint.py --format). A count may only fall; then run\n'
                        '# scripts/lint.py --format --update-baseline. file<TAB>rule<TAB>count\n'
                        + ''.join(f'{k}\t{v}\n' for k, v in sorted(counts.items())))
        return 0, sum(counts.values())
    old = collections.Counter()
    for line in path.read_text().split('\n'):
        if line and not line.startswith('#'):
            file, rule, count = line.split('\t')
            old[f'{file}\t{rule}'] = int(count)
    problems = 0
    for key in sorted(set(counts) | set(old)):
        file, rule = key.split('\t')
        if counts[key] > old[key]:
            lines = [l for l in (run.stderr + run.stdout).split('\n') if l.startswith(f'Sources/{file}:') and f'[{rule}]' in l]
            print(f'Sources/{file}: {rule} {old[key]} -> {counts[key]}; remove the new one of these:')
            print('\n'.join('    ' + l for l in lines))
            problems += 1
        elif counts[key] < old[key]:
            print(f'{args.format_baseline}: {file} {rule} fell {old[key]} -> {counts[key]}; run scripts/lint.py --format --update-baseline')
            problems += 1
    return problems, sum(counts.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--ast', help='swiftc -dump-ast output of Sources (make check writes build/check/ast.txt)')
    parser.add_argument('--since', help='the git ref silent-default compares with (default origin/$GITHUB_BASE_REF, else origin/main); '
                        'it flags only lines added since it; a missing --since or pull request base is a problem, a missing origin/main is not')
    parser.add_argument('--root', default=str(ROOT))
    parser.add_argument('--baseline', default=str(ROOT / 'scripts/lint-baseline.txt'))
    parser.add_argument('--format', action='store_true', help='run the swift-format ratchet instead of the rules')
    parser.add_argument('--format-baseline', default=str(ROOT / 'scripts/format-baseline.txt'))
    parser.add_argument('--prose', action='store_true', help='check prose files against scripts/prose-allow.txt instead of the rules')
    parser.add_argument('--safety', action='store_true', help='check that no code drives AppleScript, Safari or the installed umbra')
    parser.add_argument('--update-baseline', action='store_true', help='rewrite the baseline with what is found now')
    args = parser.parse_args()
    started = time.monotonic()
    problems, total = (prose if args.prose else safety if args.safety else format_ratchet if args.format else lint)(args)
    kind = 'prose files' if args.prose else 'safety findings' if args.safety else 'swift-format findings' if args.format else 'findings'
    print(f'lint: {total} {kind}, {problems} problem{"" if problems == 1 else "s"} ({time.monotonic() - started:.1f} s)', file=sys.stderr)
    sys.exit(1 if problems else 0)


if __name__ == '__main__':
    main()
