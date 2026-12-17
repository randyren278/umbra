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
import threading
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'tests'))
sys.path.insert(0, str(REPO / 'bench'))
from server import Server
from bench import SUPPORT, store_dir

BINARY = os.environ.get('UMBRA') or str(REPO / 'build/Umbra.app/Contents/MacOS/umbra')


class LoginPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        cls.scratch = Path(tempfile.mkdtemp())
        cls.profile = 'login-' + secrets.token_hex(4)
        cls.env = {**os.environ, 'UMBRA_PROFILE': cls.profile, 'UMBRA_IDLE': '60', 'UMBRA_UPDATES': 'off', 'UMBRA_UNSEEN': '1',
                   'UMBRA_AGENTS': str(cls.scratch / 'agents'), 'UMBRA_LOGOS': str(cls.scratch / 'logos')}
        # The daemon starts here, so each test's 3 s sign-in budget is the sign-in's own: the first test also
        # paid for the start, and ran out of it under 3 full suites at once.
        cls.srv.page('/warm', '<title>warm</title>')
        subprocess.run([BINARY, 'open', cls.srv.url('/warm')], env=cls.env, capture_output=True, timeout=60, check=True)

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

    def test_expired_discovery_does_not_save_an_account(self):
        sites = self.scratch / 'expired-sites.json'
        sites.write_text('[]')
        release = threading.Event()
        sent = threading.Event()

        @self.srv.route('/')
        def home(h):
            release.wait(10)
            h.reply(200, '<title>Shop</title><a href="/late-login">Sign in</a>')
            sent.set()

        self.srv.page('/ready', '<title>Ready</title>')
        self.srv.page('/late-login', '<title>Sign in</title><input type="password">')
        warm = subprocess.run([BINARY, 'open', self.srv.url('/ready')], env=self.env, capture_output=True, timeout=30)
        self.assertEqual(warm.returncode, 0, warm.stderr)
        count = len(self.srv.requests('/'))
        proc = subprocess.Popen([BINARY, 'sign-in', self.srv.url('/'), '--save', 'Late Shop', '--timeout', '2'],
                                env={**self.env, 'UMBRA_SITES': str(sites)}, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            self.srv.wait_for('/', timeout=5, count=count + 1)
            _, err = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 2, err)
            self.assertIn(b'deadline', err)
        finally:
            release.set()
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        self.assertTrue(sent.wait(5), 'the discovery fixture never answered')
        time.sleep(1)
        self.assertEqual(json.loads(sites.read_text()), [])
        self.assertEqual(self.srv.requests('/late-login'), [])

    def test_c_a_sign_in_link_drawn_by_scripts_is_found(self):
        # No sign-in link in the HTML: the page's script draws the header a moment after it loads.
        self.srv.route('/')(lambda h: h.reply(200, '<title>Members</title><header id=bar></header><script>'
                                                   'setTimeout(() => bar.innerHTML = \'<a href="/members/sign_in">Log in</a>\', 400)</script>'))
        self.srv.page('/members/sign_in', '<title>Sign in</title><input type=password>')
        _, saved = self.save(self.srv.url('/'))
        self.assertEqual(saved, [{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url('/members/sign_in')}])

    def test_e_a_sign_in_link_to_a_missing_page_starts_at_the_home_page(self):
        for status in (404, 400):
            with self.subTest(status=status):
                path = f'/gone{status}/login'
                self.srv.route('/')(lambda h: h.reply(200, f'<title>Shop</title><a href="{path}">Sign in</a>'))
                self.srv.route(path)(lambda h: h.reply(status, '<title>Not found</title>'))
                _, saved = self.save(self.srv.url('/'))
                self.assertEqual(saved, [{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url('/')}])
                self.assertEqual(len(self.srv.requests(path)), 1)

    def test_f_a_link_with_a_path_is_kept_as_typed(self):
        # Its page links to a sign-in that opens: a typed path is still where the sign-in starts.
        self.srv.route('/members/start')(lambda h: h.reply(200, '<title>Shop</title><a href="/members/sign_in">Log in</a>'))
        self.srv.route('/members/sign_in')(lambda h: h.reply(200, '<title>Log in</title><input type=password>'))
        _, saved = self.save(self.srv.url('/members/start'))
        self.assertEqual(saved, [{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url('/members/start')}])

    def test_d_looking_at_a_home_page_keeps_none_of_its_cookies(self):
        self.srv.route('/')(lambda h: h.reply(200, '<title>Shop</title><a href="/login">Sign in</a>',
                                              headers=[('Set-Cookie', 'tracker=1; Path=/; Max-Age=3600')]))
        self.srv.page('/login', '<title>Sign in</title><input type=password>')  # what the sign-in window opens, cookie-free
        _, saved = self.save(self.srv.url('/'))
        self.assertEqual(saved[0]['login'], self.srv.url('/login'))
        self.assertGreaterEqual(len(self.srv.requests('/')), 1)
        cookies = subprocess.run([BINARY, 'cookies', '--json'], env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(cookies.returncode, 0, cookies.stderr)
        self.assertNotIn('tracker', [c['name'] for c in json.loads(cookies.stdout)['cookies']])

    def test_shared_providers_are_refused_however_typed(self):
        for address in ('https://okta.com/', 'https://auth0.com/', 'https://login.microsoft.com/', 'https://accounts.google.com./', 'https://acme.okta.com/'):
            done, saved = self.save(address)
            self.assertEqual(done.returncode, 64, (address, done.stderr))
            self.assertIn('many sites share', done.stderr, address)
            self.assertEqual(saved, [], address)


if __name__ == '__main__':
    unittest.main(verbosity=2)
