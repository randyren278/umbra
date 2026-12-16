"""scripts/contracts.py and scripts/fails_without_fix.py: what each class's pull request must show to land
without Randy."""
import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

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
    def test_every_class_refuses_a_change_to_what_guards_the_merge(self):
        for cls in ('tests', 'lint', 'bugfix', 'feature'):
            for path in ('.github/workflows/ci.yml', '.github/auto-merge.json', 'scripts/land.py', 'scripts/contracts.py', 'scripts/verify.py',
                         'tests/run.sh', 'Makefile', 'Sources/Gate.swift'):
                self.assertEqual(contracts.check(cls, change('tests/a.py', path)), f'touches {path}: Randy reviews that')
        # class:ci is plumbing: .github/ is its job, and constitution.py, not the label, keeps it off the rules.
        green = {'check': 'success'}
        self.assertIsNone(contracts.check('ci', change('.github/workflows/ci.yml', sha='abc1234', jobs=green,
                                                       comments=['[coach audit] approved at abc1234'])))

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

    def test_lint_needs_make_check_green(self):
        self.assertIn("CI's check job is failure", contracts.check('lint', lint(check='failure')))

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

    def test_feature_needs_a_features_entry_the_contract_job_and_an_audit_for_goldens(self):
        base = json.dumps({'tests': {'commands': [], 'suites': []}, 'reading': {'commands': ['read'], 'suites': ['test_read']}})
        head = json.dumps({'tests': {'commands': [], 'suites': []}, 'reading': {'commands': ['read'], 'suites': ['test_read']},
                           'pages': {'commands': ['page'], 'suites': ['test_page']}})
        files = ('Sources/Page.swift', 'tests/test_page.py', 'tests/features.json', 'tests/golden/help.txt')
        made = lambda **parts: change(*files, **{'base': {'tests/features.json': base}, 'head': {'tests/features.json': head}, 'jobs': {'contract': 'success'}, **parts})
        self.assertIn('needs a "[coach audit] approved" comment', contracts.check('feature', made()))
        self.assertIsNone(contracts.check('feature', made(comments=['looked at the help text. [coach audit] approved'])))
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


class FailsWithoutFixTests(unittest.TestCase):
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

    def test_it_finds_the_tests_a_diff_adds_or_changes_not_their_helpers(self):
        (self.repo / 'tests/test_a.py').write_text('class T:\n    def helper(self):\n        return 2\n\n    def test_one(self):\n        x = 2\n'
                                                   '\n    def test_two(self):\n        def inner():\n            pass\n        inner()\n')
        self.assertEqual(self.fwf.changed_tests(self.base), [('test_a', 'test_one'), ('test_a', 'test_two')])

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


class OwnerTests(unittest.TestCase):
    def test_only_the_owners_comments_count_in_either_shape(self):
        self.assertTrue(contracts.owned({'user': {'login': 'randyren278'}}))  # REST commit and issue comments
        self.assertTrue(contracts.owned({'author': {'login': 'randyren278'}}))  # gh pr view --json comments
        self.assertFalse(contracts.owned({'user': {'login': 'stranger'}}))
        self.assertFalse(contracts.owned({'author': None}))  # a deleted account
        self.assertFalse(contracts.owned({}))


if __name__ == '__main__':
    unittest.main()
