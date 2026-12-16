"""safe_next (bench/site/server.py) keeps a sign-in's `next` redirect on the site."""
import importlib
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'bench/site'))
server = importlib.import_module('server')
DEFAULT = '/app'


class SiteNextTests(unittest.TestCase):
    def test_a_backslash_second_character_gives_the_default(self):
        for value in ('/\\evil.example', '/\\/evil.example', '\\\\evil.example'):
            self.assertEqual(server.safe_next(value), DEFAULT, value)

    def test_a_tab_cr_or_lf_gives_the_default(self):
        for value in ('/\t/evil.example', '/\r/evil.example', '/\n/evil.example', '/app\t/x'):
            self.assertEqual(server.safe_next(value), DEFAULT, repr(value))

    def test_a_protocol_relative_value_gives_the_default(self):
        self.assertEqual(server.safe_next('//evil.example'), DEFAULT)

    def test_a_path_on_the_site_stays(self):
        for value in ('/app/home', '/x?y=1'):
            self.assertEqual(server.safe_next(value), value)


if __name__ == '__main__':
    unittest.main()
