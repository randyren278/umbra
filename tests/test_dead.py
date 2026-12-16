"""scripts/dead.py: which Swift and Python definitions appear nowhere else in the repo, so make check can fail on them."""
import contextlib
import importlib.util
import io
import subprocess
import tempfile
import unittest
from pathlib import Path

import offline

offline.engage()
spec = importlib.util.spec_from_file_location('dead', Path(__file__).resolve().parent.parent / 'scripts/dead.py')
dead = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dead)

SWIFT_TEXT = '''func helper() {}
let limit = 3
override func load() {}
@objc func ping() {}
func show(web: WKWebView) {}
func close(win: NSWindow) {}
func notify(_ n: Notification) {}
init() {}
var body: some View { nil }
enum Color {
    case one
}
switch limit {
case one: helper()
}
'''


SWIFT_MAIN_TEXT = '''@main
struct Runner {
    func run() {}
}
'''

PYTHON_TEXT = '''LIMIT = 3


def module_helper():
    pass


@decorator
def route_handler():
    pass


class Widget:
    def method(self):
        pass

    @decorator
    def decorated(self):
        pass

    def __init__(self):
        pass

    def setUp(self):
        pass

    def do_GET(self):
        pass

    def log_message(self, msg):
        pass
'''

PYTHON_TEST_TEXT = '''class Checks:  # no 'Test' in the name: only its test method marks it
    def test_something(self):
        pass


class Other(Checks):
    def helper(self):
        pass
'''


class SwiftTests(unittest.TestCase):
    def test_definitions_are_yielded_and_framework_hooks_are_not(self):
        self.assertEqual(list(dead.swift('a.swift', SWIFT_TEXT)),
                         [(1, 'helper'), (2, 'limit'), (10, 'Color'), (11, 'one')])

    def test_the_line_after_a_bare_main_line_is_not_yielded(self):
        self.assertEqual(list(dead.swift('a.swift', SWIFT_MAIN_TEXT)), [(3, 'run')])


class PythonTests(unittest.TestCase):
    def test_definitions_are_yielded_and_hooks_decorated_names_are_not(self):
        self.assertEqual(list(dead.python('a.py', PYTHON_TEXT)),
                         [(1, 'LIMIT'), (4, 'module_helper'), (13, 'Widget'), (14, 'method')])

    def test_a_class_with_a_test_method_and_a_subclass_of_a_test_class_yield_nothing(self):
        self.assertEqual(list(dead.python('a.py', PYTHON_TEST_TEXT)), [])


class DeadTests(unittest.TestCase):
    def test_only_a_name_used_nowhere_else_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'a.py').write_text(
                'def unused_helper():\n'
                '    pass\n\n\n'
                'def used_helper():\n'
                '    pass\n\n\n'
                'def mentioned():\n'
                '    pass\n\n\n'
                'def test_helper():\n'
                '    pass\n\n\n'
                'def _private():\n'
                '    pass\n\n\n'
                'def main():\n'
                '    pass\n')
            (root / 'b.py').write_text('from a import used_helper\n\nused_helper()\n')
            (root / 'notes.txt').write_text('def txt_helper():\n    pass\n\nmentioned in prose\n')
            found = list(dead.dead(root, ['a.py', 'b.py', 'notes.txt']))
        self.assertEqual(found, [('a.py', 1, 'unused_helper')])


class MainTests(unittest.TestCase):
    def test_main_reports_the_dead_line_fails_and_a_clean_tree_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(['git', 'init', '-q'], cwd=root, check=True)
            (root / 'a.py').write_text('def unused_helper():\n    pass\n')
            subprocess.run(['git', 'add', 'a.py'], cwd=root, check=True)
            out, err = io.StringIO(), io.StringIO()
            old_root = dead.ROOT
            dead.ROOT = root
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = dead.main()
            finally:
                dead.ROOT = old_root
        self.assertEqual(code, 1)
        self.assertEqual(out.getvalue(), 'a.py:1: dead: unused_helper is defined but never used; delete it\n')
        self.assertTrue(err.getvalue().startswith('dead: 1 files, 1 problems ('))

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(['git', 'init', '-q'], cwd=root, check=True)
            (root / 'a.py').write_text('def helper():\n    pass\n\n\nhelper()\n')
            subprocess.run(['git', 'add', 'a.py'], cwd=root, check=True)
            out, err = io.StringIO(), io.StringIO()
            old_root = dead.ROOT
            dead.ROOT = root
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = dead.main()
            finally:
                dead.ROOT = old_root
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue(), '')
        self.assertTrue(err.getvalue().startswith('dead: 1 files, 0 problems ('))


if __name__ == '__main__':
    unittest.main()