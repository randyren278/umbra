"""scripts/trust.py: each class's streak of clean agent merges, and what sets it back to 0."""
import importlib.util
import random
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('trust', Path(__file__).resolve().parent.parent / 'scripts/trust.py')
trust = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trust)


def pr(number, cls, merged=None, sent_back=None, shas=()):
    at = lambda day: day and f'2026-12-{day:02d}T00:00:00Z'
    return {'number': number, 'cls': cls, 'merged_at': at(merged), 'sent_back_at': at(sent_back), 'shas': set(shas)}


class TrustTests(unittest.TestCase):
    def test_clean_merges_count_per_class(self):
        state = trust.streaks([pr(1, 'tests', 1), pr(2, 'tests', 2), pr(3, 'ci', 3), pr(4, 'tests')], [])
        self.assertEqual((state['tests']['streak'], state['ci']['streak'], state['lint']['streak']), (2, 1, 0))

    def test_a_send_back_resets_its_class_only_and_its_later_merge_is_not_clean(self):
        state = trust.streaks([pr(1, 'tests', 1), pr(2, 'tests', 3, sent_back=2), pr(3, 'ci', 2), pr(4, 'tests', 4)], [])
        self.assertEqual(state['tests'], {'streak': 1, 'clean': 2, 'reset': '#2 sent back 2026-12-02'})
        self.assertEqual(state['ci']['streak'], 1)

    def test_a_revert_of_a_merge_or_any_of_its_commits_resets_when_it_lands(self):
        prs = [pr(1, 'bugfix', 1, shas=['m1', 'c1']), pr(2, 'bugfix', 2, shas=['m2']), pr(3, 'bugfix', 4, shas=['m3'])]
        state = trust.streaks(prs, [('2026-12-03T00:00:00Z', 'c1')])
        self.assertEqual(state['bugfix'], {'streak': 1, 'clean': 3, 'reset': '#1 reverted 2026-12-03'})
        self.assertEqual(trust.streaks(prs, [('2026-12-03T00:00:00Z', 'elsewhere')])['bugfix']['streak'], 3)

    def test_the_streak_is_the_clean_merges_since_the_last_reset(self):
        for seed in range(300):
            rand = random.Random(seed)
            prs = [pr(n, 'tests', rand.randint(1, 28), rand.choice([None, None, rand.randint(1, 28)]), [f's{n}'])
                   for n in range(rand.randint(0, 12))]
            reverts = [(f'2026-12-{rand.randint(1, 28):02d}T12:00:00Z', f's{rand.randrange(12)}') for _ in range(rand.randint(0, 2))]
            resets = [p['sent_back_at'] for p in prs if p['sent_back_at']] + [at for at, sha in reverts if any(sha in p['shas'] for p in prs)]
            last = max(resets, default='')
            want = sum(1 for p in prs if p['merged_at'] and not p['sent_back_at'] and p['merged_at'] > last)
            self.assertEqual(trust.streaks(prs, reverts)['tests']['streak'], want, seed)


if __name__ == '__main__':
    unittest.main()
