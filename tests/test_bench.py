"""Tests for bench/bench.py's measure(), percentile(), stats(), ms() and summary()."""
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('bench_mod', Path(__file__).resolve().parent.parent/'bench/bench.py')
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


class BenchStatsTests(unittest.TestCase):
    def test_measure_warmup_runs_arent_sampled(self):
        # 5 iterations (warmup=2, runs=3), each calls perf_counter twice
        # Using 0.125 second increments: 0.125 * 1000 = 125.0 exactly
        clock = [0.0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875, 1.0, 1.125]
        calls = []

        def fake_step(i):
            calls.append(i)
            return f'result_{i}'

        checked = []

        def fake_check(i, out):
            checked.append((i, out))

        with patch.object(bench.time, 'perf_counter', side_effect=clock):
            samples = bench.measure(fake_step, fake_check, runs=3, warmup=2)

        self.assertEqual(len(samples), 3)
        # Samples are for i=2,3,4, each exactly 125.0ms
        self.assertEqual(samples, [125.0, 125.0, 125.0])
        self.assertEqual(calls, [0, 1, 2, 3, 4])
        self.assertEqual(checked, [(i, f'result_{i}') for i in range(5)])  # warm-up runs are checked too

    def test_measure_propagates_check_error(self):
        # warmup=1, runs=1: 2 iterations, 4 perf_counter calls
        clock = [0.0, 0.125, 0.25, 0.375]

        def fake_step(i):
            return i

        def failing_check(i, out):
            raise ValueError('check failed')

        with patch.object(bench.time, 'perf_counter', side_effect=clock):
            with self.assertRaises(ValueError):
                bench.measure(fake_step, failing_check, runs=1, warmup=1)

    def test_percentile_median_at_0_95(self):
        samples = list(range(1, 21))
        self.assertEqual(bench.percentile(samples, 0.95), 19)

    def test_percentile_median_at_0_5(self):
        samples = list(range(1, 21))
        self.assertEqual(bench.percentile(samples, 0.5), 10)

    def test_percentile_single_sample_any_q(self):
        self.assertEqual(bench.percentile([42], 0.5), 42)
        self.assertEqual(bench.percentile([42], 0.95), 42)
        self.assertEqual(bench.percentile([42], 0), 42)

    def test_percentile_sorts_unsorted_input(self):
        samples = [5, 3, 1, 4, 2]
        self.assertEqual(bench.percentile(samples, 0.5), 3)
        self.assertEqual(bench.percentile(samples, 0.95), 5)

    def test_percentile_q_0_gives_minimum(self):
        samples = [5, 3, 1, 4, 2]
        self.assertEqual(bench.percentile(samples, 0), 1)

    def test_stats_adds_p50_p95_and_rounds(self):
        cell = {'samples': [1.234, 2.567, 3.891]}
        bench.stats(cell)

        self.assertEqual((cell['p50'], cell['p95'], cell['samples']), (2.57, 3.89, [1.23, 2.57, 3.89]))

    def test_stats_does_not_change_existing_p50(self):
        cell = {'samples': [1.0, 2.0, 3.0], 'p50': 99.0, 'p95': 99.0}  # not what stats() would compute, so a recompute shows
        original = dict(cell)
        bench.stats(cell)

        self.assertEqual(cell['p50'], original['p50'])
        self.assertEqual(cell['p95'], original['p95'])
        self.assertEqual(cell['samples'], original['samples'])

    def test_stats_unchanged_without_samples(self):
        cell = {'error': 'test error'}
        original = dict(cell)
        bench.stats(cell)

        self.assertEqual(cell, original)

    def test_ms_formatting(self):
        self.assertEqual(bench.ms(9.94), '9.9')
        self.assertEqual(bench.ms(10), '10')
        self.assertEqual(bench.ms(123.6), '124')

    def test_summary_not_built(self):
        cell = {'na': 'not built'}
        self.assertEqual(bench.summary(cell), 'n/a (not built)')

    def test_summary_error(self):
        cell = {'error': 'x'}
        self.assertEqual(bench.summary(cell), 'failed: x')

    def test_summary_samples(self):
        cell = {'samples': [10.0, 20.0, 30.0, 40.0, 50.0]}
        self.assertEqual(bench.summary(cell), '30 / 50')  # median 30; p95 is the 5th of 5, 50
        self.assertEqual(bench.summary({'samples': [1.0, 2.0, 9.0]}), '2.0 / 9.0')  # under 10 ms, one decimal

    def test_summary_empty_cell(self):
        self.assertEqual(bench.summary({}), '—')

    def test_summary_na_wins_over_samples(self):
        cell = {'na': 'not built', 'samples': [10.0, 20.0]}
        self.assertEqual(bench.summary(cell), 'n/a (not built)')
        self.assertEqual(bench.summary({'na': 'not built', 'error': 'x'}), 'n/a (not built)')


if __name__ == '__main__':
    unittest.main()