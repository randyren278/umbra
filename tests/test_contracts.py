"""scripts/contracts.py and scripts/fails_without_fix.py: what each class's pull request must show to land
without Randy."""
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import offline

offline.engage()
SCRIPTS = Path(__file__).resolve().parent.parent / 'scripts'
spec = importlib.util.spec_from_file_location('contracts', SCRIPTS / 'contracts.py')
contracts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contracts)

LINT_BASE = '# header\nInteract.swift\tswallowed-result\t_ = try? page.run(x)\nAPI.swift\tcold-cookie-read\tstore.getAllCookies { found in\n'
LINT_HEAD = '# header\nAPI.swift\tcold-cookie-read\tstore.getAllCookies { found in\n'
FIX = '@@ -40,3 +40,3 @@ func go() {\n     let x = 1\n-    _ = try?   page.run(x)\n+    try page.run(x)\n     return\n'


def change(*files, **parts):
    return {'files': {f: 'modified' for f in files}, 'patches': {}, 'jobs': {}, 'base': {}, 'head': {}, 'comments': [], **parts}


def lint(files=('scripts/lint-baseline.txt', 'Sources/Interact.swift'), patch=FIX, head=LINT_HEAD, check='success', **parts):
    return change(*files, patches={'Sources/Interact.swift': patch}, jobs={'check': check},
                  base={'scripts/lint-baseline.txt': LINT_BASE}, head={'scripts/lint-baseline.txt': head}, **parts)


class ContractTests(unittest.TestCase):
    def test_tests_changes_only_tests(self):
        self.assertIsNone(contracts.check('tests', change('tests/test_a.py', 'tests/golden/help.txt', 'tests/mutants.json')))
        self.assertEqual(contracts.check('tests', change('tests/test_a.py', 'Sources/Logo.swift')), 'class:tests changes Sources/Logo.swift, outside tests/')

    def test_lint_drops_a_baseline_entry_and_changes_only_the_line_it_listed(self):
        self.assertIsNone(contracts.check('lint', lint()))

    def test_lint_refuses_a_baseline_that_grew_or_did_not_shrink(self):
        grew = LINT_BASE + 'Store.swift\tswallowed-result\ttry? x()\n'
        self.assertIn('scripts/lint-baseline.txt grew', contracts.check('lint', lint(head=grew)))
        self.assertIn('shrinks no baseline', contracts.check('lint', lint(head=LINT_BASE)))

    def test_lint_refuses_a_file_or_a_line_no_dropped_entry_names(self):
        self.assertEqual(contracts.check('lint', lint(files=('scripts/lint-baseline.txt', 'Sources/Interact.swift', 'Sources/Store.swift'))),
                         'class:lint changes Sources/Store.swift, which no dropped baseline entry names')
        other = '@@ -40,2 +40,2 @@\n-    let x = 1\n+    let x = 2\n-    _ = try? page.run(x)\n+    try page.run(x)\n'
        self.assertIn("changes a line of Sources/Interact.swift no dropped entry lists: 'let x = 1'", contracts.check('lint', lint(patch=other)))
        added = FIX + '@@ -90,0 +90,1 @@\n+    print("more")\n'
        self.assertEqual(contracts.check('lint', lint(patch=added)), 'class:lint adds lines to Sources/Interact.swift without fixing a listed one')

    def test_a_format_fix_is_held_to_its_file(self):
        base, head = 'API.swift\tNeverForceUnwrap\t4\n', 'API.swift\tNeverForceUnwrap\t3\n'
        fixed = change('scripts/format-baseline.txt', 'Sources/API.swift', jobs={'check': 'success'},
                       base={'scripts/format-baseline.txt': base}, head={'scripts/format-baseline.txt': head})
        self.assertIsNone(contracts.check('lint', fixed))
        fixed['files']['Sources/Store.swift'] = 'modified'
        self.assertIn('Sources/Store.swift, which no dropped baseline entry names', contracts.check('lint', fixed))
        self.assertIn('grew', contracts.check('lint', {**fixed, 'head': {'scripts/format-baseline.txt': 'API.swift\tNeverForceUnwrap\t5\n'}}))

    def test_bugfix_needs_a_fix_a_test_and_the_contract_job(self):
        self.assertIsNone(contracts.check('bugfix', change('Sources/Engine.swift', 'tests/test_low_memory.py', jobs={'contract': 'success'})))
        self.assertEqual(contracts.check('bugfix', change('tests/test_low_memory.py', jobs={'contract': 'success'})),
                         'class:bugfix fixes nothing outside tests/')
        self.assertIn('adds or changes no test', contracts.check('bugfix', change('Sources/Engine.swift', 'tests/golden/help.txt', jobs={'contract': 'success'})))
        for job in (None, 'failure', 'skipped'):
            self.assertIn(f'it is {job or "missing"}', contracts.check('bugfix', change('Sources/Engine.swift', 'tests/test_a.py', jobs={'contract': job})))

    def test_feature_needs_a_features_entry_and_the_contract_job(self):
        base = json.dumps({'tests': {'commands': [], 'suites': []}, 'reading': {'commands': ['read'], 'suites': ['test_read']}})
        head = json.dumps({'tests': {'commands': [], 'suites': []}, 'reading': {'commands': ['read'], 'suites': ['test_read']},
                           'pages': {'commands': ['page'], 'suites': ['test_page']}})
        files = ('Sources/Page.swift', 'tests/test_page.py', 'tests/features.json', 'tests/golden/help.txt')
        made = lambda **parts: change(*files, **{'base': {'tests/features.json': base}, 'head': {'tests/features.json': head}, 'jobs': {'contract': 'success'}, **parts})
        self.assertIsNone(contracts.check('feature', made()))
        self.assertIn('adds or changes no tests/features.json entry', contracts.check('feature', made(head={'tests/features.json': base})))
        self.assertIn('contract job green', contracts.check('feature', made(jobs={'contract': 'failure'})))
        self.assertEqual(contracts.changed_features(base, head), ['pages'])

    def test_ci_runs_its_own_sibling_judge_against_the_working_tree(self):
        ran = []
        saved, contracts.subprocess.run = contracts.subprocess.run, lambda args, **k: ran.append((args, k)) or subprocess.CompletedProcess(args, 0)
        try:
            self.assertEqual(contracts.ci('abc', ['agent', 'class:bugfix']), 0)
        finally:
            contracts.subprocess.run = saved
        (args, kwargs), = ran
        self.assertEqual((args[1], args[2]), (str(SCRIPTS / 'fails_without_fix.py'), 'abc'))
        self.assertEqual(kwargs['env']['FWF_REPO'], contracts.os.getcwd())

    def test_hunks_reads_a_unified_diff(self):
        self.assertEqual(contracts.hunks('--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n@@ -5,0 +5 @@\n+c'), [(['a'], ['b']), ([], ['c'])])


class JobsTests(unittest.TestCase):
    HEAD = 'a1b2c3d4e5f60718293a4b5c6d7e8f9012345678'
    RUNS = f'repos/{contracts.REPO}/actions/workflows/ci.yml/runs?head_sha={HEAD}&per_page=20'

    def setUp(self):
        self.pages = {}  # api path -> list of pages
        patcher = mock.patch.object(contracts, 'api', self.fake_api)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_api(self, path):
        if path not in self.pages:
            raise AssertionError(f'unstubbed api path: {path}')
        return self.pages[path]

    def test_jobs_reads_the_two_pages_of_jobs_of_the_newest_run(self):
        self.pages[self.RUNS] = [{'workflow_runs': [
            {'id': 11, 'created_at': '2026-01-01T00:00:00Z'},
            {'id': 22, 'created_at': '2026-01-02T00:00:00Z'},
        ]}]
        self.pages[f'repos/{contracts.REPO}/actions/runs/22/jobs?per_page=100'] = [
            {'jobs': [{'name': 'check', 'conclusion': 'success'}, {'name': 'contract', 'conclusion': None}]},
            {'jobs': [{'name': 'verify', 'conclusion': 'failure'}]},
        ]
        self.assertEqual(contracts.jobs(self.HEAD), {'check': 'success', 'contract': None, 'verify': 'failure'})

    def test_jobs_gives_nothing_when_no_run_exists(self):
        self.pages[self.RUNS] = [{'workflow_runs': []}]
        self.assertEqual(contracts.jobs(self.HEAD), {})

class TempRepoMixin:
    """A throwaway repo holding its own copy of fails_without_fix.py, so the script's git runs against it and
    undo_fix() can be pointed at a real diff. Mixed into every class that tests the script against git, so the
    setup is written once and no class inherits another's tests."""

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        (self.repo / 'scripts').mkdir()
        (self.repo / 'tests').mkdir()
        shutil.copy(SCRIPTS / 'fails_without_fix.py', self.repo / 'scripts')
        (self.repo / 'Sources').mkdir()
        (self.repo / 'Sources/a.swift').write_text('let a = 1\n')
        (self.repo / 'tests/test_a.py').write_text('class T:\n    def helper(self):\n        pass\n\n    def test_one(self):\n        x = 1\n')
        self.git('init', '-q')
        self.git('add', '-A')
        self.git('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'base')
        self.base = self.git('rev-parse', 'HEAD').strip()
        spec = importlib.util.spec_from_file_location('fwf', self.repo / 'scripts/fails_without_fix.py')
        self.fwf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.fwf)

    def tearDown(self):
        shutil.rmtree(self.repo)

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args], capture_output=True, text=True, check=True).stdout


class FailsWithoutFixTests(TempRepoMixin, unittest.TestCase):
    def test_it_finds_the_tests_a_diff_adds_or_changes_not_their_helpers(self):
        (self.repo / 'tests/test_a.py').write_text('class T:\n    def helper(self):\n        return 2\n\n    def test_one(self):\n        x = 2\n'
                                                   '\n    def test_two(self):\n        def inner():\n            pass\n        inner()\n')
        self.assertEqual(self.fwf.changed_tests(self.base), [('test_a', 'test_one'), ('test_a', 'test_two')])

    def test_a_blank_line_the_diff_adds_names_no_test(self):
        # #131 added blank lines and a class after the last test of a file; the test above them is not a changed test
        (self.repo / 'tests/test_a.py').write_text((self.repo / 'tests/test_a.py').read_text()
                                                   + '\n\n\nclass U:\n    def test_new(self):\n        pass\n')
        self.assertEqual(self.fwf.changed_tests(self.base), [('test_a', 'test_new')])

    def test_a_failure_counts_only_when_unittest_names_the_test(self):
        def outcome(code, text):
            saved, self.fwf.subprocess.run = self.fwf.subprocess.run, lambda *a, **k: subprocess.CompletedProcess(a, code, text, '')
            try:
                return self.fwf.run('test_a', 'test_one')[0]
            finally:
                self.fwf.subprocess.run = saved
        named = 'ERROR: test_one (__main__.T.test_one)\nKeyError: "x"\nRan 1 test in 1s\nFAILED (errors=1)\n'
        self.assertEqual(outcome(1, named), 'fail')
        self.assertEqual(outcome(1, 'Ran 1 test in 30s\nrun.sh: the suite timed out\n'), 'unclean')  # a hang, not the test's failure
        self.assertEqual(outcome(1, 'Traceback\nImportError: no module\n'), 'unclean')
        self.assertEqual(outcome(0, 'Ran 1 test in 1s\nOK\n'), 'pass')
        self.assertEqual(outcome(0, 'Ran 1 test in 1s\nOK (skipped=1)\n'), 'unclean')  # it showed nothing, with the fix or without

    def test_undoing_the_fix_restores_every_file_outside_tests(self):
        (self.repo / 'Sources/a.swift').write_text('let a = 2\n')
        (self.repo / 'Sources/b.swift').write_text('let b = 1\n')
        (self.repo / 'tests/test_a.py').write_text('changed\n')
        self.git('add', '-A')
        self.fwf.undo_fix(self.base)
        self.assertEqual((self.repo / 'Sources/a.swift').read_text(), 'let a = 1\n')
        self.assertFalse((self.repo / 'Sources/b.swift').exists())
        self.assertEqual((self.repo / 'tests/test_a.py').read_text(), 'changed\n')


class FwfMainStubMixin:
    """fails_without_fix.py loaded with git, make and the suites stubbed, for main()'s exit codes. Every call
    is recorded, so a test can say which git commands main() made and whether the revert ran."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location('fwf_main', SCRIPTS / 'fails_without_fix.py')
        self.fwf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.fwf)
        self.git_calls = []
        self.changed_tests_calls = []
        self.undo_calls = []
        self.git_status = ''  # what git status prints: '' when clean, a line when dirty
        self.changed = []
        self.run_answers = []
        self.build_returncode = 0
        self.build_stderr = ''

        def fake_git(*args):
            self.git_calls.append(args)
            if args[0] == 'status':
                return self.git_status
            if args[0] == 'reset':
                return ''
            raise AssertionError(f'unexpected git call: {args}')

        def fake_changed_tests(base):
            self.changed_tests_calls.append(base)
            return list(self.changed)

        def fake_run(suite, test):
            if not self.run_answers:
                raise AssertionError(f'unexpected run: {suite} {test}')
            return self.run_answers.pop(0)

        def fake_undo_fix(base):
            self.undo_calls.append(base)

        def fake_subprocess_run(args, **kwargs):
            if args[0] != 'make':
                raise AssertionError(f'unexpected subprocess call: {args}')
            return subprocess.CompletedProcess(args, self.build_returncode, '', self.build_stderr)

        for name, fake in [('git', fake_git), ('changed_tests', fake_changed_tests), ('run', fake_run), ('undo_fix', fake_undo_fix)]:
            patcher = mock.patch.object(self.fwf, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(self.fwf.subprocess, 'run', fake_subprocess_run)
        patcher.start()
        self.addCleanup(patcher.stop)

    def main_exit(self, argv):
        """fwf.main() under argv with stdout captured; returns (exit code, output)."""
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', argv), contextlib.redirect_stdout(out):
            code = self.fwf.main()
        return code, out.getvalue()


class FailsWithoutFixMainTests(FwfMainStubMixin, unittest.TestCase):
    def test_a_dirty_tree_gives_3_before_any_test_is_looked_for(self):
        self.git_status = ' M Sources/a.swift\n'
        code, out = self.main_exit(['fails_without_fix.py', 'main'])
        self.assertEqual(code, 3)
        self.assertIn('the tree has uncommitted changes', out)
        self.assertEqual(self.changed_tests_calls, [])

    def test_no_changed_test_gives_2(self):
        code, out = self.main_exit(['fails_without_fix.py', 'main'])
        self.assertEqual(code, 2)
        self.assertIn('no new or changed test', out)

    def test_with_the_fix_a_failing_test_gives_1_and_an_unclean_one_gives_3(self):
        self.changed = [('test_a', 'test_one')]
        self.run_answers = [('fail', ['FAIL: test_one'])]
        code, out = self.main_exit(['fails_without_fix.py', 'main'])
        self.assertEqual(code, 1)
        self.assertIn('with the fix:    test_a test_one: fail', out)
        self.run_answers = [('unclean', [])]
        code, out = self.main_exit(['fails_without_fix.py', 'main'])
        self.assertEqual(code, 3)
        self.assertIn('with the fix:    test_a test_one: unclean', out)
        self.assertEqual(self.undo_calls, [])

    def test_with_the_fix_undone_the_build_and_the_tests_decide_the_exit(self):
        self.changed = [('test_a', 'test_one')]
        self.build_returncode = 1  # the reverted tree does not build
        self.build_stderr = 'make: *** [build] Error 1\n'
        self.run_answers = [('pass', [])]  # only the with-fix run happens
        code, out = self.main_exit(['fails_without_fix.py', 'main'])
        self.assertEqual(code, 3)
        self.assertIn('the tree does not build', out)

        self.build_returncode = 0
        self.run_answers = [('pass', []), ('unclean', [])]
        code, out = self.main_exit(['fails_without_fix.py', 'main'])
        self.assertEqual(code, 3)
        self.assertIn('without the fix: test_a test_one: unclean', out)

        self.run_answers = [('pass', []), ('pass', [])]
        code, out = self.main_exit(['fails_without_fix.py', 'main'])
        self.assertEqual(code, 1)
        self.assertIn('every changed test passes without the fix too', out)

        self.run_answers = [('pass', []), ('fail', ['FAIL: test_one'])]
        code, out = self.main_exit(['fails_without_fix.py', 'main'])
        self.assertEqual(code, 0)
        self.assertIn('the fix is what makes its test pass', out)
        self.assertEqual(self.undo_calls, ['main'] * 4)

    def test_the_tree_is_reset_after_the_revert_unless_keep_is_given(self):
        self.changed = [('test_a', 'test_one')]
        self.run_answers = [('pass', []), ('fail', ['FAIL: test_one'])]
        code, _ = self.main_exit(['fails_without_fix.py', 'main'])
        self.assertEqual(code, 0)
        self.assertEqual(self.git_calls, [('status', '--porcelain', '--untracked-files=no'),
                                          ('reset', '-q', '--hard', 'HEAD')])
        self.git_calls.clear()
        self.run_answers = [('pass', []), ('fail', ['FAIL: test_one'])]
        code, _ = self.main_exit(['fails_without_fix.py', 'main', '--keep'])
        self.assertEqual(code, 0)
        self.assertEqual(self.git_calls, [('status', '--porcelain', '--untracked-files=no')])


class SmallHelperTests(unittest.TestCase):
    def test_collapse_joins_runs_of_whitespace_and_strips_the_ends(self):
        self.assertEqual(contracts.collapse('  a  b\t c  \n\n d '), 'a b c d')
        self.assertEqual(contracts.collapse(''), '')

    def test_entries_drops_blank_and_hash_lines_but_keeps_a_space_before_hash(self):
        self.assertEqual(contracts.entries('a\n\n# comment\n b # inline\nc\n'), ['a', ' b # inline', 'c'])
        self.assertEqual(contracts.entries(None), [])
        self.assertEqual(contracts.entries(''), [])

    def test_named_returns_the_entry_verbatim_only_for_the_comment_baseline(self):
        self.assertEqual(contracts.named('scripts/comment-baseline.txt', 'docs/a.md\tsome rule\nrest'), 'docs/a.md')
        self.assertEqual(contracts.named('scripts/lint-baseline.txt', 'Interact.swift\tswallowed-result\nrest'), 'Sources/Interact.swift')
        self.assertEqual(contracts.named('scripts/format-baseline.txt', 'Interact.swift\t12'), 'Sources/Interact.swift')

    def test_classes_keeps_the_prefix_less_class_labels_in_order(self):
        self.assertEqual(contracts.classes(['lint', 'class:tests', 'class:bugfix', 'feature']), ['tests', 'bugfix'])
        self.assertEqual(contracts.classes([]), [])


class ContractEdgeTests(unittest.TestCase):
    """Boundary cases of lint(), bugfix() and plumbing(): the smallest change dict each reads, pinned to the
    exact string or None it returns."""

    def test_lint_count_baseline_a_count_that_stays_is_neither_grew_nor_dropped(self):
        # scripts/format-baseline.txt entries are File.swift\tRule\tN: an unchanged N grew nothing and dropped
        # nothing, so lint() reports the shrinks-no-baseline message.
        counts = 'Logo.swift\tformat\t10\n'
        self.assertEqual(contracts.lint({'base': {'scripts/format-baseline.txt': counts},
                                         'head': {'scripts/format-baseline.txt': counts},
                                         'files': ['scripts/format-baseline.txt'], 'patches': {}, 'jobs': {},
                                         'comments': [], 'sha': ''}),
                         'class:lint shrinks no baseline (scripts/lint-baseline.txt, scripts/comment-baseline.txt, '
                         'scripts/format-baseline.txt)')

    def test_lint_count_baseline_a_count_one_lower_is_a_drop_and_needs_no_line_match(self):
        # 10 -> 9 drops the entry, so Sources/Logo.swift lands in `whole` and its patch is skipped:
        # a patch that only adds lines still passes.
        self.assertIsNone(contracts.lint({'base': {'scripts/format-baseline.txt': 'Logo.swift\tformat\t10\n'},
                                          'head': {'scripts/format-baseline.txt': 'Logo.swift\tformat\t9\n'},
                                          'files': ['scripts/format-baseline.txt', 'Sources/Logo.swift'],
                                          'patches': {'Sources/Logo.swift': '@@ -1 +1,2 @@\n func go() {}\n+ let y = 2\n'},
                                          'jobs': {'check': 'success'}, 'comments': [], 'sha': ''}))

    def test_lint_count_baseline_a_count_one_higher_is_grew_naming_file_and_rule(self):
        self.assertEqual(contracts.lint({'base': {'scripts/format-baseline.txt': 'Logo.swift\tformat\t10\n'},
                                         'head': {'scripts/format-baseline.txt': 'Logo.swift\tformat\t11\n'},
                                         'files': ['scripts/format-baseline.txt'], 'patches': {}, 'jobs': {},
                                         'comments': [], 'sha': ''}),
                         'scripts/format-baseline.txt grew: Logo.swift/format')

    def test_lint_lines_baseline_a_duplicated_entry_removed_once_is_a_drop(self):
        entry = 'Interact.swift\tswallowed-result\t_ = try? page.run(x)'
        self.assertIsNone(contracts.lint({'base': {'scripts/lint-baseline.txt': entry + '\n' + entry + '\n'},
                                          'head': {'scripts/lint-baseline.txt': entry + '\n'},
                                          'files': ['scripts/lint-baseline.txt'], 'patches': {},
                                          'jobs': {'check': 'success'}, 'comments': [], 'sha': ''}))

    def test_lint_lines_baseline_the_same_entry_added_once_more_is_grew(self):
        entry = 'Interact.swift\tswallowed-result\t_ = try? page.run(x)'
        self.assertEqual(contracts.lint({'base': {'scripts/lint-baseline.txt': entry + '\n'},
                                         'head': {'scripts/lint-baseline.txt': entry + '\n' + entry + '\n'},
                                         'files': ['scripts/lint-baseline.txt'], 'patches': {}, 'jobs': {},
                                         'comments': [], 'sha': ''}),
                         "scripts/lint-baseline.txt grew: 'Interact.swift\\tswallowed-result\\t_ = try? page.run(x)'")

    def test_lint_with_a_valid_drop_a_green_check_job_passes(self):
        self.assertIsNone(contracts.lint({'base': {'scripts/format-baseline.txt': 'Logo.swift\tformat\t10\n'},
                                          'head': {'scripts/format-baseline.txt': 'Logo.swift\tformat\t9\n'},
                                          'files': ['scripts/format-baseline.txt'], 'patches': {},
                                          'jobs': {'check': 'success'}, 'comments': [], 'sha': ''}))

    def test_bugfix_a_change_whose_only_test_file_is_not_a_test_file_adds_or_changes_no_test(self):
        # tests/server.py is not tests/test_*.py, so there is no test to fail without the fix.
        self.assertEqual(contracts.bugfix({'base': {}, 'head': {},
                                           'files': ['tests/server.py', 'Sources/Logo.swift'], 'patches': {},
                                           'jobs': {}, 'comments': [], 'sha': ''}),
                         'class:bugfix adds or changes no test (tests/test_*.py)')

    def test_bugfix_a_test_file_and_a_source_with_a_green_contract_job_passes(self):
        self.assertIsNone(contracts.bugfix({'base': {}, 'head': {},
                                            'files': ['tests/test_x.py', 'Sources/Logo.swift'], 'patches': {},
                                            'jobs': {'contract': 'success'}, 'comments': [], 'sha': ''}))

class UndoFixEdgeTests(TempRepoMixin, unittest.TestCase):
    """undo_fix() against real staged diffs: what a rename, a deletion and a tests/ path do to the tree."""

    def test_a_renamed_source_file_is_restored_under_its_old_name_and_the_new_one_is_removed(self):
        self.git('mv', 'Sources/a.swift', 'Sources/c.swift')  # a rename: git prints R100, the old path, then the new one
        self.fwf.undo_fix(self.base)
        self.assertEqual((self.repo / 'Sources/a.swift').read_text(), 'let a = 1\n')
        self.assertFalse((self.repo / 'Sources/c.swift').exists())

    def test_a_source_file_renamed_into_tests_is_restored_and_the_tests_path_is_left_alone(self):
        self.git('mv', 'Sources/a.swift', 'tests/a_fixture.swift')
        self.fwf.undo_fix(self.base)
        self.assertEqual((self.repo / 'Sources/a.swift').read_text(), 'let a = 1\n')
        self.assertTrue((self.repo / 'tests/a_fixture.swift').exists())  # tests/ is not undone, not even a rename target

    def test_a_file_renamed_out_of_tests_into_sources_is_removed_from_sources(self):
        self.git('mv', 'tests/test_a.py', 'Sources/test_a.py')  # R100, tests/test_a.py then Sources/test_a.py: the base has no Sources/test_a.py
        self.fwf.undo_fix(self.base)
        self.assertFalse((self.repo / 'Sources/test_a.py').exists())

    def test_a_deleted_source_file_comes_back_with_its_base_text(self):
        (self.repo / 'Sources/a.swift').unlink()
        self.git('add', '-A')  # a deletion: git prints D and the one path, which undo_fix() checks out from base
        self.fwf.undo_fix(self.base)
        self.assertEqual((self.repo / 'Sources/a.swift').read_text(), 'let a = 1\n')

    def test_a_file_added_under_tests_is_left_in_place(self):
        added = 'class U:\n    def test_two(self):\n        pass\n'
        (self.repo / 'tests/b_fixture.py').write_text(added)
        (self.repo / 'Sources/a.swift').write_text('let a = 2\n')
        self.git('add', '-A')  # the add under tests/ is skipped; the source beside it is still undone
        self.fwf.undo_fix(self.base)
        self.assertEqual((self.repo / 'tests/b_fixture.py').read_text(), added)
        self.assertEqual((self.repo / 'Sources/a.swift').read_text(), 'let a = 1\n')


class FailsWithoutFixBuildTests(FwfMainStubMixin, unittest.TestCase):
    """main() when the reverted tree does not build: it stops at 3, and the tree is put back either way."""

    def test_a_build_that_fails_without_the_fix_gives_3_after_the_tree_is_put_back(self):
        self.changed = [('test_a', 'test_one')]
        self.build_returncode = 1  # make build fails on the reverted tree
        self.build_stderr = 'make: *** [build] Error 1\n'
        self.run_answers = [('pass', [])]  # only the with-fix run happens; the suite is never run again
        code, out = self.main_exit(['fails_without_fix.py', 'main'])
        self.assertEqual(code, 3)
        self.assertIn('the tree does not build', out)
        self.assertEqual(self.undo_calls, ['main'])  # the revert ran, before the build
        self.assertEqual(self.git_calls, [('status', '--porcelain', '--untracked-files=no'),
                                          ('reset', '-q', '--hard', 'HEAD')])  # the tree is restored after all



class LiveLabelsTests(unittest.TestCase):
    """ci.yml's labels step: `gh pr create --label` adds the labels after the event that starts CI, so contract reads them from GitHub (#242)."""

    def labels(self, gh):
        ci = (Path(__file__).resolve().parent.parent / '.github/workflows/ci.yml').read_text()
        step = re.search(r'- id: labels\n.*?run: \|\n(.*?)\n        env:', ci, re.S).group(1)
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / 'gh'
            fake.write_text(f'#!/bin/sh\n{gh}\n')
            fake.chmod(0o755)
            env = {**os.environ, 'PATH': f'{tmp}:{os.environ["PATH"]}', 'GITHUB_REPOSITORY': 'o/r', 'PR': '7',
                   'EVENT_LABELS': 'agent class:bugfix', 'GITHUB_OUTPUT': f'{tmp}/out'}
            subprocess.run(['bash', '-e', '-c', step], env=env, check=True, capture_output=True, timeout=30)  # as Actions runs it
            return Path(f'{tmp}/out').read_text()

    def test_a_label_added_after_the_event_reaches_the_contract(self):
        self.assertEqual(self.labels('[ "$2" = repos/o/r/issues/7/labels ] && echo agent class:feature'), 'labels=agent class:feature\n')

    def test_the_events_labels_stand_when_github_cannot_be_read(self):
        self.assertEqual(self.labels('exit 1'), 'labels=agent class:bugfix\n')


if __name__ == '__main__':
    unittest.main()
