"""Tests for scripts/pycheck.py: static checks for unused imports and shadowed test methods."""
import importlib.util
import io
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

# Load pycheck module like test_ci_time.py loads ci_time
spec = importlib.util.spec_from_file_location('pycheck', Path(__file__).resolve().parent.parent / 'scripts/pycheck.py')
pycheck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pycheck)


class PycheckTests(unittest.TestCase):
    def test_syntax_error_reports_correct_line_without_unused_imports(self):
        """Case 1: A file that doesn't compile gives exactly one problem with the right line."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            # Patch ROOT so relative_to works
            with mock.patch.object(pycheck, 'ROOT', tmpdir):
                test_dir = tmpdir / 'test'
                test_dir.mkdir()
                bad_file = test_dir / 'x.py'
                bad_file.write_text('import os\ndef foo(:\n    pass\n')
                
                problems = pycheck.problems(bad_file)
                self.assertEqual(len(problems), 1)
                # Line 2 has the syntax error (the colon after foo)
                self.assertEqual(problems[0], f'test/x.py:2: does not compile: invalid syntax')
                # No unused-import findings come with it
    
    def test_unused_import_os(self):
        """Case 2a: import os unused gives the correct message."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir):
                test_dir = tmpdir / 'test'
                test_dir.mkdir()
                f = test_dir / 'x.py'
                f.write_text('import os\nprint("hello")\n')
                
                problems = pycheck.problems(f)
                self.assertEqual(problems, ['test/x.py:1: unused import os'])
    
    def test_import_os_path_used_is_not_flagged(self):
        """Case 2b: import os.path used as os.path.join gives no problems."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir):
                test_dir = tmpdir / 'test'
                test_dir.mkdir()
                f = test_dir / 'x.py'
                f.write_text('import os.path\npath = os.path.join("a", "b")\n')
                
                problems = pycheck.problems(f)
                self.assertEqual(problems, [])
    
    def test_aliased_import_uses_asname(self):
        """Case 2c: import json as j unused names j."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir):
                test_dir = tmpdir / 'test'
                test_dir.mkdir()
                f = test_dir / 'x.py'
                f.write_text('import json as j\nprint("hello")\n')
                
                problems = pycheck.problems(f)
                self.assertEqual(problems, ['test/x.py:1: unused import j'])
    
    def test_from_import_names_individual_import(self):
        """Case 2d: from a import b unused names b."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir):
                test_dir = tmpdir / 'test'
                test_dir.mkdir()
                f = test_dir / 'x.py'
                f.write_text('from a import b\nprint("hello")\n')
                
                problems = pycheck.problems(f)
                self.assertEqual(problems, ['test/x.py:1: unused import b'])
    
    def test_future_import_not_flagged(self):
        """Case 2e: from __future__ import annotations gives no problems."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir):
                test_dir = tmpdir / 'test'
                test_dir.mkdir()
                f = test_dir / 'x.py'
                f.write_text('from __future__ import annotations\ndef foo(): pass\n')
                
                problems = pycheck.problems(f)
                self.assertEqual(problems, [])
    
    def test_import_in_all_not_flagged(self):
        """Case 2f: an import named in __all__ gives no problems."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir):
                test_dir = tmpdir / 'test'
                test_dir.mkdir()
                f = test_dir / 'x.py'
                f.write_text('import os\n__all__ = ["os"]\n')
                
                problems = pycheck.problems(f)
                self.assertEqual(problems, [])
    
    def test_import_used_in_function_not_flagged(self):
        """Case 2g: an import used only inside a function gives no problems."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir):
                test_dir = tmpdir / 'test'
                test_dir.mkdir()
                f = test_dir / 'x.py'
                f.write_text('import os\ndef foo():\n    return os.getcwd()\n')
                
                problems = pycheck.problems(f)
                self.assertEqual(problems, [])
    
    def test_shadowed_test_method_reports_lines(self):
        """Case 3a: a class with two def test_x reports both lines."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir):
                test_dir = tmpdir / 'test'
                test_dir.mkdir()
                f = test_dir / 'x.py'
                f.write_text('class A:\n    def test_x(self):\n        pass\n    def test_x(self):\n        pass\n')
                
                problems = pycheck.problems(f)
                self.assertEqual(len(problems), 1)
                # Line 1: class A, Line 2: first def, Line 3: pass, Line 4: second def, Line 5: pass
                # Reports the second def's line (4) and shadows the first (2)
                self.assertEqual(problems[0], 'test/x.py:4: A.test_x shadows the one at line 2')
    
    def test_helper_duplicates_not_flagged(self):
        """Case 3b: Two def helper don't count (not starting with test)."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir):
                test_dir = tmpdir / 'test'
                test_dir.mkdir()
                f = test_dir / 'x.py'
                f.write_text('class A:\n    def helper(self):\n        pass\n    def helper(self):\n        pass\n')
                
                problems = pycheck.problems(f)
                self.assertEqual(problems, [])
    
    def test_duplicate_names_in_different_classes_not_flagged(self):
        """Case 3c: Two test_x in different classes don't count."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir):
                test_dir = tmpdir / 'test'
                test_dir.mkdir()
                f = test_dir / 'x.py'
                f.write_text('class A:\n    def test_x(self):\n        pass\nclass B:\n    def test_x(self):\n        pass\n')
                
                problems = pycheck.problems(f)
                self.assertEqual(problems, [])
    
    def test_async_duplicate_test_methods_flagged(self):
        """Case 3d: An async def test_x twice counts."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir):
                test_dir = tmpdir / 'test'
                test_dir.mkdir()
                f = test_dir / 'x.py'
                f.write_text('class A:\n    async def test_x(self):\n        pass\n    async def test_x(self):\n        pass\n')
                
                problems = pycheck.problems(f)
                self.assertEqual(len(problems), 1)
                # Line 1: class A, Line 2: first async def, Line 3: pass, Line 4: second async def, Line 5: pass
                self.assertEqual(problems[0], 'test/x.py:4: A.test_x shadows the one at line 2')
    
    def test_main_exit_zero_on_clean_file(self):
        """Case 4a: main() on a clean file exits 0, prints nothing to stdout, prints summary to stderr."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir), \
                 mock.patch.object(pycheck, 'DIRS', ('tests',)):
                tests_dir = tmpdir / 'tests'
                tests_dir.mkdir()
                clean = tests_dir / 'clean.py'
                clean.write_text('def foo():\n    pass\n')
                
                stdout_buf = io.StringIO()
                stderr_buf = io.StringIO()
                
                with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
                    with self.assertRaises(SystemExit) as cm:
                        pycheck.main()
                
                self.assertEqual(cm.exception.code, 0)
                self.assertEqual(stdout_buf.getvalue(), '')
                stderr_text = stderr_buf.getvalue()
                self.assertTrue(stderr_text.startswith('pycheck: 1 files, 0 problems'))
    
    def test_main_exit_one_with_unused_import(self):
        """Case 4b: main() on file with unused import exits 1, prints problem, summary on stderr."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir), \
                 mock.patch.object(pycheck, 'DIRS', ('tests',)):
                tests_dir = tmpdir / 'tests'
                tests_dir.mkdir()
                bad = tests_dir / 'bad.py'
                bad.write_text('import os\nprint("hello")\n')
                
                stdout_buf = io.StringIO()
                stderr_buf = io.StringIO()
                
                with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
                    with self.assertRaises(SystemExit) as cm:
                        pycheck.main()
                
                self.assertEqual(cm.exception.code, 1)
                self.assertEqual(stdout_buf.getvalue(), 'tests/bad.py:1: unused import os\n')
                stderr_text = stderr_buf.getvalue()
                self.assertTrue(stderr_text.startswith('pycheck: 1 files, 1 problems'))
    
    def test_pycache_files_skipped(self):
        """Case 4c: __pycache__ folder's .py files are skipped."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            with mock.patch.object(pycheck, 'ROOT', tmpdir), \
                 mock.patch.object(pycheck, 'DIRS', ('tests',)):
                tests_dir = tmpdir / 'tests'
                tests_dir.mkdir()
                cache_dir = tests_dir / '__pycache__'
                cache_dir.mkdir()
                cached = cache_dir / 'cached.py'
                cached.write_text('import os\n')  # unused import, but should be skipped
                
                stdout_buf = io.StringIO()
                stderr_buf = io.StringIO()
                
                with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
                    with self.assertRaises(SystemExit) as cm:
                        pycheck.main()
                
                self.assertEqual(cm.exception.code, 0)
                self.assertEqual(stdout_buf.getvalue(), '')
                stderr_text = stderr_buf.getvalue()
                self.assertTrue(stderr_text.startswith('pycheck: 0 files, 0 problems'))


if __name__ == '__main__':
    unittest.main()