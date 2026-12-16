#!/usr/bin/env python3
"""Direct tests for scripts/lint.py's races(): hand-rolled first-call-wins flags in Swift text."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location('lint', ROOT / 'scripts/lint.py')
lint = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lint)


class LintRacesTests(unittest.TestCase):
    def test_guard_then_claim_next_line(self):
        code = """
var answered = false

func send() {
    guard !answered else { return }
    answered = true
    post()
}
"""
        # Line 5 checks; line 6 claims -> line 5.
        self.assertEqual(list(lint.races(code)), [5])

    def test_check_and_claim_same_line(self):
        code = """
var answered = false

func send() { if !answered { answered = true; post() } }
"""
        # Check and claim share line 4 -> line 4.
        self.assertEqual(list(lint.races(code)), [4])

    def test_blank_line_between_check_and_claim(self):
        code = """
var answered = false

func send() {
    guard !answered else { return }

    answered = true
}
"""
        # Line 5 checks; line 6 is blank so the next non-blank line 7 claims -> line 5.
        self.assertEqual(list(lint.races(code)), [5])

    def test_claim_two_nonblank_lines_later_ignored(self):
        code = """
var answered = false

func send() {
    guard !answered else { return }
    post()
    answered = true
}
"""
        # Line 5 checks; the next non-blank line 6 is post(), so the claim on line 7 is too far -> [].
        self.assertEqual(list(lint.races(code)), [])

    def test_flag_reset_to_false_is_state_flag(self):
        code = """
var answered = false

func reset() { answered = false }

func send() {
    guard !answered else { return }
    answered = true
}
"""
        # answered = false in reset() makes it a state flag, so the guard never counts -> [].
        self.assertEqual(list(lint.races(code)), [])

    def test_flag_set_to_other_value_is_state_flag(self):
        code = """
var answered = false

func send() {
    answered = compute()
    guard !answered else { return }
    answered = true
}
"""
        # answered = compute() is neither true nor the declaration, so it is a state flag -> [].
        self.assertEqual(list(lint.races(code)), [])

    def test_self_prefix_counts(self):
        code = """
var answered = false

func send() {
    guard !self.answered else { return }
    self.answered = true
}
"""
        # Line 5 checks self.answered; line 6 claims it -> line 5.
        self.assertEqual(list(lint.races(code)), [5])

    def test_typed_declaration_counts(self):
        code = """
var answered: Bool = false

func send() {
    guard !answered else { return }
    answered = true
}
"""
        # The typed declaration still registers the flag; line 5 checks, line 6 claims -> line 5.
        self.assertEqual(list(lint.races(code)), [5])

    def test_let_constant_is_not_a_flag(self):
        code = """
let answered = false

func send() {
    guard !answered else { return }
    answered = true
}
"""
        # let declares a constant, not a flag, so the name is never registered -> [].
        self.assertEqual(list(lint.races(code)), [])

    def test_prefix_sharing_name_is_not_a_check(self):
        code = """
var answered = false

func send() {
    guard !answeredLater else { return }
    answered = true
}
"""
        # answeredLater is a different name; the word boundary stops answered from matching -> [].
        self.assertEqual(list(lint.races(code)), [])

    def test_negation_must_be_bang_not_not_equal_or_optional(self):
        code = """
var answered = false

func compare(x: Int) { if x != answered { return } }
func read(a: Box) { print(a!.answered) }
"""
        # In x != answered and a!.answered the ! is not a negation, so neither is a check -> [].
        self.assertEqual(list(lint.races(code)), [])

    def test_two_flags_each_reported(self):
        code = """
var answered = false
var handled = false

func send() {
    guard !answered else { return }
    answered = true
    reply()
}

func handle() {
    guard !handled else { return }
    handled = true
    reply()
}
"""
        # answered checks on line 6, handled on line 12; set order is arbitrary, so sort -> [6, 12].
        self.assertEqual(sorted(lint.races(code)), [6, 12])

    def test_comparison_is_not_a_claim(self):
        code = """
var answered = false

func send() {
    guard !answered else { return }
    if answered == true { post() }
}
"""
        # Line 5 checks, but line 6 compares with == rather than claiming = true -> [].
        self.assertEqual(list(lint.races(code)), [])

    def test_a_comparison_elsewhere_is_not_an_assignment(self):
        code = """
var answered = false

func send() {
    guard !answered else { return }
    answered = true
}

func log() { if answered == false { print() } }
"""
        # answered == false compares; it doesn't reassign, so the flag still races -> line 5.
        self.assertEqual(list(lint.races(code)), [5])

    def test_a_bang_after_a_word_or_bracket_is_not_a_negation(self):
        for check in ('box!answered', 'f()!answered', 'a[0]!answered'):
            code = "var answered = false\nif " + check + " {\nanswered = true\n}\n"
            self.assertEqual(list(lint.races(code)), [], check)

    def test_a_comparison_starting_the_next_line_is_not_a_claim(self):
        code = """
var answered = false

func send() {
    guard !answered else { return }
    answered == true ? post() : wait()
}
"""
        # The next line compares with ==; it doesn't claim -> [].
        self.assertEqual(list(lint.races(code)), [])

    def test_a_claim_before_the_check_on_its_line_does_not_count(self):
        code = """
var answered = false

func send() { answered = true; if !answered { post() } }
"""
        # The claim precedes the check, and no claim follows -> [].
        self.assertEqual(list(lint.races(code)), [])

if __name__ == '__main__':
    unittest.main()