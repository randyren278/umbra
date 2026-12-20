"""scripts/lint.py --prose: no prose file outside scripts/prose-allow.txt, and no comment that explains
a workaround, cites a doc, holds dead code or suppresses a rule without its reason.
The README's numbers are what its measurement JSON draws: `python3 assets/doc_figures.py` redraws them.

    python3 tests/test_prose.py [-v]
"""
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LINT = REPO / 'scripts/lint.py'


class Repo:
    """A throwaway git repo of these files (path -> text), all added to its index."""

    def __init__(self, files, allow=(), baseline=''):
        self.root = Path(tempfile.mkdtemp(prefix='umbra-prose-'))
        for name, text in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(textwrap.dedent(text))
        self.allow = self.root / 'scripts/prose-allow.txt'
        self.allow.parent.mkdir(exist_ok=True)
        self.allow.write_text(''.join(a + '\n' for a in allow))
        self.baseline = self.root / 'scripts/comment-baseline.txt'
        self.baseline.write_text(baseline)
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        subprocess.run(['git', '-C', str(self.root), 'add', '-A'], check=True)

    def lint(self, *extra):
        run = subprocess.run([sys.executable, str(LINT), '--prose', '--root', str(self.root), *extra], capture_output=True, text=True)
        return run.returncode, run.stdout

    def close(self):
        shutil.rmtree(self.root)


def flags(out):
    """{(path, line, rule)} from `path:line: rule: message` lines."""
    found = set()
    for line in out.split('\n'):
        m = re.match(r'^(\S+?):(\d+): ([a-z-]+): ', line)
        if m:
            found.add((m.group(1), int(m.group(2)), m.group(3)))
    return found


def marked(files):
    """(path, line) of every line marked BAD."""
    return {(name, i + 1) for name, text in files.items() for i, line in enumerate(textwrap.dedent(text).split('\n')) if 'BAD' in line}


class ReadmeNumberTests(unittest.TestCase):
    def test_the_low_memory_results_hold_nothing_local(self):
        # Published with the README's panel: no home path, user name, profile name, cookie or PID.
        data = json.loads((REPO / 'docs/evaluation/low-memory/results.json').read_text())
        found = []
        def walk(x, at):
            if isinstance(x, dict):
                for k, v in x.items():
                    if re.fullmatch(r'(?i)pid|.*_pid|profile|cookies?', k):
                        found.append(f'{at}.{k}')
                    walk(v, f'{at}.{k}')
            elif isinstance(x, list):
                for i, v in enumerate(x):
                    walk(v, f'{at}[{i}]')
            elif isinstance(x, str) and re.search(r'/Users/|/home/|CANARY', x):
                found.append(at)
        walk(data, '')
        self.assertEqual(found, [], 'low-memory/results.json holds local details')

    def test_every_panel_is_what_its_data_draws(self):
        sys.path.insert(0, str(REPO / 'assets'))
        import doc_figures
        files, blocks = doc_figures.readme_panels()
        readme = (REPO / 'README.md').read_text()
        for kind, block in blocks.items():
            with self.subTest(panel=kind):
                self.assertTrue(f'<!-- runtime-panel: {kind} -->\n{block}\n<!-- /runtime-panel -->' in readme,
                                f'README.md shows other numbers than the data draws for {kind}: run python3 assets/doc_figures.py')
        for name, source in files.items():
            with self.subTest(svg=name):
                path = REPO / 'assets/docs' / name
                self.assertTrue(path.exists() and path.read_text() == source, f'{name} is stale: run python3 assets/doc_figures.py')

    def test_the_readme_brags_before_it_measures(self):
        # What only Umbra does comes before the hero; the full panels, and every comparison of Umbra with
        # itself, wait in the closed Full benchmarks section that the hero's caption links to.
        readme = (REPO / 'README.md').read_text()
        at = lambda kind: readme.index(f'<!-- runtime-panel: {kind} -->')
        hero = readme[at('hero-benchmark'):readme.index('<!-- /runtime-panel -->', at('hero-benchmark'))]
        closed = readme.index('<details>', readme.index('## Full benchmarks'))
        self.assertLess(at('why-umbra'), at('hero-benchmark'))
        self.assertLess(at('hero-benchmark'), closed)
        for kind in ('competitive-benchmarks', 'low-memory-comparison', 'low-memory-reads'):
            with self.subTest(panel=kind):
                self.assertLess(closed, at(kind), f'{kind} belongs in the closed Full benchmarks section')
        self.assertIn('over the daemon socket', hero)
        self.assertIn('](#full-benchmarks)', hero)


class AssetTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(REPO / 'assets'))
        import build
        self.build = build

    def test_the_artwork_is_what_build_draws(self):
        b = self.build
        drawn = {'logo.svg': b.logo(), 'mark.svg': b.mark_svg(), 'icon.svg': b.icon(), 'banner.svg': b.banner(),
                 'penumbra-header.svg': b.penumbra_header(), 'penumbra-header-dark.svg': b.penumbra_header(dark=True),
                 **{f'AppIcon.icon/Assets/{name}': text for name, text in b.layers().items()}}
        for name, source in drawn.items():
            with self.subTest(asset=name):
                self.assertEqual((REPO / 'assets' / name).read_text(), source, f'{name} is stale: run make icon')
        receipt = json.loads((REPO / 'assets/AppIcon.json').read_text())
        for key, data in [('source', b.icon().encode()), ('smallSource', b.icon(small=True).encode()),
                          ('icns', (REPO / 'assets/AppIcon.icns').read_bytes()),
                          ('layers', json.dumps([b.ICON_JSON, b.layers()], sort_keys=True).encode()),
                          ('car', (REPO / 'assets/Assets.car').read_bytes())]:
            with self.subTest(icon=key):
                self.assertEqual(receipt[key], hashlib.sha256(data).hexdigest(), f'AppIcon {key} is stale: run make icon')

    def test_every_asset_is_drawn_or_used(self):
        """An asset nothing draws and nothing outside assets/ names is a leftover: delete it."""
        tracked = subprocess.run(['git', 'ls-files'], cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
        made = {'logo.svg', 'mark.svg', 'icon.svg', 'banner.svg', 'penumbra-header.svg', 'penumbra-header-dark.svg',
                'social-preview.png', 'AppIcon.icns', 'Assets.car', 'AppIcon.json', 'AppIcon.icon/icon.json',
                *(f'AppIcon.icon/Assets/{name}' for name in self.build.layers())}
        users = ''.join((REPO / t).read_text(errors='ignore') for t in tracked
                        if not t.startswith('assets/') and (REPO / t).is_file() and (REPO / t).stat().st_size < 3_000_000)
        left = [t for t in tracked if t.startswith('assets/') and not t.endswith('.py')
                and t.removeprefix('assets/') not in made and Path(t).name not in users]
        self.assertEqual(left, [])


class DeadReferenceTests(unittest.TestCase):
    """A file that is deleted takes its links with it: a Markdown link, a quoted repo path, or in prose
    an all-caps doc name, to a file that isn't there fails."""

    def test_links_and_paths_to_missing_files(self):
        files = {
            'README.md': '# Umbra\n[guide](docs/guide.md) [gone](docs/gone.md) BAD\n[site](https://example.com) [top](#top)\n',
            'docs/guide.md': '# Guide\n[back](../README.md) [sibling](missing.md) BAD\n',
            'docs/plan.md': 'Read ROADMAP.md first. BAD\nThe README.md and docs/guide.md say how.\nSee docs/gone.md too. BAD\n',
            'Sources/MCP.swift': 'let a = "see docs/guide.md"\nlet b = "see docs/mcp.md"  // BAD\nlet c = "answer.txt"\n',
            'tests/test_x.py': "path = 'docs/fixture-only.md'\n",
            '.gitignore': 'docs/out.json\n',
        }
        repo = Repo(files, allow=['README.md', 'docs/guide.md', 'docs/plan.md'])
        self.addCleanup(repo.close)
        code, out = repo.lint()
        self.assertEqual(code, 1, out)
        self.assertEqual({(n, i) for n, i, r in flags(out) if r == 'dead-reference'}, marked(files), out)

    def test_the_tree_has_none(self):
        run = subprocess.run([sys.executable, str(LINT), '--prose'], capture_output=True, text=True, cwd=REPO)
        self.assertNotIn('dead-reference', run.stdout)


AGENT = 'umbra-' + 'doctor'  # spelled in two, so this file never names the plugin's agents itself


class PluginTests(unittest.TestCase):
    """The Claude Code plugin is gone: umbra doctor and sign-in --save replaced its two agents."""

    def lint(self, files):
        repo = Repo({'README.md': '# Umbra\n', **files}, allow=['README.md'])
        self.addCleanup(repo.close)
        return repo.lint()

    def test_a_plugin_folder_fails_and_names_the_replacement(self):
        for name in ('plugins/x.json', '.claude-plugin/marketplace.json', 'plugins/umbra/.claude-plugin/plugin.json'):
            with self.subTest(name):
                code, out = self.lint({name: '{}\n'})
                self.assertEqual(code, 1, out)
                self.assertEqual(flags(out), {(name, 1, 'plugin')}, out)
                self.assertIn('the plugin was replaced by umbra doctor and sign-in --save; add a doctor finding or a sign-in check instead', out)

    def test_naming_an_agent_fails(self):
        for text in (AGENT, 'umbra-' + 'site-setup', '@agent-' + 'umbra'):
            with self.subTest(text):
                code, out = self.lint({'scripts/x.py': f'# fine\nprint("{text}")\n'})
                self.assertEqual(code, 1, out)
                self.assertEqual(flags(out), {('scripts/x.py', 2, 'plugin')}, out)

    def test_doctor_alone_is_fine(self):
        self.assertEqual(self.lint({'scripts/x.py': 'print("umbra doctor --report")\n'}), (0, ''))


class AllowlistTests(unittest.TestCase):
    def test_a_new_prose_file_fails_and_names_the_replacement(self):
        repo = Repo({'README.md': '# Umbra\n', 'AGENTS.md': 'one line\n', 'docs/new.md': '# New\n'}, allow=['AGENTS.md', 'README.md'])
        try:
            code, out = repo.lint()
            self.assertEqual(code, 1, out)
            self.assertEqual(flags(out), {('docs/new.md', 1, 'prose')}, out)
            self.assertIn('write a check, a type or a test, or one line in AGENTS.md', out)
        finally:
            repo.close()

    def test_untracked_files_and_every_prose_suffix_count(self):
        repo = Repo({'README.md': '# Umbra\n'}, allow=['README.md'])
        try:
            for name in ('notes.txt', 'docs/a.mdx', 'llms.txt', 'x/NOTES.MD'):
                (repo.root / name).parent.mkdir(parents=True, exist_ok=True)
                (repo.root / name).write_text('words\n')
            code, out = repo.lint()
            self.assertEqual(code, 1, out)
            self.assertEqual({f[0] for f in flags(out)}, {'notes.txt', 'docs/a.mdx', 'llms.txt', 'x/NOTES.MD'}, out)
        finally:
            repo.close()

    def test_goldens_and_tool_config_are_not_prose(self):
        repo = Repo({'README.md': '# Umbra\n', 'tests/golden/help.txt': 'usage\n', 'tests/golden/sub/x.md': 'x\n',
                     'scripts/deps.txt': 'A:\n', 'scripts/lint-baseline.txt': '', 'scripts/format-baseline.txt': '',
                     'bench/external/requirements.txt': 'playwright\n'}, allow=['README.md'])
        try:
            self.assertEqual(repo.lint(), (0, ''))
        finally:
            repo.close()

    def test_the_allowlist_only_shrinks(self):
        repo = Repo({'README.md': '# Umbra\n', 'AGENTS.md': 'x\n'}, allow=['AGENTS.md', 'README.md', 'docs/gone.md'])
        try:
            code, out = repo.lint()
            self.assertEqual(code, 1, out)
            self.assertIn('scripts/prose-allow.txt: docs/gone.md no longer exists; delete its line', out)
            self.assertEqual(repo.lint('--update-baseline'), (0, ''))
            self.assertEqual(repo.allow.read_text(), 'AGENTS.md\nREADME.md\n')
            (repo.root / 'NEW.md').write_text('x\n')
            self.assertEqual(repo.lint('--update-baseline')[0], 1, 'an update must never add a prose file')
            self.assertNotIn('NEW.md', repo.allow.read_text())
        finally:
            repo.close()

    def test_the_tree_passes(self):
        run = subprocess.run([sys.executable, str(LINT), '--prose'], capture_output=True, text=True)
        self.assertEqual((run.returncode, run.stdout), (0, ''))


class CommentTests(unittest.TestCase):
    def lint(self, files):
        repo = Repo(files)
        try:
            code, out = repo.lint()
            return code, flags(out), out
        finally:
            repo.close()

    def test_euphemisms_for_a_workaround(self):
        words = ('a stopgap', 'a stop-gap', 'an interim fix', 'a band-aid', 'a bandaid', 'a quick fix', 'a kludge',
                 'for the time being')
        files = {'scripts/e.py': ''.join(f'# {w}  BAD\n' for w in words) + '# the interval is short\n',
                 'tests/f.py': '"""the module docstring says a stopgap.  BAD"""\n'}
        code, found, out = self.lint(files)
        self.assertEqual({(f, l) for f, l, r in found if r == 'stale-comment'}, marked(files), out)

    def test_words_that_explain_a_workaround(self):
        files = {'Sources/A.swift': '''
            // TODO: retry later  BAD
            let a = 1  // a hack until the API settles  BAD
            /* fine for now  BAD */
            // Workaround for the cache  BAD
            // IMPORTANT: do not remove  BAD
            let s = "TODO for now hack"
            let t = 2  // the queue is empty here
            ''',
                 'scripts/b.py': '''
            # FIXME: flaky  BAD
            x = 'FIXME temporary'
            def f():
                """Temporary until the server answers.  BAD"""
            ''',
                 'tests/c.sh': '''
            # XXX this is too risky  BAD
            echo 'XXX'
            '''}
        code, found, out = self.lint(files)
        self.assertEqual(code, 1, out)
        self.assertEqual({(f, l) for f, l, r in found if r == 'stale-comment'}, marked(files), out)
        self.assertIn('fix the cause, or reshape the code so the comment is unnecessary; keep-list in scripts/lint.py', out)

    def test_references_to_docs(self):
        files = {'Sources/A.swift': '''
            // The capture of docs/compile/SPEC.md  BAD
            // see docs/ for more  BAD
            /// Per AGENTS.md rule 6.  BAD
            let path = "docs/a.md"
            // the skill ships in the bundle
            ''',
                 'bench/b.py': '''
            # ROADMAP.md's speed targets  BAD
            y = 'README.md'
            '''}
        code, found, out = self.lint(files)
        self.assertEqual({(f, l) for f, l, r in found if r == 'doc-reference'}, marked(files), out)

    @unittest.skipUnless(shutil.which('xcrun'), 'needs xcrun swiftc')
    def test_commented_out_code(self):
        swift = '''\
            // let x = engine.tabs.first(where: { $0.name == name })
            // tab.run(script, in: umbraWorld) { _ in }
            // the queue (a list of waiters) is empty when this runs
            // y is flipped: y = viewHeight - cssY
            // e.g. open(url)
            // Returns (ok, value) when it settles
            /// Returns the tab named `name`, or nil.
            let z = 1  // let w = 2
            '''
        python = '''\
            # print(result.stdout)
            # self.assertEqual(code, 0)
            # a list (of rows) keyed by id
            # metric -> p50 limit in ms
            z = 1
            '''
        code, found, out = self.lint({'Sources/A.swift': swift, 'tests/t.py': python})
        self.assertEqual({(f, l) for f, l, r in found if r == 'commented-code'},
                         {('Sources/A.swift', 1), ('Sources/A.swift', 2), ('tests/t.py', 1), ('tests/t.py', 2)}, out)

    @unittest.skipUnless(shutil.which('xcrun'), 'needs xcrun swiftc')
    def test_one_comment_never_hides_another(self):
        swift = '''\
            // Sources/*.swift minus main.swift by tests/test_units.py; SEED (a number) picks the inputs
            // "texts PID" prints {"trusted": …, "items": [[role, text], …]}: the
            // A form's PIN is a credential; a query's pin (?pin=true) is a page option.
            // name → (credential, secret, otp) where they differ.
            // let a = f(1)
            // the queue (a list) is empty
            '''
        code, found, out = self.lint({'Sources/A.swift': swift})
        self.assertEqual({(f, l) for f, l, r in found if r == 'commented-code'}, {('Sources/A.swift', 5)}, out)

    def test_suppressions_need_a_reason(self):
        files = {'Sources/A.swift': '''
            let BAD = tab.run(s, in: .page) { _ in }  // lint:allow page-world
            tab.run(s, in: .page) { _ in }  // lint:allow page-world the user's own eval
            ''',
                 'tests/t.py': '''
            import os, BAD  # noqa: F401
            import sys  # noqa: E402 site.py runs in its own process
            BAD = 1  # type: ignore
            '''}
        code, found, out = self.lint(files)
        self.assertEqual({(f, l) for f, l, r in found if r == 'suppression'}, marked(files), out)

    def test_the_comment_baseline_only_shrinks(self):
        repo = Repo({'Sources/A.swift': '// TODO: one\nlet a = 1\n'})
        try:
            self.assertEqual(repo.lint()[0], 1)
            self.assertEqual(repo.lint('--update-baseline'), (0, ''))
            self.assertIn('Sources/A.swift\tstale-comment\t// TODO: one', repo.baseline.read_text())
            (repo.root / 'Sources/A.swift').write_text('\n\nlet a = 1  // TODO: one\n')
            self.assertEqual(repo.lint(), (0, ''), 'a moved comment keeps its baseline entry')
            (repo.root / 'Sources/A.swift').write_text('let a = 1\n// TODO: one\n// TODO: two\n')
            code, out = repo.lint()
            self.assertEqual((code, flags(out)), (1, {('Sources/A.swift', 3, 'stale-comment')}), out)
            (repo.root / 'Sources/A.swift').write_text('let a = 1\n')
            code, out = repo.lint()
            self.assertEqual(code, 1)
            self.assertIn('no longer occurs', out)
        finally:
            repo.close()


if __name__ == '__main__':
    unittest.main()
