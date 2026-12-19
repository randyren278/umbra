import importlib.util
import unittest
from pathlib import Path

import offline
ROOT = Path(__file__).resolve().parent.parent
offline.engage()
spec = importlib.util.spec_from_file_location('loosened', ROOT / 'scripts/loosened.py')
loosened = importlib.util.module_from_spec(spec)
spec.loader.exec_module(loosened)


class JudgeRemovalTests(unittest.TestCase):
    def test_removing_a_test_reports_its_removal(self):
        old = ('class T(unittest.TestCase):\n'
               '    def test_one(self):\n'
               '        self.assertEqual(1, 1)\n'
               '\n'
               '    def test_two(self):\n'
               '        self.assertEqual(2, 2)\n')
        new = ('class T(unittest.TestCase):\n'
               '    def test_one(self):\n'
               '        self.assertEqual(1, 1)\n'
               '        self.assertEqual(2, 2)\n')
        self.assertEqual(loosened.judge({'tests/test_a.py': (old, new)}),
                         ['makes the tests less strict: removes test_two'])

    def test_moving_a_test_between_files_is_not_a_removal(self):
        old_a = ('class T(unittest.TestCase):\n'
                 '    def test_one(self):\n'
                 '        self.assertEqual(1, 1)\n'
                 '\n'
                 '    def test_two(self):\n'
                 '        self.assertEqual(2, 2)\n')
        new_a = ('class T(unittest.TestCase):\n'
                 '    def test_one(self):\n'
                 '        self.assertEqual(1, 1)\n')
        new_b = ('class T(unittest.TestCase):\n'
                 '    def test_two(self):\n'
                 '        self.assertEqual(2, 2)\n')
        change = {'tests/test_a.py': (old_a, new_a), 'tests/test_b.py': (None, new_b)}
        self.assertEqual(loosened.judge(change), [])

    def test_renaming_a_test_reports_the_old_name_removed(self):
        old = ('class T(unittest.TestCase):\n'
               '    def test_one(self):\n'
               '        self.assertEqual(1, 1)\n'
               '\n'
               '    def test_two(self):\n'
               '        self.assertEqual(2, 2)\n')
        new = ('class T(unittest.TestCase):\n'
               '    def test_one(self):\n'
               '        self.assertEqual(1, 1)\n'
               '\n'
               '    def test_three(self):\n'
               '        self.assertEqual(2, 2)\n')
        self.assertEqual(loosened.judge({'tests/test_a.py': (old, new)}),
                         ['makes the tests less strict: removes test_two'])

    def test_adding_a_test_is_not_a_removal(self):
        old = ('class T(unittest.TestCase):\n'
               '    def test_one(self):\n'
               '        self.assertEqual(1, 1)\n')
        new = ('class T(unittest.TestCase):\n'
               '    def test_one(self):\n'
               '        self.assertEqual(1, 1)\n'
               '\n'
               '    def test_two(self):\n'
               '        self.assertEqual(2, 2)\n')
        self.assertEqual(loosened.judge({'tests/test_a.py': (old, new)}), [])

    def test_two_removals_are_reported_sorted(self):
        old = ('class T(unittest.TestCase):\n'
               '    def test_a(self):\n'
               '        self.assertEqual(1, 1)\n'
               '\n'
               '    def test_b(self):\n'
               '        self.assertEqual(2, 2)\n')
        new = ('class T(unittest.TestCase):\n'
               '    def helper(self):\n'
               '        self.assertEqual(1, 1)\n'
               '        self.assertEqual(2, 2)\n')
        self.assertEqual(loosened.judge({'tests/test_a.py': (old, new)}),
                         ['makes the tests less strict: removes test_a',
                          'makes the tests less strict: removes test_b'])

    def test_deleting_a_test_file_reports_its_test_removed(self):
        old = ('class T(unittest.TestCase):\n'
               '    def test_one(self):\n'
               '        self.assertEqual(1, 1)\n')
        why = loosened.judge({'tests/test_a.py': (old, None)})
        self.assertIn('makes the tests less strict: removes test_one', why)

    def test_a_non_test_file_losing_a_test_like_function_is_not_a_removal(self):
        old = 'def helper():\n    return 1\n\ndef test_like():\n    return 2\n'
        new = 'def helper():\n    return 1\n'
        self.assertEqual(loosened.judge({'scripts/x.py': (old, new)}), [])

    def test_removing_a_workflow_job_is_reported(self):
        old = '''name: CI
on: push
jobs:
  check:
    name: Check
    steps:
      - run: echo check
  test:
    name: Test
    steps:
      - run: echo test
'''
        new = '''name: CI
on: push
jobs:
  check:
    name: Check
    steps:
      - run: echo check
'''
        why = loosened.judge({'.github/workflows/ci.yml': (old, new)})
        self.assertIn('makes CI less strict: removes job test from .github/workflows/ci.yml', why)
        self.assertNotIn('makes CI less strict: removes job check from .github/workflows/ci.yml', why)

    def test_adding_a_workflow_job_is_not_a_removal(self):
        old = '''name: CI
on: push
jobs:
  check:
    name: Check
    steps:
      - run: echo check
'''
        new = '''name: CI
on: push
jobs:
  check:
    name: Check
    steps:
      - run: echo check
  test:
    name: Test
    steps:
      - run: echo test
'''
        self.assertEqual(loosened.judge({'.github/workflows/ci.yml': (old, new)}), [])


if __name__ == '__main__':
    unittest.main()