"""The daemon's concurrency protocols as executable specs (tests/models/): every interleaving of each
fixed protocol holds its invariants, and each fix turned off brings back the bug it prevents.

    python3 tests/test_models.py
"""
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / 'models'))
import cursor  # noqa: E402
import lifecycle  # noqa: E402
import sitelock  # noqa: E402


class Models(unittest.TestCase):
    def holds(self, result):
        states, bad, steps = result
        self.assertIsNone(bad, '\n'.join(steps))
        self.assertGreater(states, 10)

    def breaks(self, result, why):
        states, bad, steps = result
        self.assertIsNotNone(bad, 'the checker no longer finds this bug')
        self.assertIn(why, bad)

    def test_a_sites_turn(self):
        self.holds(sitelock.model())
        self.breaks(sitelock.model(barge=True, crash=True, timeout=False, order=False), 'daemon crash')
        self.breaks(sitelock.model(barge=True, timeout=False), 'first come first served')
        self.breaks(sitelock.model(snapshot=True, timeout=False), 'lost update')
        self.breaks(sitelock.model(unguarded=True), 'lost update')

    def test_a_triggers_cursor(self):
        self.holds(cursor.model())
        self.breaks(cursor.model(last_first=False), 'never delivered')

    def test_idle_exit_against_an_arriving_client(self):
        self.holds(lifecycle.model())
        self.breaks(lifecycle.model(counted=False), "client ends 'closed'")
        self.breaks(lifecycle.model(waits=False), "client ends 'waiting'")


if __name__ == '__main__':
    unittest.main()
