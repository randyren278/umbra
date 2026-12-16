"""Direct tests for scripts/lint.py's bare_returns(): a run closure returning without a reply."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

spec = importlib.util.spec_from_file_location('lint', ROOT / 'scripts/lint.py')
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)


class LintReturnsTests(unittest.TestCase):

    def test_top_level_return_alone_on_line(self):
        code = """Command(name: "test") { a, b, reply in
    return
}"""
        self.assertEqual(list(lint.bare_returns(code)), [2])

    def test_guard_else_return_on_same_line(self):
        code = """Command(name: "test") { a, b, reply in
    guard ok else { return }
}"""
        self.assertEqual(list(lint.bare_returns(code)), [2])

    def test_return_with_reply_not_flagged(self):
        code = """Command(name: "test") { a, b, reply in
    return reply(.ok)
    reply(.fail); return
}"""
        self.assertEqual(list(lint.bare_returns(code)), [])

    def test_nested_block_return_not_flagged(self):
        code = """Command(name: "test") { a, b, reply in
    if x {
        return
    }
}"""
        self.assertEqual(list(lint.bare_returns(code)), [])

    def test_custom_reply_parameter_name(self):
        code_with_done = """Command(name: "test") { _, args, done in
    return done(.ok)
}"""
        self.assertEqual(list(lint.bare_returns(code_with_done)), [])
        code_bare = """Command(name: "test") { _, args, done in
    return
}"""
        self.assertEqual(list(lint.bare_returns(code_bare)), [2])

    def test_closure_without_three_params_skipped(self):
        code = """Command(name: "test") { a in
    return
}"""
        self.assertEqual(list(lint.bare_returns(code)), [])

    def test_method_call_not_matched(self):
        code = """x.Command(name: "test") { a, b, reply in
    return
}"""
        self.assertEqual(list(lint.bare_returns(code)), [])

    def test_two_commands_with_bare_returns(self):
        code = """Command(name: "first") { a, b, reply in
    return
}
Command(name: "second") { a, b, reply in
    guard ok else { return }
}"""
        self.assertEqual(list(lint.bare_returns(code)), [2, 5])

    def test_return_with_value_not_flagged(self):
        code = """Command(name: "test") { a, b, reply in
    return value
}"""
        self.assertEqual(list(lint.bare_returns(code)), [])

    def test_a_return_in_the_arguments_is_not_the_run_closure(self):
        code = """Command(name: "test", check: { return }) { a, b, reply in
    reply(.ok)
}"""
        self.assertEqual(list(lint.bare_returns(code)), [])
    def test_the_closures_own_reply_name_is_the_one_that_counts(self):
        code = """Command(name: "test") { _, args, done in
    done(.ok); return
}"""
        self.assertEqual(list(lint.bare_returns(code)), [])

    def test_a_line_that_opens_a_block_and_returns_inside_it_is_nested(self):
        code = """Command(name: "test") { a, b, reply in
    if x { return
    }
}"""
        self.assertEqual(list(lint.bare_returns(code)), [])

if __name__ == '__main__':
    unittest.main()