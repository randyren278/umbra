"""Direct tests for tests/mutate.py's owners() and changed()."""
import hashlib
import unittest
from unittest.mock import patch

import mutate


class OwnersChangedTests(unittest.TestCase):
    def test_three_distinct_keys_dealt_in_order_of_first_appearance(self):
        lines = ['a = 1', 'b = 2', 'c = 3']
        found = [(0, 'swap', 'first'), (1, 'swap', 'second'), (2, 'swap', 'third')]
        owner = mutate.owners('F.swift', lines, found, 2)
        self.assertEqual(owner('a = 1', 'swap'), 0)
        self.assertEqual(owner('b = 2', 'swap'), 1)
        self.assertEqual(owner('c = 3', 'swap'), 0)

    def test_repeated_key_keeps_its_first_shard(self):
        lines = ['x = 1', 'x = 1', 'y = 2']
        found = [(2, 'swap', 'y first'), (0, 'swap', 'x first'), (1, 'swap', 'x again')]
        owner = mutate.owners('F.swift', lines, found, 3)
        self.assertEqual(owner('y = 2', 'swap'), 0)
        self.assertEqual(owner('x = 1', 'swap'), 1)

    def test_found_key_is_the_stripped_line(self):
        count = 3
        owner = mutate.owners('A.swift', ['    x = 1'], [(0, 'swap', 'm')], count)
        fallback = int(hashlib.sha256('A.swift\tx = 1\tswap'.encode()).hexdigest(), 16) % count
        self.assertEqual(owner('x = 1', 'swap'), 0)
        self.assertNotEqual(owner('x = 1', 'swap'), fallback)

    def test_same_line_with_two_mutations_gets_two_keys(self):
        lines = ['if a < b {']
        found = [(0, 'swap <', 'm1'), (0, 'swap >=', 'm2')]
        owner = mutate.owners('F.swift', lines, found, 2)
        self.assertEqual(owner('if a < b {', 'swap <'), 0)
        self.assertEqual(owner('if a < b {', 'swap >='), 1)

    def test_unlisted_key_falls_back_to_its_sha256(self):
        count = 3
        line, what = 'guard let x = y else { return }', 'swap'
        expected_a = int(hashlib.sha256(f'A.swift\t{line}\t{what}'.encode()).hexdigest(), 16) % count
        expected_b = int(hashlib.sha256(f'Delta.swift\t{line}\t{what}'.encode()).hexdigest(), 16) % count
        self.assertEqual(mutate.owners('A.swift', [], [], count)(line, what), expected_a)
        self.assertEqual(mutate.owners('Delta.swift', [], [], count)(line, what), expected_b)
        self.assertNotEqual(expected_a, expected_b)

    def test_count_one_means_every_key_is_shard_zero(self):
        owner = mutate.owners('F.swift', ['a = 1', 'b = 2'], [(0, 'swap', 'm')], 1)
        self.assertEqual(owner('a = 1', 'swap'), 0)
        self.assertEqual(owner('unlisted', 'swap'), 0)

    def changed_with(self, diff_text):
        """Calls mutate.changed() with subprocess.run patched, as (result, mock)."""
        with patch.object(mutate.subprocess, 'run') as run:
            run.return_value.stdout = diff_text
            return mutate.changed('Sources/X.swift', 'origin/main'), run

    def test_changed_returns_one_line_for_a_single_line_hunk(self):
        diff = ('diff --git a/Sources/X.swift b/Sources/X.swift\n'
                '@@ -3 +4 @@\n'
                '-let old = 1\n'
                '+let new = 2\n')
        result, _ = self.changed_with(diff)
        self.assertEqual(result, {4})

    def test_changed_unions_multi_line_hunks(self):
        one = ('@@ -3,2 +5,3 @@\n'
               '-let a = 1\n'
               '-let b = 2\n'
               '+let a = 10\n'
               '+let b = 20\n'
               '+let c = 30\n')
        result, _ = self.changed_with(one)
        self.assertEqual(result, {5, 6, 7})
        two = one + ('@@ -10 +14 @@\n'
                     '-let d = 4\n'
                     '+let d = 40\n')
        result, _ = self.changed_with(two)
        self.assertEqual(result, {5, 6, 7, 14})

    def test_changed_adds_nothing_for_a_pure_deletion_hunk(self):
        diff = ('@@ -3,2 +2,0 @@\n'
                '-let a = 1\n'
                '-let b = 2\n')
        result, _ = self.changed_with(diff)
        self.assertEqual(result, set())

    def test_changed_runs_git_diff_in_the_repo(self):
        _, run = self.changed_with('@@ -1 +1 @@\n-old\n+new\n')
        self.assertEqual(run.call_args.args[0],
                         ['git', 'diff', '-U0', '--no-color', 'origin/main...HEAD', '--', 'Sources/X.swift'])
        self.assertEqual(run.call_args.kwargs['cwd'], mutate.REPO)


if __name__ == '__main__':
    unittest.main()