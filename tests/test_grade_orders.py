#!/usr/bin/env python3
"""Tests for the helpers and order graders in bench/grade.py."""
import csv
import hashlib
import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('grade', ROOT / 'bench/grade.py')
grade = importlib.util.module_from_spec(spec)
spec.loader.exec_module(grade)
site = grade.site


class GradeOrdersTests(unittest.TestCase):
    def test_numbers_reads_digits_and_number_words(self):
        self.assertEqual(grade.numbers('1,234.50 and 7'), [1234.5, 7.0])
        self.assertEqual(grade.numbers('three orders'), [3.0])
        self.assertEqual(grade.numbers('Twenty'), [20.0])
        self.assertEqual(grade.numbers('someone'), [])
        self.assertEqual(grade.numbers('v2'), [])
        self.assertEqual(grade.numbers('.5'), [])

    def test_need_raises_only_for_none(self):
        with self.assertRaises(grade.Fail) as caught:
            grade.need(None, 'X')
        self.assertEqual(str(caught.exception), 'needs X')
        self.assertEqual(grade.need(0, 'X'), 0)
        self.assertEqual(grade.need('', 'X'), '')
        self.assertEqual(grade.need('answer', 'X'), 'answer')

    def test_says_is_case_insensitive(self):
        grade.says('the order for Dana Whitfield', 'dana whitfield', 'customer name')
        with self.assertRaises(grade.Fail) as caught:
            grade.says('no name here', 'dana', 'customer name')
        self.assertEqual(str(caught.exception),
                         'answer does not contain the customer name dana')
        with self.assertRaises(grade.Fail) as caught:
            grade.says(None, 'dana', 'customer name')
        self.assertEqual(str(caught.exception), 'needs --answer')

    def test_says_number_accepts_within_half_a_cent(self):
        grade.says_number('total 12.004', 12, 'order total')
        with self.assertRaises(grade.Fail) as caught:
            grade.says_number('total 12.01', 12, 'order total')
        self.assertEqual(str(caught.exception),
                         'answer does not state the order total (12)')
        with self.assertRaises(grade.Fail) as caught:
            grade.says_number('total 5', 1234, 'order total')
        self.assertEqual(str(caught.exception),
                         'answer does not state the order total (1,234)')
        with self.assertRaises(grade.Fail) as caught:
            grade.says_number('total 5', 12.5, 'order total')
        self.assertEqual(str(caught.exception),
                         'answer does not state the order total (12.50)')
        with self.assertRaises(grade.Fail) as caught:
            grade.says_number(None, 12, 'order total')
        self.assertEqual(str(caught.exception), 'needs --answer')

    def test_pending_count_requires_login(self):
        state = {'events': [{'type': 'export'}], 'orders': []}
        with self.assertRaises(grade.Fail) as caught:
            grade.pending_count(state, '3 pending', out=None)
        self.assertEqual(str(caught.exception), 'never signed in through the login form')

    def test_pending_count_counts_pending_orders(self):
        state = {'events': [{'type': 'login'}], 'orders': [
            {'id': 1, 'status': 'pending'},
            {'id': 2, 'status': 'pending'},
            {'id': 3, 'status': 'shipped'},
        ]}
        self.assertEqual(grade.pending_count(state, 'there are 2 pending orders', out=None),
                         '2 pending orders')
        with self.assertRaises(grade.Fail) as caught:
            grade.pending_count(state, 'there are 3 pending orders', out=None)
        self.assertEqual(str(caught.exception),
                         'answer does not state the pending order count (2)')

    def test_shipped_total_sums_shipped_orders(self):
        state = {'events': [], 'orders': [
            {'id': 1, 'status': 'shipped', 'total': 100.005},
            {'id': 2, 'status': 'shipped', 'total': 24.995},
            {'id': 3, 'status': 'pending', 'total': 999.0},
        ]}
        expected = round(100.005 + 24.995, 2)
        self.assertEqual(grade.shipped_total(state, f'the total is {expected}', out=None),
                         f'shipped total {site.money(expected)}')
        with self.assertRaises(grade.Fail) as caught:
            grade.shipped_total(state, 'the total is 100.00', out=None)
        self.assertEqual(str(caught.exception),
                         'answer does not state the shipped total (125)')

    def test_refund_1017_needs_exactly_one_refund(self):
        with self.assertRaises(grade.Fail) as caught:
            grade.refund_1017({'events': [{'type': 'login'}]})
        self.assertEqual(str(caught.exception),
                         'no refund was issued (was the confirm() dialog accepted?)')
        with self.assertRaises(grade.Fail) as caught:
            grade.refund_1017({'events': [{'type': 'refund', 'order': 1018},
                                          {'type': 'refund', 'order': 1020}]})
        self.assertEqual(str(caught.exception), 'refunded other orders: [1018, 1020]')
        with self.assertRaises(grade.Fail) as caught:
            grade.refund_1017({'events': [{'type': 'refund', 'order': 1017},
                                          {'type': 'refund', 'order': 1017}]})
        self.assertEqual(str(caught.exception), 'issued 2 refunds for 1017')
        self.assertEqual(
            grade.refund_1017({'events': [{'type': 'refund', 'order': 1017}]}),
            'refunded 1017 once')

    def test_export_csv_needs_the_file_to_match_the_server(self):
        orders = [
            {'id': 1, 'customer': 'Amy Liu', 'total': 10.5, 'status': 'pending', 'date': '2024-01-02'},
            {'id': 2, 'customer': 'Bob Wu', 'total': 20.25, 'status': 'shipped', 'date': '2024-01-03'},
        ]
        with self.assertRaises(grade.Fail) as caught:
            grade.export_csv({'events': [{'type': 'login'}], 'orders': orders}, out=None)
        self.assertEqual(str(caught.exception), "the site's CSV export was never requested")
        with self.assertRaises(grade.Fail) as caught:
            grade.export_csv({'events': [{'type': 'export'}], 'orders': orders}, out=None)
        self.assertEqual(str(caught.exception), 'needs --out')

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(grade.Fail) as caught:
                grade.export_csv({'events': [{'type': 'export'}], 'orders': orders}, out=tmp)
            self.assertEqual(str(caught.exception),
                             f'{Path(tmp) / "orders.csv"} does not exist')

            def write(header, rows):
                path = Path(tmp) / 'orders.csv'
                with path.open('w', newline='', encoding='utf-8-sig') as file:
                    writer = csv.writer(file)
                    writer.writerow(header)
                    writer.writerows(rows)

            write(['id', 'customer', 'total'],
                  [[1, 'Amy Liu', 10.5], [2, 'Bob Wu', 20.25]])
            with self.assertRaises(grade.Fail) as caught:
                grade.export_csv({'events': [{'type': 'export'}], 'orders': orders}, out=tmp)
            self.assertEqual(str(caught.exception),
                             "unexpected columns: ['customer', 'id', 'total']")

            write(['id', 'customer', 'total', 'status', 'date', 'notes'],
                  [[1, 'Amy Liu', 10.5, 'pending', '2024-01-02', ''], [2, 'Bob Wu', 20.25, 'shipped', '2024-01-03', '']])
            with self.assertRaises(grade.Fail) as caught:  # an extra column is as wrong as a missing one
                grade.export_csv({'events': [{'type': 'export'}], 'orders': orders}, out=tmp)
            self.assertEqual(str(caught.exception),
                             "unexpected columns: ['customer', 'date', 'id', 'notes', 'status', 'total']")

            write(['id', 'customer', 'total', 'status', 'date'],
                  [[1, 'Amy Liu', 10.5, 'pending', '2024-01-02']])
            with self.assertRaises(grade.Fail) as caught:
                grade.export_csv({'events': [{'type': 'export'}], 'orders': orders}, out=tmp)
            self.assertEqual(str(caught.exception),
                             '1 rows; expected the 2 orders 1–2')

            write(['id', 'customer', 'total', 'status', 'date'],
                  [[1, 'Amy Liu', 10.6, 'pending', '2024-01-02'],
                   [2, 'Bob Wu', 20.25, 'shipped', '2024-01-03']])
            with self.assertRaises(grade.Fail) as caught:
                grade.export_csv({'events': [{'type': 'export'}], 'orders': orders}, out=tmp)
            self.assertEqual(str(caught.exception),
                             "row 1 does not match the server: {'id': '1', 'customer': 'Amy Liu', "
                             "'total': '10.6', 'status': 'pending', 'date': '2024-01-02'}")

            write(['id', 'customer', 'total', 'status', 'date'],
                  [[1, 'Amy Liu', 10.5, 'pending', '2024-01-02'],
                   [2, 'Bob Wu', 20.25, 'shipped', '2024-01-03']])
            self.assertEqual(
                grade.export_csv({'events': [{'type': 'export'}], 'orders': orders}, out=tmp),
                f'2 orders saved to {Path(tmp) / "orders.csv"}')

    def test_wizard_checks_fields_and_confirmation(self):
        with self.assertRaises(grade.Fail) as caught:
            grade.wizard({'events': []}, 'WIZ-42')
        self.assertEqual(str(caught.exception), 'the wizard was never completed')
        with self.assertRaises(grade.Fail) as caught:
            grade.wizard({'events': [{'type': 'wizard_complete', 'confirmation': 'WIZ-42'},
                                    {'type': 'wizard_complete', 'confirmation': 'WIZ-42'}]},
                         'WIZ-42')
        self.assertEqual(str(caught.exception), 'the wizard was submitted 2 times')

        want = {'name': 'Dana Whitfield', 'email': 'dana.whitfield@example.com',
                'plan': 'team', 'seats': 12}
        got = {'name': 'Dana Whitfield', 'email': 'dana.whitfield@example.com',
               'plan': 'team', 'seats': 10}
        with self.assertRaises(grade.Fail) as caught:
            grade.wizard({'events': [{'type': 'wizard_complete', 'name': 'Dana Whitfield',
                                     'email': 'dana.whitfield@example.com', 'plan': 'team',
                                     'seats': 10, 'confirmation': 'WIZ-42'}]}, 'WIZ-42')
        self.assertEqual(str(caught.exception), f'submitted {got}, expected {want}')

        with self.assertRaises(grade.Fail) as caught:
            grade.wizard({'events': [{'type': 'wizard_complete', 'name': 'Dana Whitfield',
                                     'email': 'dana.whitfield@example.com', 'plan': 'solo',
                                     'seats': 12, 'confirmation': 'WIZ-42'}]}, 'WIZ-42')
        self.assertEqual(str(caught.exception),
                         "submitted {'name': 'Dana Whitfield', 'email': "
                         "'dana.whitfield@example.com', 'plan': 'solo', 'seats': 12}, "
                         "expected {'name': 'Dana Whitfield', 'email': "
                         "'dana.whitfield@example.com', 'plan': 'team', 'seats': 12}")

        # the email is compared case-insensitively, and the answer must carry the confirmation
        self.assertEqual(
            grade.wizard({'events': [{'type': 'wizard_complete', 'name': 'Dana Whitfield',
                                     'email': 'Dana.Whitfield@Example.com', 'plan': 'team',
                                     'seats': 12, 'confirmation': 'WIZ-42'}]},
                         'done, confirmation WIZ-42'),
            'completed, confirmation WIZ-42')
        with self.assertRaises(grade.Fail) as caught:
            grade.wizard({'events': [{'type': 'wizard_complete', 'name': 'Dana Whitfield',
                                     'email': 'dana.whitfield@example.com', 'plan': 'team',
                                     'seats': 12, 'confirmation': 'WIZ-42'}]}, 'done')
        self.assertEqual(str(caught.exception),
                         'answer does not contain the confirmation number WIZ-42')

    def test_upload_invoice_needs_the_real_bytes_under_its_name(self):
        digest = hashlib.sha256((ROOT / 'bench/site/fixtures/invoice.pdf').read_bytes()).hexdigest()
        other = {'type': 'upload', 'sha256': '0' * 64, 'filename': 'invoice.pdf', 'size': 3, 'receipt': 'R-1'}
        with self.assertRaises(grade.Fail) as caught:
            grade.upload_invoice({'events': [other]}, 'R-1')
        self.assertEqual(str(caught.exception),
                         "the server never received invoice.pdf intact (uploads seen: [('invoice.pdf', 3)])")
        with self.assertRaises(grade.Fail) as caught:
            grade.upload_invoice({'events': []}, 'R-1')
        self.assertEqual(str(caught.exception), 'the server never received invoice.pdf intact (uploads seen: none)')
        renamed = {'type': 'upload', 'sha256': digest, 'filename': 'scan.pdf', 'size': 9, 'receipt': 'R-2'}
        with self.assertRaises(grade.Fail) as caught:
            grade.upload_invoice({'events': [renamed]}, 'R-2')
        self.assertEqual(str(caught.exception), "uploaded as 'scan.pdf', not invoice.pdf")
        right = dict(renamed, filename='invoice.pdf', receipt='R-3')
        self.assertEqual(grade.upload_invoice({'events': [renamed, right]}, 'receipt r-3'), 'uploaded, receipt R-3')
        with self.assertRaises(grade.Fail) as caught:
            grade.upload_invoice({'events': [right, renamed]}, 'receipt R-3')  # the last intact upload counts
        self.assertEqual(str(caught.exception), "uploaded as 'scan.pdf', not invoice.pdf")

if __name__ == '__main__':
    unittest.main()