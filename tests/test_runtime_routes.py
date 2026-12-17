#!/usr/bin/env python3
"""Route-wide gate tests for bench/runtime.py's summarize(..., expected=...)."""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'bench'))
_spec = importlib.util.spec_from_file_location('runtime', ROOT / 'bench/runtime.py')
runtime = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runtime)

MIB = 2 ** 20
BUDGET_MIB = 128


def _summary(throughput, footprint, task_p95, socket_p95, cli_p95, loaded_p95, failures):
    return {
        'successfulTasksPerSecond': throughput,
        'peakActivePhysicalFootprintBytes': footprint,
        'failures': failures,
        'warmupFailures': 0,
        'loadedControlFailures': 0,
        'idleControlFailures': 0,
        'taskTypes': {'fetch': {'latencyMs': {'p95': task_p95}}},
        'controls': {'socket': {'p95': socket_p95}, 'cli': {'p95': cli_p95}},
        'loadedControlLatencyMs': {'p95': loaded_p95},
    }


def make_pair(route, concurrency, repeat, throughput=(100.0, 200.0), footprint=(100 * MIB, 60 * MIB),
              task_p95=(100.0, 100.0), socket_p95=(50.0, 50.0), cli_p95=(60.0, 60.0),
              loaded_p95=(20.0, 20.0), failures=(0, 0)):
    """One baseline/candidate pair; each number is (baseline, candidate).

    Defaults pass every gate: ratio exactly 2x, 60MiB against 100MiB (a 40% cut,
    inside a 128MiB budget), and no p95 regression anywhere.
    """
    base = _summary(throughput[0], footprint[0], task_p95[0], socket_p95[0], cli_p95[0], loaded_p95[0], failures[0])
    cand = _summary(throughput[1], footprint[1], task_p95[1], socket_p95[1], cli_p95[1], loaded_p95[1], failures[1])
    return [
        {'label': 'baseline', 'route': route, 'concurrency': concurrency, 'repeat': repeat, 'summary': base},
        {'label': 'candidate', 'route': route, 'concurrency': concurrency, 'repeat': repeat, 'summary': cand},
    ]


def full_grid(route, levels, repeats):
    cells = []
    for level in levels:
        for repeat in range(repeats):
            cells.extend(make_pair(route, level, repeat))
    return cells


class RuntimeRoutesTests(unittest.TestCase):
    def test_without_expected_no_groups_or_gates(self):
        cells = full_grid('matched', [1, 4], 2)
        result = runtime.summarize(cells, BUDGET_MIB)
        self.assertEqual(result['repeatGroups'], [])
        self.assertEqual(result['routeGates'], [])

    def test_full_grid_passes_every_route_gate(self):
        cells = full_grid('matched', [1, 4], 2)
        result = runtime.summarize(cells, BUDGET_MIB, expected=(['matched'], [1, 4], 2))
        self.assertEqual(len(result['routeGates']), 1)
        gate = result['routeGates'][0]
        self.assertEqual(gate['route'], 'matched')
        self.assertEqual(gate['expectedPairs'], 4)
        self.assertEqual(gate['observedPairs'], 4)
        self.assertEqual(gate['eligiblePairs'], 4)
        self.assertTrue(gate['fullSelectedGridEligible'])
        self.assertTrue(gate['twofoldEverySelectedCellGate'])
        self.assertTrue(gate['memory30PercentEverySelectedCellGate'])
        self.assertTrue(gate['noP95RegressionEverySelectedCellGate'])
        self.assertEqual(len(result['repeatGroups']), 2)
        self.assertEqual(sorted(group['concurrency'] for group in result['repeatGroups']), [1, 4])
        for group in result['repeatGroups']:
            self.assertEqual(group['expectedRepeats'], 2)
            self.assertEqual(group['observedRepeats'], 2)
            self.assertEqual(group['eligibleRepeats'], 2)
            self.assertEqual(group['throughputRatioSpread']['n'], 2)
            self.assertAlmostEqual(group['throughputRatioSpread']['p50'], 2.0)

    def test_missing_pair_fails_the_route_gate(self):
        cells = full_grid('matched', [1, 4], 2)
        cells = [cell for cell in cells if (cell['concurrency'], cell['repeat']) != (4, 1)]
        result = runtime.summarize(cells, BUDGET_MIB, expected=(['matched'], [1, 4], 2))
        gate = result['routeGates'][0]
        self.assertEqual(gate['expectedPairs'], 4)
        self.assertEqual(gate['observedPairs'], 3)
        self.assertEqual(gate['eligiblePairs'], 3)
        self.assertFalse(gate['fullSelectedGridEligible'])
        self.assertFalse(gate['twofoldEverySelectedCellGate'])
        self.assertFalse(gate['memory30PercentEverySelectedCellGate'])
        self.assertFalse(gate['noP95RegressionEverySelectedCellGate'])
        level4 = next(group for group in result['repeatGroups'] if group['concurrency'] == 4)
        self.assertEqual(level4['observedRepeats'], 1)
        self.assertEqual(level4['eligibleRepeats'], 1)

    def test_invalid_pair_fails_the_route_gate(self):
        cells = full_grid('matched', [1, 4], 2)
        cells = [cell for cell in cells if (cell['concurrency'], cell['repeat']) != (4, 1)]
        cells.extend(make_pair('matched', 4, 1, failures=(0, 1)))
        result = runtime.summarize(cells, BUDGET_MIB, expected=(['matched'], [1, 4], 2))
        gate = result['routeGates'][0]
        self.assertEqual(gate['expectedPairs'], 4)
        self.assertEqual(gate['observedPairs'], 4)
        self.assertEqual(gate['eligiblePairs'], 3)
        self.assertFalse(gate['fullSelectedGridEligible'])
        self.assertFalse(gate['twofoldEverySelectedCellGate'])
        self.assertFalse(gate['memory30PercentEverySelectedCellGate'])
        self.assertFalse(gate['noP95RegressionEverySelectedCellGate'])
        level4 = next(group for group in result['repeatGroups'] if group['concurrency'] == 4)
        self.assertEqual(level4['observedRepeats'], 2)
        self.assertEqual(level4['eligibleRepeats'], 1)

    def test_sub_twofold_throughput_fails_only_the_twofold_gate(self):
        cells = full_grid('matched', [1, 4], 2)
        cells = [cell for cell in cells if (cell['concurrency'], cell['repeat']) != (4, 1)]
        cells.extend(make_pair('matched', 4, 1, throughput=(100.0, 150.0)))
        result = runtime.summarize(cells, BUDGET_MIB, expected=(['matched'], [1, 4], 2))
        gate = result['routeGates'][0]
        self.assertEqual(gate['observedPairs'], 4)
        self.assertEqual(gate['eligiblePairs'], 4)
        self.assertTrue(gate['fullSelectedGridEligible'])
        self.assertFalse(gate['twofoldEverySelectedCellGate'])
        self.assertTrue(gate['memory30PercentEverySelectedCellGate'])
        self.assertTrue(gate['noP95RegressionEverySelectedCellGate'])
        slow = next(row for row in result['pairs'] if row['repeat'] == 1 and row['concurrency'] == 4)
        self.assertTrue(slow['validCompletePair'])
        self.assertAlmostEqual(slow['throughputRatio'], 1.5)
        self.assertFalse(slow['twofoldGate'])

    def test_two_routes_get_their_own_gates(self):
        cells = full_grid('matched', [1], 2)
        result = runtime.summarize(cells, BUDGET_MIB, expected=(['matched', 'public'], [1], 2))
        self.assertEqual(len(result['routeGates']), 2)
        gates = {gate['route']: gate for gate in result['routeGates']}
        self.assertEqual(set(gates), {'matched', 'public'})
        matched = gates['matched']
        self.assertEqual(matched['expectedPairs'], 2)
        self.assertEqual(matched['observedPairs'], 2)
        self.assertEqual(matched['eligiblePairs'], 2)
        self.assertTrue(matched['fullSelectedGridEligible'])
        self.assertTrue(matched['twofoldEverySelectedCellGate'])
        self.assertTrue(matched['memory30PercentEverySelectedCellGate'])
        self.assertTrue(matched['noP95RegressionEverySelectedCellGate'])
        public = gates['public']
        self.assertEqual(public['expectedPairs'], 2)
        self.assertEqual(public['observedPairs'], 0)
        self.assertEqual(public['eligiblePairs'], 0)
        self.assertFalse(public['fullSelectedGridEligible'])
        self.assertFalse(public['twofoldEverySelectedCellGate'])
        self.assertFalse(public['memory30PercentEverySelectedCellGate'])
        self.assertFalse(public['noP95RegressionEverySelectedCellGate'])
        public_group = next(group for group in result['repeatGroups'] if group['route'] == 'public')
        self.assertEqual(public_group['observedRepeats'], 0)
        self.assertEqual(public_group['eligibleRepeats'], 0)
        self.assertEqual(public_group['throughputRatioSpread']['n'], 0)
        self.assertIsNone(public_group['throughputRatioSpread']['p50'])

    def test_throughput_ratio_spread_keeps_invalid_and_drops_none(self):
        cells = []
        cells.extend(make_pair('matched', 1, 0))
        cells.extend(make_pair('matched', 1, 1, throughput=(100.0, 150.0)))
        cells.extend(make_pair('matched', 1, 2, failures=(0, 1)))
        cells.extend(make_pair('matched', 1, 3, throughput=(0.0, 0.0)))
        result = runtime.summarize(cells, BUDGET_MIB, expected=(['matched'], [1], 3))
        none_row = next(row for row in result['pairs'] if row['repeat'] == 3)
        self.assertIsNone(none_row['throughputRatio'])
        invalid_row = next(row for row in result['pairs'] if row['repeat'] == 2)
        self.assertFalse(invalid_row['validCompletePair'])
        self.assertAlmostEqual(invalid_row['throughputRatio'], 2.0)
        group = result['repeatGroups'][0]
        spread = group['throughputRatioSpread']
        self.assertEqual(group['observedRepeats'], 4)
        self.assertEqual(group['eligibleRepeats'], 3)
        self.assertEqual(spread['n'], 3)
        self.assertAlmostEqual(spread['p50'], 2.0)
        self.assertAlmostEqual(spread['p95'], 2.0)
        self.assertAlmostEqual(spread['min'], 1.5)
        self.assertAlmostEqual(spread['max'], 2.0)


if __name__ == '__main__':
    unittest.main()