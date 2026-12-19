"""Direct tests for mutate.py's run(), builds(), environment() and unmutated()."""
import os
import subprocess
import sys
import unittest
from unittest import mock

import mutate


class MutateRunTests(unittest.TestCase):
    def test_run_returns_returncode_and_passes_the_arguments(self):
        with mock.patch.object(mutate.subprocess, 'run', return_value=mock.Mock(returncode=3)) as fake:
            self.assertEqual(mutate.run('echo hi', {'Q87': 'x'}, 7), 3)
        self.assertEqual(fake.call_args.args, ('echo hi',))
        self.assertEqual(fake.call_args.kwargs['shell'], True)
        self.assertEqual(fake.call_args.kwargs['cwd'], mutate.REPO)
        self.assertEqual(fake.call_args.kwargs['env'], {'Q87': 'x'})
        self.assertEqual(fake.call_args.kwargs['timeout'], 7)

    def test_run_returns_timeout_when_the_subprocess_times_out(self):
        with mock.patch.object(mutate.subprocess, 'run', side_effect=subprocess.TimeoutExpired('x', 1)):
            self.assertEqual(mutate.run('echo hi', {}, 1), 'timeout')

    def test_builds_lists_commands_in_order(self):
        self.assertEqual(mutate.builds(['app', 'units']),
                         [['make', '-s', 'dev'], [sys.executable, 'tests/test_units.py', '--build', str(mutate.UNITS)]])
        self.assertEqual(mutate.builds([]), [])

    def test_environment_app_has_umbra_and_keeps_the_environment(self):
        with mock.patch.dict(os.environ, {'Q87_KEEP': 'x'}):
            env = mutate.environment(['app'])
        self.assertEqual(env['UMBRA'], str(mutate.REPO / 'build-dev/Umbra.app/Contents/MacOS/umbra'))
        self.assertNotIn('UMBRA_UNITS', env)
        self.assertEqual(env['Q87_KEEP'], 'x')

    def test_environment_units_adds_umbra_units(self):
        env = mutate.environment(['app', 'units'])
        self.assertEqual(env['UMBRA_UNITS'], str(mutate.UNITS))

    def test_unmutated_build_failure_skips_the_test(self):
        with mock.patch.object(mutate.subprocess, 'run',
                               side_effect=[mock.Mock(returncode=0), mock.Mock(returncode=1)]) as fake:
            with mock.patch.object(mutate, 'run') as mut_run:
                self.assertEqual(mutate.unmutated('T', 7, ['app', 'units']),
                                 'the build fails with no mutant')
        self.assertEqual(fake.call_count, 2)
        mut_run.assert_not_called()

    def test_unmutated_test_failure_names_the_test(self):
        for result in (1, 'timeout'):
            with self.subTest(result=result):
                build_ok = mock.patch.object(mutate.subprocess, 'run', side_effect=[mock.Mock(returncode=0)])
                test_result = mock.patch.object(mutate, 'run', return_value=result)
                with build_ok, test_result:
                    self.assertEqual(mutate.unmutated('T', 7, ['app']), '`T` fails with no mutant')

    def test_unmutated_returns_none_when_build_and_test_pass(self):
        with mock.patch.object(mutate.subprocess, 'run', side_effect=[mock.Mock(returncode=0)]):
            with mock.patch.object(mutate, 'run', return_value=0):
                self.assertIsNone(mutate.unmutated('T', 7, ['app']))


if __name__ == '__main__':
    unittest.main()