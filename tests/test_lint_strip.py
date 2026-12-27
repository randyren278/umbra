#!/usr/bin/env python3
"""Direct tests for scripts/lint.py's strip(), closing(), line_of() and literals()."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('lint', ROOT / 'scripts/lint.py')
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)


class LintStripTests(unittest.TestCase):
    def stripped(self, src, expected, spans=None):
        """strip(src) must equal expected exactly, keep the length and the newline positions."""
        out = lint.strip(src, spans)
        self.assertEqual(out, expected)
        self.assertEqual(len(out), len(src))
        self.assertEqual([i for i, c in enumerate(src) if c == '\n'],
                         [i for i, c in enumerate(out) if c == '\n'])
        return out

    def test_plain_code_unchanged(self):
        self.stripped('let x = 1 + 2\n', 'let x = 1 + 2\n')

    def test_line_comment_blanked_to_newline_span_recorded(self):
        src = 'let x = 1 // two\nlet y = 2\n'
        spans = []
        self.stripped(src, 'let x = 1       \nlet y = 2\n', spans)
        self.assertEqual(spans, [(10, 16)])

    def test_block_comment_blank_across_lines_keeps_newlines_span_recorded(self):
        src = '/* a\nb */ code\n'
        spans = []
        self.stripped(src, '    \n     code\n', spans)
        self.assertEqual(spans, [(0, 9)])

    def test_nested_block_comment_ends_at_the_first_close(self):
        src = '/* a /* b */ c */'
        spans = []
        self.stripped(src, '             c */', spans)
        self.assertEqual(spans, [(0, 12)])

    def test_string_contents_blank_quotes_kept_inner_slashes_are_not_comments(self):
        src = 'let s = "a // b"\n'
        spans = []
        self.stripped(src, 'let s = "      "\n', spans)
        self.assertEqual(spans, [])

    def test_escaped_quote_does_not_end_the_string(self):
        src = 'let s = "a\\"b"\n'
        spans = []
        self.stripped(src, 'let s = "    "\n', spans)
        self.assertEqual(spans, [])

    def test_interpolation_keeps_the_code_and_blanks_the_string_parts(self):
        src = 'let s = "x \\(f(1)) y"\n'
        spans = []
        self.stripped(src, 'let s = "    f(1)   "\n', spans)
        self.assertEqual(spans, [])

    def test_multiline_triple_string_is_blank_across_its_lines(self):
        src = 'let s = """\nabc\ndef"""\n'
        spans = []
        self.stripped(src, 'let s = """\n   \n   """\n', spans)
        self.assertEqual(spans, [])

    def test_raw_string_contents_blank_delimiters_kept(self):
        src = 'let r = #"a"#\n'
        spans = []
        self.stripped(src, 'let r = #" "#\n', spans)
        self.assertEqual(spans, [])
        self.stripped('let r = #"a"b"#\n', 'let r = #"   "#\n')  # a quote inside is content

    def test_regex_literal_contents_blank_delimiters_kept(self):
        self.stripped('let r = #/a b/#\n', 'let r = #/   /#\n')
        self.stripped('let r = #/a\\(b/#\n', 'let r = #/    /#\n')  # raw: \( starts nothing

    def test_a_string_left_open_ends_at_its_line(self):
        self.stripped('let s = "abc\nlet t = 1\n', 'let s = "   \nlet t = 1\n')
        self.stripped('let s = "abc', 'let s = "   ')  # open at the end of the source

    def test_nested_parens_inside_interpolation_stay_code(self):
        self.stripped('f("a\\(g("b"))c")\n', 'f("   g(" ")  ")\n')

    def test_closing_finds_the_matching_bracket(self):
        self.assertEqual(lint.closing('f({ { } })', 2, '{'), 8)
        self.assertEqual(lint.closing('f((a)(b))', 1, '('), 8)
        self.assertEqual(lint.closing('{ {', 0, '{'), 3)  # unclosed: the end of the code

    def test_line_of(self):
        self.assertEqual(lint.line_of('a\nb\nc', 0), 1)
        self.assertEqual(lint.line_of('a\nb\nc', 1), 1)  # the newline itself is still line 1
        self.assertEqual(lint.line_of('a\nb\nc', 2), 2)
        self.assertEqual(lint.line_of('a\nb\nc', 4), 3)

    def test_literals_gives_each_string_outside_comments(self):
        raw = 'let a = "xy" // "no"\nlet b = "p q"\n'
        self.assertEqual(list(lint.literals(raw, lint.strip(raw))), [(9, 'xy'), (30, 'p q')])
    def test_a_raw_string_has_no_interpolation(self):
        self.stripped('let r = #"\\(x)"#\n', 'let r = #"    "#\n')

if __name__ == '__main__':
    unittest.main()