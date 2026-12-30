"""make check's own rules (scripts/lint.py, scripts/deps.py): each rule flags a bad snippet and passes
a good one, and the baselines only shrink. Needs no build, only python3 and, for the AST rules, xcrun swiftc.

    python3 tests/test_lint.py [-v] [LintTests.test_name ...]
"""
import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parent.parent
LINT = REPO / 'scripts/lint.py'
DEPS = REPO / 'scripts/deps.py'


class Tree:
    """A throwaway repo root with Sources/*.swift."""

    def __init__(self, files):
        self.root = Path(tempfile.mkdtemp(prefix='umbra-lint-'))
        (self.root / 'Sources').mkdir()
        for name, text in files.items():
            (self.root / 'Sources' / name).write_text(textwrap.dedent(text))
        self.baseline = self.root / 'baseline.txt'

    def lint(self, *extra, env=None):
        """A pull request's run sets GITHUB_BASE_REF for every step; a throwaway repo has no such base, so drop it unless env sets it."""
        env = {k: v for k, v in os.environ.items() if k != 'GITHUB_BASE_REF'} | (env or {})
        run = subprocess.run([sys.executable, str(LINT), '--root', str(self.root), '--baseline', str(self.baseline), *extra],
                             capture_output=True, text=True, env=env)
        return run.returncode, run.stdout

    def ast(self):
        out = self.root / 'ast.txt'
        swift = sorted(str(p.relative_to(self.root)) for p in (self.root / 'Sources').glob('*.swift'))
        with open(out, 'w') as dump:  # one file dumps to stdout, several to stderr
            subprocess.run(['xcrun', 'swiftc', '-dump-ast', *swift], cwd=self.root, stdout=dump, stderr=subprocess.STDOUT, check=True)
        return str(out)

    def close(self):
        shutil.rmtree(self.root)


def flagged(out):
    """{(file, line, rule)} from lint.py's `Sources/X.swift:LINE: rule: message` lines."""
    found = set()
    for line in out.split('\n'):
        if line.startswith('Sources/'):
            where, rule = line.split(': ')[:2]
            file, number = where.rsplit(':', 1)
            found.add((file.split('/')[-1], int(number), rule))
    return found


class LintTests(unittest.TestCase):
    def check(self, rule, bad, good, extra=(), file='A.swift'):
        """The rule flags each line of `bad` marked `// BAD` and nothing in `good`."""
        for text, expect in ((bad, True), (good, False)):
            tree = Tree({file: text})
            try:
                code, out = tree.lint(*(extra(tree) if callable(extra) else extra))
                marked = {i + 1 for i, line in enumerate(textwrap.dedent(text).split('\n')) if '// BAD' in line}
                hits = {line for file, line, r in flagged(out) if r == rule}
                if expect:
                    self.assertEqual(hits, marked, out)
                    self.assertEqual(code, 1, out)
                else:
                    self.assertEqual(hits, set(), out)
            finally:
                tree.close()

    def test_unguarded_remove(self):
        self.check('unguarded-remove', '''
            func release() {
                held.remove(name)
                if let next = waiting[name]?.removeFirst() { run(next) }  // BAD
                queue.removeLast()  // BAD
            }''', '''
            func release() {
                if waiting[name]?.isEmpty == false, let next = waiting[name]?.removeFirst() { run(next) }
                guard !queue.isEmpty else { return }
                queue.removeLast()
                while host.hasSuffix(".") { host.removeLast() }
            }''')

    def test_cold_cookie_read(self):
        self.check('cold-cookie-read', '''
            func mark(done: @escaping (Int) -> Void) {
                store.httpCookieStore.getAllCookies { cookies in done(cookies.count) }  // BAD
            }''', '''
            func mark(done: @escaping (Int) -> Void) {
                withCookiesLoaded {
                    let note = "getAllCookies { }"
                    store.httpCookieStore.getAllCookies { cookies in done(cookies.count) }
                }
            }''')

    def test_swallowed_result(self):
        self.check('swallowed-result', '''
            page.run(hrefsJS, in: umbraWorld) { result in
                for item in (try? result.get()) as? [[Any]] ?? [] { use(item) }  // BAD
            }''', '''
            page.run(hrefsJS, in: umbraWorld) { result in
                if case .failure(let error) = result { return done(error.message) }
                for item in (try? result.get()) as? [[Any]] ?? [] { use(item) }
            }''')

    def test_direct_time(self):
        bad = '''
            func notify(finish: @escaping () -> Void) {
                let at = Date()  // BAD
                DispatchQueue.main.asyncAfter(deadline: .now() + 5, execute: finish)  // BAD
                usleep(1000)  // BAD
                let later = Date(timeIntervalSinceNow: 30)  // BAD
            }'''
        self.check('direct-time', bad, '''
            func notify(finish: @escaping () -> Void) {
                let at = clock.now
                clock.after(5, on: .main, finish)
                pause(0.001)
                let label = "Date()"
            }''', file='Notify.swift')
        tree = Tree({'A.swift': bad})  # a file not yet on the clock
        try:
            self.assertFalse({r for _, _, r in flagged(tree.lint()[1])} & {'direct-time'})
        finally:
            tree.close()

    def test_runtime_bypass(self):
        self.check('runtime-bypass', '''
            lookup("fetch")!.run(Args(values: values), engine) { result in done(result) }  // BAD
            ''', '''
            engine.runtime.nested("fetch", values) { result in done(result) }
            let usage = usageLine(lookup("fetch")!)
            ''')

    def test_bare_return_in_run(self):
        self.check('bare-return-in-run', '''
            let commands = [
                Command(name: "go", help: "Goes.", params: [Param(name: "x", kind: .string, help: "x")]) { args, engine, reply in
                    guard let operation = args.operation else { return }  // BAD
                    if args.bool("quiet") { return }  // BAD
                    engine.later { done in
                        return
                    }
                    reply(.success(["text": "ok"]))
                },
            ]''', '''
            let commands = [
                Command(name: "go", help: "Goes { return }.") { args, engine, reply in
                    guard let tab = pick(args, engine, reply) else { return }
                    guard let operation = args.operation else { return reply(.failure(UmbraError(1, "no operation"))) }
                    engine.later { done in
                        return
                    }
                    reply(.success(["text": "ok"]))
                },
            ]''')

    def test_page_world(self):
        self.check('page-world', '''
            tab.run(script, in: .page) { _ in }  // BAD
            controller.add(handler, contentWorld: .page, name: "x")  // BAD
            ''', '''
            tab.run(script, in: umbraWorld) { _ in }
            let help = "runs in: .page"
            tab.run(script, in: .page) { _ in }  // lint:allow page-world the user's own eval
            ''')

    def test_lookup_literal(self):
        self.check('lookup-literal', '''
            let a = Command(name: "fetch", help: "", aliases: ["get"]) { args, engine, reply in reply(.success([:])) }
            let b = lookup("fecth")!  // BAD
            ''', '''
            let a = Command(name: "fetch", help: "", aliases: ["get"]) { args, engine, reply in reply(.success([:])) }
            let b = lookup("fetch")!
            let c = lookup("get")!
            let d = LoginPage.lookup("github.com")
            ''')

    def test_background_hop(self):
        self.check('background-hop', '''
            DispatchQueue.global().async { work() }  // BAD
            Thread.detachNewThread { work() }  // BAD
            let reading = Thread { work() }  // BAD
            ''', '''
            DispatchQueue.main.async { work() }
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { work() }
            ''')

    def test_shout(self):
        self.check('shout', '''
            let a = "Signed in!"  // BAD
            let b = Command(name: "x", help: "Done! Now go")  // BAD
            let c = "Ready \N{PARTY POPPER}"  // BAD
            let d = "a" + "b \\(n)!"  // BAD
            ''', '''
            let a = "Signed in"
            let b = x != y ? "a" : "b"
            let c = "if (!ok) return; a !== b"
            let d = value as! [String]
            let e = "\N{CIRCLE WITH LEFT HALF BLACK} working"
            let f = x! + "y"  // Done!
            ''')

    def test_hand_rolled_race(self):
        self.check('hand-rolled-race', '''
            func a(_ done: @escaping () -> Void) {
                var called = false
                let once = { if !called { called = true; done() } }  // BAD
                DispatchQueue.main.asyncAfter(deadline: .now() + 1, execute: once)
            }
            final class T {
                var finished = false
                func finish() {
                    guard !finished else { return }  // BAD
                    finished = true
                }
            }
            func b(_ t: T) { guard !t.finished else { return }; t.finished = true }  // BAD
            ''', '''
            func a(_ done: @escaping () -> Void) {
                let race = Race()
                let once = { if race.win() { done() } }
            }
            final class Busy {
                var checking = false
                func check() {
                    guard !checking else { return }
                    checking = true
                    later { self.checking = false }
                }
            }
            func c(_ load: (@escaping () -> Void) -> Void, _ done: @escaping () -> Void) {
                var answered = false
                DispatchQueue.main.asyncAfter(deadline: .now() + 5) { guard !answered else { return }; stop() }
                load { answered = true; done() }
            }
            ''')

    def test_an_allowed_site_covers_one_line(self):
        tree = Tree({'Update.swift': 'DispatchQueue.global().async { stage() }\nDispatchQueue.global().async { other() }\n'})
        try:
            code, out = tree.lint()
            self.assertEqual(flagged(out), {('Update.swift', 2, 'background-hop')}, out)
        finally:
            tree.close()

    def test_comments_strings_and_regexes_never_match(self):
        tree = Tree({'A.swift': '''
            // DispatchQueue.global().async { }
            /* Thread.detachNewThread { } */
            let js = #"""
                queue.removeFirst(); lookup("nope")!.run(x); tab.run(s, in: .page)
            """#
            let s = "DispatchQueue.global() \\(name.count) Thread {"
            let r = #/Thread \\{ .global\\(/#
            '''})
        try:
            self.assertEqual(tree.lint(), (0, ''))
        finally:
            tree.close()

    def test_allow_needs_a_reason(self):
        tree = Tree({'A.swift': 'queue.removeFirst()  // lint:allow unguarded-remove\n'
                                'queue.removeLast()  // lint:allow unguarded-remove the caller checked\n'})
        try:
            code, out = tree.lint()
            self.assertEqual(flagged(out), {('A.swift', 1, 'unguarded-remove')}, out)
        finally:
            tree.close()

    def silent(self, old, new):
        """The (line, rule) findings for new.swift's lines when the base commit held old and HEAD holds new."""
        tree = Tree({'A.swift': old})
        git = lambda *a: subprocess.run(['git', '-C', str(tree.root), '-c', 'user.name=t', '-c', 'user.email=t@t', *a],
                                        capture_output=True, text=True, check=True)
        try:
            git('init', '-q')
            git('add', '.')
            git('commit', '-qm', 'base')
            base = git('rev-parse', 'HEAD').stdout.strip()
            (tree.root / 'Sources/A.swift').write_text(textwrap.dedent(new))
            git('commit', '-qam', 'head')
            code, out = tree.lint('--since', base)
            return {(line, rule) for file, line, rule in flagged(out) if rule == 'silent-default'}, out
        finally:
            tree.close()

    def test_silent_default(self):
        got, out = self.silent('let a = 1\n', 'let a = 1\nlet b = x ?? false\n')
        self.assertEqual(got, {(2, 'silent-default')}, out)
        self.assertIn('Sources/A.swift:2: silent-default: `?? <literal>` hides a failure behind a value no input reaches; '
                      'handle the nil, or say why the default is real: // lint:allow silent-default WHY\n    let b = x ?? false', out)
        for literal in ('false', 'true', '0', '""', '[]', '[:]', 'nil', 'Data()'):
            got, out = self.silent('let a = 1\n', f'let a = 1\nlet b = x ?? {literal}\n')
            self.assertEqual(got, {(2, 'silent-default')}, literal + out)

    def test_silent_default_allow_needs_a_reason(self):
        old = 'let a = 1\n'
        got, out = self.silent(old, old + 'let b = x ?? false  // lint:allow silent-default because X\n')
        self.assertEqual(got, set(), out)
        got, out = self.silent(old, old + 'let b = x ?? false  // lint:allow silent-default\n')
        self.assertEqual(got, {(2, 'silent-default')}, out)

    def test_silent_default_leaves_real_fallbacks_and_old_lines(self):
        got, out = self.silent('let a = x ?? 0\n', 'let a = x ?? 0\nlet b = x ?? someVariable\nlet c = x ?? .default\n'
                               'let d = x ?? 0.5\nlet e = \"?? false\"  // x ?? true\n')
        self.assertEqual(got, set(), out)

    def test_silent_default_without_origin_main_reports_nothing(self):
        tree = Tree({'A.swift': 'let a = x ?? false\n'})
        try:
            self.assertEqual(tree.lint(), (0, ''))
        finally:
            tree.close()

    def test_silent_default_with_a_named_base_missing_is_a_problem(self):
        tree = Tree({'A.swift': 'let a = x ?? false\n'})
        try:
            self.assertEqual(tree.lint('--since', 'no-such-ref'), (1, 'scripts/lint.py: silent-default has no no-such-ref to compare with; '
                                                                     'fetch it (CI checks out with fetch-depth: 0)\n'))
            self.assertEqual(tree.lint(env={'GITHUB_BASE_REF': 'main'}), (1, 'scripts/lint.py: silent-default has no origin/main to compare '
                                                                                 'with; fetch it (CI checks out with fetch-depth: 0)\n'))
        finally:
            tree.close()

    @unittest.skipUnless(shutil.which('xcrun'), 'needs xcrun swiftc')
    def test_cookie_value(self):
        def ast(tree):
            return ('--ast', tree.ast())
        self.check('cookie-value', '''
            import Foundation
            func leak(_ cookie: HTTPCookie) { print(cookie.value) }  // BAD
            func same(_ cookie: HTTPCookie, _ old: String) -> Bool { cookie.value == old }  // lint:allow cookie-value compares, never prints
            let values = [HTTPCookie]().map(\\.value)  // BAD
            ''', '''
            import Foundation
            func name(_ cookie: HTTPCookie) -> String { cookie.name }
            struct Pair { let value = "x" }
            let shown = Pair().value
            ''', extra=ast)

    def test_baseline_keys_survive_moves_and_only_shrink(self):
        tree = Tree({'A.swift': 'func f() {\n    queue.removeFirst()\n}\n'})
        try:
            code, out = tree.lint()
            self.assertEqual(code, 1)
            self.assertEqual(tree.lint('--update-baseline'), (0, ''))
            self.assertIn('A.swift\tunguarded-remove\tqueue.removeFirst()', tree.baseline.read_text())
            source = tree.root / 'Sources/A.swift'
            source.write_text('// moved\n\nfunc f() {\n        queue.removeFirst()\n}\n')
            self.assertEqual(tree.lint(), (0, ''))
            source.write_text('func f() {\n    queue.removeFirst()\n    other.removeLast()\n}\n')
            code, out = tree.lint()
            self.assertEqual((code, flagged(out)), (1, {('A.swift', 3, 'unguarded-remove')}), out)
            source.write_text('func f() {}\n')
            code, out = tree.lint()
            self.assertEqual(code, 1)
            self.assertIn('no longer occurs', out)
            self.assertEqual(tree.lint('--update-baseline'), (0, ''))
            self.assertNotIn('removeFirst', tree.baseline.read_text())
        finally:
            tree.close()

    def test_same_line_twice_needs_two_entries(self):
        tree = Tree({'A.swift': 'queue.removeFirst()\n'})
        try:
            tree.lint('--update-baseline')
            (tree.root / 'Sources/A.swift').write_text('queue.removeFirst()\nqueue.removeFirst()\n')
            code, out = tree.lint()
            self.assertEqual(code, 1, out)
            self.assertEqual(len(flagged(out)), 1, out)
        finally:
            tree.close()

    @unittest.skipUnless(shutil.which('xcrun'), 'needs xcrun swift-format')
    def test_format_ratchet(self):
        tree = Tree({'A.swift': 'let a: Int? = 1\nlet b = a!\n'})
        shutil.copy(REPO / '.swift-format', tree.root / '.swift-format')
        counts = tree.root / 'format.txt'
        fmt = ('--format', '--format-baseline', str(counts))
        try:
            self.assertEqual(tree.lint(*fmt, '--update-baseline')[0], 0)
            self.assertIn('A.swift\tNeverForceUnwrap\t1', counts.read_text())
            self.assertEqual(tree.lint(*fmt), (0, ''))
            (tree.root / 'Sources/A.swift').write_text('let a: Int? = 1\nlet b = a!\nlet c = try! String(contentsOfFile: "x")\n')
            code, out = tree.lint(*fmt)
            self.assertEqual(code, 1)
            self.assertIn('A.swift: NeverUseForceTry 0 -> 1', out)
            (tree.root / 'Sources/A.swift').write_text('let a: Int? = 1\nlet b = a ?? 0\n')
            code, out = tree.lint(*fmt)
            self.assertEqual(code, 1)
            self.assertIn('NeverForceUnwrap fell 1 -> 0', out)
        finally:
            tree.close()


@unittest.skipUnless(shutil.which('xcrun'), 'needs xcrun swiftc')
class DepsTests(unittest.TestCase):
    def test_new_edge_fails_and_gone_edge_is_reported(self):
        tree = Tree({'Leaf.swift': 'func leaf() -> Int { 1 }\n',
                     'Mid.swift': 'func mid() -> Int { leaf() }\n',
                     'Top.swift': 'func top() -> Int { mid() }\n'})
        try:
            ast = tree.ast()
            allowed = tree.root / 'deps.txt'

            def deps(*extra):
                run = subprocess.run([sys.executable, str(DEPS), ast, str(allowed), *extra], capture_output=True, text=True)
                return run.returncode, run.stdout
            allowed.write_text('Leaf:\nMid: Leaf\nTop: Mid\n')
            self.assertEqual(deps(), (0, ''))
            allowed.write_text('Leaf:\nMid:\nTop: Mid\n\n# Allowed for now\nMid -> Leaf\n')
            self.assertEqual(deps(), (0, ''))
            allowed.write_text('Leaf:\nMid:\nTop: Mid\n')
            code, out = deps()
            self.assertEqual(code, 1)
            self.assertIn('new dependency Mid -> Leaf', out)
            allowed.write_text('Leaf:\nMid: Leaf\nTop: Mid, Leaf\n')
            code, out = deps()
            self.assertEqual(code, 1)
            self.assertIn('Top -> Leaf no longer occurs', out)
        finally:
            tree.close()


class DepsUnitTests(unittest.TestCase):
    """deps.py's own edges(), read() and main(), on ASTs short enough to write by hand: no xcrun."""

    # swiftc's shape: a `(source_file "..."` line opens a file, and a `decl="main.name@path/X.swift:"`
    # line inside it names the file that made that declaration. A also refers to its own A, which is no
    # edge, and Lonely refers to nothing at all.
    USES_BC = '''(source_file "/repo/Sources/A.swift"
decl="main.a@/repo/Sources/B.swift:1:1"
decl="main.b@/repo/Sources/C.swift:2:2"
decl="main.own@/repo/Sources/A.swift:3:3"
)
(source_file "/repo/Sources/Lonely.swift"
)
'''
    USES_C = '(source_file "/repo/Sources/A.swift"\ndecl="main.a@/repo/Sources/C.swift:1:1"\n)\n'
    # A uses B; C uses A, the back-edge deps.txt allows, and D.
    BACK = '''(source_file "/repo/Sources/A.swift"
decl="main.a@/repo/Sources/B.swift:1:1"
)
(source_file "/repo/Sources/C.swift"
decl="main.c@/repo/Sources/A.swift:1:1"
decl="main.d@/repo/Sources/D.swift:2:2"
)
'''

    def setUp(self):
        spec = importlib.util.spec_from_file_location('deps_unit', DEPS)
        self.deps = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.deps)
        self.root = Path(tempfile.mkdtemp(prefix='umbra-deps-'))
        self.addCleanup(shutil.rmtree, self.root)
        self.ast_path, self.deps_path = self.root / 'ast.txt', self.root / 'deps.txt'

    def run_deps(self, ast, deps, *extra):
        """(exit code, stdout, DEPS text after the run) from deps.py's main() over hand-written files."""
        self.ast_path.write_text(ast)
        self.deps_path.write_text(deps)
        out, err = io.StringIO(), io.StringIO()  # the timing line goes to stderr, not the problems
        argv = [str(DEPS), str(self.ast_path), str(self.deps_path), *extra]
        with patch.object(sys, 'argv', argv), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                self.deps.main()
            except SystemExit as exit:
                code = exit.code
            else:
                if '--update' in extra:
                    code = None  # --update rewrites DEPS and returns without a verdict
                else:
                    self.fail('deps.py printed no problems and never exited')
        return code, out.getvalue(), self.deps_path.read_text()

    def test_edges_groups_decls_under_their_source_file(self):
        self.assertEqual(dict(self.deps.edges(self.USES_BC)), {'A': {'B', 'C'}, 'Lonely': set()})

    def test_read_splits_the_map_from_the_allowed_for_now_tail(self):
        self.deps_path.write_text('# Which Sources files each file may use.\nA: B, C\nB:\n\n# Allowed for now\nC -> A\n')
        self.assertEqual(self.deps.read(self.deps_path), ({'A': {'B', 'C'}, 'B': set()}, {('C', 'A')}))

    def test_a_file_that_deps_does_not_know_is_new(self):
        code, out, _ = self.run_deps(self.USES_BC, 'Lonely:\n')
        self.assertEqual((code, out), (1, f'{self.deps_path}: A.swift is new; add the line `A: B, C` if the design wants those\n'))

    def test_an_allowed_edge_that_no_longer_occurs_fails(self):
        gone = f'{self.deps_path}: A -> B no longer occurs; delete it from {self.deps_path}\n'
        code, out, _ = self.run_deps(self.USES_C, 'A: C\n\n# Allowed for now\nA -> B\n')  # a tail edge that stopped
        self.assertEqual((code, out), (1, gone))
        code, out, _ = self.run_deps(self.USES_C, 'A: B, C\n\n# Allowed for now\n')  # a map edge that stopped
        self.assertEqual((code, out), (1, gone))

    def test_update_rewrites_deps_from_the_ast(self):
        old = ('# Which Sources files each file may use.\n'
               '# The back-edges the design still tolerates stay under Allowed for now.\n'
               'A: B\nC: A, D, Gone\n\n# Allowed for now\nC -> A\nA -> B\nC -> Gone\n')
        code, out, text = self.run_deps(self.BACK, old, '--update')
        self.assertIsNone(code)
        self.assertEqual(out, '')
        self.assertEqual(text, '# Which Sources files each file may use.\n'
                               '# The back-edges the design still tolerates stay under Allowed for now.\n'
                               'A:\n'  # B is a kept back-edge, so A no longer lists it
                               'C: D\n'  # A is a kept back-edge; Gone no longer occurs
                               '\n# Allowed for now\n'
                               'A -> B\n'
                               'C -> A\n')  # C -> Gone is dropped

class StripTests(unittest.TestCase):
    """lint.py's strip(), closing() and line_of(), read directly: the blanking every Swift rule runs on."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location('lint', LINT)
        lint = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lint)
        self.strip, self.closing, self.line_of = lint.strip, lint.closing, lint.line_of

    def check(self, src, expected, comments=None):
        """strip(src) is exactly expected: same length, newlines at the same offsets. With comments,
        the spans strip recorded slice src back to each comment's text."""
        spans = [] if comments is not None else None
        out = self.strip(src, spans)
        self.assertEqual(out, expected)
        self.assertEqual(len(out), len(src))
        self.assertEqual([i for i, c in enumerate(out) if c == '\n'], [i for i, c in enumerate(src) if c == '\n'])
        if comments is not None:
            self.assertEqual([src[a:b] for a, b in spans], comments)

    def setUp(self):
        spec = importlib.util.spec_from_file_location('lint', LINT)
        lint = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lint)
        self.strip, self.literals = lint.strip, lint.literals
        self.races, self.bare_returns = lint.races, lint.bare_returns

    def test_an_interpolations_code_is_not_part_of_the_literal_text_around_it(self):
        raw = 'let v = "a\\(name)b"'  # Swift: a literal whose content is `a\(name)b`
        found = list(self.literals(raw, self.strip(raw)))
        # the interpolation code `name` is kept by strip, so the text splits around it:
        # `a\(` before it and `)b` after, each slice back to raw at its offset
        self.assertEqual(found, [(9, 'a\\('), (16, ')b')])
        for at, text in found:
            self.assertEqual(raw[at:at + len(text)], text)

    def test_bare_returns_ignores_a_command_with_no_trailing_run_closure(self):
        raw = 'let c = Command(name: "go", run: go)\nreturn'
        self.assertEqual(list(self.bare_returns(self.strip(raw))), [])


class RatchetTests(unittest.TestCase):
    """lint.py's ratchet(), norm() and ast_findings(), read directly: the baseline comparison,
    the AST-dump normaliser and the cookie-value finder the lint runs are built from."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location('lint', LINT)
        lint = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lint)
        self.ratchet, self.norm, self.ast_findings = lint.ratchet, lint.norm, lint.ast_findings
        self.dir = tempfile.mkdtemp(dir=os.environ['TMPDIR'])
        self.baseline = Path(self.dir) / 'baseline.txt'

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_ast_findings_reports_a_cookie_line_indented_under_a_where_matching_parent(self):
        # the decl line matches COOKIE and walks up to the parent line, which WHERE reads as
        # file and line; the finding is that location plus the cookie-value rule
        ast = ('dump\n'
               'value_decl location=Sources/Browser.swift:12:\n'
               '  decl="Foundation.(file).HTTPCookie.value@"\n')
        self.assertEqual(self.ast_findings(ast), [('Sources/Browser.swift', 12, 'cookie-value')])

    def test_ast_findings_reports_two_cookie_lines_under_one_parent_once(self):
        # both decl lines walk up to the same parent, and the set keeps one entry
        ast = ('dump\n'
               'value_decl location=Sources/Browser.swift:12:\n'
               '  decl="Foundation.(file).HTTPCookie.value@"\n'
               '  decl="Foundation.(file).HTTPCookie.value@"\n')
        self.assertEqual(self.ast_findings(ast), [('Sources/Browser.swift', 12, 'cookie-value')])

    def test_ast_findings_names_only_the_nearest_located_parent(self):
        # the walk stops at the first located line above the cookie: the call at line 5, not its function at 1
        ast = ('dump\n'
               'func_decl location=Sources/A.swift:1:\n'
               ' call_expr location=Sources/A.swift:5:\n'
               '  decl="Foundation.(file).HTTPCookie.value@"\n')
        self.assertEqual(self.ast_findings(ast), [('Sources/A.swift', 5, 'cookie-value')])

    def test_ast_findings_returns_the_findings_sorted(self):
        # the text lists the B.swift parent first, but the findings come back sorted by file
        ast = ('dump\n'
               'cookie_b location=Sources/B.swift:1:\n'
               '  decl="Foundation.(file).HTTPCookie.value@"\n'
               'cookie_a location=Sources/A.swift:3:\n'
               '  decl="Foundation.(file).HTTPCookie.value@"\n')
        self.assertEqual(self.ast_findings(ast),
                         [('Sources/A.swift', 3, 'cookie-value'), ('Sources/B.swift', 1, 'cookie-value')])


class CommentRuleTests(unittest.TestCase):
    """lint.py's comment and prose rules: comments_in(), line_comments(), rules_for(), note(),
    dead_references() and prose(), each boundary on the smallest tree that tells it from
    its neighbour. Trees are throwaway git roots; the swift case runs swiftc through xcrun."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location('lint', LINT)
        self.lint = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.lint)
        self.root = Path(tempfile.mkdtemp(prefix='umbra-lintc-'))
        self.addCleanup(shutil.rmtree, self.root)
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)

    def put(self, files):
        for name, text in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(textwrap.dedent(text))

    def run_lint(self, flag, files, *extra):
        """(exit code, stdout lines) of `lint.py FLAG --root` on a tree of these files."""
        self.put(files)
        run = subprocess.run([sys.executable, str(LINT), flag, '--root', str(self.root), *extra], capture_output=True, text=True)
        return run.returncode, [l for l in run.stdout.split('\n') if l]

    def comments(self, name, raw):
        return list(self.lint.comments_in(name, raw))

    def dead(self, files):
        self.put(files)
        return list(self.lint.dead_references(self.root, sorted(files)))

    def test_links_are_read_only_in_markdown_but_a_repo_path_is_read_in_any_shipped_file(self):
        found = self.dead({'src/y.py': 'x = "[l](gone.md)"\ny = "docs/gone.md"\n', 'docs/real.md': ''})
        self.assertEqual(found, [('src/y.py', 2, 'docs/gone.md')])

    def test_prose_works_without_an_allowlist_file_and_flags_every_prose_file(self):
        code, out = self.run_lint('--prose', {'a.txt': 'x\n'})
        self.assertEqual((code, out), (1, ['a.txt:1: prose: new prose file; write a check, a type or a test, or one line in AGENTS.md']))

    def test_update_baseline_leaves_an_allowlist_that_is_already_right_alone(self):
        self.put({'a.md': 'x\n', 'scripts/prose-allow.txt': 'a.md\n'})
        allow = self.root / 'scripts/prose-allow.txt'
        os.utime(allow, (1, 1))
        self.assertEqual(self.run_lint('--prose', {}, '--update-baseline'), (0, []))
        self.assertEqual(allow.stat().st_mtime, 1)

    def test_update_baseline_creates_a_missing_allowlist(self):
        self.put({'scripts/x.py': 'x = 1\n'})
        self.assertEqual(self.run_lint('--prose', {}, '--update-baseline'), (0, []))
        self.assertEqual((self.root / 'scripts/prose-allow.txt').read_text(), '')

    def test_comments_are_read_from_py_swift_sh_and_yaml_files_and_from_a_makefile_only(self):
        files = {'a.py': '# TODO one\n', 'B.PY': '# TODO two\n', 'c.sh': '# TODO three\n', 'Makefile': '# TODO four\n',
                 'd.c': '// TODO five\n', 'e.rb': '# TODO six\n'}
        code, out = self.run_lint('--prose', files)
        self.assertEqual((code, [l for l in out if not l.startswith(' ')]),
                         (1, ['B.PY:1: stale-comment: fix the cause, or reshape the code so the comment is unnecessary; keep-list in scripts/lint.py',
                              'Makefile:1: stale-comment: fix the cause, or reshape the code so the comment is unnecessary; keep-list in scripts/lint.py',
                              'a.py:1: stale-comment: fix the cause, or reshape the code so the comment is unnecessary; keep-list in scripts/lint.py',
                              'c.sh:1: stale-comment: fix the cause, or reshape the code so the comment is unnecessary; keep-list in scripts/lint.py']))


if __name__ == '__main__':
    unittest.main()
