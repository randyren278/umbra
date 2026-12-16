"""make check's own rules (scripts/lint.py, scripts/deps.py): each rule flags a bad snippet and passes
a good one, the baselines only shrink, and the rules catch this week's bugs in the sources before
their fix (eaa08f8). Needs no build, only python3 and, for the AST rules, xcrun swiftc.

    python3 tests/test_lint.py [-v] [LintTests.test_name ...]
"""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LINT = REPO / 'scripts/lint.py'
DEPS = REPO / 'scripts/deps.py'
FIXED = 'eaa08f8'


def has_commit(sha):
    return subprocess.run(['git', '-C', str(REPO), 'cat-file', '-e', sha + '^{commit}'], capture_output=True).returncode == 0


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
    def check(self, rule, bad, good, extra=()):
        """The rule flags each line of `bad` marked `// BAD` and nothing in `good`."""
        for text, expect in ((bad, True), (good, False)):
            tree = Tree({'A.swift': text})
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

    @unittest.skipUnless(has_commit(FIXED + '^'), f'needs git history with {FIXED}')
    def test_catches_this_weeks_bugs_before_their_fix(self):
        """The SiteLock crash, expiryMark's cold cookie read and Explore's dropped links, as committed."""
        for sha, expect in ((FIXED + '^', True), (FIXED, False)):
            tree = Tree({})
            try:
                archive = subprocess.run(['git', '-C', str(REPO), 'archive', sha, 'Sources'], capture_output=True, check=True).stdout
                subprocess.run(['tar', '-x', '-C', str(tree.root)], input=archive, check=True)
                found = flagged(tree.lint()[1])
                bugs = {('Sessions.swift', 190, 'unguarded-remove'), ('Sessions.swift', 277, 'cold-cookie-read'), ('Explore.swift', 82, 'swallowed-result')}
                if expect:
                    self.assertLessEqual(bugs, found, sha)
                else:
                    rules = {'unguarded-remove', 'cold-cookie-read'}
                    self.assertEqual({f for f in found if f[0] == 'Sessions.swift' and f[2] in rules}, set(), sha)
                    lines = (tree.root / 'Sources/Explore.swift').read_text().split('\n')
                    fixed = next(i + 1 for i, line in enumerate(lines) if 'for item in (try? result.get()) as? [[Any]]' in line)
                    self.assertNotIn(('Explore.swift', fixed, 'swallowed-result'), found, sha)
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



class DeadTests(unittest.TestCase):
    def test_a_name_used_nowhere_else_is_dead(self):
        sys.path.insert(0, str(REPO / 'scripts'))
        import dead
        files = {
            'Sources/A.swift': textwrap.dedent("""\
                func used() -> Int { 1 }
                func unused() -> Int { used() }  // BAD
                final class Window: NSObject, NSWindowDelegate {
                    func windowWillClose(_ notification: Notification) {}
                    @objc func clicked() {}
                    override func viewDidLoad() {}
                }
                enum Mode { case on, off }
                enum Left { case gone }  // BAD
                func pick(_ m: Mode) -> Int { switch m { case .on: return used(); case off: return 0 } }
                @main
                struct Entry { static func main() { _ = pick(.on); _ = Window() } }
                """),
            'tools/b.py': textwrap.dedent("""\
                import unittest
                LIMIT = 3
                STALE = 4  # BAD
                def helper():
                    return LIMIT
                def orphan():  # BAD
                    pass
                @route('/x')
                def page(h):
                    pass
                class Shape:  # BAD
                    def area(self):  # BAD
                        return helper()
                class Cases(unittest.TestCase):
                    def test_it(self):
                        pass
                class More(Cases):
                    pass
                """),
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in files.items():
                (Path(tmp) / name).parent.mkdir(parents=True, exist_ok=True)
                (Path(tmp) / name).write_text(text)
            found = {(f, line) for f, line, _ in dead.dead(Path(tmp), list(files))}
        self.assertEqual(found, {(f, i + 1) for f, text in files.items() for i, line in enumerate(text.split('\n')) if 'BAD' in line})


if __name__ == '__main__':
    unittest.main()
