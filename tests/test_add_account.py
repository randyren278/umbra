"""The Add Account window says, before anything is added, which page a site's sign-in will open: the
sign-in its home page links to, or the home page itself when it links to none. Read from the window,
as a person sees it, with the Accessibility permission."""
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_umbra as base
from server import Server
from test_daemon import daemon_pids, press, texts, wait_for

NONE = 'no sign-in link on its home page: it opens there'


@unittest.skipUnless(base.window_server(), 'no window server (not in an Aqua session): skipping the Add Account window')
class AddAccountTests(base.UmbraCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        cls.srv.page('/account/login', '<title>Log in</title><input type=password>')

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def tearDown(self):
        self.umbra('stop')

    def preview(self, home):
        """What Add Account says of this test server's address, with this home page: picked from the
        sites the profile used, as a person picks one instead of typing it."""
        self.srv.page('/', home)
        self.assertExit(self.umbra('open', self.srv.url('/')), 0)  # the profile uses the site
        self.assertExit(self.umbra('sign-in', sites=base.write_sites([])), 0)  # the window, empty
        [pid] = daemon_pids(self.profile)
        if texts(pid) is None:
            self.skipTest('reading the window needs the Accessibility permission for this terminal')
        self.assertTrue(wait_for(lambda: press(pid, 'Add Account…'), 10), texts(pid))
        self.assertTrue(wait_for(lambda: press(pid, '127.0.0.1'), 10), texts(pid))
        said = lambda: next((text for role, text in texts(pid) or [] if role == 'AXStaticText' and text.startswith('Adds ')), None)
        return wait_for(said, 30, step=0.2) or texts(pid)

    def test_a_home_page_that_links_to_its_sign_in_opens_that(self):
        said = self.preview('<title>Shop</title><a href="/pricing">Pricing</a><a href="/account/login">Log in</a>')
        self.assertTrue(str(said).endswith(' · opens 127.0.0.1/account/login'), said)

    def test_a_home_page_that_links_to_no_sign_in_opens_itself(self):
        said = self.preview('<title>Shop</title><a href="/pricing">Pricing</a>')
        self.assertTrue(str(said).endswith(' · ' + NONE), said)

    def test_a_sign_in_link_to_a_missing_page_opens_the_home_page(self):
        said = self.preview('<title>Shop</title><a href="/gone/login">Log in</a>')
        self.assertTrue(str(said).endswith(' · ' + NONE), said)

    def test_a_home_page_that_is_the_sign_in_opens_itself_as_found(self):
        said = self.preview('<title>Shop</title><form><input name=u><input type=password></form>')
        self.assertTrue(str(said).endswith(' · opens 127.0.0.1/'), said)


if __name__ == '__main__':
    unittest.main()
