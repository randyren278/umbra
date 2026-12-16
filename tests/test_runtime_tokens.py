#!/usr/bin/env python3
"""Tests for bench/runtime.py token_counts()."""
import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'bench'))


def _load_runtime():
    spec = importlib.util.spec_from_file_location('runtime', ROOT / 'bench' / 'runtime.py')
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    return runtime


class FakeTokenizer:
    name = 'fake'

    def __init__(self):
        self.seen = []

    def encode(self, s):
        self.seen.append(s)
        return list(s)


class RuntimeTokensTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = _load_runtime()

    def setUp(self):
        self.runtime.TOKENIZER = FakeTokenizer()
        self.runtime.TOKENIZER_VERSION = '0.0'
        self.addCleanup(setattr, self.runtime, 'TOKENIZER', None)
        self.addCleanup(setattr, self.runtime, 'TOKENIZER_VERSION', None)

    def test_tokenizer_none_returns_none(self):
        self.runtime.TOKENIZER = None
        self.assertIsNone(self.runtime.token_counts({'text': 'x'}, {'text': 'y'}))

    def test_exact_counts(self):
        full = {'text': 'abcdef'}
        delta = {'text': 'abc'}
        counts = self.runtime.token_counts(full, delta)
        tokenizer = self.runtime.TOKENIZER
        self.assertEqual(
            tokenizer.seen,
            ['{"text":"abcdef"}', '{"text":"abc"}', 'abcdef', 'abc'],
        )
        self.assertEqual(counts['encoding'], 'fake')
        self.assertEqual(counts['tiktokenVersion'], '0.0')
        self.assertEqual(counts['fullPayload'], len(json.dumps(full, sort_keys=True, separators=(',', ':'))))
        self.assertEqual(counts['deltaPayload'], len(json.dumps(delta, sort_keys=True, separators=(',', ':'))))
        self.assertEqual(counts['fullPayload'], 17)
        self.assertEqual(counts['deltaPayload'], 14)
        self.assertEqual(counts['fullText'], len(full['text']))
        self.assertEqual(counts['deltaText'], len(delta['text']))
        self.assertEqual(counts['fullText'], 6)
        self.assertEqual(counts['deltaText'], 3)

    def test_payload_and_text_reductions(self):
        full = {'text': 'abcdef'}
        delta = {'text': 'abc'}
        counts = self.runtime.token_counts(full, delta)
        self.assertAlmostEqual(counts['payloadReduction'], 1 - 14 / 17)
        self.assertAlmostEqual(counts['textReduction'], 1 - 3 / 6)

    def test_fifty_percent_payload_gate(self):
        # payload length for {'text': t} is 11 + len(t) under compact JSON.
        scenarios = [
            ('exactly half passes', 21, 5, True),
            ('one token more fails', 21, 6, False),
            ('larger than full is negative and fails', 5, 21, False),
        ]
        for label, full_len, delta_len, expected in scenarios:
            with self.subTest(label):
                full = {'text': 'a' * full_len}
                delta = {'text': 'a' * delta_len}
                counts = self.runtime.token_counts(full, delta)
                if delta_len > full_len:
                    self.assertLess(counts['payloadReduction'], 0)
                self.assertEqual(counts['fiftyPercentPayloadGate'], expected)

    def test_scope_note_present(self):
        counts = self.runtime.token_counts({'text': 'abcdef'}, {'text': 'abc'})
        self.assertIn('scope', counts)
        self.assertIsInstance(counts['scope'], str)
        self.assertTrue(counts['scope'].startswith('Actual counts of canonical compact JSON'))

    def test_payload_is_counted_with_sorted_keys_and_no_spaces(self):
        self.runtime.token_counts({'text': 'ab', 'id': 1}, {'text': 'a', 'id': 1})
        self.assertEqual(self.runtime.TOKENIZER.seen[:2], ['{"id":1,"text":"ab"}', '{"id":1,"text":"a"}'])

if __name__ == '__main__':
    unittest.main()