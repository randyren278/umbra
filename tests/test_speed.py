"""Agent tabs spend no time on spell checking, and the system does not rewrite what an agent typed."""
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_umbra as base
from server import Server


def spell_checkers():
    """Processes macOS starts for spell checking (a web view with checking on asks AppleSpell for the words it sees)."""
    listing = subprocess.run(['ps', '-axo', 'pid=,command='], capture_output=True, text=True, timeout=30).stdout
    return {line.split()[0] for line in listing.splitlines() if 'AppleSpell' in line}


class SpellCheckTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        cls.srv.page('/form', '<title>f</title><textarea id=t rows=3></textarea>')

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def tearDown(self):
        self.umbra('stop')

    def value(self):
        return self.umbra('eval', 'return t.value').text.strip('\n')

    def test_typing_a_misspelling_is_left_alone_and_trusted(self):
        before = spell_checkers()
        self.assertExit(self.umbra('open', self.srv.url('/form')), 0)
        self.assertExit(self.umbra('eval', 'window.trusted = []; t.addEventListener("input", e => trusted.push(e.isTrusted)); return 1'), 0)
        self.assertExit(self.umbra('click', '#t'), 0)
        self.assertExit(self.umbra('type', 'teh '), 0)
        self.assertEqual(self.value(), 'teh ')
        self.assertEqual(self.umbra('eval', 'return trusted.length > 0 && trusted.every(Boolean)').text.strip(), 'true')
        self.assertEqual(spell_checkers() - before, set())

    def test_key_presses_are_not_autocorrected(self):
        self.assertExit(self.umbra('open', self.srv.url('/form')), 0)
        self.assertExit(self.umbra('click', '#t'), 0)
        for key in ['"', 'a', '"', 'Space', '-', '-', 'Space']:
            self.assertExit(self.umbra('press', key), 0)
        self.assertEqual(self.value(), '"a" -- ')


if __name__ == '__main__':
    unittest.main()
