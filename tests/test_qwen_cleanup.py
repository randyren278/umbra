"""Direct tests for scripts/qwen/run.py cleanup(), which removes one throwaway profile and nothing else."""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts/qwen'))
import run


def profile_uuid(profile):
    """The WebKit store directory name for a profile: sha256 prefix grouped 8-4-4-4-12."""
    h = hashlib.sha256(f'umbra profile {profile}'.encode()).hexdigest()[:32]
    return '-'.join((h[:8], h[8:12], h[12:16], h[16:20], h[20:]))


class QwenCleanupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / 'root'
        self.support = base / 'support'
        self.stores = base / 'stores'
        self.downloads = base / 'downloads'
        self.agents = base / 'agents'
        for directory in (self.root, self.support, self.stores, self.downloads, self.agents):
            directory.mkdir(parents=True)
        for name in ('ROOT', 'SUPPORT', 'STORES', 'DOWNLOADS'):
            patcher = mock.patch.object(run, name, getattr(self, name.lower()))
            patcher.start()
            self.addCleanup(patcher.stop)
        run_patch = mock.patch.object(run.subprocess, 'run')
        self.fake_run = run_patch.start()
        self.addCleanup(run_patch.stop)

    def fake_binary(self, build):
        path = self.root / build / 'Umbra.app/Contents/MacOS/umbra'
        path.parent.mkdir(parents=True)
        path.write_text('')
        return path

    def test_stop_runs_once_per_existing_binary_with_the_profile_env(self):
        dev = self.fake_binary('build-dev')
        build = self.fake_binary('build')

        run.cleanup('test-123', self.agents)

        self.assertEqual(self.fake_run.call_count, 2)
        calls = [call.args[0] for call in self.fake_run.call_args_list]
        self.assertEqual(calls, [[str(dev), 'stop'], [str(build), 'stop']])
        for call in self.fake_run.call_args_list:
            self.assertEqual(call.kwargs['env']['UMBRA_PROFILE'], 'test-123')

        self.fake_run.reset_mock()
        (self.root / 'build/Umbra.app/Contents/MacOS/umbra').unlink()

        run.cleanup('test-123', self.agents)

        self.assertEqual(self.fake_run.call_count, 1)
        self.assertEqual(self.fake_run.call_args.args[0], [str(dev), 'stop'])

    def test_support_removes_only_this_profiles_files(self):
        names = ['daemon-test-123.sock', 'state-test-123.json', 'daemon-test-1234.sock', 'daemon-other.sock',
                 'test-123.json']
        for name in names:
            (self.support / name).write_text('x')

        run.cleanup('test-123', self.agents)

        for name in ('daemon-test-123.sock', 'state-test-123.json'):
            self.assertFalse((self.support / name).exists(), name)
        for name in ('daemon-test-1234.sock', 'daemon-other.sock', 'test-123.json'):
            self.assertTrue((self.support / name).exists(), name)
        self.assertEqual(self.fake_run.call_count, 0)

    def test_stores_removes_only_this_profiles_webkit_store(self):
        mine = profile_uuid('test-123')
        (self.stores / mine).mkdir()
        (self.stores / profile_uuid('test-1234')).mkdir()

        self.assertEqual(len(mine), 36)
        self.assertEqual([i for i, c in enumerate(mine) if c == '-'], [8, 13, 18, 23])

        run.cleanup('test-123', self.agents)

        self.assertFalse((self.stores / mine).exists())
        self.assertTrue((self.stores / profile_uuid('test-1234')).exists())

    def test_downloads_removes_only_this_profiles_directory(self):
        (self.downloads / 'test-123').mkdir()
        (self.downloads / 'test-123' / 'report.pdf').write_text('x')
        (self.downloads / 'other').mkdir()
        (self.downloads / 'other' / 'keep.pdf').write_text('x')

        run.cleanup('test-123', self.agents)

        self.assertTrue(self.downloads.exists())
        self.assertFalse((self.downloads / 'test-123').exists())
        self.assertTrue((self.downloads / 'other/keep.pdf').exists())

    def test_agents_bootouts_each_plist_then_removes_the_directory(self):
        (self.agents / 'com.x.one.plist').write_text('<plist/>')
        (self.agents / 'com.x.two.plist').write_text('<plist/>')

        run.cleanup('test-123', self.agents)

        self.assertEqual(self.fake_run.call_count, 2)
        targets = sorted(call.args[0] for call in self.fake_run.call_args_list)
        self.assertEqual(targets, [
            ['launchctl', 'bootout', f'gui/{os.getuid()}/com.x.one'],
            ['launchctl', 'bootout', f'gui/{os.getuid()}/com.x.two'],
        ])
        self.assertFalse(self.agents.exists())

    def test_cleanup_raises_nothing_when_there_is_nothing_to_clean(self):
        agents = self.root / 'gone-agents'

        run.cleanup('test-123', agents)

        self.assertEqual(self.fake_run.call_count, 0)
        self.assertFalse(agents.exists())
        for directory in (self.support, self.stores, self.downloads, self.agents):
            self.assertTrue(directory.exists())


if __name__ == '__main__':
    unittest.main()