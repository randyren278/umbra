"""scripts/release.sh writes the release notes: the subjects of the commits since the last tag go into
the annotated tag, and CI publishes the tag's message as the GitHub release's notes. Runs in a
throwaway repository whose origin is a local bare one, with a stub `gh`, so nothing leaves the machine.

    python3 tests/test_release.py [-v]
"""
import itertools
import os
import re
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
        self.env.pop('UMBRA_RELEASE_AGENT', None)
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

    def test_agent_release_commit_ends_with_the_agent_trailer(self):
        self.env['UMBRA_RELEASE_AGENT'] = 'claude-code'
        run = self.release('0.2.0')
        self.assertEqual(run.returncode, 0, run.stderr)
        message = self.git('log', '-1', '--pretty=format:%B', 'v0.2.0^{commit}')
        self.assertEqual(message, 'Release v0.2.0\n\nAgent: claude-code\n')

    def test_human_release_keeps_the_author_and_subject_only(self):
        run = self.release('0.2.0')
        self.assertEqual(run.returncode, 0, run.stderr)
        commit = 'v0.2.0^{commit}'
        self.assertEqual(self.git('log', '-1', '--pretty=format:%B', commit), 'Release v0.2.0\n')
        self.assertEqual(self.git('log', '-1', '--pretty=format:%an <%ae>', commit), 't <t@t>')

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
        # Regression: v0.9.0 (run 51769071876) published nothing, as gh had come to refuse --notes-from-tag with --repo.
        # So the step itself runs here, against a gh that refuses it too and has no release yet.
        ci = (REPO / '.github/workflows/ci.yml').read_text()
        self.assertNotIn('--generate-notes', ci)
        step = ci.split('- name: Attach to the GitHub Release\n', 1)[1].split('        run: |\n', 1)[1]
        script = ''.join(line[10:] or '\n' for line in itertools.takewhile(lambda l: not l.strip() or l.startswith(' ' * 10), step.splitlines(True)))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'dist').mkdir()
            (root / 'dist/Umbra-0.2.0.zip').write_text('zip')
            (root / 'gh').write_text("""#!/bin/sh
case "$*" in
  "release view"*) exit 1 ;;
  *--notes-from-tag*) echo 'using --notes-from-tag with --repo is not supported' >&2; exit 1 ;;
  "api repos/o/r/git/ref/tags/v0.2.0 --jq .object.sha") echo abc123 ;;
  "api repos/o/r/git/tags/abc123 --jq .message") echo 'the notes of the tag' ;;
  "release create v0.2.0 dist/Umbra-0.2.0.zip "*"--notes-file notes.md") cp notes.md published ;;
  *) echo "unexpected: gh $*" >&2; exit 1 ;;
esac
""")
            (root / 'gh').chmod(0o755)
            run = subprocess.run(['bash', '-e', '-c', script], cwd=root, capture_output=True, text=True, timeout=30,
                                 env={'PATH': f'{root}:/usr/bin:/bin', 'TAG': 'v0.2.0', 'GITHUB_REPOSITORY': 'o/r'})
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual((root / 'published').read_text(), 'the notes of the tag\n')


    def test_a_tag_whose_tree_was_tested_green_still_publishes(self):
        # v0.8.0 (run 49688240130, attempt 3): main had tested its tree, so the tests skipped (#12) and package
        # ran, but release, with no status function in its if:, inherited the skip and published nothing.
        ci = (REPO / '.github/workflows/ci.yml').read_text()
        job = re.split(r'\n  \S', ci.split('\n  release:\n', 1)[1], maxsplit=1)[0] if '\n  release:\n' in ci else ''
        condition = next((l.split('if:', 1)[1] for l in job.splitlines() if l.startswith('    if:')), '')
        self.assertIn('always()', condition, 'release must not inherit the tests\' designed skip')
        self.assertIn("needs.package.result == 'success'", condition, 'and still needs a packaged build')


    def test_every_job_after_one_that_can_skip_says_whether_it_skips_too(self):
        # GitHub skips a job whose needs skipped unless its if: holds a status function: v0.8.0's release did,
        # silently. So each such job either runs anyway (always(), success(), failure(), cancelled()) or says
        # in a comment that it inherits the skip, and why.
        ci = (REPO / '.github/workflows/ci.yml').read_text()
        blocks = re.split(r'\n  (?=[a-z][\w-]*:\n)', '\n' + ci.split('\njobs:\n', 1)[1])[1:]
        jobs = {block.split(':', 1)[0]: block for block in blocks}
        def condition(job):
            m = re.search(r'^    if: *(>-\n(?:      .*\n?)+|.*)$', jobs[job], re.M)
            return m[1] if m else ''
        def needs(job):
            m = re.search(r'^    needs: *(.*)$', jobs[job], re.M)
            return re.findall(r'[\w-]+', m[1]) if m else []
        self.assertIn('release', jobs)
        for job in jobs:
            for need in (n for n in needs(job) if condition(n)):
                with self.subTest(job=job, needs=need):
                    runs = re.search(r'\b(always|success|failure|cancelled)\(\)', condition(job))
                    said = f'# inherits the skip of {need}:' in jobs[job]
                    self.assertTrue(runs or said, f'{job} needs {need}, which can skip; give {job} a status function or say it skips too')


if __name__ == '__main__':
    unittest.main()
