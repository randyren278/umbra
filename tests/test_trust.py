"""scripts/trust.py: per class, which merges were first-try clean, the fail rate, and the streak."""
import importlib.util
import random
import unittest
from pathlib import Path

import offline

offline.engage()
spec = importlib.util.spec_from_file_location('trust', Path(__file__).resolve().parent.parent / 'scripts/trust.py')
trust = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trust)

AGENT, HUMAN, OLD = 'fix\n\nAgent: claude-code', 'fix', 'fix'


def at(day):
    return day and f'2026-12-{day:02d}T12:00:00Z'


def pr(number, cls, merged=None, sent_back=None, commits=((AGENT, 20),)):
    shas = [f'{number}c{i}' for i in range(len(commits))]
    return {'number': number, 'cls': cls, 'merged_at': at(merged), 'sent_back_at': at(sent_back), 'shas': {f'{number}m', *shas},
            'commits': [{'sha': sha, 'message': message, 'at': at(day)} for sha, (message, day) in zip(shas, commits)]}


class TrustTests(unittest.TestCase):
    def test_agent_merges_count_per_class(self):
        table, verdicts = trust.judge([pr(1, 'tests', 20), pr(2, 'tests', 21), pr(3, 'ci', 22), pr(4, 'tests')], [])
        self.assertEqual([table[c]['streak'] for c in ('tests', 'ci', 'lint')], [2, 1, 0])
        self.assertEqual((table['tests']['merged'], table['tests']['clean'], table['tests']['fail rate']), (2, 2, 0))
        self.assertIsNone(table['lint']['fail rate'])
        self.assertNotIn(4, verdicts)

    def test_a_send_back_resets_its_class_when_labeled_and_its_merge_is_not_clean(self):
        table, verdicts = trust.judge([pr(1, 'tests', 20), pr(2, 'tests', 23, sent_back=21), pr(3, 'ci', 22), pr(4, 'tests', 24)], [])
        self.assertEqual(verdicts[2], (['sent back'], False))
        self.assertEqual(table['tests'], {'merged': 3, 'clean': 2, 'fail rate': 1 / 3, 'streak': 1, 'reset': '#2 sent back 2026-12-23',
                                          'failures': [(at(21), '#2 sent back 2026-12-21'), (at(23), '#2 sent back 2026-12-23')]})
        self.assertEqual(table['ci']['streak'], 1)

    def test_a_pull_request_sent_back_and_closed_resets_without_a_merge(self):
        table, _ = trust.judge([pr(1, 'lint', 20), pr(2, 'lint', None, sent_back=21)], [])
        self.assertEqual((table['lint']['merged'], table['lint']['streak'], table['lint']['reset']), (1, 0, '#2 sent back 2026-12-21'))

    def test_a_revert_of_its_merge_or_any_commit_fails_it_and_resets_when_it_lands(self):
        prs = [pr(1, 'bugfix', 20, commits=((AGENT, 20), (AGENT, 20))), pr(2, 'bugfix', 21), pr(3, 'bugfix', 23)]
        table, verdicts = trust.judge(prs, [(at(22), '1c1')])
        self.assertEqual(verdicts[1], (['reverted'], False))
        self.assertEqual((table['bugfix']['clean'], table['bugfix']['streak'], table['bugfix']['reset']), (2, 1, '#1 reverted 2026-12-22'))
        self.assertEqual(trust.judge(prs, [(at(22), 'elsewhere')])[0]['bugfix']['streak'], 3)

    def test_a_commit_without_the_agent_trailer_is_a_humans_and_one_before_trailers_is_unknown(self):
        table, verdicts = trust.judge([pr(1, 'tests', 20, commits=((AGENT, 20), (HUMAN, 20))), pr(2, 'tests', 21, commits=((OLD, 1), (AGENT, 20)))], [])
        self.assertEqual(verdicts[1], (['human commit 1c1'], False))
        self.assertEqual(verdicts[2], ([], True))
        self.assertEqual((table['tests']['clean'], table['tests']['streak']), (1, 1))

    def test_randys_word_settles_the_unknown_human_check(self):
        _, verdicts = trust.judge([pr(11, 'tests', 20, commits=((OLD, 1),)), pr(12, 'tests', 21, commits=((OLD, 1),))], [])
        self.assertEqual((verdicts[11], verdicts[12]), (([], False), ([], True)))

    def test_an_early_commit_with_the_trailer_is_known_to_be_an_agents(self):
        _, verdicts = trust.judge([pr(17, 'tests', 20, commits=((AGENT, 1),))], [])
        self.assertEqual(verdicts[17], ([], False))

    def test_the_first_finished_run_on_the_branchs_commits_decides_first_run_green(self):
        def run(sha, conclusion, day):
            return {'head_sha': sha, 'conclusion': conclusion, 'created_at': at(day)}
        runs = [run('b', 'success', 3), run('a', 'cancelled', 1), run('a', 'failure', 2), run('other', 'success', 1)]
        self.assertIs(trust.first_run_green(runs, {'a', 'b'}), False)
        self.assertIs(trust.first_run_green(runs[:2], {'a', 'b'}), True)
        self.assertIsNone(trust.first_run_green([run('a', None, 1), run('a', 'cancelled', 2)], {'a'}))

    def test_auto_merge_is_on_from_randys_time_until_the_classs_first_failure_since(self):
        on = {'tests': at(22), 'lint': at(22)}
        table, _ = trust.judge([pr(1, 'tests', 20, sent_back=21), pr(2, 'tests', 23), pr(3, 'lint', 23), pr(4, 'lint', None, sent_back=24),
                                pr(5, 'ci', 23)], [])
        self.assertEqual(trust.auto_merge('tests', table['tests'], on), ('on', None))  # its send-back came before Randy's time
        self.assertEqual(trust.auto_merge('lint', table['lint'], on),
                         ('off', 'class:lint auto-merge is off since #4 sent back 2026-12-24 (Randy turns it back on in .github/auto-merge.json)'))
        self.assertEqual(trust.auto_merge('lint', table['lint'], {'lint': at(25)}), ('on', None))  # Randy moved its time past it
        self.assertEqual(trust.auto_merge('bugfix', table['bugfix'], on)[0], 'off')  # never turned on (null in the file)
        self.assertEqual(trust.auto_merge('ci', table['ci'], {'ci': at(1)}), ('on', None))  # plumbing, by the same rule
        self.assertEqual(trust.auto_merge('ci', table['ci'], on)[0], 'off')  # until Randy turns it on
        table, _ = trust.judge([pr(6, 'tests', 23)], [(at(24), '6m')])
        self.assertEqual(trust.auto_merge('tests', table['tests'], on)[0], 'off')  # a revert
        table, _ = trust.judge([pr(7, 'tests', 23, commits=((HUMAN, 23),))], [])
        self.assertEqual(trust.auto_merge('tests', table['tests'], on)[0], 'off')  # a human commit

    def test_mains_record_turns_classes_on_not_a_branchs(self):
        self.assertIn("'git', 'show', f'origin/main:{ON}'", Path(trust.__file__).read_text())

    def test_the_streak_is_the_clean_merges_since_the_class_last_failed(self):
        for seed in range(300):
            rand = random.Random(seed)
            prs = [pr(n, 'tests', rand.choice([None, rand.randint(16, 28)]), rand.choice([None, None, rand.randint(16, 28)]),
                      [(rand.choice([AGENT, AGENT, HUMAN]), 20)]) for n in range(rand.randint(0, 12))]
            reverts = [(at(rand.randint(16, 28)), f'{rand.randrange(12)}m') for _ in range(rand.randint(0, 2))]
            table, verdicts = trust.judge(prs, reverts)
            fails = [p['sent_back_at'] for p in prs if p['sent_back_at']]
            fails += [a for a, sha in reverts if any(sha in p['shas'] for p in prs)]
            fails += [p['merged_at'] for p in prs if p['merged_at'] and verdicts[p['number']][0]]
            last = max(fails, default='')
            want = sum(1 for p in prs if p['merged_at'] and not verdicts[p['number']][0] and p['merged_at'] > last)
            self.assertEqual(table['tests']['streak'], want, seed)
            merged = [p for p in prs if p['merged_at']]
            self.assertEqual(table['tests']['clean'], sum(1 for p in merged if not verdicts[p['number']][0]), seed)


if __name__ == '__main__':
    unittest.main()
