"""Where a new account's sign-in starts, from a site's bare address: `sign-in ADDRESS --save NAME`
against local home pages. Single sign-on redirects start at the home page, even when the identity
provider builds its form with scripts; shared identity providers are refused however they are typed."""
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'tests'))
sys.path.insert(0, str(REPO / 'bench'))
from server import Server  # noqa: E402
from bench import SUPPORT, store_dir  # noqa: E402

BINARY = os.environ.get('UMBRA') or str(REPO / 'build/Umbra.app/Contents/MacOS/umbra')


class LoginPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        cls.scratch = Path(tempfile.mkdtemp())
        cls.profile = 'login-' + secrets.token_hex(4)
        cls.env = {**os.environ, 'UMBRA_PROFILE': cls.profile, 'UMBRA_IDLE': '60', 'UMBRA_UPDATES': 'off', 'UMBRA_UNSEEN': '1',
                   'UMBRA_AGENTS': str(cls.scratch / 'agents'), 'UMBRA_LOGOS': str(cls.scratch / 'logos')}

    @classmethod
    def tearDownClass(cls):
        subprocess.run([BINARY, 'stop'], env=cls.env, capture_output=True, timeout=30)
        cls.srv.close()
        shutil.rmtree(store_dir(cls.profile), ignore_errors=True)
        for file in SUPPORT.glob(f'*-{cls.profile}.*'):
            file.unlink(missing_ok=True)
        shutil.rmtree(cls.scratch, ignore_errors=True)

    def save(self, address):
        sites = self.scratch / 'sites.json'
        sites.write_text('[]')
        done = subprocess.run([BINARY, 'sign-in', address, '--save', 'Shop', '--timeout', '3'], env={**self.env, 'UMBRA_SITES': str(sites)},
                              capture_output=True, text=True, timeout=60)
        return done, json.loads(sites.read_text())

    def test_a_redirect_to_a_script_built_sign_in_starts_at_the_home_page(self):
        idp = self.srv.url('/idp/authorize?client=shop', 'localhost')
        # The provider's page has no password field in its HTML (its scripts draw the form) and a
        # tempting "Sign in" link of its own.
        self.srv.page('/idp/authorize', '<title>Sign in</title><div id=app></div><a href="/idp/help">Sign in help</a><a href="/idp/other">Sign in</a>')
        self.srv.route('/')(lambda h: h.redirect(idp))
        _, saved = self.save(self.srv.url('/'))
        self.assertEqual(saved, [{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url('/')}])
        self.assertEqual(self.srv.requests('/idp/other'), [])

    def test_b_a_sign_in_link_to_a_shared_provider_starts_at_the_home_page(self):
        # The home page links straight to a shared provider's OAuth page, with a one-time state: never the login page.
        self.srv.route('/')(lambda h: h.reply(200, '<title>Shop</title><a href="https://accounts.google.com/o/oauth2/auth?client_id=x&state=abc123">Sign in</a>'))
        _, saved = self.save(self.srv.url('/'))
        self.assertEqual(saved, [{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url('/')}])

    def test_shared_providers_are_refused_however_typed(self):
        for address in ('https://okta.com/', 'https://auth0.com/', 'https://login.microsoft.com/', 'https://accounts.google.com./', 'https://acme.okta.com/'):
            done, saved = self.save(address)
            self.assertEqual(done.returncode, 64, (address, done.stderr))
            self.assertIn('many sites share', done.stderr, address)
            self.assertEqual(saved, [], address)


if __name__ == '__main__':
    unittest.main(verbosity=2)
