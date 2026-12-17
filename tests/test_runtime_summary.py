#!/usr/bin/env python3
"""Tests for bench/runtime.py's percentile(), distribution(), write() and summarize()."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'bench'))
spec = importlib.util.spec_from_file_location('runtime', ROOT / 'bench/runtime.py')
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


def make_cell(label, *, throughput=100, footprint=1000, task_p95=100,
              socket_p95=50, cli_p95=60, loaded_p95=80,
              failures=0, warmup_failures=0,
              route='public_http', concurrency=1, repeat=1,
              budget_abort=False, cell_error=False,
              loaded_control_failures=0, idle_control_failures=0):
    """Build a minimal cell dict with only the keys summarize() reads."""
    return {
        'label': label,
        'route': route,
        'concurrency': concurrency,
        'repeat': repeat,
        'budgetAbort': budget_abort,
        'cellError': cell_error,
        'summary': {
            'successfulTasksPerSecond': throughput,
            'peakActivePhysicalFootprintBytes': footprint,
            'failures': failures,
            'warmupFailures': warmup_failures,
            'taskTypes': {'fetch': {'latencyMs': {'p95': task_p95}}},
            'controls': {'socket': {'p95': socket_p95}, 'cli': {'p95': cli_p95}},
            'loadedControlLatencyMs': {'p95': loaded_p95},
            'loadedControlFailures': loaded_control_failures,
            'idleControlFailures': idle_control_failures,
        },
    }


class RuntimeSummaryTests(unittest.TestCase):

    def test_percentile_and_distribution_empty(self):
        self.assertIsNone(runtime.percentile([], .5))
        self.assertIsNone(runtime.percentile([], .95))
        dist = runtime.distribution([])
        self.assertEqual(dist['n'], 0)
        self.assertIsNone(dist['p50'])
        self.assertIsNone(dist['p95'])
        self.assertIsNone(dist['min'])
        self.assertIsNone(dist['max'])

    def test_percentile_and_distribution_values(self):
        shuffled = [15, 3, 19, 7, 1, 11, 5, 13, 17, 9,
                    2, 8, 16, 4, 12, 6, 14, 10, 18, 20]
        self.assertEqual(runtime.percentile(shuffled, .5), 10)
        self.assertEqual(runtime.percentile(shuffled, .95), 19)
        self.assertEqual(runtime.percentile([4, 1, 5, 2, 3], .5), 3)  # 2.5 rounds up to the third, not down to the second
        dist = runtime.distribution(shuffled)
        self.assertEqual(dist['n'], 20)
        self.assertEqual(dist['p50'], 10)
        self.assertEqual(dist['p95'], 19)
        self.assertEqual(dist['min'], 1)
        self.assertEqual(dist['max'], 20)

    def test_write_is_indent2_sorted_with_trailing_newline_and_no_tmp_left(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'result.json'
            runtime.write(path, {'b': 2, 'a': 1})
            self.assertEqual(path.read_text(), '{\n  "a": 1,\n  "b": 2\n}\n')
            self.assertFalse(path.with_suffix('.json.tmp').exists())

    def test_clean_pair_passes_every_gate(self):
        baseline = make_cell('baseline', throughput=100, footprint=1000,
                             task_p95=100, socket_p95=50, cli_p95=60, loaded_p95=80)
        candidate = make_cell('candidate', throughput=200, footprint=700,
                              task_p95=110, socket_p95=55, cli_p95=66, loaded_p95=88)
        pair = runtime.summarize([baseline, candidate], budget_mib=1)['pairs'][0]
        self.assertTrue(pair['validCompletePair'])
        self.assertAlmostEqual(pair['throughputRatio'], 2.0)
        self.assertAlmostEqual(pair['peakPhysicalFootprintReduction'], 0.3)
        self.assertTrue(pair['bothWithinBudget'])
        self.assertTrue(pair['twofoldGate'])
        self.assertTrue(pair['memory30PercentGate'])
        self.assertTrue(pair['noTaskP95RegressionOver10PercentGate'])
        self.assertTrue(pair['noControlP95RegressionOver10PercentGate'])
        self.assertTrue(pair['noLoadedControlP95RegressionOver10PercentGate'])
        self.assertTrue(pair['noP95RegressionOver10PercentGate'])

    def test_throughput_199_fails_only_twofold_gate(self):
        baseline = make_cell('baseline', throughput=100, footprint=1000,
                             task_p95=100, socket_p95=50, cli_p95=60, loaded_p95=80)
        candidate = make_cell('candidate', throughput=199, footprint=700,
                              task_p95=110, socket_p95=55, cli_p95=66, loaded_p95=88)
        pair = runtime.summarize([baseline, candidate], budget_mib=1)['pairs'][0]
        self.assertAlmostEqual(pair['throughputRatio'], 1.99)
        self.assertFalse(pair['twofoldGate'])
        self.assertTrue(pair['validCompletePair'])
        self.assertTrue(pair['memory30PercentGate'])
        self.assertTrue(pair['noP95RegressionOver10PercentGate'])

    def test_footprint_071_fails_only_memory_gate(self):
        baseline = make_cell('baseline', throughput=100, footprint=1000,
                             task_p95=100, socket_p95=50, cli_p95=60, loaded_p95=80)
        candidate = make_cell('candidate', throughput=200, footprint=710,
                              task_p95=110, socket_p95=55, cli_p95=66, loaded_p95=88)
        pair = runtime.summarize([baseline, candidate], budget_mib=1)['pairs'][0]
        self.assertAlmostEqual(pair['peakPhysicalFootprintReduction'], 0.29)
        self.assertFalse(pair['memory30PercentGate'])
        self.assertTrue(pair['validCompletePair'])
        self.assertTrue(pair['twofoldGate'])
        self.assertTrue(pair['noP95RegressionOver10PercentGate'])

    def test_task_p95_ratio_111_fails_task_and_p95_gates_110_passes(self):
        baseline = make_cell('baseline', throughput=100, footprint=1000,
                             task_p95=100, socket_p95=50, cli_p95=60, loaded_p95=80)
        fail_candidate = make_cell('candidate', throughput=200, footprint=700,
                                   task_p95=111, socket_p95=55, cli_p95=66, loaded_p95=88)
        fail_pair = runtime.summarize([baseline, fail_candidate], budget_mib=1)['pairs'][0]
        self.assertAlmostEqual(fail_pair['taskP95Latency']['fetch']['ratio'], 1.11)
        self.assertFalse(fail_pair['noTaskP95RegressionOver10PercentGate'])
        self.assertFalse(fail_pair['noP95RegressionOver10PercentGate'])
        self.assertTrue(fail_pair['twofoldGate'])
        self.assertTrue(fail_pair['memory30PercentGate'])
        pass_candidate = make_cell('candidate', throughput=200, footprint=700,
                                   task_p95=110, socket_p95=55, cli_p95=66, loaded_p95=88)
        pass_pair = runtime.summarize([baseline, pass_candidate], budget_mib=1)['pairs'][0]
        self.assertAlmostEqual(pass_pair['taskP95Latency']['fetch']['ratio'], 1.10)
        self.assertTrue(pass_pair['noTaskP95RegressionOver10PercentGate'])
        self.assertTrue(pass_pair['noP95RegressionOver10PercentGate'])

    def test_control_p95_ratio_111_fails_only_no_control_gate(self):
        baseline = make_cell('baseline', throughput=100, footprint=1000,
                             task_p95=100, socket_p95=100, cli_p95=60, loaded_p95=80)
        candidate = make_cell('candidate', throughput=200, footprint=700,
                              task_p95=110, socket_p95=111, cli_p95=66, loaded_p95=88)
        pair = runtime.summarize([baseline, candidate], budget_mib=1)['pairs'][0]
        self.assertAlmostEqual(pair['controlP95Latency']['socket']['ratio'], 1.11)
        self.assertFalse(pair['noControlP95RegressionOver10PercentGate'])
        self.assertTrue(pair['noP95RegressionOver10PercentGate'])
        self.assertTrue(pair['twofoldGate'])
        self.assertTrue(pair['memory30PercentGate'])

    def test_loaded_control_ratio_111_fails_loaded_and_p95_gates(self):
        baseline = make_cell('baseline', throughput=100, footprint=1000,
                             task_p95=100, socket_p95=50, cli_p95=60, loaded_p95=100)
        candidate = make_cell('candidate', throughput=200, footprint=700,
                              task_p95=110, socket_p95=55, cli_p95=66, loaded_p95=111)
        pair = runtime.summarize([baseline, candidate], budget_mib=1)['pairs'][0]
        self.assertAlmostEqual(pair['loadedControlP95Latency']['ratio'], 1.11)
        self.assertFalse(pair['noLoadedControlP95RegressionOver10PercentGate'])
        self.assertFalse(pair['noP95RegressionOver10PercentGate'])
        self.assertTrue(pair['noTaskP95RegressionOver10PercentGate'])
        self.assertTrue(pair['noControlP95RegressionOver10PercentGate'])
        self.assertTrue(pair['twofoldGate'])
        self.assertTrue(pair['memory30PercentGate'])

    def test_any_failure_makes_valid_false_and_every_gate_false(self):
        gates = ('twofoldGate', 'memory30PercentGate',
                 'noTaskP95RegressionOver10PercentGate',
                 'noControlP95RegressionOver10PercentGate',
                 'noLoadedControlP95RegressionOver10PercentGate',
                 'noP95RegressionOver10PercentGate')
        baseline = make_cell('baseline', throughput=100, footprint=1000,
                             task_p95=100, socket_p95=50, cli_p95=60, loaded_p95=80)
        scenarios = (
            ('failures', {'failures': 1}),
            ('warmupFailures', {'warmup_failures': 1}),
            ('budgetAbort', {'budget_abort': True}),
            ('cellError', {'cell_error': True}),
            ('loadedControlFailures', {'loaded_control_failures': 1}),
            ('idleControlFailures', {'idle_control_failures': 1}),
        )
        for name, overrides in scenarios:
            candidate = make_cell('candidate', throughput=200, footprint=700,
                                  task_p95=110, socket_p95=55, cli_p95=66,
                                  loaded_p95=88, **overrides)
            pair = runtime.summarize([baseline, candidate], budget_mib=1)['pairs'][0]
            self.assertFalse(pair['validCompletePair'], msg=name)
            for gate in gates:
                self.assertFalse(pair[gate], msg=f'{name}: {gate}')

    def test_a_footprint_over_the_budget_fails_within_budget_and_twofold(self):
        baseline = make_cell('baseline', footprint=1000)
        candidate = make_cell('candidate', throughput=200, footprint=2**20 + 1, task_p95=100, socket_p95=50, cli_p95=60, loaded_p95=80)
        pair = runtime.summarize([baseline, candidate], budget_mib=1)['pairs'][0]  # 1 MiB budget; the candidate is one byte over
        self.assertTrue(pair['validCompletePair'])
        self.assertEqual(pair['sameBudgetBytes'], 2**20)
        self.assertFalse(pair['bothWithinBudget'])
        self.assertFalse(pair['twofoldGate'])

    def test_a_candidate_without_a_matching_baseline_is_skipped(self):
        baseline = make_cell('baseline')
        for key, value in (('route', 'matched'), ('concurrency', 4), ('repeat', 2)):
            candidate = make_cell('candidate', throughput=200, footprint=700, **{key: value})
            self.assertEqual(runtime.summarize([baseline, candidate], budget_mib=1)['pairs'], [], key)

    def test_a_baseline_throughput_of_zero_gives_no_ratio_and_no_twofold(self):
        baseline = make_cell('baseline', throughput=0)
        candidate = make_cell('candidate', throughput=200, footprint=700)
        pair = runtime.summarize([baseline, candidate], budget_mib=1)['pairs'][0]
        self.assertIsNone(pair['throughputRatio'])
        self.assertFalse(pair['twofoldGate'])

if __name__ == '__main__':
    unittest.main()