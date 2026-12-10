"""The observation benchmark's harness: a solvable task passes, an impossible one fails and says why."""
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'bench'))
import observe_tasks as o

BUTTON = '<title>t</title><button onclick="fetch(\'/done?task=@T@\')">Go</button>'


def solve(a):
    a.do('open', a.url)
    a.do('click', o.one(a.snapshot(), 'Go').ref)


def look_for_missing(a):
    a.do('open', a.url)
    o.one(a.snapshot(), 'Nonexistent')


def click_but_never_report(a):
    a.do('open', a.url)
    a.do('click', o.one(a.snapshot(), 'Go').ref)


class HarnessTests(unittest.TestCase):
    def results(self, *tasks):
        return {r['task']: r for r in o.run(list(tasks))}

    def test_solvable_task_passes_and_impossible_ones_fail(self):
        got = self.results(
            o.Task('easy', 'button', BUTTON, solve, None),
            o.Task('missing', 'button', BUTTON, look_for_missing, None),
            o.Task('silent', 'button', '<title>t</title><button>Go</button>', click_but_never_report, None),
        )
        self.assertTrue(got['easy']['passed'], got['easy'])
        self.assertGreaterEqual(got['easy']['calls'], 3)
        self.assertGreater(got['easy']['bytes'], 0)
        self.assertFalse(got['missing']['passed'])
        self.assertIn('Nonexistent', got['missing']['reason'])
        self.assertFalse(got['silent']['passed'])
        self.assertIn('never reported', got['silent']['reason'])

    def test_wrong_control_first_fails_even_if_the_right_one_follows(self):
        page = ('<title>t</title><button onclick="fetch(\'/wrong?task=@T@\')">Bad</button>'
                '<button onclick="fetch(\'/done?task=@T@\')">Go</button>')

        def bad_then_good(a):
            a.do('open', a.url)
            text = a.snapshot()
            a.do('click', o.one(text, 'Bad').ref)
            a.do('click', o.one(text, 'Go').ref)
        self.assertFalse(self.results(o.Task('wrong', 'button', page, bad_then_good, None))['wrong']['passed'])

    def test_row_search_reports_unnamed_controls(self):
        text = '- text: Mady\n  - clickable [ref=e1]\n  - clickable [ref=e2]\n- text: Alex\n  - clickable "trash" [ref=e3]\n'
        with self.assertRaises(o.Stuck) as err:
            o.in_row(text, 'Mady', 'Alex', 'trash')
        self.assertIn('2 without a name', str(err.exception))
        self.assertEqual(o.in_row(text, 'Alex', 'Zed', 'trash').ref, 'e3')


if __name__ == '__main__':
    unittest.main()
