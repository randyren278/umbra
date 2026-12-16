"""Direct tests for scripts/ghread.py's retry rules, with gh and sleep faked."""
import importlib.util
import subprocess
import unittest
from pathlib import Path

import offline

ROOT = Path(__file__).resolve().parent.parent
offline.engage()  # ghread calls gh: no real gh may answer, even run alone (test_offline checks this)


class GhReadTests(unittest.TestCase):
    """Each test installs a fake subprocess.run that records argv and replays canned answers, and a
    fake sleep that records waits, so no real gh runs and nothing ever sleeps."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location('ghread', ROOT / 'scripts/ghread.py')
        self.ghread = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.ghread)
        self.calls = []
        self.waits = []
        self.results = []
        self.addCleanup(setattr, self.ghread.time, 'sleep', self.ghread.time.sleep)
        self.ghread.time.sleep = self.waits.append

    def fake(self, *answers):
        """Answers are (returncode, stdout, stderr) tuples, consumed one per call."""
        pending = list(answers)

        def run(argv, **kwargs):
            self.calls.append(list(argv))
            self.assertTrue(pending, 'ghread tried more times than the test allowed')
            code, stdout, stderr = pending.pop(0)
            result = subprocess.CompletedProcess(argv, code, stdout, stderr)
            self.results.append(result)
            return result

        self.addCleanup(setattr, self.ghread.subprocess, 'run', self.ghread.subprocess.run)
        self.ghread.subprocess.run = run

    def test_first_success_returns_at_once(self):
        self.fake((0, '{"ok": true}', ''))
        r = self.ghread.read('api', 'x')
        self.assertEqual(self.calls, [['gh', 'api', 'x']])
        self.assertEqual(self.waits, [])
        self.assertIs(r, self.results[0])
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, '{"ok": true}')

    def test_502_is_retried_then_success(self):
        self.fake((1, '', 'gh: HTTP 502: Bad Gateway (HTTP 502)'), (0, 'ok', ''))
        r = self.ghread.read('api', 'x')
        self.assertEqual(self.calls, [['gh', 'api', 'x'], ['gh', 'api', 'x']])
        self.assertEqual(self.waits, [2])
        self.assertIs(r, self.results[1])
        self.assertEqual(r.returncode, 0)

    def test_503_exhausts_four_tries(self):
        fail = (1, '', 'gh: HTTP 503: Service Unavailable (HTTP 503)')
        self.fake(fail, fail, fail, fail)
        r = self.ghread.read('api', 'x')
        self.assertEqual(self.calls, [['gh', 'api', 'x']] * 4)
        self.assertEqual(self.waits, [2, 4, 8])
        self.assertIs(r, self.results[3])
        self.assertEqual(r.returncode, 1)

    def test_dropped_connection_is_retried_like_5xx(self):
        fail = (1, '', 'error connecting to api.github.com')
        self.fake(fail, fail, (0, 'ok', ''))
        r = self.ghread.read('api', 'x')
        self.assertEqual(self.calls, [['gh', 'api', 'x']] * 3)
        self.assertEqual(self.waits, [2, 4])
        self.assertIs(r, self.results[2])
        self.assertEqual(r.returncode, 0)

    def test_4xx_fails_at_once(self):
        for code in (404, 403, 422):
            with self.subTest(code=code):
                self.calls.clear()
                self.waits.clear()
                self.results.clear()
                self.fake((1, '', f'gh: HTTP {code}: nope (HTTP {code})'))
                r = self.ghread.read('api', 'x')
                self.assertEqual(self.calls, [['gh', 'api', 'x']])
                self.assertEqual(self.waits, [])
                self.assertIs(r, self.results[0])
                self.assertEqual(r.returncode, 1)

    def test_429_is_retried_then_success(self):
        self.fake((1, '', 'gh: API rate limit exceeded (HTTP 429)'), (0, 'ok', ''))
        r = self.ghread.read('api', 'x')
        self.assertEqual(self.calls, [['gh', 'api', 'x']] * 2)
        self.assertEqual(self.waits, [2])
        self.assertIs(r, self.results[1])
        self.assertEqual(r.returncode, 0)

    def test_bare_404_in_text_is_retried(self):
        self.fake((1, '', 'gh: run 404123 failed'), (0, 'ok', ''))
        r = self.ghread.read('api', 'x')
        self.assertEqual(self.calls, [['gh', 'api', 'x']] * 2)
        self.assertEqual(self.waits, [2])
        self.assertIs(r, self.results[1])
        self.assertEqual(r.returncode, 0)

    def test_500_in_paren_form_is_retried_not_4xx(self):
        self.fake((1, '', 'gh: HTTP 500: Internal Server Error (HTTP 500)'), (0, 'ok', ''))
        r = self.ghread.read('api', 'x')
        self.assertEqual(self.calls, [['gh', 'api', 'x']] * 2)
        self.assertEqual(self.waits, [2])
        self.assertIs(r, self.results[1])
        self.assertEqual(r.returncode, 0)


if __name__ == '__main__':
    unittest.main()