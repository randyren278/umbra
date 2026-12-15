"""scripts/ci_time.py: what counts as a run's time to green, and how the ceiling moves."""
import importlib.util
import random
import unittest
from pathlib import Path

import offline

offline.engage()
spec = importlib.util.spec_from_file_location('ci_time', Path(__file__).resolve().parent.parent / 'scripts/ci_time.py')
ci_time = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci_time)

def job(name, end, conclusion='success', start='2026-12-14T10:00:00Z'):
    return {'name': name, 'conclusion': conclusion, 'started_at': start, 'completed_at': end}


class TimeToGreenTests(unittest.TestCase):
    def test_a_run_is_timed_from_its_first_job_start_to_its_last_test_job(self):
        jobs = [job('check', '2026-12-14T10:01:00Z'), job('test (0/2)', '2026-12-14T10:12:00Z', start='2026-12-14T10:01:10Z'),
                job('test (1/2)', '2026-12-14T10:15:30Z', start='2026-12-14T10:01:10Z'), job('time', '2026-12-14T10:16:00Z', start='2026-12-14T10:15:40Z'),
                job('package', '2026-12-14T10:15:40Z', 'skipped', start='2026-12-14T09:59:00Z')]
        self.assertEqual(ci_time.to_green(jobs), 930)

    def test_a_run_whose_tests_failed_or_were_skipped_has_no_time(self):
        for bad in ('failure', 'skipped', 'cancelled'):
            jobs = [job('test (0/2)', '2026-12-14T10:12:00Z'), job('test (1/2)', '2026-12-14T10:13:00Z', bad)]
            self.assertIsNone(ci_time.to_green(jobs), bad)
        self.assertIsNone(ci_time.to_green([job('check', '2026-12-14T10:01:00Z')]))

    def test_the_ceiling_is_the_slowest_recent_run_plus_slack_under_the_cap(self):
        self.assertEqual(ci_time.ceiling(2000, [900, 950]), 950 + ci_time.SLACK)
        self.assertEqual(ci_time.ceiling(1056, [900, 1040]), 1056)
        self.assertEqual(ci_time.ceiling(1056, []), 1056)

    def test_the_ceiling_never_rises_by_more_than_its_slack_and_never_past_the_cap(self):
        # Only a run under the ceiling is green and joins the window, so the ceiling can't run away.
        rng = random.Random(7)
        window = [rng.uniform(800, 1000) for _ in range(ci_time.WINDOW)]
        for _ in range(2000):
            limit = ci_time.ceiling(1056, window)
            took = rng.uniform(700, 1100)
            if took <= limit:
                window = [took] + window[:-1]
                self.assertLessEqual(ci_time.ceiling(1056, window), min(1056, limit + ci_time.SLACK))
            self.assertLessEqual(ci_time.ceiling(1056, window), 1056)


if __name__ == '__main__':
    unittest.main()
