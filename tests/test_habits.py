"""Cheaper steps and habits on Northwind Ops: the spare tab, observe --since last, the at-login and
warming launch agents (written to a temporary UMBRA_AGENTS) and the usage log."""
import json
import os
import plistlib
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'bench'))
from bench import SUPPORT, Failed, Umbra, start_site  # noqa: E402
from server import Server  # noqa: E402

BINARY = os.environ.get('UMBRA') or str(REPO / 'build/Umbra.app/Contents/MacOS/umbra')


class HabitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agents = Path(tempfile.mkdtemp())
        os.environ['UMBRA_AGENTS'] = str(cls.agents)
        cls.site, cls.origin = start_site()
        cls.umbra = Umbra(BINARY, cls.origin)
        cls.umbra.cli('open', url=cls.origin + '/__login?next=/app')

    @classmethod
    def tearDownClass(cls):
        for plist in cls.agents.glob('*.plist'):
            os.system(f'launchctl bootout gui/{os.getuid()}/{plist.stem} 2>/dev/null')
        cls.umbra.cleanup()
        cls.site.terminate()
        cls.site.wait()
        cls.site.stdout.close()
        shutil.rmtree(cls.agents, ignore_errors=True)
        os.environ.pop('UMBRA_AGENTS', None)

    def call(self, command, **args):
        return self.umbra.call(command, **args)

    def test_a_new_tab_takes_the_spare_and_is_what_was_asked(self):
        self.call('open', url=self.origin + '/app', tab='first')
        time.sleep(0.8)  # the spare is made half a second after a tab opens
        self.call('open', url=self.origin + '/app/orders', tab='quiet', nonvisual=True)
        self.call('open', url=self.origin + '/app/settings', tab='seen')
        tabs = {t['tab']: t for t in self.call('tabs')['tabs']}
        self.assertTrue(tabs['quiet']['nonvisual'])
        self.assertFalse(tabs['seen']['nonvisual'])
        self.assertIn('Orders', self.call('text', tab='quiet')['text'])
        self.assertIn('Display name', self.call('snapshot', interactive=True, tab='seen')['text'])
        self.call('click', target='text=Teal', tab='seen')  # native input works in a tab that began as a spare
        for name in ('first', 'quiet', 'seen'):
            self.call('tab', action='close', name=name)

    def test_observe_since_last_sends_only_what_changed(self):
        self.call('open', url=self.origin + '/app/settings', tab='look')
        first = self.call('observe', interactive=True, since='last', tab='look')
        self.assertEqual(first['mode'], 'full')
        again = self.call('observe', interactive=True, since='last', tab='look')
        self.assertEqual(again['text'], 'no change')
        self.call('fill', target='#display-name', value='Ada', tab='look')
        self.call('click', target='text=Teal', tab='look')
        changed = self.call('observe', interactive=True, since='last', tab='look')
        self.assertEqual(changed['mode'], 'delta')
        self.assertLess(len(changed['text']), len(first['text']))
        self.call('tab', action='close', name='look')

    def test_at_login_installs_a_status_agent_or_says_why_not(self):
        plist = self.agents / f'com.randyren.umbra.at-login.{self.umbra.profile}.plist'
        try:
            self.call('at-login', state='on')
        except Failed as failed:  # no gui launchd domain here: nothing is left behind
            self.assertIn('logged-in session', str(failed))
            self.assertFalse(plist.exists())
            return
        job = plistlib.loads(plist.read_bytes())
        self.assertEqual(job['ProgramArguments'][1:], ['status'])
        self.assertEqual((job['RunAtLoad'], job['StartInterval']), (True, 300))
        self.assertEqual(job['EnvironmentVariables']['UMBRA_PROFILE'], self.umbra.profile)
        self.call('at-login', state='off')
        self.assertFalse(plist.exists())

    def test_habits_log_pages_not_queries_and_warm_the_most_used_page(self):
        for _ in range(3):
            self.call('open', url=self.origin + '/app/orders/1017?secret=1#frag', tab='use')
        self.call('open', url=self.origin + '/app/feed', tab='use')
        log = (SUPPORT / f'usage-{self.umbra.profile}.jsonl').read_text()
        self.assertIn('"path":"/app/orders/1017"', log)
        self.assertNotIn('secret', log)
        self.assertNotIn('frag', log)
        self.assertNotIn('Northwind', log)  # no page content
        habits = self.call('habits')
        self.assertIn(self.origin, [s['site'] for s in habits['sites']])
        warmed = self.call('habits', warm=True)
        self.assertIn(self.origin + '/app/orders/1017', warmed['warmed'])
        tabs = {t['tab']: t for t in self.call('tabs')['tabs']}
        self.assertTrue(tabs['warm-127.0.0.1']['nonvisual'])
        self.assertTrue(tabs['warm-127.0.0.1']['url'].endswith('/app/orders/1017'))
        for name in ('use', 'warm-127.0.0.1'):
            self.call('tab', action='close', name=name)

    def test_a_sign_in_page_an_agent_lands_on_is_marked(self):
        srv = Server()
        try:
            srv.page('/signin', '<title>Sign in</title><form><input name=u><input type=password name=p></form>')
            srv.page('/news', '<title>News</title><p>Nothing to sign in to</p>')
            for path in ('/signin', '/news'):
                self.call('open', url=srv.url(path), tab='wall')
            self.call('back', tab='wall')  # lands on the sign-in page again: a wall, but no page opened
            self.call('reload', tab='wall')
            entries = [json.loads(line) for line in (SUPPORT / f'usage-{self.umbra.profile}.jsonl').read_text().splitlines()]
            site = srv.url('/').rstrip('/')
            mine = [e for e in entries if e['site'] == site]
            self.assertTrue(next(e for e in mine if e['path'] == '/signin' and 'by' not in e).get('wall'))
            self.assertNotIn('wall', next(e for e in mine if e['path'] == '/news'))
            self.assertEqual(sorted(e['by'] for e in mine if 'by' in e), ['back', 'reload'])
            self.assertTrue(all(e.get('wall') for e in mine if 'by' in e))
            self.assertEqual(len([e for e in mine if 'by' not in e]), 2)  # only the opens count as pages used
        finally:
            self.call('tab', action='close', name='wall')
            srv.close()

    def test_warming_never_opens_a_sign_out_page(self):
        for _ in range(4):  # the most used page here signs out (a GET that changes something)
            self.call('open', url=self.origin + '/account/logout', tab='use2')
        self.call('open', url=self.origin + '/app/orders', tab='use2')
        warmed = self.call('habits', warm=True)['warmed']
        self.assertTrue(warmed and not any('logout' in w for w in warmed), warmed)
        for name in ('use2', 'warm-127.0.0.1'):
            self.call('tab', action='close', name=name)

    def test_warming_never_opens_a_one_time_link_and_never_logs_its_token(self):
        token = 'a8F3k29Qz7LmX0pT4vW1'
        for _ in range(4):  # the most used pages are one-time links: verifying an email, a magic sign-in, a token in the path
            for path in (f'/account/verify/{token}', '/auth/magic?u=1', f'/invite/{token}'):
                self.call('open', url=self.origin + path, tab='use3')
        self.call('open', url=self.origin + '/app/orders', tab='use3')
        log = (SUPPORT / f'usage-{self.umbra.profile}.jsonl').read_text()
        self.assertNotIn(token, log)
        warmed = self.call('habits', warm=True)['warmed']
        self.assertTrue(warmed and not any(w for w in warmed if any(k in w for k in ('verify', 'magic', 'invite', '*'))), warmed)
        for name in ('use3', 'warm-127.0.0.1'):
            self.call('tab', action='close', name=name)

    def test_the_usage_log_stays_private_when_it_rotates(self):
        log = SUPPORT / f'usage-{self.umbra.profile}.jsonl'
        line = '{"t":1,"site":"http://127.0.0.1:1","path":"/x"}\n'
        log.write_text(line * (1_100_000 // len(line)))
        log.chmod(0o600)
        self.call('open', url=self.origin + '/app', tab='rot')
        self.assertLess(log.stat().st_size, 700_000)  # rotated: the newer half kept
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.call('tab', action='close', name='rot')


if __name__ == '__main__':
    unittest.main(verbosity=2)
