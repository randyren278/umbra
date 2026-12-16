"""scripts/release_gate.py: each check fails on its own problem, the version comes from the classes, notes group by class."""
import contextlib
import copy
import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

import offline

offline.engage()
spec = importlib.util.spec_from_file_location('release_gate', Path(__file__).resolve().parent.parent / 'scripts/release_gate.py')
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

CLEAN = {
    'head': '8278251d359bb01e00bef84c5a1eb6d9516b65b3', 'tag': 'v0.7.1',
    'prs': [{'number': 3, 'title': 'Doctor replaces the plugin', 'labels': ['agent', 'class:feature'], 'merged_at': '2026-12-20T10:00:00Z',
             'comments': ['[coach audit] approved']},
            {'number': 21, 'title': 'A refused pop-up is reported', 'labels': ['agent', 'class:bugfix'], 'merged_at': '2026-12-20T11:00:00Z', 'comments': []},
            {'number': 44, 'title': 'MCP: no force unwrap', 'labels': ['agent', 'class:lint'], 'merged_at': '2026-12-20T12:00:00Z', 'comments': []}],
    'feature_on': '2026-12-19T00:00:00Z',
    'main_run': {'id': 1, 'conclusion': 'success', 'jobs': {'check': 'success', 'test (0/2)': 'success', 'test (1/2)': 'success', 'package': 'skipped'}},
    'mutation': {'id': 2, 'event': 'schedule', 'created_at': '2026-12-15T01:37:59Z', 'head_sha': '7904b13', 'conclusion': 'success'},
    'features': {'count': 21, 'problems': [], 'tree': 't'},
}


def failing(facts):
    return [name for passed, name, _ in gate.judge(facts) if not passed]


def judged(facts):
    """Each check as name -> (passed, evidence), for asserting what the gate says."""
    return {name: (passed, why) for passed, name, why in gate.judge(facts)}


REPO_PATH = f'repos/{gate.REPO}'


class Fake:
    """git and gh answered from dicts: every read the gate makes is stubbed, and a read no test stubbed is loud."""

    def __init__(self):
        self.calls = []
        self.git = {}       # the git args after 'git' -> (returncode, stdout)
        self.archived = {}  # what 'git archive HEAD tests' holds: name -> text
        self.gh = {}        # api path -> the JSON response

    def run(self, args, **kw):
        self.calls.append((list(args), kw))
        if args[0] == 'git' and args[1] == 'archive':
            blob = io.BytesIO()
            with tarfile.open(fileobj=blob, mode='w') as tar:
                for name, text in self.archived.items():
                    entry = tarfile.TarInfo(name)
                    entry.size = len(text.encode())
                    tar.addfile(entry, io.BytesIO(text.encode()))
            return subprocess.CompletedProcess(args, 0, blob.getvalue(), '')
        if args[0] == 'git':
            code, text = self.git.get(tuple(args[1:]), (0, ''))
            if code and kw.get('check'):
                raise subprocess.CalledProcessError(code, args, output=text)
            return subprocess.CompletedProcess(args, code, text, '')
        if args[0] == 'gh':
            path = args[2]
            if path not in self.gh:
                raise AssertionError(f'gh api {path}: no test stubbed this read')
            return subprocess.CompletedProcess(args, 0, json.dumps(self.gh[path]), '')
        if args[0] == 'tar':
            with tarfile.open(fileobj=io.BytesIO(kw['input'])) as tar:
                for member in tar:
                    target = Path(args[3]) / member.name
                    if member.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                    elif member.isfile():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(tar.extractfile(member).read())
            return subprocess.CompletedProcess(args, 0, '', '')
        raise AssertionError(f'{args[0]}: a test let a real command run')


@contextlib.contextmanager
def stubbed(fake):
    """Puts the fake on subprocess.run, the way tests/test_contracts.py does, and restores it after."""
    saved, gate.subprocess.run = gate.subprocess.run, fake.run
    try:
        yield
    finally:
        gate.subprocess.run = saved


class ReleaseGateTests(unittest.TestCase):
    def test_clean_facts_pass_every_check(self):
        self.assertEqual(failing(CLEAN), [])

    def test_each_problem_fails_its_own_check(self):
        plants = {
            'features': lambda f: f['features']['problems'].append('planted: test_x is not a suite'),
            'mutation': lambda f: f['mutation'].update(conclusion='failure'),
            'audits': lambda f: f['prs'][0]['comments'].clear(),
            'main': lambda f: f['main_run'].update(conclusion='failure'),
            'notes': lambda f: f['prs'][2]['labels'].remove('class:lint'),
        }
        for check, plant in plants.items():
            facts = copy.deepcopy(CLEAN)
            plant(facts)
            self.assertEqual(failing(facts), [check], check)

    def test_a_run_that_skipped_its_tests_counts_the_run_that_tested_the_same_tree(self):
        # A push of files CI already tested green skips the tests (#12, scripts/tested.py), as main 760ad22's run did.
        skipped = copy.deepcopy(CLEAN)
        skipped['main_run'].update(jobs={'check': 'success', 'test (${{ matrix.share }}/4)': 'skipped', 'package': 'skipped'},
                                   tree='4b825dc', tested_by=7)
        found = {name: (passed, why) for passed, name, why in gate.judge(skipped)}
        self.assertEqual(failing(skipped), [])
        self.assertIn('tested green by run 7', found['features'][1])
        skipped['main_run']['tested_by'] = None  # no green run has tested these files
        self.assertEqual(failing(skipped), ['features'])

    def test_a_red_test_share_fails_features_and_main(self):
        facts = copy.deepcopy(CLEAN)
        facts['main_run'].update(conclusion='failure')
        facts['main_run']['jobs']['test (1/2)'] = 'failure'
        self.assertEqual(failing(facts), ['features', 'main'])

    def test_no_mutation_run_on_main_and_no_ci_run_fail(self):
        facts = copy.deepcopy(CLEAN)
        facts.update(mutation=None, main_run=None)
        self.assertEqual(failing(facts), ['features', 'mutation', 'main'])

    def test_a_feature_the_coach_sent_back_fails_even_once_approved(self):
        facts = copy.deepcopy(CLEAN)
        facts['prs'][0]['comments'].append('[coach audit] sent back: the golden diff renames a field')
        self.assertEqual(failing(facts), ['audits'])

    def test_only_features_merged_since_feature_auto_merge_went_on_owe_a_verdict(self):
        # Before then (or while it is off) Randy's click merged them.
        for on in (None, '2026-12-21T00:00:00Z'):
            facts = copy.deepcopy(CLEAN)
            facts['prs'][0]['comments'].clear()
            facts['feature_on'] = on
            self.assertEqual(failing(facts), [], on)
        facts['feature_on'] = '2026-12-20T10:00:00Z'  # merged the second it went on
        self.assertEqual(failing(facts), ['audits'])

    def test_a_feature_makes_a_minor_version_and_anything_else_a_patch(self):
        self.assertEqual(gate.next_version('v0.7.1', CLEAN['prs'])[0], '0.8.0')
        self.assertEqual(gate.next_version('v0.7.1', CLEAN['prs'][1:])[0], '0.7.2')
        facts = copy.deepcopy(CLEAN)
        facts['prs'] = []
        self.assertEqual(failing(facts), ['version'])

    def test_notes_list_each_pull_request_under_its_class_features_first(self):
        text = gate.notes(list(reversed(CLEAN['prs'])))
        self.assertLess(text.index('### Features'), text.index('### Fixes'))
        self.assertLess(text.index('### Fixes'), text.index('### Lint'))
        self.assertIn('- A refused pop-up is reported (#21)', text)

    def test_features_evidence_names_its_problem_and_its_run(self):
        facts = copy.deepcopy(CLEAN)
        facts['features']['problems'].append('planted: test_x is not a suite')
        self.assertEqual(judged(facts)['features'], (False, 'tests/features.json: planted: test_x is not a suite (1 problems)'))
        self.assertEqual(judged(CLEAN)['features'], (True, '21 features, map holds; their suites passed in run 1 (2 test shares) of 8278251'))

    def test_features_names_the_shares_that_did_not_pass_or_none_ran(self):
        facts = copy.deepcopy(CLEAN)
        facts['main_run']['jobs']['test (1/2)'] = 'failure'
        self.assertEqual(judged(facts)['features'],
                         (False, "CI's run of 8278251 did not pass every test share: {'test (0/2)': 'success', 'test (1/2)': 'failure'}"))
        facts['main_run']['jobs'] = {'check': 'success'}  # no test share ran at all
        self.assertEqual(judged(facts)['features'], (False, "CI's run of 8278251 did not pass every test share: none ran"))

    def test_skipped_tests_evidence_names_the_tree_or_a_question_mark(self):
        skipped = copy.deepcopy(CLEAN)
        skipped['main_run'].update(jobs={'check': 'success', 'test (${{ matrix.share }}/4)': 'skipped', 'package': 'skipped'},
                                   tree='4b825dc', tested_by=7)
        self.assertEqual(judged(skipped)['features'],
                         (True, 'run 1 of 8278251 skipped its tests: tree 4b825dc tested green by run 7 (scripts/tested.py)'))
        del skipped['main_run']['tree']  # a run that never recorded its tree
        self.assertEqual(judged(skipped)['features'],
                         (True, 'run 1 of 8278251 skipped its tests: tree ? tested green by run 7 (scripts/tested.py)'))
        skipped['main_run']['tested_by'] = None
        self.assertEqual(judged(skipped)['features'],
                         (False, 'run 1 of 8278251 skipped its tests: tree ? has no green run that tested it'))

    def test_mutation_evidence_names_its_run_or_lacks_one(self):
        self.assertEqual(judged(CLEAN)['mutation'], (True, 'run 2 (schedule, 2026-12-15T01:37:59Z, 7904b13): success'))
        facts = copy.deepcopy(CLEAN)
        facts['mutation']['conclusion'] = 'failure'
        self.assertEqual(judged(facts)['mutation'], (False, 'run 2 (schedule, 2026-12-15T01:37:59Z, 7904b13): failure'))
        facts['mutation'] = None
        self.assertEqual(judged(facts)['mutation'],
                         (False, "no full mutation gate run on main yet, only pull requests'; it runs Mondays 06:17 UTC, or: gh workflow run mutate.yml --ref main"))

    def test_audits_evidence_lists_owed_prs_randy_s_clicks_and_verdicts(self):
        self.assertEqual(judged(CLEAN)['audits'],
                         (True, '1 class:feature pull requests merged since feature auto-merge went on (2026-12-19T00:00:00Z), each approved'))
        facts = copy.deepcopy(CLEAN)
        facts['feature_on'] = None  # the switch never went on: Randy's click merged the feature
        self.assertEqual(judged(facts)['audits'],
                         (True, "0 class:feature pull requests merged since feature auto-merge went on (never), each approved; Randy's click merged #3"))
        facts['feature_on'] = '2026-12-21T00:00:00Z'  # went on after the merge
        self.assertEqual(judged(facts)['audits'],
                         (True, "0 class:feature pull requests merged since feature auto-merge went on (2026-12-21T00:00:00Z), each approved; Randy's click merged #3"))

    def test_a_coach_verdict_is_named_in_the_audits_evidence(self):
        facts = copy.deepcopy(CLEAN)
        facts['prs'][0]['comments'].append('[coach audit] sent back: the golden diff renames a field')
        self.assertEqual(judged(facts)['audits'], (False, '#3 was sent back by the coach'))
        facts['prs'][0]['comments'].clear()
        self.assertEqual(judged(facts)['audits'], (False, '#3 has no "[coach audit] approved" comment'))

    def test_main_evidence_names_the_run_its_bad_jobs_or_no_run(self):
        self.assertEqual(judged(CLEAN)['main'], (True, 'run 1 of 8278251: success, 4 jobs'))
        facts = copy.deepcopy(CLEAN)
        facts['main_run'] = None
        self.assertEqual(judged(facts)['main'], (False, 'CI has no push run of 8278251'))
        facts = copy.deepcopy(CLEAN)
        facts['main_run'].update(conclusion='failure')
        facts['main_run']['jobs']['test (1/2)'] = 'failure'
        self.assertEqual(judged(facts)['main'], (False, "run 1 of 8278251: failure, {'test (1/2)': 'failure'}"))
        facts = copy.deepcopy(CLEAN)
        facts['main_run']['jobs']['check'] = 'failure'  # a red job the conclusion does not name
        self.assertEqual(judged(facts)['main'], (False, "run 1 of 8278251: success, {'check': 'failure'}"))
        self.assertEqual(failing(facts), ['main'])  # the test shares still passed, so features holds

    def test_version_evidence_names_the_bump_and_its_reason(self):
        self.assertEqual(judged(CLEAN)['version'], (True, 'v0.7.1 -> v0.8.0 (class:feature #3)'))
        facts = copy.deepcopy(CLEAN)
        facts['prs'] = CLEAN['prs'][1:]  # no class:feature among them
        self.assertEqual(judged(facts)['version'], (True, 'v0.7.1 -> v0.7.2 (no class:feature)'))
        facts['prs'] = []
        self.assertEqual(judged(facts)['version'], (False, 'nothing merged since v0.7.1'))

    def test_notes_evidence_names_what_needs_a_class_label(self):
        self.assertEqual(judged(CLEAN)['notes'], (True, '3 pull requests since v0.7.1'))
        facts = copy.deepcopy(CLEAN)
        facts['prs'][2]['labels'].remove('class:lint')
        self.assertEqual(judged(facts)['notes'], (False, 'needs one class: label: #44 (no class)'))
        facts = copy.deepcopy(CLEAN)
        facts['prs'][0]['labels'].append('class:ci')
        self.assertEqual(judged(facts)['notes'], (False, 'needs one class: label: #3 (feature, ci)'))

    def test_notes_group_every_class_heading_with_an_unknown_one_last(self):
        prs = [{'number': 9, 'title': 'A docs note', 'labels': ['class:docs'], 'merged_at': '2026-12-20T09:00:00Z', 'comments': []},
               {'number': 6, 'title': 'A tests-only change', 'labels': ['class:tests'], 'merged_at': '2026-12-20T09:00:00Z', 'comments': []},
               {'number': 5, 'title': 'Doctor replaces the plugin', 'labels': ['class:feature'], 'merged_at': '2026-12-20T09:00:00Z', 'comments': []},
               {'number': 8, 'title': 'CI shards rebalanced', 'labels': ['class:ci'], 'merged_at': '2026-12-20T09:00:00Z', 'comments': []},
               {'number': 7, 'title': 'A refused pop-up is reported', 'labels': ['class:bugfix'], 'merged_at': '2026-12-20T09:00:00Z', 'comments': []},
               {'number': 10, 'title': 'A second fix', 'labels': ['class:bugfix'], 'merged_at': '2026-12-20T09:00:00Z', 'comments': []},
               {'number': 4, 'title': 'MCP: no force unwrap', 'labels': ['class:lint'], 'merged_at': '2026-12-20T09:00:00Z', 'comments': []}]
        # A class no heading knows keeps its own name and sorts after the known ones; two of a class share one list.
        self.assertEqual(gate.notes(prs),
                         '### Features\n- Doctor replaces the plugin (#5)\n\n### Fixes\n- A refused pop-up is reported (#7)\n'
                         '- A second fix (#10)\n\n### Tests\n- A tests-only change (#6)\n\n### Lint\n- MCP: no force unwrap (#4)\n'
                         '\n### CI\n- CI shards rebalanced (#8)\n\n### docs\n- A docs note (#9)\n')
        self.assertEqual(gate.notes([]), '')

    def test_gather_reads_pull_requests_comments_and_the_newest_runs(self):
        head = '9f26c3e5b7a4d1c8e0f3a6b9d2c5e8f1a4b7c0d3'
        tree = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'
        fake = Fake()
        fake.git[('fetch', '-q', '--tags', 'origin', 'main')] = (0, '')
        fake.git[('rev-parse', head)] = (0, head)
        fake.git[('log', '--first-parent', '--merges', '--format=%s', f'v0.7.1..{head}')] = (0, 'Merge pull request #30\nMerge pull request #31\nRoll back the experiment')
        fake.git[('rev-parse', f'{head}^{{tree}}')] = (0, tree)
        fake.git[('show', f'{head}:.github/auto-merge.json')] = (0, '{"feature": "2026-12-19T00:00:00Z"}')
        fake.archived = {'tests/features.json': json.dumps({'doctor': {'commands': [], 'tests': ['mcp_conformance', 'smoke']}}),
                         'tests/golden/schema.json': json.dumps({'commands': []})}
        fake.gh[f'{REPO_PATH}/pulls/30'] = {'title': 'Doctor replaces the plugin', 'labels': [{'name': 'agent'}, {'name': 'class:feature'}],
                                            'merged_at': '2026-12-20T10:00:00Z', 'head': {'sha': 'aaa1111'}}
        fake.gh[f'{REPO_PATH}/pulls/31'] = {'title': 'A refused pop-up is reported', 'labels': [{'name': 'agent'}, {'name': 'class:bugfix'}],
                                            'merged_at': '2026-12-20T11:00:00Z', 'head': {'sha': 'bbb2222'}}
        fake.gh[f'{REPO_PATH}/issues/30/comments?per_page=100'] = [{'body': 'looks right. [coach audit] approved'}]
        fake.gh[f'{REPO_PATH}/commits/aaa1111/comments?per_page=100'] = [{'body': 'the golden diff matches'}]
        fake.gh[f'{REPO_PATH}/actions/workflows/ci.yml/runs?head_sha={head}&event=push&branch=main&per_page=20'] = {'workflow_runs': [
            {'id': 101, 'created_at': '2026-12-20T09:00:00Z', 'conclusion': 'failure'},
            {'id': 102, 'created_at': '2026-12-21T09:00:00Z', 'conclusion': 'success'}]}
        fake.gh[f'{REPO_PATH}/actions/runs/102/jobs?per_page=100'] = {'jobs': [{'name': 'check', 'conclusion': 'success'},
            {'name': 'test (0/2)', 'conclusion': 'success'}, {'name': 'test (1/2)', 'conclusion': 'success'},
            {'name': 'package', 'conclusion': 'skipped'}]}
        fake.gh[f'{REPO_PATH}/actions/workflows/mutate.yml/runs?branch=main&status=completed&per_page=50'] = {'workflow_runs': [
            {'id': 201, 'event': 'pull_request', 'created_at': '2026-12-22T00:00:00Z', 'head_sha': 'c3d4e5f', 'conclusion': 'success'},
            {'id': 202, 'event': 'schedule', 'created_at': '2026-12-21T06:17:00Z', 'head_sha': '7904b13', 'conclusion': 'success'},
            {'id': 203, 'event': 'workflow_dispatch', 'created_at': '2026-12-18T06:17:00Z', 'head_sha': '1234567', 'conclusion': 'failure'}]}
        with stubbed(fake):
            facts = gate.gather(head, 'v0.7.1')
        self.assertEqual(facts, {
            'head': head, 'tag': 'v0.7.1',
            'prs': [{'number': 30, 'title': 'Doctor replaces the plugin', 'labels': ['agent', 'class:feature'],
                     'merged_at': '2026-12-20T10:00:00Z', 'comments': ['looks right. [coach audit] approved', 'the golden diff matches']},
                    {'number': 31, 'title': 'A refused pop-up is reported', 'labels': ['agent', 'class:bugfix'],
                     'merged_at': '2026-12-20T11:00:00Z', 'comments': []}],
            'main_run': {'id': 102, 'conclusion': 'success',
                         'jobs': {'check': 'success', 'test (0/2)': 'success', 'test (1/2)': 'success', 'package': 'skipped'}},
            'mutation': {'id': 202, 'event': 'schedule', 'created_at': '2026-12-21T06:17:00Z', 'head_sha': '7904b13', 'conclusion': 'success'},
            'feature_on': '2026-12-19T00:00:00Z',
            'features': {'count': 1, 'problems': [], 'tree': tree},
        })
        # --since was given: no describe call, and the older run and the pull request's mutation run were not read further.
        self.assertNotIn('describe', [args[1] for args, _ in fake.calls])
        self.assertEqual(fake.calls[0][0], ['git', 'fetch', '-q', '--tags', 'origin', 'main'])

    def test_gather_falls_back_to_origin_main_and_reports_what_main_lacks(self):
        head = '1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d'
        tree = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
        fake = Fake()
        fake.git[('fetch', '-q', '--tags', 'origin', 'main')] = (0, '')
        fake.git[('rev-parse', 'origin/main')] = (0, head)
        fake.git[('describe', '--tags', '--abbrev=0', '--match', 'v[0-9]*', head)] = (0, 'v0.7.1')
        fake.git[('log', '--first-parent', '--merges', '--format=%s', f'v0.7.1..{head}')] = (0, 'Release v0.7.1')
        fake.git[('rev-parse', f'{head}^{{tree}}')] = (0, tree)
        fake.git[('show', f'{head}:.github/auto-merge.json')] = (1, '')  # no switch file at this head yet
        fake.archived = {'tests/test_nothing.py': 'pass = True\n'}
        fake.gh[f'{REPO_PATH}/actions/workflows/ci.yml/runs?head_sha={head}&event=push&branch=main&per_page=20'] = {'workflow_runs': []}
        fake.gh[f'{REPO_PATH}/actions/workflows/mutate.yml/runs?branch=main&status=completed&per_page=50'] = {'workflow_runs': [
            {'id': 301, 'event': 'pull_request', 'created_at': '2026-12-20T00:00:00Z', 'head_sha': 'deadbeef', 'conclusion': 'success'}]}
        with stubbed(fake):
            facts = gate.gather(None, None)
        self.assertEqual(facts, {'head': head, 'tag': 'v0.7.1', 'prs': [], 'main_run': None, 'mutation': None,
                                 'feature_on': None, 'features': {'count': 0, 'problems': ['1a2b3c4 has no tests/features.json'], 'tree': tree}})
        ran = [args for args, _ in fake.calls]
        self.assertIn(['git', 'rev-parse', 'origin/main'], ran)
        self.assertIn(['git', 'describe', '--tags', '--abbrev=0', '--match', 'v[0-9]*', head], ran)
        fake.git[('show', f'{head}:.github/auto-merge.json')] = (0, '{}')  # the switch exists but says nothing about feature
        with stubbed(fake):
            self.assertIsNone(gate.gather(None, None)['feature_on'])

    def test_gather_asks_tested_py_whether_a_skipped_run_tree_was_tested_green(self):
        head = 'abcdef1234567890abcdef1234567890abcdef12'
        tree = '0123456789abcdef0123456789abcdef01234567'
        fake = Fake()
        fake.git[('fetch', '-q', '--tags', 'origin', 'main')] = (0, '')
        fake.git[('rev-parse', head)] = (0, head)
        fake.git[('log', '--first-parent', '--merges', '--format=%s', f'v0.7.1..{head}')] = (0, 'Merge pull request #40')
        fake.git[('rev-parse', f'{head}^{{tree}}')] = (0, tree)
        fake.git[('show', f'{head}:.github/auto-merge.json')] = (0, '{"feature": "2026-12-19T00:00:00Z"}')
        fake.archived = {}
        fake.gh[f'{REPO_PATH}/pulls/40'] = {'title': 'A refused pop-up is reported', 'labels': [{'name': 'agent'}, {'name': 'class:bugfix'}],
                                            'merged_at': '2026-12-20T11:00:00Z', 'head': {'sha': 'ccc3333'}}
        fake.gh[f'{REPO_PATH}/actions/workflows/ci.yml/runs?head_sha={head}&event=push&branch=main&per_page=20'] = {'workflow_runs': [
            {'id': 110, 'created_at': '2026-12-20T09:00:00Z', 'conclusion': 'success'}]}
        fake.gh[f'{REPO_PATH}/actions/runs/110/jobs?per_page=100'] = {'jobs': [{'name': 'check', 'conclusion': 'success'},
            {'name': 'test (0/4)', 'conclusion': 'skipped'}, {'name': 'package', 'conclusion': 'skipped'}]}
        fake.gh[f'{REPO_PATH}/actions/workflows/mutate.yml/runs?branch=main&status=completed&per_page=50'] = {'workflow_runs': []}
        artifacts = f'{REPO_PATH}/actions/artifacts?name=tested-{tree}&per_page=20'
        fake.gh[artifacts] = {'artifacts': [{'expired': False, 'workflow_run': {'id': 55, 'head_repository_id': 7, 'repository_id': 7}}]}
        fake.gh[f'{REPO_PATH}/actions/runs/55/jobs?per_page=100'] = {'jobs': [{'name': 'check', 'conclusion': 'success'},
            {'name': 'test (0/4)', 'conclusion': 'success'}, {'name': 'test (1/4)', 'conclusion': 'success'}]}
        # scripts/tested.py reads GITHUB_REPOSITORY when it loads; pin it so the stub answers its reads.
        saved = os.environ.get('GITHUB_REPOSITORY')
        os.environ['GITHUB_REPOSITORY'] = gate.REPO
        try:
            with stubbed(fake):
                facts = gate.gather(head, 'v0.7.1')
        finally:
            if saved is None:
                os.environ.pop('GITHUB_REPOSITORY', None)
            else:
                os.environ['GITHUB_REPOSITORY'] = saved
        self.assertEqual(facts['main_run'], {'id': 110, 'conclusion': 'success',
                                             'jobs': {'check': 'success', 'test (0/4)': 'skipped', 'package': 'skipped'},
                                             'tree': tree, 'tested_by': 55})
        self.assertIn(['gh', 'api', artifacts], [args for args, _ in fake.calls])
        fake.gh[artifacts] = {'artifacts': []}  # nothing tested this tree green
        with stubbed(fake):
            self.assertIsNone(gate.gather(head, 'v0.7.1')['main_run']['tested_by'])
        fake.gh[f'{REPO_PATH}/actions/runs/110/jobs?per_page=100'] = {'jobs': [{'name': 'check', 'conclusion': 'success'},
            {'name': 'package', 'conclusion': 'skipped'}]}  # a run with no test share at all
        with stubbed(fake):
            self.assertEqual(gate.gather(head, 'v0.7.1')['main_run'],
                             {'id': 110, 'conclusion': 'success', 'jobs': {'check': 'success', 'package': 'skipped'}})

    def test_main_judges_a_facts_file_and_records_what_it_read(self):
        with tempfile.TemporaryDirectory() as d:
            facts_path = Path(d) / 'facts.json'
            record_path = Path(d) / 'record.json'
            facts_path.write_text(json.dumps(CLEAN))
            saved, sys.argv = sys.argv, ['release_gate.py', '--facts', str(facts_path), '--record', str(record_path)]
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    code = gate.main()
            finally:
                sys.argv = saved
            self.assertEqual(code, 0)
            self.assertEqual(out.getvalue(),
                             'ok    features  21 features, map holds; their suites passed in run 1 (2 test shares) of 8278251\n'
                             'ok    mutation  run 2 (schedule, 2026-12-15T01:37:59Z, 7904b13): success\n'
                             'ok    audits    1 class:feature pull requests merged since feature auto-merge went on (2026-12-19T00:00:00Z), each approved\n'
                             'ok    main      run 1 of 8278251: success, 4 jobs\n'
                             'ok    version   v0.7.1 -> v0.8.0 (class:feature #3)\n'
                             'ok    notes     3 pull requests since v0.7.1\n'
                             '\nrelease gate: all 6 checks hold\n'
                             '\nNotes for v0.8.0:\n\n### Features\n- Doctor replaces the plugin (#3)\n'
                             '\n### Fixes\n- A refused pop-up is reported (#21)\n\n### Lint\n- MCP: no force unwrap (#44)\n\n')
            self.assertEqual(record_path.read_text(), json.dumps(CLEAN, indent=1) + '\n')

    def test_main_reports_each_failing_check_and_the_notes_for_a_head_that_fails(self):
        with tempfile.TemporaryDirectory() as d:
            facts_path = Path(d) / 'facts.json'
            facts = copy.deepcopy(CLEAN)
            facts['main_run'].update(conclusion='failure')
            facts['main_run']['jobs']['test (1/2)'] = 'failure'
            facts_path.write_text(json.dumps(facts))
            saved, sys.argv = sys.argv, ['release_gate.py', '--facts', str(facts_path)]
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    code = gate.main()
            finally:
                sys.argv = saved
            self.assertEqual(code, 1)
            self.assertEqual(out.getvalue(),
                             "FAIL  features  CI's run of 8278251 did not pass every test share: {'test (0/2)': 'success', 'test (1/2)': 'failure'}\n"
                             'ok    mutation  run 2 (schedule, 2026-12-15T01:37:59Z, 7904b13): success\n'
                             'ok    audits    1 class:feature pull requests merged since feature auto-merge went on (2026-12-19T00:00:00Z), each approved\n'
                             "FAIL  main      run 1 of 8278251: failure, {'test (1/2)': 'failure'}\n"
                             'ok    version   v0.7.1 -> v0.8.0 (class:feature #3)\n'
                             'ok    notes     3 pull requests since v0.7.1\n'
                             '\nrelease gate: 2 of 6 checks fail\n'
                             '\nNotes for v0.8.0:\n\n### Features\n- Doctor replaces the plugin (#3)\n'
                             '\n### Fixes\n- A refused pop-up is reported (#21)\n\n### Lint\n- MCP: no force unwrap (#44)\n\n')

    def test_main_gathers_the_head_when_no_facts_file_is_given(self):
        head = '1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d'
        fake = Fake()
        fake.git[('fetch', '-q', '--tags', 'origin', 'main')] = (0, '')
        fake.git[('rev-parse', 'origin/main')] = (0, head)
        fake.git[('describe', '--tags', '--abbrev=0', '--match', 'v[0-9]*', head)] = (0, 'v0.7.1')
        fake.git[('log', '--first-parent', '--merges', '--format=%s', f'v0.7.1..{head}')] = (0, 'Release v0.7.1')
        fake.git[('rev-parse', f'{head}^{{tree}}')] = (0, 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa')
        fake.git[('show', f'{head}:.github/auto-merge.json')] = (1, '')
        fake.archived = {'tests/test_nothing.py': 'pass = True\n'}
        fake.gh[f'{REPO_PATH}/actions/workflows/ci.yml/runs?head_sha={head}&event=push&branch=main&per_page=20'] = {'workflow_runs': []}
        fake.gh[f'{REPO_PATH}/actions/workflows/mutate.yml/runs?branch=main&status=completed&per_page=50'] = {'workflow_runs': []}
        saved, sys.argv = sys.argv, ['release_gate.py']
        out = io.StringIO()
        try:
            with stubbed(fake), contextlib.redirect_stdout(out):
                code = gate.main()
        finally:
            sys.argv = saved
        self.assertEqual(code, 1)
        self.assertEqual(out.getvalue(),
                         'FAIL  features  tests/features.json: 1a2b3c4 has no tests/features.json (1 problems)\n'
                         "FAIL  mutation  no full mutation gate run on main yet, only pull requests'; it runs Mondays 06:17 UTC, or: gh workflow run mutate.yml --ref main\n"
                         'ok    audits    0 class:feature pull requests merged since feature auto-merge went on (never), each approved\n'
                         'FAIL  main      CI has no push run of 1a2b3c4\n'
                         'FAIL  version   nothing merged since v0.7.1\n'
                         'ok    notes     0 pull requests since v0.7.1\n'
                         '\nrelease gate: 4 of 6 checks fail\n')
        ran = [args for args, _ in fake.calls]
        self.assertEqual(ran[0], ['git', 'fetch', '-q', '--tags', 'origin', 'main'])
        self.assertIn(['git', 'rev-parse', 'origin/main'], ran)
        self.assertIn(['git', 'describe', '--tags', '--abbrev=0', '--match', 'v[0-9]*', head], ran)

class FailingFake(Fake):
    """The same fake, except the commands whose first args match `fail` exit 1, as a real git or gh does when it fails."""

    def __init__(self, *fail):
        super().__init__()
        self.fail = [list(f) for f in fail]

    def run(self, args, **kw):
        if any(list(args[:len(f)]) == f for f in self.fail):
            self.calls.append((list(args), kw))
            if kw.get('check'):
                raise subprocess.CalledProcessError(1, args)
            return subprocess.CompletedProcess(args, 1, b'', '')
        return super().run(args, **kw)


class GatherResolutionTests(unittest.TestCase):
    HEAD = '1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d'
    TREE = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'

    def fake(self, cls=Fake, *fail, head=None, tag='v0.7.1'):
        """The reads gather makes for a head with no pull requests, no runs and no mutation run."""
        head = head or self.HEAD
        fake = cls(*fail) if fail else cls()
        fake.git[('rev-parse', head)] = (0, head)
        fake.git[('rev-parse', 'origin/main')] = (0, 'f' * 40)
        fake.git[('describe', '--tags', '--abbrev=0', '--match', 'v[0-9]*', head)] = (0, 'v0.7.1')
        fake.git[('log', '--first-parent', '--merges', '--format=%s', f'{tag}..{head}')] = (0, '')
        fake.git[('rev-parse', f'{head}^{{tree}}')] = (0, self.TREE)
        fake.git[('show', f'{head}:.github/auto-merge.json')] = (1, '')
        fake.archived = {'tests/test_nothing.py': 'pass = True\n'}
        fake.gh[f'{REPO_PATH}/actions/workflows/ci.yml/runs?head_sha={head}&event=push&branch=main&per_page=20'] = {'workflow_runs': []}
        fake.gh[f'{REPO_PATH}/actions/workflows/mutate.yml/runs?branch=main&status=completed&per_page=50'] = {'workflow_runs': []}
        return fake

    def test_no_head_resolves_origin_main(self):
        head = 'f' * 40
        fake = self.fake(head=head)
        with stubbed(fake):
            facts = gate.gather(None, None)
        self.assertEqual(facts['head'], head)
        self.assertIn(['git', 'rev-parse', 'origin/main'], [args for args, _ in fake.calls])

    def test_a_given_head_is_used_as_is_and_origin_main_is_not_read(self):
        fake = self.fake()
        with stubbed(fake):
            facts = gate.gather(self.HEAD, None)
        self.assertEqual(facts['head'], self.HEAD)
        self.assertNotIn(['git', 'rev-parse', 'origin/main'], [args for args, _ in fake.calls])

    def test_a_given_since_is_the_tag_and_describe_does_not_run(self):
        fake = self.fake(tag='v0.5.0')
        with stubbed(fake):
            facts = gate.gather(self.HEAD, 'v0.5.0')
        self.assertEqual(facts['tag'], 'v0.5.0')
        self.assertNotIn('describe', [args[1] for args, _ in fake.calls])

    def test_no_since_describes_the_last_v_tag_of_the_head(self):
        fake = self.fake()
        with stubbed(fake):
            facts = gate.gather(self.HEAD, None)
        self.assertEqual(facts['tag'], 'v0.7.1')
        self.assertIn(['git', 'describe', '--tags', '--abbrev=0', '--match', 'v[0-9]*', self.HEAD], [args for args, _ in fake.calls])

    def test_no_mutation_run_on_main_is_none_not_an_empty_list_or_dict(self):
        fake = self.fake()
        with stubbed(fake):
            self.assertIsNone(gate.gather(self.HEAD, None)['mutation'])
        fake.gh[f'{REPO_PATH}/actions/workflows/mutate.yml/runs?branch=main&status=completed&per_page=50'] = {'workflow_runs': [
            {'id': 301, 'event': 'pull_request', 'created_at': '2026-12-20T00:00:00Z', 'head_sha': 'deadbeef', 'conclusion': 'success'}]}
        with stubbed(fake):
            self.assertIsNone(gate.gather(self.HEAD, None)['mutation'])

    def test_a_failing_git_raises_instead_of_going_on_with_its_output(self):
        fake = FailingFake(('git', 'rev-parse', 'origin/main'))
        with stubbed(fake), self.assertRaises(subprocess.CalledProcessError):
            gate.git('rev-parse', 'origin/main')

    def test_a_failing_gh_raises_instead_of_going_on_with_its_output(self):
        fake = FailingFake(('gh', 'api'))
        with stubbed(fake), self.assertRaises(subprocess.CalledProcessError):
            gate.api('repos/randyren278/umbra/pulls/1')

    def test_a_failing_git_archive_of_the_head_tests_stops_the_gather(self):
        fake = self.fake(FailingFake, ('git', 'archive'))
        with stubbed(fake), self.assertRaises(subprocess.CalledProcessError):
            gate.gather(self.HEAD, None)

    def test_a_failing_tar_extract_stops_the_gather(self):
        fake = self.fake(FailingFake, ('tar',))
        with stubbed(fake), self.assertRaises(subprocess.CalledProcessError):
            gate.gather(self.HEAD, None)


if __name__ == '__main__':
    unittest.main()
