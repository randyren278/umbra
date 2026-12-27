"""tests/run.sh itself: a suite that fails is reported FAILED and fails the run, in every mode.
Runs a copy of run.sh in a scratch repo layout, so no real suite or build is involved. And the
mutation gate's CI workflow runs when any file it gates, or any test that pins one, changes. And the
feature map (scripts/verify.py) gives every command one feature and every suite a feature.

    python3 tests/test_runner.py [-v]
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
OK = 'import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\nunittest.main()\n'
BAD = 'import unittest\nclass T(unittest.TestCase):\n    def test_bad(self): self.fail("expected")\nunittest.main()\n'


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / 'tests').mkdir()
        shutil.copy(HERE / 'run.sh', self.repo / 'tests' / 'run.sh')
        (self.repo / 'tests' / 'test_good.py').write_text(OK)
        (self.repo / 'tests' / 'test_bad.py').write_text(BAD)

    def run_sh(self, *args):
        # UMBRA names an existing file, so run.sh builds nothing.
        env = dict(os.environ, UMBRA=shutil.which('true'), UMBRA_SHARD='0/1')
        env.pop('UMBRA_SELECT', None)  # CI's own selection would filter this repo's suites
        return subprocess.run(['zsh', str(self.repo / 'tests' / 'run.sh'), *args], env=env,
                              capture_output=True, text=True, timeout=120)

    def test_a_failing_suite_is_reported_failed_and_fails_the_run(self):
        r = self.run_sh('--only', 'test_good', 'test_bad')
        summary = r.stdout.split('== summary', 1)[-1]
        self.assertRegex(summary, r'test_bad\.py\s+FAILED')
        self.assertRegex(summary, r'test_good\.py\s+passed')
        self.assertNotEqual(r.returncode, 0, r.stdout[-2000:])

    def test_every_test_prints_its_seconds(self):
        # The flake table reads each test's time from CI's logs: unittest's --durations 0, in every suite.
        (self.repo / 'tests' / 'test_slow.py').write_text(
            'import time, unittest\nclass T(unittest.TestCase):\n    def test_slow(self): time.sleep(0.02)\nunittest.main()\n')
        r = self.run_sh('--only', 'test_slow')
        self.assertRegex(r.stdout, r'\d+\.\d+s\s+test_slow \(', r.stdout[-2000:])

    def test_passing_suites_pass_the_run(self):
        r = self.run_sh('--only', 'test_good')
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])

    def test_the_whole_run_runs_every_suite_even_one_with_no_weight(self):
        (self.repo / 'tests' / 'test_bad.py').unlink()
        for name in ('test_umbra', 'test_daemon', 'test_unweighed'):
            (self.repo / 'tests' / f'{name}.py').write_text(OK)
        (self.repo / 'tests' / 'smoke.sh').write_text('#!/bin/sh\nexit 0\n')
        (self.repo / 'tests' / 'smoke.sh').chmod(0o755)
        r = self.run_sh()
        summary = r.stdout.split('== summary', 1)[-1]
        for name in ('test_good', 'test_unweighed', 'test_umbra', 'test_daemon'):
            self.assertRegex(summary, name + r'\.py\s+passed')
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])


    def test_each_whole_suite_runs_all_its_tests_on_the_share_it_is_dealt(self):
        # Like test_umbra.ShareLoader: a suite keeps only every Nth test under UMBRA_SHARD=i/N.
        split = ('import os, unittest\nclass T(unittest.TestCase):\n'
                 + ''.join(f'    def test_{n}(self): open(os.environ["RAN"], "a").write("{n}\\n")\n' for n in range(4))
                 + 'i, n = map(int, os.environ["UMBRA_SHARD"].split("/"))\n'
                 + 'tests = sorted(unittest.defaultTestLoader.loadTestsFromTestCase(T), key=lambda t: t.id())[i::n]\n'
                 + 'raise SystemExit(not unittest.TextTestRunner().run(unittest.TestSuite(tests)).wasSuccessful())\n')
        (self.repo / 'tests' / 'test_bad.py').unlink()
        (self.repo / 'tests' / 'test_whole.py').write_text(split)
        for name in ('test_umbra', 'test_daemon'):
            (self.repo / 'tests' / f'{name}.py').write_text(OK)
        (self.repo / 'tests' / 'smoke.sh').write_text('#!/bin/sh\nexit 0\n')
        (self.repo / 'tests' / 'smoke.sh').chmod(0o755)
        ran = self.repo / 'ran'
        for share in ('0/2', '1/2'):
            env = dict(os.environ, UMBRA=shutil.which('true'), UMBRA_SHARD=share, RAN=str(ran))
            env.pop('UMBRA_SELECT', None)  # CI's own selection would filter this repo's suites
            subprocess.run(['zsh', str(self.repo / 'tests' / 'run.sh')], env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(sorted(ran.read_text().split()), ['0', '1', '2', '3'], 'every test of a dealt suite runs once')

    def lanes_run(self, share='0/1', **bodies):
        """run.sh in two lanes over test_umbra and test_daemon (4 tests each, split by UMBRA_SHARD) and bodies."""
        split = ('import os, time, unittest\nclass T(unittest.TestCase):\n'
                 + ''.join(f'    def test_{n}(self): open(os.environ["RAN"], "a").write(f"{{NAME}}.{n}\\n")\n' for n in range(4))
                 + 'NAME = os.path.basename(__file__)[:-3]\n'
                 + 'i, n = map(int, os.environ["UMBRA_SHARD"].split("/"))\n'
                 + 'tests = sorted(unittest.defaultTestLoader.loadTestsFromTestCase(T), key=lambda t: t.id())[i::n]\n'
                 + 'raise SystemExit(not unittest.TextTestRunner().run(unittest.TestSuite(tests)).wasSuccessful())\n')
        (self.repo / 'tests' / 'test_bad.py').unlink(missing_ok=True)
        for name in ('test_umbra', 'test_daemon'):
            (self.repo / 'tests' / f'{name}.py').write_text(split)
        for name, body in bodies.items():
            (self.repo / 'tests' / f'{name}.py').write_text(body)
        (self.repo / 'tests' / 'smoke.sh').write_text('#!/bin/sh\necho smoke >> $RAN\n')
        (self.repo / 'tests' / 'smoke.sh').chmod(0o755)
        env = dict(os.environ, UMBRA=shutil.which('true'), UMBRA_SHARD=share, UMBRA_LANES='2', RAN=str(self.repo / 'ran'))
        env.pop('UMBRA_SELECT', None)  # CI's own selection would filter this repo's suites
        return subprocess.run(['zsh', str(self.repo / 'tests' / 'run.sh')], env=env, capture_output=True, text=True, timeout=120)

    def test_lanes_run_every_test_once_across_the_shares(self):
        for share in ('0/2', '1/2'):
            r = self.lanes_run(share)
            self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        self.assertEqual(sorted((self.repo / 'ran').read_text().split()),
                         ['smoke'] + [f'test_{s}.{n}' for s in ('daemon', 'umbra') for n in range(4)])

    def test_a_failure_in_any_lane_or_after_them_fails_the_run(self):
        for name in ('test_failing', 'test_speed'):  # dealt to a lane; run alone after the lanes
            with self.subTest(suite=name):
                r = self.lanes_run(**{name: BAD})
                self.assertRegex(r.stdout.split('== summary', 1)[-1], name + r'\.py\s+FAILED')
                self.assertNotEqual(r.returncode, 0)
                (self.repo / 'tests' / f'{name}.py').unlink()

    def test_a_lane_that_dies_fails_the_run(self):
        # The suite kills the shell that runs its lane, so nothing says it failed.
        r = self.lanes_run(test_keepalive='import os\n'
                           'os.kill(os.getppid(), 9)\n')
        self.assertRegex(r.stderr, r'run\.sh: +\d+ of 7 suites reported')
        self.assertNotEqual(r.returncode, 0)

    def test_lanes_overlap_and_a_suite_that_reads_the_machine_overlaps_none(self):
        # Each of the two waits for the other to start, so both pass only at once; the third needs both ended,
        # and one lane is free 2 s before the other.
        body = ('import os, time, unittest\nfrom pathlib import Path\nHERE = Path(__file__).parent\n'
                'class T(unittest.TestCase):\n    def test_t(self):\n')
        meet = body + ('        (HERE / "{0}.started").touch()\n        end = time.monotonic() + 60\n'
                       '        while not (HERE / "{1}.started").exists() and time.monotonic() < end: time.sleep(0.01)\n'
                       '        self.assertTrue((HERE / "{1}.started").exists())\n        time.sleep({2})\n        (HERE / "{0}.ended").touch()\nunittest.main()\n')
        r = self.lanes_run(test_keepalive=meet.format('one', 'two', 2), test_compile=meet.format('two', 'one', 0),
                           test_headroom=body + '        self.assertEqual(len(list(HERE.glob("*.ended"))), 2)\nunittest.main()\n')
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])


class MutationWorkflowTests(unittest.TestCase):
    def test_the_workflow_runs_when_a_gated_file_or_its_tests_change(self):
        workflow = (HERE.parent / '.github/workflows/mutate.yml').read_text()
        [gated] = re.findall(r"grep -xE '([^']+)'", workflow)
        needed = {'tests/mutants.json', 'tests/mutate.py'}
        for file, entry in json.loads((HERE / 'mutants.json').read_text()).items():
            needed |= {file} | set(re.findall(r'tests/\w+\.py', entry['test']))
        missed = {path for path in needed if not re.fullmatch(gated, path)}
        self.assertEqual(missed, set(), "add these to the gated job's pattern in .github/workflows/mutate.yml")



class FeatureMapTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(HERE.parent / 'scripts'))
        import verify
        self.verify = verify
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / 'tests/golden').mkdir(parents=True)
        (self.root / 'tests/golden/schema.json').write_text(json.dumps({'commands': [{'name': 'open'}, {'name': 'click'}]}))
        for name in ('test_daemon', 'test_surface'):
            (self.root / f'tests/{name}.py').write_text('')

    def problems(self, features):
        return self.verify.problems(self.root, features)

    def test_the_real_map_holds(self):
        self.assertEqual(self.verify.problems(HERE.parent, json.loads((HERE.parent / 'tests/features.json').read_text())), [])

    def test_each_gap_is_named(self):
        whole = ['mcp_conformance', 'smoke', 'test_daemon', 'test_surface']
        self.assertEqual(self.problems({'a': {'commands': ['open', 'click'], 'tests': whole}}), [])
        self.assertEqual(self.problems({'a': {'commands': ['open'], 'tests': whole}}), ['click: no feature owns it'])
        self.assertEqual(self.problems({'a': {'commands': ['open', 'click'], 'tests': whole}, 'b': {'commands': ['click'], 'tests': []}}),
                         ['click: owned by a, b; one feature only'])
        self.assertEqual(self.problems({'a': {'commands': ['open', 'click', 'tap'], 'tests': whole}}), ['tap: not a command'])
        self.assertEqual(self.problems({'a': {'commands': ['open', 'click'], 'tests': whole + ['test_gone']}}), ['a: test_gone is not a suite'])
        self.assertEqual(self.problems({'a': {'commands': ['open', 'click'], 'tests': whole[1:]}}), ['mcp_conformance: no feature lists this suite'])


if __name__ == '__main__':
    unittest.main()
