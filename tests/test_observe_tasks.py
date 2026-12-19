#!/usr/bin/env python3
"""Direct tests for the observation parsers and the results table in bench/observe_tasks.py."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location('observe_tasks', ROOT / 'bench' / 'observe_tasks.py')
ot = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ot)


class ObserveTasksTests(unittest.TestCase):
    def test_line(self):
        button = ot.Line('  - button "Save" [ref=e3]')
        self.assertEqual(button.ref, 'e3')
        self.assertEqual(button.name, 'Save')
        self.assertEqual(button.role, 'button')
        text = ot.Line('  - text: Total due')
        self.assertIsNone(text.ref)
        self.assertEqual(text.name, 'Total due')
        self.assertEqual(text.role, 'text')
        bare = ot.Line('  - button [ref=e3]')
        self.assertEqual(bare.name, '')
        dashed = ot.Line('  - menu-item "Open" [ref=e9]')
        self.assertEqual(dashed.role, 'menu-item')
        self.assertIsNone(ot.Line('  - button "X" [ref=e3 extra]').ref)

    def test_refs(self):
        text = (
            '  - button "Save" [ref=e1]\n'
            '  - text: Total due\n'
            '  - button "save draft" [ref=e2]\n'
            '  - menu-item "Save for later" [ref=e3]\n'
        )
        found = ot.refs(text, 'save')
        self.assertEqual([line.ref for line in found], ['e1', 'e2', 'e3'])
        self.assertEqual(ot.refs(text, 'total'), [])
        buttons = ot.refs(text, '.', role='button')
        self.assertEqual([line.ref for line in buttons], ['e1', 'e2'])

    def test_in_row(self):
        text = (
            '- row "Alice" [ref=e1]\n'
            '  - button "Edit" [ref=e2]\n'
            '- row "Bob" [ref=e3]\n'
            '  - button "Edit" [ref=e4]\n'
            '- row "Carol" [ref=e5]\n'
            '  - button "Edit" [ref=e6]\n'
        )
        others = r'- row "'
        bob = ot.in_row(text, r'- row "Bob"', others, 'Edit')
        self.assertEqual(bob.ref, 'e4')
        carol = ot.in_row(text, r'- row "Carol"', others, 'Edit')
        self.assertEqual(carol.ref, 'e6')
        with self.assertRaises(ot.Stuck) as raised:
            ot.in_row(text, r'- row "Dave"', others, 'Edit')
        self.assertEqual(str(raised.exception), 'row \'- row "Dave"\' not in the observation')
        no_match = (
            '- row "Alice" [ref=e1]\n'
            '  - button [ref=e2]\n'
            '  - button "Edit" [ref=e3]\n'
            '- row "Bob" [ref=e4]\n'
            '  - button "Edit" [ref=e5]\n'
        )
        with self.assertRaises(ot.Stuck) as raised:
            ot.in_row(no_match, r'- row "Alice"', others, 'Save')
        self.assertEqual(str(raised.exception),
                         'no control matching /Save/ in row \'- row "Alice"\': 3 controls, 1 without a name')

    def test_one(self):
        text = (
            '  - button "Save" [ref=e1]\n'
            '  - button "Save draft" [ref=e2]\n'
        )
        self.assertEqual(ot.one(text, 'save').ref, 'e1')
        with self.assertRaises(ot.Stuck) as raised:
            ot.one(text, 'delete')
        self.assertEqual(str(raised.exception), 'nothing matching /delete/ with a ref in the observation')
        text_line = '  - text: Pay now\n'
        ot.TEXT_FALLBACK = True
        try:
            got = ot.one(text_line, 'pay')
            self.assertEqual(got.ref, 'text=Pay now')
            self.assertEqual(got.name, 'Pay now')
            self.assertEqual(got.role, 'text')
        finally:
            ot.TEXT_FALLBACK = False
        with self.assertRaises(ot.Stuck):
            ot.one(text_line, 'pay')

    def test_table(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name)
        self.assertEqual(ot.table(out), '')
        base_results = [
            {'task': 'save', 'family': 'form', 'passed': True, 'calls': 3, 'bytes': 2048, 'ms': 120, 'reason': ''},
            {'task': 'open-menu', 'family': 'menu', 'passed': False, 'calls': 5, 'bytes': 1024, 'ms': 200, 'reason': 'stuck'},
        ]
        oracle_results = [
            {'task': 'save', 'family': 'form', 'passed': True, 'calls': 1, 'bytes': 4096, 'ms': 30, 'reason': ''},
        ]
        (out / 'results-z-base.json').write_text(json.dumps({
            'label': 'base', 'umbra': 'umbra-test', 'date': '2026-02-14', 'machine': 'mac1',
            'results': base_results}))
        (out / 'results-a-oracle.json').write_text(json.dumps({
            'label': 'oracle', 'umbra': 'umbra-test', 'date': '2026-02-14', 'machine': 'mac2',
            'results': oracle_results}))
        expected = (
            '| Task | Shape | base result | calls | KB | ms | oracle result | calls | KB | ms |\n'
            '|---|---|' + '---|---|---|---|' * 2 + '\n'
            '| save | form | PASS | 3 | 2.0 | 120 | PASS | 1 | 4.0 | 30 |\n'
            '| open-menu | menu | FAIL | 5 | 1.0 | 200 | - | - | - | - |\n'
            '\n**base**: 1/2 passed; build `umbra-test`, 2026-02-14, mac1.\n- open-menu: stuck\n'
            '\n**oracle**: 1/1 passed; build `umbra-test`, 2026-02-14, mac2.\n\n'
        )
        self.assertEqual(ot.table(out), expected)


if __name__ == '__main__':
    unittest.main()