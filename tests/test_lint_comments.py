"""Direct tests for scripts/lint.py's comments_in() and line_comments(), which every comment rule reads."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('lint', ROOT / 'scripts/lint.py')
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)


class LintCommentsTests(unittest.TestCase):
    def test_swift_line_comments(self):
        src = '// a\nlet x = 1 // b\n/// doc\n'
        self.assertEqual(list(lint.comments_in('x.swift', src)), [
            (1, '// a', (True, False, 'swift')),
            (2, '// b', (False, False, 'swift')),
            (3, '/// doc', (False, True, 'swift')),
        ])

    def test_swift_block_comment(self):
        src = '/* one\ntwo */\nlet s = "// no"\n'
        self.assertEqual(list(lint.comments_in('x.swift', src)), [
            (1, '/* one', (False, False, 'swift')),
            (2, 'two */', (False, False, 'swift')),
        ])

    def test_python_comments(self):
        src = '"""mod\nlines"""\n# a\nx = 1  # b\ndef f():\n    """doc"""\n    return 1\ns = "# str"\n'
        self.assertEqual(list(lint.comments_in('a.py', src)), [
            (3, '# a', (True, False, 'py')),
            (4, '# b', (False, False, 'py')),
            (1, 'mod', (False, True, 'py')),
            (2, 'lines', (False, True, 'py')),
            (6, 'doc', (False, True, 'py')),
        ])

    def test_line_comments_hash(self):
        self.assertEqual(list(lint.line_comments('  # whole', '#')), ['# whole'])
        self.assertEqual(list(lint.line_comments('#!bang', '#')), [])
        self.assertEqual(list(lint.line_comments('x = 1  # x', '#')), ['# x'])
        self.assertEqual(list(lint.line_comments("x = '# y'", '#')), [])
        self.assertEqual(list(lint.line_comments("x = ' # y'", '#')), [])  # a space-mark inside an open quote
        self.assertEqual(list(lint.line_comments('x = " # y" # z', '#')), ['# z'])  # quotes closed again
        self.assertEqual(list(lint.line_comments('x = 1  # b  # c', '#')), ['# b  # c'])

    def test_line_comments_slash(self):
        self.assertEqual(list(lint.line_comments('  // whole', '//')), ['// whole'])
        self.assertEqual(list(lint.line_comments('#!bang', '//')), [])
        self.assertEqual(list(lint.line_comments('x = 1 // x', '//')), ['// x'])
        self.assertEqual(list(lint.line_comments("x = '// y'", '//')), [])
        self.assertEqual(list(lint.line_comments('x = " // y"', '//')), [])
        self.assertEqual(list(lint.line_comments('x = 1 // b // c', '//')), ['// b // c'])

    def test_other_files(self):
        self.assertEqual(list(lint.comments_in('a.sh', '# a\nx=1 # b\n')), [
            (1, '# a', (True, False, 'other')),
            (2, '# b', (False, False, 'other')),
        ])
        src = '// a\nx = 1 // b\n'
        for name in ('a.js', 'a.mjs', 'a.ts'):
            self.assertEqual(list(lint.comments_in(name, src)), [
                (1, '// a', (True, False, 'other')),
                (2, '// b', (False, False, 'other')),
            ])

    def test_python_class_docstring(self):
        self.assertEqual(list(lint.comments_in('a.py', 'class C:\n    """one\n    two"""\n')), [
            (2, 'one', (False, True, 'py')),
            (3, 'two', (False, True, 'py')),
        ])

    def test_suffix_is_case_insensitive(self):
        self.assertEqual(list(lint.comments_in('X.SWIFT', '// a\n')), [(1, '// a', (True, False, 'swift'))])
        self.assertEqual(list(lint.comments_in('A.PY', '# a\n')), [(1, '# a', (True, False, 'py'))])


if __name__ == '__main__':
    unittest.main()