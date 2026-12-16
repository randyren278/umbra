"""Sources/Gate.swift (and the Clock.swift its timer uses), compiled with tests/gate_unit.swift: every interleaving of three callers for one
site's turn (arrivals, handoffs, releases, a second release and timeouts) against a reference model,
plus Once's single reply.

    python3 tests/test_gate.py
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parent.parent


class GateTests(unittest.TestCase):
    def test_every_interleaving_of_three_callers(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / 'gate-unit'
            sources = [REPO / 'Sources/Gate.swift', REPO / 'Sources/Clock.swift', REPO / 'tests/gate_unit.swift']
            build = subprocess.run(['xcrun', 'swiftc', '-O', '-o', str(binary), *map(str, sources)],
                                   capture_output=True, text=True, timeout=120)
            self.assertEqual(build.returncode, 0, build.stderr)
            run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=30, env={'UMBRA_CHECK': '1'})
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn('first come first served', run.stdout)
            self.assertEqual(run.stderr, 'invariant: fixture replied twice\n', 'Once reports a second reply, once')


if __name__ == '__main__':
    unittest.main()
