#!/usr/bin/env python3
"""Tests for the seeded data functions in bench/site/server.py."""
import importlib.util
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'bench/site'))
_spec = importlib.util.spec_from_file_location('server', ROOT / 'bench/site/server.py')
server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server)

SEEDS = list(range(0, 31))
STATUSES = {'pending', 'paid', 'shipped', 'refunded'}


class SiteDataTests(unittest.TestCase):

    def test_make_orders_same_seed_equal_and_seeds_differ(self):
        self.assertEqual(server.make_orders(5), server.make_orders(5))
        self.assertNotEqual(server.make_orders(1), server.make_orders(2))

    def test_make_orders_shape_and_fields(self):
        for seed in SEEDS:
            with self.subTest(seed=seed):
                orders = server.make_orders(seed)
                self.assertEqual(len(orders), 40)
                self.assertEqual([o['id'] for o in orders], list(range(1001, 1041)))
                by_id = {o['id']: o for o in orders}
                self.assertEqual(by_id[1017]['status'], 'paid')
                for i, order in enumerate(orders):
                    self.assertIn(order['status'], STATUSES)
                    self.assertIn(order['customer'], server.CUSTOMERS)
                    expected = (date(2026, 8, 24) + timedelta(days=i)).isoformat()
                    self.assertEqual(order['date'], expected)

    def test_make_orders_totals_in_range_and_rounded(self):
        for seed in SEEDS:
            with self.subTest(seed=seed):
                for order in server.make_orders(seed):
                    total = order['total']
                    self.assertGreaterEqual(total, 38)
                    self.assertLessEqual(total, 2400)
                    self.assertEqual(total, round(total, 2))

    def test_order_lines_products_and_amounts(self):
        for seed in SEEDS:
            with self.subTest(seed=seed):
                for order in server.make_orders(seed):
                    lines = server.order_lines(order, seed)
                    self.assertTrue(1 <= len(lines) <= 3)
                    names = [name for name, _ in lines]
                    self.assertEqual(len(names), len(set(names)))
                    for name, amount in lines:
                        self.assertIn(name, server.PRODUCTS)
                        self.assertGreater(amount, 0)
                    self.assertEqual(round(sum(a for _, a in lines) * 100),
                                     round(order['total'] * 100))

    def test_order_lines_deterministic(self):
        for seed in SEEDS:
            with self.subTest(seed=seed):
                order = server.make_orders(seed)[0]
                self.assertEqual(server.order_lines(order, seed),
                                 server.order_lines(order, seed))

    def test_feed_items_count_numbers_codes_and_featured(self):
        for seed in SEEDS:
            with self.subTest(seed=seed):
                items = server.feed_items(seed)
                self.assertEqual(len(items), server.FEED_TOTAL)
                self.assertEqual([it['n'] for it in items],
                                 list(range(1, server.FEED_TOTAL + 1)))
                codes = [it['code'] for it in items]
                self.assertEqual(len(set(codes)), server.FEED_TOTAL)
                for code in codes:
                    self.assertRegex(code, r'^FX-\d{4}$')
                featured = [i for i, it in enumerate(items) if it['featured']]
                self.assertEqual(len(featured), 1)
                self.assertGreaterEqual(featured[0], 60)

    def test_feed_items_ago_strings(self):
        for seed in SEEDS:
            with self.subTest(seed=seed):
                items = server.feed_items(seed)
                self.assertEqual(items[0]['ago'], '4 min ago')
                # minutes = 4 + i * 13; the first item whose minutes reach 60 is at i=5
                first_hour = next(i for i in range(len(items)) if 4 + i * 13 >= 60)
                self.assertEqual(items[first_hour]['ago'], f'{(4 + first_hour * 13) // 60} h ago')
                self.assertRegex(items[first_hour]['ago'], r'^\d+ h ago$')

    def test_report_number_format_and_deterministic(self):
        for seed in SEEDS:
            with self.subTest(seed=seed):
                number = server.report_number(seed)
                self.assertRegex(number, r'^RPT-\d{6}$')
                self.assertEqual(number, server.report_number(seed))

    def test_open_tickets_range(self):
        for seed in SEEDS:
            with self.subTest(seed=seed):
                tickets = server.open_tickets(seed)
                self.assertIsInstance(tickets, int)
                self.assertGreaterEqual(tickets, 5)
                self.assertLessEqual(tickets, 29)

    def test_forecast_format_and_value(self):
        for seed in SEEDS:
            with self.subTest(seed=seed):
                forecast = server.forecast(seed)
                self.assertRegex(forecast, r'^\$\d{1,3}(,\d{3})+$')
                value = int(forecast.replace('$', '').replace(',', ''))
                self.assertEqual(value % 1000, 0)
                self.assertGreaterEqual(value, 900_000)
                self.assertLessEqual(value, 1_900_000)

    def test_confirmation_format(self):
        for seed in SEEDS:
            with self.subTest(seed=seed):
                code = server.confirmation('Alex Rivera', 'alex@northwind.test', 'team', 3)
                self.assertRegex(code, r'^NW-\d{6}$')

    def test_confirmation_ignores_case_and_spaces(self):
        base = server.confirmation('Alex Rivera', 'alex@northwind.test', 'team', 3)
        self.assertEqual(base, server.confirmation('  alex rivera  ', 'ALEX@NORTHWIND.TEST ', 'team', 3))

    def test_confirmation_differs_by_plan_or_seats(self):
        base = server.confirmation('Alex Rivera', 'alex@northwind.test', 'team', 3)
        self.assertNotEqual(base, server.confirmation('Alex Rivera', 'alex@northwind.test', 'starter', 3))
        self.assertNotEqual(base, server.confirmation('Alex Rivera', 'alex@northwind.test', 'team', 4))

    def test_receipt_and_money(self):
        self.assertEqual(server.receipt('abcdef0123456789'), 'RC-ABCDEF01')
        self.assertEqual(server.money(1234.5), '$1,234.50')
        self.assertEqual(server.money(0), '$0.00')


if __name__ == '__main__':
    unittest.main()