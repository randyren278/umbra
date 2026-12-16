"""Offline tests for bench/observation_tokens.py: canonical JSON counting, native text, result parsing and semantics checks."""
import importlib.util
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

_PATH = Path(__file__).resolve().parent.parent / 'bench/observation_tokens.py'
_spec = importlib.util.spec_from_file_location('observation_tokens', _PATH)
obs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(obs)

BASE_TEXT = 'Sign in\nWelcome back\ninput value="user@example.com" [checked] panel [ref=e5]'
BASE_EXPECTED = {'visible': ['Sign in', 'Welcome back'], 'entry': 'user@example.com',
                 'checked': True, 'expanded': False}


class CharacterEncoding:
    """A fake tokenizer: one token per character, recording what it was asked to encode."""

    def __init__(self):
        self.seen = []

    def encode(self, s):
        self.seen.append(s)
        return list(s)


class ObservationTokensTests(unittest.TestCase):
    def test_count_is_canonical_json(self):
        enc = CharacterEncoding()
        self.assertEqual(obs.count(enc, {'b': 1, 'a': [1, 2]}), {'tokens': 17, 'bytes': 17})
        self.assertEqual(enc.seen, ['{"a":[1,2],"b":1}'])

    def test_count_bytes_are_utf8(self):
        enc = CharacterEncoding()
        result = obs.count(enc, {'k': 'é'})
        # json escapes the non-ASCII character as \u00e9: six ASCII bytes stand in
        # for one character, so the JSON carries more bytes than the character it
        # came from, and the byte count is the UTF-8 length of that JSON.
        self.assertEqual(result, {'tokens': 14, 'bytes': 14})
        self.assertEqual(enc.seen, ['{"k":"\\u00e9"}'])
        self.assertGreater(result['bytes'], len('é'))
        self.assertEqual(result['bytes'], len(enc.seen[-1].encode('utf-8')))

    def test_native_text_joins_only_text_parts_in_order(self):
        result = {'content': [
            {'type': 'text', 'text': 'first'},
            {'type': 'image', 'data': 'iVBORw0KGgo='},
            {'type': 'text', 'text': 'second'},
            {'type': 'image', 'data': 'other'},
            {'type': 'resource', 'text': 'not a text part'},  # carries text, but isn't type text
        ]}
        self.assertEqual(obs.native_text(result), 'first\nsecond')

    def test_native_text_without_text_parts_is_empty(self):
        self.assertEqual(obs.native_text({'content': []}), '')
        self.assertEqual(obs.native_text({'content': [{'type': 'image', 'data': 'x'}]}), '')

    def test_evaluated_parses_json_between_result_markers_across_lines(self):
        result = {'content': [
            {'type': 'text', 'text': 'page log\n### Result\n{"visible": ["hi"],\n "ok": true}\n### trailing'},
        ]}
        self.assertEqual(obs.evaluated(result), {'visible': ['hi'], 'ok': True})
        later = {'content': [{'type': 'text', 'text': '### Result\n{"a": 1}\n### Ran Playwright code\nawait x\n### Page'}]}
        self.assertEqual(obs.evaluated(later), {'a': 1})  # up to the next heading, not the last

    def test_evaluated_without_result_section_raises(self):
        with self.assertRaises(RuntimeError) as caught:
            obs.evaluated({'content': [{'type': 'text', 'text': 'nothing evaluated here'}]})
        self.assertEqual(str(caught.exception), 'missing Playwright evaluation result: nothing evaluated here')

    def test_evaluated_error_message_truncates_to_600_chars(self):
        text = 'x' * 700
        with self.assertRaises(RuntimeError) as caught:
            obs.evaluated({'content': [{'type': 'text', 'text': text}]})
        self.assertEqual(str(caught.exception), 'missing Playwright evaluation result: ' + 'x' * 600)

    def test_check_semantics_full_match_returns_nothing_missing(self):
        self.assertEqual(obs.check_semantics(BASE_TEXT, BASE_EXPECTED), [])

    def test_check_semantics_visible_string_absent(self):
        expected = dict(BASE_EXPECTED, visible=['Sign in', 'Farewell'])
        self.assertEqual(obs.check_semantics(BASE_TEXT, expected), ['Farewell'])

    def test_check_semantics_whitespace_differences_do_not_count(self):
        expected = dict(BASE_EXPECTED, visible=['Sign   in', 'Welcome\tback'])
        self.assertEqual(obs.check_semantics(BASE_TEXT, expected), [])

    def test_check_semantics_entry_absent(self):
        expected = dict(BASE_EXPECTED, entry='someone@example.com')
        self.assertEqual(obs.check_semantics(BASE_TEXT, expected), ['current textbox value'])

    def test_check_semantics_empty_entry_needs_nothing(self):
        expected = dict(BASE_EXPECTED, entry='')
        text = 'Sign in\nWelcome back [checked] panel [ref=e5]'
        self.assertEqual(obs.check_semantics(text, expected), [])

    def test_check_semantics_checked_true_without_marker(self):
        text = BASE_TEXT.replace(' [checked]', '')
        self.assertEqual(obs.check_semantics(text, BASE_EXPECTED), ['checkbox state'])

    def test_check_semantics_checked_false_with_marker(self):
        expected = dict(BASE_EXPECTED, checked=False)
        self.assertEqual(obs.check_semantics(BASE_TEXT, expected), ['checkbox state'])

    def test_check_semantics_expanded_true_without_marker(self):
        expected = dict(BASE_EXPECTED, expanded=True)
        self.assertEqual(obs.check_semantics(BASE_TEXT, expected), ['menu expanded state'])

    def test_check_semantics_expanded_false_with_marker(self):
        text = BASE_TEXT + ' [expanded]'
        self.assertEqual(obs.check_semantics(text, BASE_EXPECTED), ['menu expanded state'])

    def test_check_semantics_without_refs(self):
        text = BASE_TEXT.replace(' [ref=e5]', ' preferences, see reference')
        self.assertEqual(obs.check_semantics(text, BASE_EXPECTED), ['actionable refs'])  # the word alone isn't a ref

    def test_check_semantics_reports_everything_missing_in_order(self):
        expected = {'visible': ['Sign in', 'Farewell'], 'entry': 'user@example.com',
                    'checked': True, 'expanded': True}
        self.assertEqual(obs.check_semantics('Sign in', expected),
                         ['Farewell', 'current textbox value', 'checkbox state',
                          'menu expanded state', 'actionable refs'])


if __name__ == '__main__':
    unittest.main()