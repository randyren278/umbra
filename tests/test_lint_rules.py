"""Direct tests for scripts/lint.py's rules_for(): which findings each comment gets."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('lint', ROOT / 'scripts/lint.py')
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)


class LintRulesTests(unittest.TestCase):
    def test_stale_words(self):
        for word in ('TODO', 'FIXME', 'XXX', 'IMPORTANT'):
            self.assertEqual(list(lint.rules_for(word, False, False, 'py')), ['stale-comment'], word)
        self.assertEqual(list(lint.rules_for('TODOS', False, False, 'py')), [])
        self.assertEqual(list(lint.rules_for('XXXL', False, False, 'py')), [])
        self.assertEqual(list(lint.rules_for('todo', False, False, 'py')), [])

    def test_excuse_words(self):
        words = ('workaround', 'for now', 'Temporary', 'hacky', "don't remove", 'stop-gap',
                 'stopgap', 'band-aid', 'kludge', 'for the time being', 'interim')
        for word in words:
            self.assertEqual(list(lint.rules_for(word, False, False, 'py')), ['stale-comment'], word)
        self.assertEqual(list(lint.rules_for('hackathon', False, False, 'py')), [])

    def test_doc_reference(self):
        self.assertEqual(list(lint.rules_for('see docs/x', False, False, 'py')), ['doc-reference'])
        self.assertEqual(list(lint.rules_for('README.md', False, False, 'py')), ['doc-reference'])
        self.assertEqual(list(lint.rules_for('md', False, False, 'py')), [])
        self.assertEqual(list(lint.rules_for('See DOCS/x', False, False, 'py')), ['doc-reference'])
        self.assertEqual(list(lint.rules_for('NOTES.MD', False, False, 'py')), ['doc-reference'])
        self.assertEqual(list(lint.rules_for('TODO: see docs/x', False, False, 'py')),
                         ['stale-comment', 'doc-reference'])

    def test_doc_comment_stops(self):
        self.assertEqual(list(lint.rules_for('TODO note lint:allow some-rule', False, True, 'py')),
                         ['stale-comment'])

    def test_commented_code(self):
        self.assertEqual(list(lint.rules_for('# x = f(1)', True, False, 'py')), ['commented-code'])
        self.assertEqual(list(lint.rules_for('# f(a, b)', True, False, 'py')), ['commented-code'])
        self.assertEqual(list(lint.rules_for('# just words here', True, False, 'py')), [])
        self.assertEqual(list(lint.rules_for('# a ( b', True, False, 'py')), [])
        self.assertEqual(list(lint.rules_for('# noqa: E501', True, False, 'py')), ['suppression'])
        self.assertEqual(list(lint.rules_for('# type: ignore', True, False, 'py')), ['suppression'])
        self.assertEqual(list(lint.rules_for('# type: int = 1', True, False, 'py')), [])  # parses, but a type comment
        self.assertEqual(list(lint.rules_for('# noqa = f(1)', True, False, 'py')), [])
        self.assertEqual(list(lint.rules_for('# hello', True, False, 'py')), [])  # parses as a name: no ( or =, not code
        self.assertEqual(list(lint.rules_for('# x = f(1)', False, False, 'py')), [])
        self.assertEqual(list(lint.rules_for('# x = f(1)', True, False, 'swift')), [])
        self.assertEqual(list(lint.rules_for('# x = f(1)', True, False, 'other')), [])
        self.assertEqual(list(lint.rules_for('## y = 2', True, False, 'py')), ['commented-code'])

    def test_suppression(self):
        words = ('lint:allow some-rule', 'noqa', 'noqa: E501', 'type: ignore', 'type: ignore[attr]',
                 'swiftlint:disable:next force_cast', 'swift-format-ignore', 'eslint-disable-next-line')
        for word in words:
            self.assertEqual(list(lint.rules_for(word, False, False, 'py')), ['suppression'], word)
        self.assertEqual(list(lint.rules_for('noqa because x', False, False, 'py')), [])
        self.assertEqual(list(lint.rules_for('lint:allow some-rule because x', False, False, 'py')), [])

if __name__ == '__main__':
    unittest.main()
