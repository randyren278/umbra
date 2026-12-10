"""Cheaper steps and habits on Northwind Ops: the spare tab, observe --since last, the at-login and
warming launch agents (written to a temporary UMBRA_AGENTS), the usage log and monitors of learned tasks."""
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'bench'))
sys.path.insert(0, str(REPO / 'tests'))
import muscle_memory as mm  # noqa: E402
from bench import SUPPORT, Failed  # noqa: E402

BINARY = os.environ.get('UMBRA') or str(REPO / 'build/Umbra.app/Contents/MacOS/umbra')


class HabitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agents = Path(tempfile.mkdtemp())
        os.environ['UMBRA_AGENTS'] = str(cls.agents)
        cls.site = mm.Site()
        cls.umbra = mm.Umbra(BINARY, cls.site.base)
        cls.umbra.cli('open', url=cls.site.origin + '/__login?next=/app')

    @classmethod
    def tearDownClass(cls):
        for plist in cls.agents.glob('*.plist'):
            os.system(f'launchctl bootout gui/{os.getuid()}/{plist.stem} 2>/dev/null')
        cls.umbra.cleanup()
        cls.site.close()
        shutil.rmtree(cls.agents, ignore_errors=True)
        os.environ.pop('UMBRA_AGENTS', None)

    def call(self, command, **args):
        return mm.Run(self.umbra).call(command, **args)

    def test_a_new_tab_takes_the_spare_and_is_what_was_asked(self):
        self.call('open', url=self.site.origin + '/app', tab='first')
        time.sleep(0.8)  # the spare is made half a second after a tab opens
        self.call('open', url=self.site.origin + '/app/orders', tab='quiet', nonvisual=True)
        self.call('open', url=self.site.origin + '/app/settings', tab='seen')
        tabs = {t['tab']: t for t in self.call('tabs')['tabs']}
        self.assertTrue(tabs['quiet']['nonvisual'])
        self.assertFalse(tabs['seen']['nonvisual'])
        self.assertIn('Orders', self.call('text', tab='quiet')['text'])
        self.assertIn('Display name', self.call('snapshot', interactive=True, tab='seen')['text'])
        self.call('click', target='text=Teal', tab='seen')  # native input works in a tab that began as a spare
        for name in ('first', 'quiet', 'seen'):
            self.call('tab', action='close', name=name)

    def test_observe_since_last_sends_only_what_changed(self):
        self.call('open', url=self.site.origin + '/app/settings', tab='look')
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
            self.call('open', url=self.site.origin + '/app/orders/1017?secret=1#frag', tab='use')
        self.call('open', url=self.site.origin + '/app/feed', tab='use')
        log = (SUPPORT / f'usage-{self.umbra.profile}.jsonl').read_text()
        self.assertIn('"path":"/app/orders/1017"', log)
        self.assertNotIn('secret', log)
        self.assertNotIn('frag', log)
        self.assertNotIn('Northwind', log)  # no page content
        habits = self.call('habits')
        self.assertIn(self.site.origin, [s['site'] for s in habits['sites']])
        warmed = self.call('habits', warm=True)
        self.assertIn(self.site.origin + '/app/orders/1017', warmed['warmed'])
        tabs = {t['tab']: t for t in self.call('tabs')['tabs']}
        self.assertTrue(tabs['warm-127.0.0.1']['nonvisual'])
        self.assertTrue(tabs['warm-127.0.0.1']['url'].endswith('/app/orders/1017'))
        for name in ('use', 'warm-127.0.0.1'):
            self.call('tab', action='close', name=name)

    def test_warming_never_opens_a_sign_out_page(self):
        for _ in range(4):  # the most used page here signs out (a GET that changes something)
            self.call('open', url=self.site.origin + '/account/logout', tab='use2')
        self.call('open', url=self.site.origin + '/app/orders', tab='use2')
        warmed = self.call('habits', warm=True)['warmed']
        self.assertTrue(warmed and not any('logout' in w for w in warmed), warmed)
        for name in ('use2', 'warm-127.0.0.1'):
            self.call('tab', action='close', name=name)

    def test_warming_never_opens_a_one_time_link_and_never_logs_its_token(self):
        token = 'a8F3k29Qz7LmX0pT4vW1'
        for _ in range(4):  # the most used pages are one-time links: verifying an email, a magic sign-in, a token in the path
            for path in (f'/account/verify/{token}', '/auth/magic?u=1', f'/invite/{token}'):
                self.call('open', url=self.site.origin + path, tab='use3')
        self.call('open', url=self.site.origin + '/app/orders', tab='use3')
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
        self.call('open', url=self.site.origin + '/app', tab='rot')
        self.assertLess(log.stat().st_size, 700_000)  # rotated: the newer half kept
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.call('tab', action='close', name='rot')

    def done_twice(self, runs, tab):
        """Each run as an agent does it, in its own tab closed afterwards: Umbra learns the task after the second."""
        for task, steps in runs:
            for command, args in steps:
                self.call(command, **args, tab=tab, agent='tester', task=task)
            self.call('tab', action='close', name=tab, agent='tester', task=task)

    def test_monitor_replays_a_read_only_recipe_and_notices_change(self):
        read = [('open', {'url': self.site.origin + '/app/orders/1017'})]
        self.done_twice([('read the orders', read)] * 2, 'reading')
        first = self.call('recipe', action='check', name='read-the-orders', tab='mon')
        self.assertFalse(first['changed'])
        same = self.call('recipe', action='check', name='read-the-orders', tab='mon')
        self.assertFalse(same['changed'])
        self.call('eval', tab='mon', script="return fetch('/api/refund', {method: 'POST', headers: {'Content-Type': 'application/json'}, "
                                            "body: JSON.stringify({id: 1017})}).then(r => r.status)")  # the site changes between checks
        changed = self.call('recipe', action='check', name='read-the-orders', tab='mon')
        self.assertTrue(changed['changed'])
        plist = self.agents / f'com.randyren.umbra.monitor.read-the-orders.{self.umbra.profile}.plist'
        try:
            self.call('recipe', action='monitor', name='read-the-orders', every=30)
            job = plistlib.loads(plist.read_bytes())
            self.assertEqual(job['ProgramArguments'][1:], ['recipe', 'check', 'read-the-orders'])
            self.assertEqual(job['StartInterval'], 1800)
            self.call('recipe', action='monitor', name='read-the-orders', every=0)
        except Failed as failed:  # no gui launchd domain here
            self.assertIn('logged-in session', str(failed))
        self.assertFalse(plist.exists())
        self.call('tab', action='close', name='mon')
        self.call('recipe', action='forget', name='read-the-orders')

    def refunded(self):  # since the last reset
        return {o['id'] for o in self.site.state()['orders'] if 'efund' in str(o['status'])} - self.site.before

    def test_monitor_runs_a_recipe_with_side_effects_on_schedule(self):
        self.site.reset(0)
        self.call('open', url=self.site.origin + '/__login?next=/app', tab='fx')  # a reset ends the fixture's sessions
        refund = lambda n: [('open', {'url': f'{self.site.origin}/app/orders/{n}'}), ('dialog', {'action': 'accept'}),  # noqa: E731
                            ('click', {'target': '#refund'}), ('wait', {'text': 'issued for', 'timeout': 5})]
        self.done_twice([('refund order 1010', refund(1010)), ('refund order 1014', refund(1014))], 'fx')
        self.assertEqual(self.refunded(), {1010, 1014})
        self.site.reset(0)
        self.call('open', url=self.site.origin + '/__login?next=/app', tab='fx')
        label = f'com.randyren.umbra.monitor.refund-order.{self.umbra.profile}'
        plist = self.agents / f'{label}.plist'
        try:
            self.call('recipe', action='monitor', name='refund-order', every=5, vars='{"order": "1017"}')
        except Failed as failed:  # no gui launchd domain: the same check runs directly
            self.assertIn('logged-in session', str(failed))
            self.call('recipe', action='check', name='refund-order', vars='{"order": "1017"}', tab='fx')
        else:
            job = plistlib.loads(plist.read_bytes())
            self.assertEqual(job['ProgramArguments'][1:], ['recipe', 'check', 'refund-order', '--vars', '{"order": "1017"}'])
            self.assertEqual(job['StartInterval'], 300)
            subprocess.run(['launchctl', 'kickstart', f'gui/{os.getuid()}/{label}'], check=True)  # the schedule's run, now
            deadline = time.monotonic() + 30
            while 1017 not in self.refunded() and time.monotonic() < deadline:
                time.sleep(0.2)
            self.call('recipe', action='monitor', name='refund-order', every=0)
            self.assertFalse(plist.exists())
        self.assertEqual(self.refunded(), {1017})  # launchd ran it: exactly the order asked for, nothing else
        self.call('tab', action='close', name='fx')


if __name__ == '__main__':
    os.environ['UMBRA_EXPERIMENTAL_LEARNING'] = '1'
    unittest.main(verbosity=2)
