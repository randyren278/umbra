"""Direct tests for scripts/qwen/run.py's server_metrics() and summarize()."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts/qwen'))
import run


class QwenSummaryTests(unittest.TestCase):
    def test_server_metrics_parses_rows_and_own_prefill(self):
        text = (
            'Done · request 1 · input 1,234 · cached 200 · output 300 · total 8.0s TTFT 0.5s · 40.0 tok/s\n'
            'Done · request 2 · input 1,234 · cached 200 · output 300 · total 8.0s TTFT 0.5s · 40.0 tok/s\n'
            'TTFT of request 1: 500.0 ms: own prefill 400.0\n'
        )
        rows = run.server_metrics(text)
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row['input'], 1234)
            self.assertEqual(row['cached'], 200)
            self.assertEqual(row['output'], 300)
            self.assertEqual(row['ttft_s'], 0.5)
            self.assertEqual(row['decode_tps'], 40.0)
        # request 1 has its own prefill line; request 2 does not
        self.assertEqual(rows[0]['prefill_tps'], round((1234 - 200) / (400.0 / 1000), 1))
        self.assertIsNone(rows[1]['prefill_tps'])

    def test_server_metrics_row_with_input_equal_to_cached_has_no_prefill(self):
        # a prefill line IS present, so only the fresh > 0 guard can make this None
        text = (
            'Done · request 1 · input 200 · cached 200 · output 300 · total 8.0s TTFT 0.5s · 40.0 tok/s\n'
            'TTFT of request 1: 500.0 ms: own prefill 400.0\n'
        )
        rows = run.server_metrics(text)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['input'], 200)
        self.assertEqual(rows[0]['cached'], 200)
        self.assertIsNone(rows[0]['prefill_tps'])

    def test_summarize_counts_turns_guard_blocks_errors_and_denials(self):
        events = [
            {'type': 'turn_start'},
            {'type': 'turn_start'},
            {'type': 'turn_start'},
            # guard block: isError true but the guard text wins over a tool error
            {'type': 'tool_execution_end', 'toolName': 'bash', 'durationMs': 100,
             'result': 'refused by the lane guard', 'isError': True},
            # a plain tool error: isError true, no guard text
            {'type': 'tool_execution_end', 'toolName': 'bash', 'durationMs': 100,
             'result': 'command failed', 'isError': True},
            # a sandbox denial on its own, isError false
            {'type': 'tool_execution_end', 'toolName': 'bash', 'durationMs': 100,
             'result': 'Operation not permitted', 'isError': False},
            # a guard block that is ALSO a sandbox denial: counts both
            {'type': 'tool_execution_end', 'toolName': 'bash', 'durationMs': 100,
             'result': 'refused by the lane guard: Operation not permitted', 'isError': True},
        ]
        summary = run.summarize(events, [])
        self.assertEqual(summary['turns'], 3)
        self.assertEqual(summary['tools'], {'bash': 4})
        self.assertEqual(summary['guard_blocks'], 2)
        self.assertEqual(summary['tool_errors'], 1)
        self.assertEqual(summary['sandbox_denials'], 2)

    def test_summarize_usage_is_assistant_only_with_peak_and_last_stop(self):
        events = [
            {'type': 'message_end', 'message': {'role': 'assistant',
             'usage': {'input': 100, 'output': 50, 'cacheRead': 20, 'reasoning': 5},
             'stopReason': 'toolUse', 'durationMs': 1000}},
            {'type': 'message_end', 'message': {'role': 'assistant',
             'usage': {'input': 200, 'output': 100, 'cacheRead': 50, 'reasoning': 10},
             'stopReason': 'stop', 'durationMs': 2000}},
            # a user message_end with usage and a stopReason must be ignored entirely
            {'type': 'message_end', 'message': {'role': 'user',
             'usage': {'input': 999, 'output': 999, 'cacheRead': 999, 'reasoning': 999},
             'stopReason': 'userDone', 'durationMs': 500}},
        ]
        summary = run.summarize(events, [])
        self.assertEqual(summary['usage'], {'input': 300, 'output': 150, 'cacheRead': 70, 'reasoning': 15})
        self.assertEqual(summary['peak_context'], 350)
        self.assertEqual(summary['stop'], 'stop')
        self.assertEqual(summary['model_s'], 3.0)

    def test_summarize_rates_honor_thresholds_and_cache_hit(self):
        rows = [
            # decode counts (output >= 64); prefill counts (prefill set, fresh >= 512)
            {'input': 1000, 'cached': 400, 'output': 100, 'ttft_s': 0.5, 'decode_tps': 40.0, 'prefill_tps': 2000.0},
            # output < 64 and fresh 500 < 512: excluded from BOTH medians
            {'input': 600, 'cached': 100, 'output': 30, 'ttft_s': 0.2, 'decode_tps': 20.0, 'prefill_tps': 1500.0},
            # counts in both
            {'input': 2000, 'cached': 500, 'output': 200, 'ttft_s': 0.8, 'decode_tps': 60.0, 'prefill_tps': 3000.0},
            # output >= 64 so decode counts; prefill_tps None so prefill does not
            {'input': 500, 'cached': 500, 'output': 100, 'ttft_s': 0.3, 'decode_tps': 50.0, 'prefill_tps': None},
        ]
        summary = run.summarize([], rows)
        self.assertEqual(summary['requests'], 4)
        self.assertEqual(summary['decode_tps_median'], 50.0)
        self.assertEqual(summary['prefill_tps_median'], 2500.0)
        self.assertEqual(summary['ttft_s_median'], 0.4)
        self.assertEqual(summary['cache_hit'], 0.366)

    def test_summarize_with_no_events_and_no_rows(self):
        summary = run.summarize([], [])
        self.assertEqual(summary['turns'], 0)
        self.assertEqual(summary['requests'], 0)
        self.assertIsNone(summary['stop'])
        self.assertIsNone(summary['decode_tps_median'])
        self.assertIsNone(summary['prefill_tps_median'])
        self.assertIsNone(summary['ttft_s_median'])


if __name__ == '__main__':
    unittest.main()