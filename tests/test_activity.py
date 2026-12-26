"""The Activity log on Northwind Ops: kept on disk per profile across sessions, bounded to the newest
10,000 commands younger than 30 days, and never holding what was typed, scripts, URLs or page content."""
import json
import os
import sys
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'bench'))
from bench import SUPPORT, Failed, Umbra, start_site

BINARY = os.environ.get('UMBRA') or str(REPO / 'build/Umbra.app/Contents/MacOS/umbra')
FIELDS = {'t', 'command', 'ms', 'session', 'tab', 'agent', 'task', 'exit', 'interrupted'}


def log(umbra):
    path = SUPPORT / f'activity-{umbra.profile}.jsonl'
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


class ActivityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site, cls.origin = start_site()

    @classmethod
    def tearDownClass(cls):
        cls.site.terminate()
        cls.site.wait()
        cls.site.stdout.close()

    def setUp(self):
        self.umbra = Umbra(BINARY, self.origin)

    def tearDown(self):
        self.umbra.cleanup()

    def test_keeps_what_ran_never_what_was_typed(self):
        u = self.umbra
        u.cli('open', url=self.origin + '/login?q=QUERY-MARK', tab='work')
        u.call('fill', target='#username', value='USER-MARK', tab='work', agent='claude', task='sign in')
        u.call('fill', target='#password', value='PASSWORD-MARK', tab='work')
        u.call('eval', script='"SCRIPT-MARK".length', tab='work')
        with self.assertRaises(Failed):
            u.call('click', target='text=No such button', tab='work', timeout=1)
        u.call('status')  # the daemon looking after itself: not an agent's work
        entries = log(u)
        self.assertEqual([e['command'] for e in entries], ['open', 'fill', 'fill', 'eval', 'click'])
        self.assertEqual((entries[1]['agent'], entries[1]['task'], entries[1]['tab']), ('claude', 'sign in', 'work'))
        self.assertIn('exit', entries[-1])
        for entry in entries:
            self.assertLessEqual(set(entry), FIELDS)
        text = (SUPPORT / f'activity-{u.profile}.jsonl').read_text()
        for mark in ('QUERY-MARK', 'USER-MARK', 'PASSWORD-MARK', 'SCRIPT-MARK', '/login', 'No such button'):
            self.assertNotIn(mark, text)
        self.assertEqual(oct((SUPPORT / f'activity-{u.profile}.jsonl').stat().st_mode & 0o777), '0o600')

    def test_survives_a_restart_as_another_session(self):
        u = self.umbra
        u.cli('open', url=self.origin + '/login', tab='one')
        first = log(u)
        u.stop()
        u.cli('open', url=self.origin + '/login', tab='two')
        entries = log(u)
        self.assertEqual(entries[:len(first)], first)
        self.assertEqual(len({e['session'] for e in entries}), 2)

    def test_keeps_the_newest_ten_thousand_younger_than_thirty_days(self):
        u, now = self.umbra, time.time()
        old = [{'t': now - 31 * 86400 + i, 'command': 'open', 'ms': 1, 'session': 1} for i in range(500)]
        fresh = [{'t': now - 86400 + i, 'command': 'click', 'ms': 1, 'session': 2} for i in range(10_500)]
        path = SUPPORT / f'activity-{u.profile}.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)  # The fixture can precede the first daemon launch.
        path.write_text(''.join(json.dumps(e) + '\n' for e in old + fresh))
        u.cli('open', url=self.origin + '/login', tab='bound')
        entries = log(u)
        self.assertEqual(len(entries), 9_000)  # over 10,000 with this command: trimmed to the newest 9,000
        self.assertTrue(all(e['t'] > now - 30 * 86400 for e in entries))
        self.assertEqual(entries[-1]['command'], 'open')
        for _ in range(1_000):  # back up to 10,000, never past it
            u.call('get', target='#username', tab='bound')
        self.assertEqual(len(log(u)), 10_000)
        u.call('get', target='#username', tab='bound')
        self.assertEqual(len(log(u)), 9_000)

if __name__ == '__main__':
    unittest.main(verbosity=2)
