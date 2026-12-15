"""scripts/release.sh writes the release notes: the subjects of the commits since the last tag go into
the annotated tag, and CI publishes the tag's message as the GitHub release's notes. Runs in a
throwaway repository whose origin is a local bare one, with a stub `gh`, so nothing leaves the machine.

    python3 tests/test_release.py [-v]
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleShortVersionString</key><string>0.1.0</string>
<key>CFBundleVersion</key><string>7</string>
</dict></plist>
"""


class ReleaseNotesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='umbra-release-'))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root, origin, stubs = self.tmp / 'umbra', self.tmp / 'origin.git', self.tmp / 'bin'
        (self.root / 'scripts').mkdir(parents=True)
        shutil.copy(REPO / 'scripts/release.sh', self.root / 'scripts/release.sh')
        (self.root / 'Info.plist').write_text(PLIST)
        stubs.mkdir()
        (stubs / 'gh').write_text('#!/bin/sh\necho active\n')
        (stubs / 'gh').chmod(0o755)
        self.env = {**os.environ, 'PATH': f'{stubs}:{os.environ["PATH"]}', 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
                    'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
        self.git('init', '-q', '-b', 'main')
        subprocess.run(['git', 'init', '-q', '--bare', str(origin)], check=True)
        self.git('remote', 'add', 'origin', str(origin))
        self.commit('Before the last release')
        self.git('tag', '-a', 'v0.1.0', '-m', 'Umbra 0.1.0')
        self.commit('Sign-in remembers the last site')
        self.git('checkout', '-q', '-b', 'side')
        self.commit('Forms preview a submit')
        self.git('checkout', '-q', 'main')
        self.git('merge', '-q', '--no-ff', 'side', '-m', "Merge branch 'side'")
        self.git('push', '-q', 'origin', 'main', 'v0.1.0')

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.root), *args], env=self.env, check=True, capture_output=True, text=True).stdout

    def commit(self, subject):
        with (self.root / 'log').open('a') as f:
            f.write(subject + '\n')
        self.git('add', '-A')
        self.git('commit', '-q', '-m', subject)

    def release(self, *args):
        return subprocess.run(['zsh', str(self.root / 'scripts/release.sh'), *args], env=self.env, capture_output=True, text=True)

    def test_the_tag_holds_the_subjects_since_the_last_release(self):
        run = self.release('0.2.0')
        self.assertEqual(run.returncode, 0, run.stderr)
        notes = self.git('tag', '-l', '--format=%(contents)', 'v0.2.0')
        self.assertIn('- Sign-in remembers the last site', notes)
        self.assertIn('- Forms preview a submit', notes)
        self.assertNotIn('Before the last release', notes)
        self.assertNotIn('Merge branch', notes)
        self.assertNotIn('Release v0.2.0', notes)
        self.assertIn('v0.2.0', self.git('ls-remote', '--tags', 'origin'))

    def test_a_dry_run_prints_the_notes_and_changes_nothing(self):
        head = self.git('rev-parse', 'HEAD')
        run = self.release('--dry-run', '0.2.0')
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('- Sign-in remembers the last site', run.stdout)
        self.assertEqual(self.git('rev-parse', 'HEAD'), head)
        self.assertEqual(self.git('tag', '-l', 'v0.2.0'), '')

    def test_untracked_files_neither_stop_a_release_nor_go_into_it(self):
        # Agents keep local notes in .claude/ beside Randy's checkout; the release commits Info.plist only.
        (self.root / '.claude/rung4').mkdir(parents=True)
        (self.root / '.claude/rung4/REPORT.md').write_text('notes\n')
        run = self.release('0.2.0')
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.git('diff-tree', '--no-commit-id', '--name-only', '-r', 'v0.2.0^{commit}').split(), ['Info.plist'])
        self.assertNotIn('.claude', self.git('ls-tree', '-r', '--name-only', 'v0.2.0'))

    def test_a_changed_tracked_file_still_stops_a_release(self):
        (self.root / 'log').write_text('edited\n')
        run = self.release('--dry-run', '0.2.0')
        self.assertEqual(run.returncode, 1)
        self.assertIn('the working tree has changes', run.stderr)

    def test_nothing_to_release_fails(self):
        self.release('0.2.0')
        run = self.release('0.3.0')
        self.assertEqual(run.returncode, 1)
        self.assertIn('no commits since v0.2.0', run.stderr)

    def test_the_release_assets_are_named_as_the_updaters_expect(self):
        version = subprocess.run(['/usr/libexec/PlistBuddy', '-c', 'Print :CFBundleShortVersionString', 'Info.plist'],
                                 cwd=REPO, capture_output=True, text=True, check=True).stdout.strip()
        made = subprocess.run(['make', '-n', 'release'], cwd=REPO, capture_output=True, text=True).stdout
        self.assertIn(f'dist/Umbra-{version}.zip.sha256', made)
        self.assertIn('"Umbra-\\(version).zip"', (REPO / 'Sources/Update.swift').read_text())
        self.assertIn('"Umbra-\\(version).zip.sha256"', (REPO / 'Sources/Update.swift').read_text())
        self.assertIn("grep '/Umbra-[^/]*\\.zip$'", (REPO / 'install.sh').read_text())

    def test_ci_publishes_the_tags_notes(self):
        ci = (REPO / '.github/workflows/ci.yml').read_text()
        self.assertIn('--notes-from-tag', ci)
        self.assertNotIn('--generate-notes', ci)


if __name__ == '__main__':
    unittest.main()
