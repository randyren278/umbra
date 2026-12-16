"""bench.write_results() stores results.json and prints the results page."""
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('bench_results', Path(__file__).resolve().parent.parent / 'bench/bench.py')
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


class BenchResultsTests(unittest.TestCase):
    def base(self):
        """The smallest data dict with every key write_results reads."""
        return {
            'date': '2026-01-15',
            'umbra_version': '0.1.0',
            'playwright': '1.49.0',
            'runs': 5,
            'warmup': 2,
            'scale': 2,
            'machine': {'model': 'Mac14,2', 'cpu': 'Apple M2 Pro', 'cores': 10, 'memory_gb': 32,
                        'macos': '15.3', 'build': '24D70', 'load_average': [1.5, 1.6, 1.7],
                        'umbra_commit': 'abc1234'},
            'metrics': {key: {} for key, _, _ in bench.METRICS},
        }

    def render(self, data):
        """Run write_results against a throwaway REPO; return (printed text, results.json text)."""
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(bench, 'REPO', Path(folder)):
                out = io.StringIO()
                with redirect_stdout(out):
                    bench.write_results(data)
                raw = (Path(folder) / 'docs/evaluation/latency' / 'results.json').read_text()
        return out.getvalue(), raw

    def rows(self, text, header):
        """The data rows of the markdown table whose header starts with `header`."""
        lines = text.split('\n')
        start = next(i for i, line in enumerate(lines) if line.startswith(header))
        table = []
        for line in lines[start + 2:]:
            if not line.startswith('|'):
                break
            table.append([cell.strip() for cell in line.split('|')[1:-1]])
        return table

    def test_results_json_holds_data_verbatim_with_indent_one(self):
        data = self.base()
        expected = json.dumps(data, indent=1) + '\n'
        _, raw = self.render(data)
        self.assertEqual(raw, expected)

    def test_metrics_table_has_a_row_per_metric_and_a_cell_per_column(self):
        data = self.base()
        data['metrics']['cold']['umbra_cli'] = {'samples': [3.5, 4.5, 5.5]}
        data['metrics']['snapshot']['chromium'] = {'samples': [12.0, 14.0]}
        text, _ = self.render(data)
        header = next(line for line in text.split('\n') if line.startswith('| Metric |'))
        self.assertEqual([cell.strip() for cell in header.split('|')[1:-1]],
                         ['Metric'] + [label for _, label in bench.COLUMNS])
        table = self.rows(text, '| Metric |')
        self.assertEqual(len(table), len(bench.METRICS))
        self.assertEqual([row[0] for row in table], [label for _, label, _ in bench.METRICS])
        for row in table:
            self.assertEqual(len(row), len(bench.COLUMNS) + 1)
        self.assertEqual(table[0][1:], ['4.5 / 5.5', '—', '—', '—'])
        snapshot = next(row for row in table if row[0] == 'Accessibility snapshot (orders table)')
        self.assertEqual(snapshot[1:], ['—', '—', '13 / 14', '—'])
        fill = next(row for row in table if row[0] == 'Fill a field (React-controlled input)')
        self.assertEqual(fill[1:], ['—', '—', '—', '—'])

    def test_speed_targets_mark_met_and_missed_and_use_summary_without_p50(self):
        data = self.base()
        metrics = data['metrics']
        metrics['snapshot']['umbra_cli'] = {'p50': 20, 'p95': 25}      # under the 25 ms target
        metrics['snapshot']['umbra_socket'] = {'p50': 25, 'p95': 26}   # exactly at the target
        metrics['click']['umbra_cli'] = {'p50': 41, 'p95': 50}         # over the 40 ms target
        metrics['cold']['umbra_cli'] = {'na': 'CLI only'}
        metrics['read']['umbra_socket'] = {'error': 'boom'}
        metrics['navigate']['umbra_socket'] = {}
        text, _ = self.render(data)
        table = self.rows(text, '| Target |')
        self.assertEqual(len(table), len(bench.TARGETS))
        labels = {key: label for key, label, _ in bench.METRICS}
        by_label = {row[0].split(' < ')[0]: row for row in table}

        def cell(key, column):
            row = by_label[labels[key]]
            self.assertEqual(row[0], f'{labels[key]} < {bench.TARGETS[key]} ms')
            return row[1 + column]

        self.assertEqual(cell('snapshot', 0), '20 (25) met')
        self.assertEqual(cell('snapshot', 1), '25 (26) MISSED')
        self.assertEqual(cell('click', 0), '41 (50) MISSED')
        self.assertEqual(cell('cold', 0), 'n/a (CLI only)')
        self.assertEqual(cell('read', 1), 'failed: boom')
        self.assertEqual(cell('navigate', 1), '—')

    def test_header_reports_browsers_or_playwright_not_run(self):
        data = self.base()
        text, _ = self.render(data)
        self.assertIn('Playwright not run.', text)
        data['browsers'] = {'chromium': '120.0.6099.109', 'webkit': '17.4'}
        text, _ = self.render(data)
        self.assertIn('Playwright 1.49.0 with chromium 120.0.6099.109 and webkit 17.4.', text)
        self.assertNotIn('Playwright not run.', text)

    def test_errors_section_lists_each_error_and_is_absent_without_them(self):
        data = self.base()
        text, _ = self.render(data)
        self.assertNotIn('## Errors', text)
        data['errors'] = {'cold': 'daemon died', 'read': 'timed out'}
        text, _ = self.render(data)
        self.assertIn('## Errors', text)
        self.assertIn('- cold: daemon died', text)
        self.assertIn('- read: timed out', text)

    def test_missing_load_average_end_prints_a_question_mark(self):
        data = self.base()
        text, _ = self.render(data)
        self.assertIn('load average 1.5 at the start and ? at the end', text)
        data['machine']['load_average_end'] = [2.5, 2.4, 2.3]
        text, _ = self.render(data)
        self.assertIn('load average 1.5 at the start and 2.5 at the end', text)


if __name__ == '__main__':
    unittest.main()