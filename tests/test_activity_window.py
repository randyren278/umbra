"""The actual Activity view, using the same isolated profile as the loopback reads."""
import json
import os
import subprocess
import unittest

import test_umbra as base
from server import Server


class ActivityWindowTests(base.UmbraCase):
    def test_open_accounts_from_reads_stopped_by_the_sign_in_check(self):
        site = Server()
        self.addCleanup(site.close)
        self.addCleanup(self.umbra, 'stop')
        site.page('/booking', '<title>Reservation</title>')
        url = site.url('/booking')
        self.assertExit(self.umbra('open', url), 0)
        self.assertExit(self.umbra('read', url, input='return document.title'), 0)
        self.assertExit(self.umbra('read', url, input='throw Error("No seat")'), 2)
        for _ in range(2):
            blocked = self.umbra('read', url, '--cookie', 'missing_read_marker', input='return document.title')
            self.assertExit(blocked, 3)
        self.assertExit(self.umbra('stop'), 0)

        # Exercise AppKit in process without needing Accessibility access to other applications.
        sources = [p for p in sorted((base.REPO / 'Sources').glob('*.swift')) if p.name != 'main.swift']
        program = self.tmp / 'check-activity'
        jobs = min(8, os.cpu_count() or 1)
        build = subprocess.run(['xcrun', 'swiftc', '-Onone', '-j', str(jobs), '-swift-version', '5', '-o', program,
                                *sources, base.REPO / 'tests/activity_window.swift'],
                               capture_output=True, text=True, timeout=300)
        self.assertEqual(build.returncode, 0, build.stderr[-2000:])
        def view(sites=None):
            env = base.environment(self.profile, sites, {'UMBRA_UNSEEN': '1'})
            run = subprocess.run([program], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr[-2000:])
            return json.loads(run.stdout)

        self.assertEqual(view(), {
            'reads': 4, 'stopped': 2, 'otherError': 1, 'summary': 1, 'actions': 1, 'accounts': True,
            'emptyAdvice': True, 'focused': True, 'savedAdvice': False, 'menuFocused': False,
        })
        saved = self.tmp / 'sites.json'
        saved.write_text(json.dumps([dict(name='Library', domain='127.0.0.1', login=site.url('/login'))]))
        self.assertEqual(view(saved), {
            'reads': 4, 'stopped': 2, 'otherError': 1, 'summary': 1, 'actions': 1, 'accounts': False,
            'emptyAdvice': False, 'focused': False, 'savedAdvice': True, 'menuFocused': True,
        })


if __name__ == '__main__':
    unittest.main()
