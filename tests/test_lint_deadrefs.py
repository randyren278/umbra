#!/usr/bin/env python3
"""dead_references over small fixture trees: a deleted file must take its references with it."""
import importlib.util, tempfile, unittest
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('lint', ROOT / 'scripts/lint.py')
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)


class LintDeadRefsTests(unittest.TestCase):
    @contextmanager
    def tree(self, files):
        """files maps repo-relative names to text or bytes; yields (root, sorted names)."""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name, body in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body) if isinstance(body, bytes) else path.write_text(body)
            yield root, sorted(files)

    def test_markdown_link_to_a_missing_file_names_its_line(self):
        with self.tree({'README.md': 'Umbra\n\nSee [gone](docs/gone.md).\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)), [('README.md', 3, 'docs/gone.md')])

    def test_markdown_link_to_an_existing_file_finds_nothing(self):
        with self.tree({'README.md': 'See [here](docs/here.md).\n', 'docs/here.md': 'Here\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)), [])

    def test_a_link_resolves_against_the_markdown_files_own_folder(self):
        with self.tree({'docs/a.md': '[sibling](b.md)\n[gone](c.md)\n', 'docs/b.md': 'B\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)), [('docs/a.md', 2, 'c.md')])

    def test_a_link_checks_only_the_file_before_its_anchor_or_query(self):
        with self.tree({'README.md': '[x](x.md#part)\n[y](y.md?z)\n', 'x.md': 'X\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)), [('README.md', 2, 'y.md')])

    def test_url_links_are_skipped(self):
        with self.tree({'README.md': '[a](http://e.com/a.md)\n[b](https://e.com/b.md)\n[c](mailto:me@e.com)\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)), [])

    def test_absolute_home_and_variable_paths_are_skipped(self):
        with self.tree({'README.md': '[d](/abs.md)\n[e](~/x.md)\n[f]($VAR/x.md)\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)), [])

    def test_a_quoted_repo_path_in_shipped_code_is_checked(self):
        with self.tree({'docs/here.md': 'Here\n',
                        'app/main.py': "P = 'docs/here.md'\nQ = 'docs/gone.md'\n",
                        'Sources/Engine.swift': 'let p = "docs/also-gone.md"\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)),
                             [('Sources/Engine.swift', 1, 'docs/also-gone.md'), ('app/main.py', 2, 'docs/gone.md')])

    def test_only_a_known_top_folder_and_a_read_extension_make_a_quoted_path_count(self):
        with self.tree({'docs/here.md': 'Here\n',
                        'app/main.py': "A = 'docs/notes.txt'\nB = 'docs/diagram.svg'\nC = 'docs/palette.json'\n"
                                       "D = 'docs/icon.png'\nE = 'docs/data.sh'\nF = 'scripts/gone.md'\n"}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)),
                             [('app/main.py', 1, 'docs/notes.txt'), ('app/main.py', 2, 'docs/diagram.svg'),
                              ('app/main.py', 3, 'docs/palette.json'), ('app/main.py', 4, 'docs/icon.png')])

    def test_an_all_caps_doc_name_in_prose_counts_only_when_no_file_has_it(self):
        with self.tree({'README.md': 'See GUIDE.md for the setup.\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)), [('README.md', 1, 'GUIDE.md')])
        with self.tree({'README.md': 'See GUIDE.md for the setup.\n', 'GUIDE.md': 'Guide\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)), [])
        with self.tree({'README.md': 'See GUIDE.md for the setup.\n', 'docs/GUIDE.md': 'Guide\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)), [])
        with self.tree({'README.md': 'See GUIDE.md.\n', 'app/main.py': 'P = "See GUIDE.md."\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)), [('README.md', 1, 'GUIDE.md')])

    def test_tests_gitignore_and_json_files_are_skipped_but_markdown_is_not(self):
        with self.tree({'docs/here.md': 'Here\n',
                        'tests/x.py': "P = 'docs/gone.md'\n",
                        '.gitignore': 'docs/gone.md\n',
                        'a.json': '{"k": "docs/gone.md"}\n',
                        'a.jsonl': '{"k": "docs/gone.md"}\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)), [])
        with self.tree({'docs/here.md': 'Here\n', 'tests/README.md': 'See docs/gone.md.\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)), [('tests/README.md', 1, 'docs/gone.md')])

    def test_a_file_that_is_not_utf8_is_skipped_without_an_error(self):
        with self.tree({'notes.md': b'\xff\xfe', 'README.md': 'See [gone](docs/gone.md).\n'}) as (root, names):
            self.assertEqual(list(lint.dead_references(root, names)), [('README.md', 1, 'docs/gone.md')])


if __name__ == '__main__':
    unittest.main()