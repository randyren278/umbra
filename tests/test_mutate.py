"""tests/mutate.py's gate: a survivor it doesn't list fails and is named, a listed one that no longer
survives fails, shards split the mutants without losing or repeating one, and --since mutates only
the lines a branch changed. Runs a copy of mutate.py in a scratch git repo against a three-line
Swift file whose "test" is a grep, so no build runs: about a second.

    python3 tests/test_mutate.py [-v]
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = 'func f(a: Int) -> Bool {\n    if a == 1 { return true }\n    return a < 3\n}\n'
# Kills only `== -> !=` on line 2: `true -> false` (line 2) and `< -> <=` (line 3) survive.
TEST = "grep -q 'a == 1' Sources/X.swift"
LISTED = [{'line': 'if a == 1 { return true }', 'mutant': 'true -> false', 'why': 'the grep reads no value'},
          {'line': 'return a < 3', 'mutant': '< -> <=', 'why': 'the grep reads no value'}]


class GateTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='umbra-mutate-'))
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / 'tests').mkdir()
        (self.root / 'Sources').mkdir()
        shutil.copy(HERE / 'mutate.py', self.root / 'tests/mutate.py')
        (self.root / 'Sources/X.swift').write_text(SOURCE)
        self.git('init', '-q', '-b', 'main')
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'base')

    def git(self, *args):
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args], cwd=self.root, check=True, capture_output=True)

    def gate(self, survivors, *flags):
        (self.root / 'tests/mutants.json').write_text(json.dumps({'Sources/X.swift': {'test': TEST, 'build': [], 'survivors': survivors}}))
        r = subprocess.run([sys.executable, 'tests/mutate.py', '--gate', 'tests/mutants.json', *flags], cwd=self.root, capture_output=True, text=True)
        r.ran = re.findall(r'^\[\d+/\d+ .*?\] Sources/X\.swift:(\d+): (.+?): (killed|SURVIVED|does not compile)', r.stdout, re.M)
        return r

    def test_every_survivor_listed_passes_without_a_build(self):
        r = self.gate(LISTED)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(r.ran), [('2', '== -> !=', 'killed'), ('2', 'true -> false', 'SURVIVED'), ('3', '< -> <=', 'SURVIVED')])

    def test_an_unlisted_survivor_fails_and_is_named(self):
        r = self.gate(LISTED[1:])
        self.assertEqual(r.returncode, 1)
        self.assertIn('true -> false survived 1x on `if a == 1 { return true }`', r.stdout)

    def test_a_stale_entry_fails_and_is_named(self):
        r = self.gate(LISTED + [{'line': 'return a > 9', 'mutant': '> -> >=', 'why': 'planted'}])
        self.assertEqual(r.returncode, 1)
        self.assertIn('> -> >= on `return a > 9` is listed as a survivor but no longer survives', r.stdout)

    def test_shards_run_each_mutant_once_and_each_judges_its_own_entries(self):
        stale = {'line': 'return a > 9', 'mutant': '> -> >=', 'why': 'planted'}
        whole = sorted(self.gate(LISTED).ran)
        shards = [self.gate(LISTED + [stale], '--shard', f'{i}/3') for i in range(3)]
        self.assertEqual(sorted(m for r in shards for m in r.ran), whole)
        self.assertEqual(sum(r.returncode for r in shards), 1, 'exactly one shard owns the stale entry')
        self.assertTrue(any('return a > 9' in r.stdout for r in shards))

    def test_since_mutates_only_the_changed_lines_and_never_judges_entries(self):
        (self.root / 'Sources/X.swift').write_text(SOURCE.replace('a < 3', 'a < 4'))
        self.git('commit', '-q', '-am', 'change')
        r = self.gate(LISTED + [{'line': 'return a > 9', 'mutant': '> -> >=', 'why': 'planted'}], '--since', 'HEAD~1')
        self.assertEqual(r.ran, [('3', '< -> <=', 'SURVIVED')])
        self.assertEqual(r.returncode, 1, 'the changed line is a new survivor')
        self.assertIn('< -> <= survived 1x on `return a < 4`', r.stdout)
        self.assertNotIn('no longer survives', r.stdout, 'stale entries are the full run\'s to judge')
        listed = self.gate(LISTED + [{'line': 'return a < 4', 'mutant': '< -> <=', 'why': 'the grep reads no value'}], '--since', 'HEAD~1')
        self.assertEqual(listed.returncode, 0, listed.stdout)

    def gate_entry(self, **entry):
        (self.root / 'tests/mutants.json').write_text(json.dumps({'Sources/X.swift': {'test': TEST, 'build': [], 'survivors': LISTED, **entry}}))
        return subprocess.run([sys.executable, 'tests/mutate.py', '--gate', 'tests/mutants.json'], cwd=self.root, capture_output=True, text=True)

    def test_a_build_that_fails_without_a_mutant_stops_the_gate(self):
        r = self.gate_entry(build=['units'])  # this scratch repo has no tests/test_units.py
        self.assertEqual(r.returncode, 1)
        self.assertIn('Sources/X.swift: the build fails with no mutant', r.stdout)
        self.assertNotIn('does not compile', r.stdout, 'no mutant runs on a build that never worked')

    def test_a_test_that_fails_without_a_mutant_stops_the_gate(self):
        r = self.gate_entry(test='false')
        self.assertEqual(r.returncode, 1)
        self.assertIn('Sources/X.swift: `false` fails with no mutant', r.stdout)
        self.assertNotIn('killed', r.stdout, 'a test that always fails kills nothing')

    def test_since_with_no_changed_gated_line_runs_nothing(self):
        r = self.gate(LISTED, '--since', 'HEAD')
        self.assertEqual((r.returncode, r.ran), (0, []), r.stdout)


if __name__ == '__main__':
    unittest.main()
