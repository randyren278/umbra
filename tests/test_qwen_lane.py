"""scripts/qwen/run.py's fence and collapse detector, against a scripted stand-in for pi.

    python3 tests/test_qwen_lane.py [-v]
"""
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts/qwen'))
import run


def pi(events, linger=30):
    """A process that prints these pi events, one per line, then hangs as a stuck model would."""
    script = ''.join(f'print({json.dumps(json.dumps(e))}, flush=True)\n' for e in events) + f'import time; time.sleep({linger})\n'
    return subprocess.Popen([sys.executable, '-c', script], stdout=subprocess.PIPE, text=True)


def call(tool, args):
    return {'type': 'tool_execution_start', 'toolName': tool, 'args': args}


def turn(reasoning):
    return {'type': 'message_end', 'message': {'role': 'assistant', 'usage': {'reasoning': reasoning}}}


class WatchTests(unittest.TestCase):
    def watch(self, events, minutes=10, started=None):
        out = Path(tempfile.mkdtemp()) / 'events.jsonl'
        proc = pi(events)
        t = time.monotonic()
        events, _, why = run.watch(proc, out, minutes, started or time.time())
        self.assertLess(time.monotonic() - t, 20, 'the attempt was not killed')
        return why

    def test_the_same_call_nine_times_is_killed(self):
        why = self.watch([call('bash', {'command': 'od -c x'})] * 9)
        self.assertIn('same bash call', why)

    def test_eight_repeats_or_different_calls_are_not(self):
        out = Path(tempfile.mkdtemp()) / 'events.jsonl'
        proc = pi([call('bash', {'command': 'od -c x'})] * 8 + [call('bash', {'command': f'ls {i}'}) for i in range(20)], linger=0)
        self.assertIsNone(run.watch(proc, out, 10, time.time())[2])

    def test_ten_turns_without_thinking_are_killed(self):
        why = self.watch([turn(400)] + [turn(0)] * 10)
        self.assertIn('reasoning under', why)

    def test_a_turn_that_thinks_resets_the_count(self):
        out = Path(tempfile.mkdtemp()) / 'events.jsonl'
        proc = pi(([turn(0)] * 9 + [turn(300)]) * 3, linger=0)
        self.assertIsNone(run.watch(proc, out, 10, time.time())[2])

    def test_no_edit_within_the_budget_is_killed(self):
        why = self.watch([call('read', {'path': 'a'})], minutes=10, started=time.time() - 11 * 60)
        self.assertEqual(why, 'no edit within its budget')

    def test_twice_the_budget_is_killed_even_after_an_edit(self):
        why = self.watch([call('write', {'path': 'a'})], minutes=10, started=time.time() - 21 * 60)
        self.assertEqual(why, 'over twice its budget')


    def test_silence_after_an_edit_is_killed(self):
        # W2a-a1: pi waited on a server that had dropped its model, printing nothing for 20 minutes.
        silent, run.SILENT_S = run.SILENT_S, 2
        self.addCleanup(setattr, run, 'SILENT_S', silent)
        why = self.watch([call('write', {'path': 'a'})])
        self.assertEqual(why, 'no output for 2 s')


class FenceTests(unittest.TestCase):
    def matches(self, entry, path):
        return re.match(run.pattern(entry), str(run.ROOT / path)) is not None

    def test_a_file_entry_is_that_file_only(self):
        self.assertTrue(self.matches('scripts/lint.py', 'scripts/lint.py'))
        self.assertFalse(self.matches('scripts/lint.py', 'scripts/lint.pyc'))
        self.assertFalse(self.matches('scripts/lint.py', 'scripts/lintXpy'))

    def test_a_folder_entry_is_its_subtree(self):
        self.assertTrue(self.matches('docs/', 'docs/a/b.md'))
        self.assertTrue(self.matches('docs/', 'docs'))
        self.assertFalse(self.matches('docs/', 'docs2/a.md'))

    def test_a_task_may_narrow_but_not_widen_its_lane(self):
        lane = ['claims/', 'scripts/lint.py', 'Sources/*.swift']
        self.assertTrue(run.owned('claims/AGENTS.md.json', lane))
        self.assertTrue(run.owned('claims/docs/', lane))
        self.assertTrue(run.owned('Sources/Gate.swift', lane))
        self.assertFalse(run.owned('scripts/lint-baseline.txt', lane))
        self.assertFalse(run.owned('claims2/x.json', lane))
        self.assertFalse(run.owned('Sources/', lane))

    def test_a_star_is_one_segment(self):
        self.assertTrue(self.matches('Sources/*.swift', 'Sources/Gate.swift'))
        self.assertFalse(self.matches('Sources/*.swift', 'Sources/x/Gate.swift'))



class SandboxTests(unittest.TestCase):
    SUPPORT = Path.home() / 'Library/Application Support/Umbra'

    def write(self, name):
        """Whether lane.sb lets a process create this file in Umbra's support folder (removed again)."""
        path = self.SUPPORT / name
        code = 'import sys, os; open(sys.argv[1], "w").close(); os.remove(sys.argv[1])'
        return subprocess.run(['sandbox-exec', '-f', str(run.HERE / 'lane.sb'), sys.executable, '-c', code, str(path)],
                              capture_output=True).returncode == 0

    def test_throwaway_profiles_the_suites_name_are_writable(self):
        # U1-a1: test_units' SQL property opens records-unit-*.sqlite, which a lane could not create.
        for prefix in ('qwen', 'test', 'unit', 'golden', 'mcp', 'sdk'):
            with self.subTest(prefix=prefix):
                self.assertTrue(self.write(f'records-{prefix}-{os.getpid()}.sqlite'))

    def test_the_owners_files_are_not(self):
        self.assertFalse(self.write(f'probe-{os.getpid()}'))
        self.assertFalse(self.write(f'records-{os.getpid()}.sqlite'))

    def test_scratch_in_the_shared_tmp_is_not(self):
        # Q08-a1 put its scratch in /tmp and tried to rm -rf it there: run.py points TMPDIR into the worktree instead
        for folder in ('/tmp', '/private/tmp'):
            with self.subTest(folder=folder):
                self.assertFalse(self.write(Path(folder) / f'qwen-scratch-{os.getpid()}'))
        self.assertTrue(self.write(Path(tempfile.gettempdir()) / f'qwen-scratch-{os.getpid()}'))

    def connect(self, host, port):
        """What a lane process gets connecting to host:port: 'connected' or the errno's name."""
        code = ('import errno, socket, sys\ns = socket.socket(); s.settimeout(3)\n'
                'try: s.connect((sys.argv[1], int(sys.argv[2]))); print("connected")\n'
                'except OSError as e: print(errno.errorcode.get(e.errno, "timeout"))')
        return subprocess.run(['sandbox-exec', '-f', str(run.HERE / 'lane.sb'), sys.executable, '-c', code, host, str(port)],
                              capture_output=True, text=True).stdout.strip()

    def test_the_lane_reaches_this_mac(self):
        # the model server is 127.0.0.1:9949; test pages and daemons are local too
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            self.assertEqual(self.connect('127.0.0.1', listener.getsockname()[1]), 'connected')

    def test_the_lane_reaches_no_other_host(self):
        # GitHub, with whatever the keychain holds: refused before a packet leaves (192.0.2.1 is TEST-NET,
        # which no one answers, so an unfenced connect times out instead)
        self.assertEqual(self.connect('192.0.2.1', 443), 'EPERM')

if __name__ == '__main__':
    unittest.main()
