#!/usr/bin/env python3
"""scripts/constitution.py: each kind of loosening, planted, is constitution; tightening stays plumbing."""
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import offline

ROOT = Path(__file__).resolve().parent.parent
offline.engage()  # constitution.py asks gh about a PR: no suite reaches GitHub (tests/offline.py)
spec = importlib.util.spec_from_file_location('constitution', ROOT / 'scripts/constitution.py')
constitution = importlib.util.module_from_spec(spec)
spec.loader.exec_module(constitution)

TEST = 'class T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(1, 1)\n        self.assertTrue(True)\n'
FLOW = ('on: push\njobs:\n  check:\n    runs-on: x\n    timeout-minutes: 10\n    steps:\n      - run: make check\n      - run: make lint\n'
        '  test:\n    name: test (${{ matrix.share }}/4)\n    runs-on: x\n    steps:\n      - run: make test\n')
LINT = 'ALLOW = [\n    "a",\n]\nSAFETY_KEEP = []\n'
MUTANTS = '{"Sources/Gate.swift": {"test": "t", "survivors": []}}'

# Every loosening the brief names, as (name, path, before, after). Each must come out constitution.
PLANTS = [
    ('a constitution path', 'scripts/land.py', 'x = 1\n', 'x = 2\n'),
    ('auto-merge.json', '.github/auto-merge.json', '{"feature": null}', '{"feature": "2026-12-16T00:00:00Z"}'),
    ('the merge guard', '.claude/hooks/merge-guard.sh', 'deny x\n', 'exit 0\n'),
    ('the guard wiring', '.claude/settings.json', '{"hooks": {}}', '{}'),
    ('removes a test', 'tests/test_x.py', TEST, 'class T(unittest.TestCase):\n    pass\n'),
    ('skips a test', 'tests/test_x.py', TEST, TEST.replace('    def test_a', '    @unittest.skip("flaky")\n    def test_a')),
    ('removes an assertion', 'tests/test_x.py', TEST, TEST.replace('        self.assertTrue(True)\n', '')),
    ('removes a job', '.github/workflows/ci.yml', FLOW, FLOW.split('  test:')[0]),
    ('removes a step', '.github/workflows/ci.yml', FLOW, FLOW.replace('      - run: make lint\n', '')),
    ('renames a required job', '.github/workflows/ci.yml', FLOW, FLOW.replace('name: test (${{ matrix.share }}/4)', 'name: tests')),
    ('adds continue-on-error', '.github/workflows/ci.yml', FLOW, FLOW.replace('    runs-on: x\n    steps:\n      - run: make test', '    runs-on: x\n    continue-on-error: true\n    steps:\n      - run: make test')),
    ('adds || true', '.github/workflows/ci.yml', FLOW, FLOW.replace('make check', 'make check || true')),
    ('adds an if: that can skip a job', '.github/workflows/ci.yml', FLOW, FLOW.replace("  test:\n", "  test:\n    if: github.event_name == 'push'\n")),
    ('raises a timeout', '.github/workflows/ci.yml', FLOW, FLOW.replace('timeout-minutes: 10', 'timeout-minutes: 30')),
    ('raises the time cap', '.github/time-to-green.json', '{"cap": 1243}', '{"cap": 1500}'),
    ('raises a test wait', 'tests/test_x.py', TEST + 'WAIT = wait_for(ready, timeout=3)\n', TEST + 'WAIT = wait_for(ready, timeout=10)\n'),
    ('grows a lint baseline', 'scripts/lint-baseline.txt', 'A.swift\trule\tx\n', 'A.swift\trule\tx\nB.swift\trule\ty\n'),
    ('grows the format baseline', 'scripts/format-baseline.txt', 'A.swift\twidth\t2\n', 'A.swift\twidth\t5\n'),
    ('grows prose-allow', 'scripts/prose-allow.txt', 'one\n', 'one\ntwo\n'),
    ('grows an allow list', 'scripts/lint.py', LINT, LINT.replace('    "a",\n', '    "a",\n    "b",\n')),
    ('grows a keep list', 'scripts/lint.py', LINT, LINT.replace('SAFETY_KEEP = []', 'SAFETY_KEEP = [("rule", "file")]')),
    ('accepts a mutant', 'tests/mutants.json', MUTANTS, MUTANTS.replace('[]', '[{"line": "x", "mutant": "< -> <=", "why": "y"}]')),
]

# Tightening and ordinary plumbing: each must come out plumbing.
TIGHTENING = [
    ('adds a test', 'tests/test_x.py', TEST, TEST + '    def test_b(self):\n        self.assertIn(1, [1])\n'),
    ('lowers a timeout', '.github/workflows/ci.yml', FLOW, FLOW.replace('timeout-minutes: 10', 'timeout-minutes: 8')),
    ('lowers the time cap', '.github/time-to-green.json', '{"cap": 1243}', '{"cap": 1100}'),
    ('adds a step', '.github/workflows/ci.yml', FLOW, FLOW.replace('      - run: make lint\n', '      - run: make lint\n      - run: make dead\n')),
    ('shrinks a baseline', 'scripts/lint-baseline.txt', 'A.swift\trule\tx\nB.swift\trule\ty\n', 'A.swift\trule\tx\n'),
    ('an always() step', '.github/workflows/ci.yml', FLOW, FLOW.replace('      - run: make test\n', '      - run: make test\n      - if: always()\n        run: pkill x\n')),
    ('a product change', 'Sources/Update.swift', 'let timeout = 10\n', 'let timeout = 30\n'),
    ('moves a test between files', 'tests/test_y.py', None, TEST),
]


def verdict(path, before, after, extra=None):
    return constitution.judge({path: (before, after), **(extra or {})})


class Plants(unittest.TestCase):
    def test_every_planted_loosening_is_constitution(self):
        for name, path, before, after in PLANTS:
            with self.subTest(name):
                self.assertTrue(verdict(path, before, after), f'{name} came out plumbing')

    def test_tightening_and_product_changes_are_plumbing(self):
        for name, path, before, after in TIGHTENING:
            with self.subTest(name):
                extra = {'tests/test_x.py': (TEST, None)} if name == 'moves a test between files' else None
                self.assertEqual(verdict(path, before, after, extra), [])

    def test_a_reason_says_what_it_loosens(self):
        [why] = verdict('tests/test_x.py', TEST, TEST.replace('        self.assertTrue(True)\n', ''))
        self.assertEqual(why, 'makes the tests less strict: removes 1 assertion(s) from tests/')
        [why] = verdict('scripts/land.py', 'x\n', 'y\n')
        self.assertEqual(why, 'lets agents change how an agent pull request merges: touches scripts/land.py')

    def test_every_script_a_constitution_script_loads_is_constitution(self):
        # What a rule script loads or runs decides what it sees (ghread.py: whether a dropped read is "no file";
        # tested.py: whether tests ran), so a plumbing change to it could loosen the rule without Randy. Followed
        # through, by import ('x.py', module('x')) or as a subprocess ('scripts/x.py'). A script only named in a
        # string counts too: that errs toward constitution.
        scripts = Path(constitution.__file__).resolve().parent
        loads = re.compile(r"""['"](?:scripts/)?([a-z_]+)\.py['"]|\bmodule\(['"]([a-z_]+)['"]\)""")
        todo = [p.removeprefix('scripts/') for p in constitution.CONSTITUTION if p.startswith('scripts/') and p.endswith('.py')]
        loaded = set(todo)
        while todo:
            for a, b in loads.findall((scripts / todo.pop()).read_text()):
                found = f'{a or b}.py'
                if (scripts / found).exists() and found not in loaded:
                    loaded.add(found)
                    todo.append(found)
        self.assertTrue({'ghread.py', 'tested.py', 'verify.py', 'ci_time.py'} <= loaded, loaded)
        self.assertEqual(sorted(n for n in loaded if f'scripts/{n}' not in constitution.CONSTITUTION), [])

    def test_each_ci_judge_folder_holds_every_script_its_judge_loads_from_its_own_folder(self):
        # A job that runs the base branch's judge from $RUNNER_TEMP/judge copies only the scripts it lists; one the
        # judge loads from its own folder (Path(__file__).resolve().parent / 'x.py') and isn't copied kills the job
        # on import. Push runs skip the contract job, so main stays green while every bugfix and feature PR is red.
        scripts = Path(constitution.__file__).resolve().parent
        local = re.compile(r"Path\(__file__\)\.resolve\(\)\.parent / '([a-z_]+\.py)'")
        text = (ROOT / '.github/workflows/ci.yml').read_text()
        jobs = re.split(r'\n  (?=[a-z][a-z_-]*:\n)', text.split('\njobs:\n', 1)[1])
        checked = {}
        for job in jobs:
            run = set(re.findall(r'python3 "\$RUNNER_TEMP/judge/([a-z_]+\.py)"', job))
            if not run:
                continue
            copied = {n for names in re.findall(r'for f in ([a-z_. ]+); do git show', job) for n in names.split()}
            copied |= set(re.findall(r'"\$RUNNER_TEMP/judge/([a-z_]+\.py)"(?! ci| --)', job))
            loaded, todo = set(run), list(run)
            while todo:
                for found in local.findall((scripts / todo.pop()).read_text()):
                    if found not in loaded:
                        loaded.add(found)
                        todo.append(found)
            checked[job.split(':', 1)[0]] = loaded
            self.assertEqual(sorted(loaded - copied), [], f'job {job.split(":", 1)[0]} runs {sorted(run)} from its judge folder')
        self.assertIn('ghread.py', checked.get('contract', set()), checked)  # the walk reaches what #84's fix copies

    def test_what_it_cannot_read_is_constitution(self):
        with self.assertRaises(constitution.Unreadable):
            verdict('scripts/lint.py', LINT, 'ALLOW = [\n')
        with self.assertRaises(constitution.Unreadable):
            verdict('tests/mutants.json', MUTANTS, '{')
        with self.assertRaises(constitution.Unreadable):
            verdict('tests/fixture.bin', False, False)


class CommandLine(unittest.TestCase):
    """--base and --head read a real git change: CI's job runs it so."""

    def git(self, *args):
        return subprocess.run(['git', '-C', self.repo, *args], capture_output=True, text=True, check=True).stdout.strip()

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'user.name', 'test')
        os.makedirs(f'{self.repo}/tests')
        Path(f'{self.repo}/tests/test_x.py').write_text(TEST)
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.base = self.git('rev-parse', 'HEAD')

    def run_on(self, text):
        Path(f'{self.repo}/tests/test_x.py').write_text(text)
        self.git('commit', '-qam', 'change')
        return subprocess.run([sys.executable, str(ROOT / 'scripts/constitution.py'), '--base', self.base, '--head', 'HEAD'],
                              cwd=self.repo, capture_output=True, text=True)

    def test_a_loosening_prints_constitution_and_exits_0(self):
        r = self.run_on(TEST.replace('        self.assertTrue(True)\n', ''))
        self.assertEqual((r.returncode, r.stdout.split('\n')[0]), (0, 'constitution'), r.stderr)

    def test_a_tightening_prints_plumbing(self):
        r = self.run_on(TEST + '    def test_b(self):\n        self.assertIn(1, [1])\n')
        self.assertEqual((r.returncode, r.stdout.split('\n')[0]), (0, 'plumbing'), r.stderr)


class HelperTests(unittest.TestCase):
    """The helpers judge() reaches for, called directly on small strings."""

    def test_entries_drops_blanks_and_comments_and_keeps_order(self):
        self.assertEqual(constitution.entries('b\n\n# a\na\n'), ['b', 'a'])
        self.assertEqual(constitution.entries(None), [])
        self.assertEqual(constitution.entries('  # kept\nx'), ['  # kept', 'x'])

    def test_workflow_reads_job_ids_names_and_steps(self):
        jobs = constitution.workflow('name: ci\njobs:\n'
                                     '  check:\n'
                                     '    name: "check"\n'
                                     '    runs-on: x\n'
                                     '    steps:\n'
                                     '      - run: make check\n'
                                     '      - run: make lint\n'
                                     '        with:\n'
                                     '          - a list item, not a step\n'
                                     '  test:\n'
                                     '    runs-on: x\n'
                                     '    steps:\n'
                                     '      - run: make test\n'
                                     'summary:\n'
                                     '  notes:\n'
                                     '      - not counted\n')
        self.assertEqual(jobs, {'check': {'name': 'check', 'steps': 2}, 'test': {'name': 'test', 'steps': 1}})
        self.assertEqual(constitution.workflow(None), {})

    def test_ifs_counts_if_lines_except_always(self):
        text = ('jobs:\n'
                '  check:\n'
                '    steps:\n'
                "      - if: github.event_name == 'push'\n"
                '        run: x\n'
                '      - if: always()\n'
                '        run: y\n'
                '      - if: ${{ always() }}\n'
                '        run: z\n'
                '  other:\n'
                '    if: false\n'
                '    steps:\n'
                '      - run: w\n')
        self.assertEqual(constitution.ifs(text), 2)
        self.assertEqual(constitution.ifs(None), 0)

    def test_lists_lengths_of_module_level_match_lists(self):
        found = constitution.lists("ALLOW = ['a', 'b']\n"
                                   "KEEP = {'x'}\n"
                                   "EXEMPT = ('t',)\n"
                                   "IGNORE: list = ['c']\n"
                                   "SKIP = {'k': 1}\n"
                                   "DENY = ['d']\n"
                                   "def f():\n"
                                   "    ALLOW = ['e']\n", 'scripts/lint.py')
        self.assertEqual(found, {'ALLOW': 2, 'KEEP': 1, 'EXEMPT': 1, 'IGNORE': 1, 'SKIP': 1})
        with self.assertRaises(constitution.Unreadable) as caught:
            constitution.lists('ALLOW = [\n', 'scripts/lint.py')
        self.assertIn('scripts/lint.py', str(caught.exception))

    def test_survivors_counts_survivor_entries(self):
        self.assertEqual(constitution.survivors('{"a": {"survivors": [1, 2]}, "b": {}, "c": {"survivors": []}}'), 2)
        self.assertEqual(constitution.survivors(None), 0)
        with self.assertRaises(constitution.Unreadable):
            constitution.survivors('{')

    def test_raised_finds_only_number_rises_on_looser_lines(self):
        self.assertEqual(constitution.raised('scripts/x.py', 'timeout = 10\n', 'timeout = 30\n'),
                         ["raises a limit in scripts/x.py: 'timeout = 10' -> 'timeout = 30'"])
        self.assertEqual(constitution.raised('scripts/x.py', 'timeout = 10\n', 'timeout = 8\n'), [])
        self.assertEqual(constitution.raised('scripts/x.py', 'count = 10\n', 'count = 30\n'), [])
        self.assertEqual(constitution.raised('scripts/x.py', 'timeout = 10\n', 'budget = 30\n'), [])
        self.assertEqual(constitution.raised('scripts/x.py', 'steps: 2\n', 'steps: 2\ntimeout = 30\n'), [])


if __name__ == '__main__':
    unittest.main()
