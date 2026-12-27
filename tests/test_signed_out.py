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
        # Pages with one field. /to/NAME redirects to NAME here, /over/NAME to it on localhost, another host.
        email = '<input type=email name=email><button>Next</button>'
        for name, title, body in [
            ('email', 'Sign in', email), ('acme', 'Acme - Log in to Acme', '<header><input type=search name=q></header><main><input name=identifier></main>'),
            ('both', 'Log in or sign up | Acme', email), ('v3/signin/identifier', 'Konto', email),
            ('newsletter', 'Newsletter', email), ('signup', 'Sign up', email), ('login/reset', 'Reset password', email),
            ('comment', 'Sign in to comment - Cats', email), ('docs', 'How to sign in with SSO | Docs', email),
            ('history', 'Login history', '<input name=user>'), ('petition', 'Sign on to our letter', email),
            ('checkout', 'Checkout - sign in or continue as guest', email), ('blog/login-tips/x', 'Tips', email),
            ('code', 'Sign in', '<input name=q>'), ('two', 'Sign in', email + '<input name=card>')]:
            srv.page('/' + name, f'<title>{title}</title>{body}')
            srv.route('/to/' + name)(lambda h, name=name: h.redirect('/' + name))
            srv.route('/over/' + name)(lambda h, name=name: h.redirect(srv.url('/' + name, 'localhost')))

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

    def wall(self, path, sites):
        r = self.open(path, '--json', sites=sites)
        self.assertExit(r, 0)
        return json.loads(r.out).get('signInWall')

    def test_a_redirect_to_an_email_first_sign_in_is_flagged(self):
        # Shop is signed out, but one email field is weak evidence: flagged, never a failure.
        for path in '/to/email', '/over/email', '/over/acme', '/over/both', '/over/v3/signin/identifier':
            with self.subTest(path):
                self.assertTrue(self.wall(path, self.site()))
        unchecked = base.write_sites([{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url('/signin')}])
        self.assertTrue(self.wall('/to/email', unchecked))

    def test_other_pages_with_one_field_are_not_flagged(self):
        sites = self.site()
        for name in ('newsletter', 'signup', 'login/reset', 'comment', 'docs', 'history', 'petition', 'checkout',
                     'blog/login-tips/x', 'code', 'two'):
            with self.subTest(name):
                self.assertIsNone(self.wall('/over/' + name, sites))
        self.assertIsNone(self.wall('/email', sites))  # asked for, not sent there

    def test_until_waits_through_a_silent_sign_in(self):
        self.srv.page('/silent', '<title>Sign in</title><input type=email>'
                      f'<script>setTimeout(() => location.href = "{self.srv.url("/plain")}", 300)</script>')
        self.srv.route('/lapsed')(lambda h: h.redirect(self.srv.url('/silent', 'localhost')))
        r = self.open('/lapsed', '--until', 'document.title === "Plain"', '--timeout', '10', '--json')
        self.assertExit(r, 0)
        out = json.loads(r.out)
        self.assertEqual((out['title'], out.get('signInWall')), ('Plain', None))


if __name__ == '__main__':
    unittest.main()
