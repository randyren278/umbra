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
        return subprocess.run(['zsh', str(self.repo / 'tests' / 'run.sh'), *args], env=env,
                              capture_output=True, text=True, timeout=120)

    def test_a_failing_suite_is_reported_failed_and_fails_the_run(self):
        r = self.run_sh('--only', 'test_good', 'test_bad')
        summary = r.stdout.split('== summary', 1)[-1]
        self.assertRegex(summary, r'test_bad\.py\s+FAILED')
        self.assertRegex(summary, r'test_good\.py\s+passed')
        self.assertNotEqual(r.returncode, 0, r.stdout[-2000:])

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


class MutationWorkflowTests(unittest.TestCase):
    def test_the_workflow_runs_when_a_gated_file_or_its_tests_change(self):
        workflow = (HERE.parent / '.github/workflows/mutate.yml').read_text()
        paths = set(re.findall(r'^      - (\S+)$', workflow, re.M))
        needed = {'tests/mutants.json', 'tests/mutate.py'}
        for file, entry in json.loads((HERE / 'mutants.json').read_text()).items():
            needed |= {file} | set(re.findall(r'tests/\w+\.py', entry['test']))
        self.assertEqual(needed - paths, set(), 'add these to the pull_request paths of .github/workflows/mutate.yml')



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
