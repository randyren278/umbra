"""Signed out is explicit: `open` of a site in the sites file that lands on its sign-in wall exits 3 and
names the site (CLI and MCP), a password form on an unlisted site is only flagged, and `open --sign-in`
has the person sign in, then opens the page again.

    python3 tests/test_signed_out.py [-v] [-k PATTERN]
"""
import json
import subprocess
import unittest

import test_umbra as base
from server import Server

SIGNED = [('Set-Cookie', 'sess=on; Path=/; Max-Age=3600')]


class SignedOutTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        on = lambda h: h.req.cookies.get('sess') == 'on'
        # Cookie session: the app sends anyone without the cookie to /login. The site's own sign-in page,
        # /signin, signs in by script as a person would; the hidden tabs of an agent report visible too,
        # so it is only ever opened by the sign-in window.
        srv.route('/app')(lambda h: h.reply(200, '<title>App</title><p>inside</p>') if on(h) else h.redirect('/login'))
        srv.page('/login', '<title>Log in</title><input type=password>')
        srv.page('/signin', '<title>Log in</title><input type=password><script>'
                            'setTimeout(async () => { await fetch("/set"); location = "/app" }, 500)</script>')
        srv.page('/set', 'ok', headers=SIGNED)
        # A single-page app whose login page is the app's own address; its form is drawn by scripts.
        srv.route('/spa')(lambda h: h.reply(200, '<title>Dashboard</title>') if on(h)
                          else h.reply(200, '<title>Welcome</title><script>setTimeout(() => document.body.innerHTML = "<input type=password>", 200)</script>'))
        # Single sign-on: the app sends anyone without the cookie to a login page with no password field.
        srv.route('/sso-app')(lambda h: h.reply(200, '<title>App</title>') if on(h) else h.redirect('/sso'))
        srv.page('/sso', '<title>Welcome</title><button>Continue with single sign-on</button>')
        # A form on a site nobody listed; a settings page with a password field on a listed site that has a cookie.
        srv.page('/form', '<title>Form</title><input type=password>')
        srv.route('/settings')(lambda h: h.reply(200, '<title>Settings</title><input type=password>') if on(h) else h.redirect('/login'))
        srv.page('/plain', '<title>Plain</title><input type=text>')
        # Email-first sign-in walls (same host and cross-host) and look-alike pages that are not walls.
        srv.page('/email-login', '<title>Sign in</title><input type=email><button>Next</button>')
        srv.page('/idp-id', '<title>Sign in to Acme</title><header><input type=search name=q></header>'
                            '<main><input name=identifier autocomplete="username webauthn"><input type=checkbox><button>Next</button></main>')
        srv.page('/start', '<title>Log in or sign up</title><input type=email><button>Continue</button>')
        srv.route('/both-other')(lambda h: h.redirect(srv.url('/start', 'localhost')))
        srv.route('/email-same')(lambda h: h.redirect('/email-login'))
        srv.route('/email-other')(lambda h: h.redirect(srv.url('/email-login', 'localhost')))
        srv.route('/idp-other')(lambda h: h.redirect(srv.url('/idp-id', 'localhost')))
        srv.route('/pw-other')(lambda h: h.redirect(srv.url('/login', 'localhost')))
        srv.route('/plain-other')(lambda h: h.redirect(srv.url('/plain', 'localhost')))
        srv.page('/newsletter', '<title>Newsletter</title><input type=email name=email><button>Subscribe</button>')
        srv.page('/signup', '<title>Sign up</title><input type=email name=email><button>Continue</button>')
        srv.page('/login/reset', '<title>Reset password</title><input type=email name=email><button>Send link</button>')
        srv.page('/search', '<title>Search</title><input type=search name=q>')
        srv.page('/checkout', '<title>Sign in</title><input type=email name=email><input type=text name=card><button>Pay</button>')
        srv.route('/go-newsletter')(lambda h: h.redirect(srv.url('/newsletter', 'localhost')))
        srv.route('/go-signup')(lambda h: h.redirect(srv.url('/signup', 'localhost')))
        srv.route('/go-reset')(lambda h: h.redirect(srv.url('/login/reset', 'localhost')))
        srv.route('/go-search')(lambda h: h.redirect(srv.url('/search', 'localhost')))
        srv.route('/go-checkout')(lambda h: h.redirect(srv.url('/checkout', 'localhost')))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def tearDown(self):
        base.spawn('stop', profile=self.profile)

    def site(self, login='/signin', **extra):
        return base.write_sites([{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url(login), 'cookie': 'sess', **extra}])

    def open(self, path, *flags, sites=None, **kwargs):
        return self.umbra('open', self.srv.url(path), *flags, sites=sites or self.site(), **kwargs)

    def sign_in_cookie(self, sites):
        self.assertExit(self.umbra('open', self.srv.url('/set'), sites=sites), 0)

    def test_signed_in_open_is_unchanged(self):
        sites = self.site()
        self.sign_in_cookie(sites)
        r = self.open('/app', sites=sites)
        self.assertExit(r, 0)
        self.assertIn('App', r.text)
        out = json.loads(self.open('/app', '--json', sites=sites).out)
        self.assertNotIn('signInWall', out)
        self.assertEqual(out['title'], 'App')

    def test_signed_out_open_of_a_listed_site_exits_3_and_names_it(self):
        r = self.open('/app')
        self.assertExit(r, 3)
        self.assertSays(r, 'Shop', 'umbra sign-in Shop')
        error = json.loads(self.open('/app', '--json').err)['error']
        self.assertEqual((error['code'], error['site'], error['loginURL']), (3, 'Shop', self.srv.url('/signin')))

    def test_a_signed_out_page_of_the_site_waiting_for_a_condition_still_says_signed_out(self):
        # The timeout also covers the daemon's start; under 3 full suites at once, 3 s ran out before the check did.
        r = self.open('/app', '--until', 'document.title == "App"', '--timeout', '10')
        self.assertExit(r, 3)

    def test_a_redirect_to_the_login_page_is_a_wall_without_a_password_field_but_asking_for_it_is_not(self):
        sites = self.site('/sso')
        self.assertExit(self.open('/sso-app', sites=sites), 3)
        self.assertExit(self.open('/sso', sites=sites), 0)

    def test_a_single_page_app_at_the_login_address_says_when_it_shows_its_sign_in(self):
        sites = self.site('/spa')
        r = self.open('/spa', '--until', 'document.querySelector("input")', '--json', sites=sites)
        self.assertExit(r, 0)  # asked for the login address: not a failure, but flagged
        self.assertEqual((json.loads(r.out)['signInWall'], json.loads(r.out)['site']), (True, 'Shop'))
        self.sign_in_cookie(sites)
        r = self.open('/spa', '--json', sites=sites)
        self.assertExit(r, 0)
        self.assertEqual(json.loads(r.out)['title'], 'Dashboard')
        self.assertNotIn('signInWall', json.loads(r.out))

    def test_a_signed_in_site_may_show_a_password_field(self):
        sites = self.site()
        self.sign_in_cookie(sites)
        r = self.open('/settings', '--json', sites=sites)
        self.assertExit(r, 0)
        self.assertTrue(json.loads(r.out)['signInWall'], 'flagged for the agent, not failed')

    def test_a_login_form_on_an_unlisted_site_is_flagged_not_failed(self):
        sites = base.write_sites([{'name': 'Other', 'domain': 'localhost', 'login': self.srv.url('/login', 'localhost'), 'cookie': 'sess'}])
        r = self.open('/form', '--json', sites=sites)
        self.assertExit(r, 0)
        self.assertTrue(json.loads(r.out)['signInWall'])
        r = self.open('/plain', '--json', sites=sites)
        self.assertExit(r, 0)
        self.assertNotIn('signInWall', json.loads(r.out))

    def test_a_listed_site_that_cannot_be_checked_fails_only_on_a_sign_in_page(self):
        sites = base.write_sites([{'name': 'Bare', 'domain': '127.0.0.1', 'login': self.srv.url('/signin-static')}])
        self.srv.page('/signin-static', '<title>Log in</title><input type=password>')
        self.srv.route('/bare-app')(lambda h: h.redirect('/login'))
        self.assertExit(self.open('/bare-app', sites=sites), 3)  # sent to a sign-in step
        self.assertExit(self.open('/form', sites=sites), 0)  # a password field on a page that is no sign-in step

    def test_opening_the_login_page_itself_is_how_an_agent_signs_in(self):
        for name, extra, path in [('cookie', {'cookie': 'sess'}, '/signin-static'), ('bare', {}, '/signin-static')]:
            with self.subTest(name):
                self.srv.page('/signin-static', '<title>Log in</title><input type=password>')
                sites = base.write_sites([{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url(path), **extra}])
                for url in [path, path + '?next=/app#top']:
                    r = self.open(url, '--json', sites=sites)
                    self.assertExit(r, 0)
                    out = json.loads(r.out)
                    self.assertEqual((out['signInWall'], out['site'], out['loginURL']), (True, 'Shop', self.srv.url(path)))
                self.assertExit(self.umbra('reload', sites=sites), 0)

    def test_navigations_after_open_say_signed_out_too(self):
        sites = self.site()
        self.assertExit(self.open('/plain', sites=sites), 0)
        self.assertExit(self.open('/app', sites=sites), 3)
        self.assertExit(self.umbra('reload', sites=sites), 3)
        self.assertExit(self.open('/plain', sites=sites), 0)
        self.assertExit(self.umbra('back', sites=sites), 3)

    def test_mcp_failure_carries_the_site_and_login_url(self):
        mcp = base.spawn('mcp', profile=self.profile, sites=self.site(), stdin=subprocess.PIPE)
        try:
            def request(id, method, params):
                mcp.stdin.write((json.dumps({'jsonrpc': '2.0', 'id': id, 'method': method, 'params': params}) + '\n').encode())
                mcp.stdin.flush()
                return json.loads(mcp.stdout.readline())['result']
            request(1, 'initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}})
            tools = {t['name']: t for t in request(2, 'tools/list', {})['tools']}
            self.assertIn('sign-in', tools['open']['inputSchema']['properties'])
            result = request(3, 'tools/call', {'name': 'open', 'arguments': {'url': self.srv.url('/app')}})
            self.assertTrue(result['isError'])
            structured = result['structuredContent']
            self.assertEqual((structured['code'], structured['site'], structured['loginURL']), (3, 'Shop', self.srv.url('/signin')))
            self.assertIn('sign-in', structured['hint'])
            self.assertIn('Shop', result['content'][0]['text'])
        finally:
            mcp.stdin.close()
            mcp.wait(10)

    def test_sign_in_flag_has_the_person_sign_in_then_opens_the_page_again(self):
        sites = self.site()
        start = len(self.srv.log)
        r = self.open('/app', '--sign-in', '--timeout', '60', '--json', sites=sites, timeout=90)
        self.assertExit(r, 0)
        out = json.loads(r.out)
        self.assertEqual(out['title'], 'App')
        self.assertTrue(out['url'].endswith('/app'))
        self.assertGreaterEqual(len([q for q in self.srv.log[start:] if q.path == '/app']), 2, 'the page is opened again after the sign-in')

    def test_sign_in_flag_gives_up_at_the_timeout(self):
        sites = self.site('/login-never')
        self.srv.page('/login-never', '<title>Log in</title><input type=password>')
        r = self.open('/app', '--sign-in', '--timeout', '4', sites=sites, timeout=60)
        self.assertIn(r.code, (2, 3), r.err)
        self.assertSays(r)

    def test_email_first_redirect_flags_sign_in_wall_on_same_and_other_host(self):
        unlisted = base.write_sites([])
        for path, landed, title in [
            ('/email-same', self.srv.url('/email-login'), 'Sign in'),
            ('/email-other', self.srv.url('/email-login', 'localhost'), 'Sign in'),
            ('/idp-other', self.srv.url('/idp-id', 'localhost'), 'Sign in to Acme'),
            ('/both-other', self.srv.url('/start', 'localhost'), 'Log in or sign up'),
        ]:
            with self.subTest(path):
                r = self.open(path, '--json', sites=unlisted)
                self.assertExit(r, 0)
                out = json.loads(r.out)
                self.assertTrue(out['signInWall'])
                self.assertEqual((out['url'], out['title']), (landed, title))

    def test_saved_site_redirected_to_another_host_checks_session(self):
        sites = self.site()
        for path in ('/email-other', '/pw-other', '/email-same'):
            with self.subTest(expired=path):
                r = self.open(path, '--json', sites=sites)
                self.assertExit(r, 3)
                error = json.loads(r.err)['error']
                self.assertEqual((error['code'], error['site'], error['loginURL']), (3, 'Shop', self.srv.url('/signin')))
        self.assertSays(self.open('/email-other', sites=sites), 'Shop', 'umbra sign-in Shop')
        # An ordinary redirect to another host stays exit 0 without signInWall even while signed out.
        plain = self.open('/plain-other', '--json', sites=sites)
        self.assertExit(plain, 0)
        plain_out = json.loads(plain.out)
        self.assertNotIn('signInWall', plain_out)
        self.assertEqual(plain_out['url'], self.srv.url('/plain', 'localhost'))
        # While still signed in, the same redirects stay exit 0 (never reported signed out).
        self.sign_in_cookie(sites)
        for path in ('/email-other', '/pw-other'):
            with self.subTest(signed_in=path):
                r = self.open(path, '--json', sites=sites)
                self.assertExit(r, 0)
                self.assertTrue(json.loads(r.out)['signInWall'])

    def test_another_sites_login_does_not_blame_a_site_that_cannot_be_checked(self):
        sites = base.write_sites([{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url('/signin')}])
        for path in ('/email-other', '/pw-other'):
            with self.subTest(path):
                r = self.open(path, '--json', sites=sites)
                self.assertExit(r, 0)
                out = json.loads(r.out)
                self.assertTrue(out['signInWall'])
                self.assertNotIn('site', out)

    def test_non_sign_in_and_direct_email_pages_are_not_sign_in_walls(self):
        sites = self.site()
        unlisted = base.write_sites([])
        for label, s in [('saved', sites), ('unlisted', unlisted)]:
            for path in ('/go-newsletter', '/go-signup', '/go-reset', '/go-search', '/go-checkout', '/email-login', '/plain'):
                with self.subTest(f'{label}:{path}'):
                    r = self.open(path, '--json', sites=s)
                    self.assertExit(r, 0)
                    self.assertNotIn('signInWall', json.loads(r.out))


if __name__ == '__main__':
    unittest.main()
