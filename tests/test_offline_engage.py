"""Direct tests for tests/offline.py's engage(): every GitHub token removed, a fresh empty
GH_CONFIG_DIR registered for atexit, the offline gh first on PATH exactly once, and the fake gh refusing."""
import os
import shutil
import subprocess
import unittest
from unittest import mock

import offline


class OfflineEngageTests(unittest.TestCase):
    def setUp(self):
        self.saved_env = dict(os.environ)
        patcher = mock.patch.object(offline.atexit, 'register')
        self.register = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._restore)

    def _restore(self):
        for call in self.register.call_args_list:
            shutil.rmtree(call.args[1], ignore_errors=True)
        os.environ.clear()
        os.environ.update(self.saved_env)

    def test_engage_removes_every_github_token(self):
        os.environ['GH_TOKEN'] = 'x'
        os.environ['GITHUB_TOKEN'] = 'x'
        os.environ['GH_ENTERPRISE_TOKEN'] = 'x'
        os.environ['GITHUB_ENTERPRISE_TOKEN'] = 'x'
        os.environ['KEEP_ME'] = 'x'
        offline.engage()
        for name in ('GH_TOKEN', 'GITHUB_TOKEN', 'GH_ENTERPRISE_TOKEN', 'GITHUB_ENTERPRISE_TOKEN'):
            self.assertNotIn(name, os.environ)
        self.assertEqual(os.environ['KEEP_ME'], 'x')

    def test_engage_with_no_token_set_does_not_raise(self):
        for name in ('GH_TOKEN', 'GITHUB_TOKEN', 'GH_ENTERPRISE_TOKEN', 'GITHUB_ENTERPRISE_TOKEN'):
            os.environ.pop(name, None)
        self.assertIsNone(offline.engage())

    def test_config_dir_is_fresh_empty_and_registered_with_atexit(self):
        offline.engage()
        first = os.environ['GH_CONFIG_DIR']
        self.assertTrue(os.path.isdir(first))
        self.assertEqual(os.listdir(first), [])
        self.assertTrue(os.path.basename(first).startswith('gh-offline-'))
        offline.engage()
        second = os.environ['GH_CONFIG_DIR']
        self.assertNotEqual(first, second)
        self.assertTrue(os.path.isdir(second))
        self.assertEqual(os.listdir(second), [])
        self.assertTrue(os.path.basename(second).startswith('gh-offline-'))
        self.register.assert_called_with(shutil.rmtree, second, True)

    def test_path_gets_fake_first_exactly_once(self):
        os.environ['PATH'] = os.pathsep.join(p for p in os.environ['PATH'].split(os.pathsep) if p != str(offline.FAKE))
        before = os.environ['PATH']
        offline.engage()
        path = os.environ['PATH']
        self.assertTrue(path.startswith(str(offline.FAKE) + os.pathsep))
        self.assertEqual(path[len(str(offline.FAKE)) + len(os.pathsep):], before)
        offline.engage()
        offline.engage()
        parts = os.environ['PATH'].split(os.pathsep)
        self.assertEqual(parts.count(str(offline.FAKE)), 1)

    def test_fake_gh_refuses(self):
        result = subprocess.run([str(offline.FAKE / 'gh'), 'api', 'user'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 97)
        self.assertIn('tests never do', result.stderr)


if __name__ == '__main__':
    unittest.main()