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

    def run_sh(self, *args, shard='0/1', lanes='1'):
        # UMBRA names an existing file, so run.sh builds nothing.
        env = dict(os.environ, UMBRA=shutil.which('true'), UMBRA_SHARD=shard, UMBRA_LANES=lanes)
        env.pop('UMBRA_SELECT', None)  # CI's own selection would filter this repo's suites
        return subprocess.run(['zsh', str(self.repo / 'tests' / 'run.sh'), *args], env=env,
                              capture_output=True, text=True, timeout=120)

    def test_a_failing_suite_is_reported_failed_and_fails_the_run(self):
        r = self.run_sh('--only', 'test_good', 'test_bad')
        summary = r.stdout.split('== summary', 1)[-1]
        self.assertRegex(summary, r'test_bad\.py\s+FAILED')
        self.assertRegex(summary, r'test_good\.py\s+passed')
        self.assertNotEqual(r.returncode, 0, r.stdout[-2000:])

    def test_only_runs_each_named_suite_once_in_lanes(self):
        (self.repo / 'tests' / 'test_good2.py').write_text(OK)
        r = self.run_sh('--only', 'test_good', 'test_bad', 'test_good2', lanes='2')
        summary = r.stdout.split('== summary', 1)[-1]
        self.assertEqual(sorted(re.findall(r'(test_\w+)\.py\s+(passed|FAILED)', summary)),
                         [('test_bad', 'FAILED'), ('test_good', 'passed'), ('test_good2', 'passed')])
        self.assertNotEqual(r.returncode, 0)

    def test_a_lane_that_dies_fails_the_run(self):
        # The suite kills its lane's shell, so nothing is reported for it.
        (self.repo / 'tests' / 'test_killer.py').write_text(
            'import os, signal\n'
            'os.kill(int(os.environ["LANE"]), signal.SIGKILL)\n')
        run = self.repo / 'tests' / 'run.sh'
        run.write_text(run.read_text().replace('( for s in ', '( zmodload zsh/system; export LANE=$sysparams[pid]; for s in '))
        r = self.run_sh('--only', 'test_killer', 'test_good', lanes='2')
        self.assertRegex(r.stderr, r'run\.sh: +1 of 2 suites reported')
        self.assertNotEqual(r.returncode, 0)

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


    def test_every_suite_that_starts_umbra_has_a_weight(self):
        # test_ahead had none, so its 124 s counted as 10 and one share ran past CI's time limit (corpus I21).
        table = re.search(r'^weights=\((.*?)\)$', (HERE / 'run.sh').read_text(), re.M | re.S).group(1)
        weighed = {pair.split(':')[0] for pair in table.split()} | {'test_umbra', 'test_daemon'}  # these two are split by test
        suites = {p.stem for p in HERE.glob('test_*.py') if re.search(r'^(import|from) test_umbra\b', p.read_text(), re.M)}
        self.assertIn('test_ahead', suites)
        self.assertEqual(suites - weighed, set())

    def test_a_suite_far_over_its_weight_fails_its_share(self):
        # test_database took 131 s and counted as 30, so one share ran past CI's time limit (corpus I22).
        script = self.repo / 'tests' / 'run.sh'
        script.write_text(script.read_text().replace('slack=30', 'slack=1').replace('weights=(', 'weights=(test_slow:0 ', 1))
        (self.repo / 'tests' / 'test_bad.py').unlink()
        (self.repo / 'tests' / 'test_slow.py').write_text(OK.replace('pass', '__import__("time").sleep(1.5)'))
        for name in ('test_umbra', 'test_daemon'):
            (self.repo / 'tests' / f'{name}.py').write_text(OK)
        (self.repo / 'tests' / 'smoke.sh').write_text('#!/bin/sh\nexit 0\n')
        (self.repo / 'tests' / 'smoke.sh').chmod(0o755)
        shares = [self.run_sh(shard=f'{i}/2') for i in (0, 1)]
        slow, other = sorted(shares, key=lambda r: 'test_slow.py' not in r.stdout)
        self.assertIn('run.sh: test_slow took 2s but its weight is 0', slow.stdout)
        self.assertEqual((slow.returncode, other.returncode), (1, 0), slow.stdout[-2000:] + other.stdout[-2000:])
        self.assertEqual(self.run_sh().returncode, 0, 'a whole run on one machine has no shares to keep even')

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
