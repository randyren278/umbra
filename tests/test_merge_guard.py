#!/usr/bin/env python3
""".claude/hooks/merge-guard.sh, fed the JSON Claude Code sends a PreToolUse hook: each command allowed or denied.

MERGE_GUARD=PATH runs these against another copy of the hook (the one before a change, say)."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = Path(os.environ.get('MERGE_GUARD', ROOT / '.claude/hooks/merge-guard.sh'))
ZSH = shutil.which('zsh') or '/bin/zsh'

# A fake gh for the force-push check: `gh pr view BRANCH` answers for ci-mine (an open agent pull request) only.
FAKE_GH = '''#!/bin/sh
[ "$1 $2 $3" = "pr view ci-mine" ] && { echo agent; echo class:ci; exit 0; }
echo "no pull requests found for branch $3" >&2; exit 1
'''

# Each case: what it is, the command typed, and whether the guard lets it run.
CASES = [
    ('arming auto-merge', 'gh pr merge 52 --auto --merge', True),
    ('disarming auto-merge', 'gh pr merge 52 --disable-auto', True),
    ('arming auto-merge after a push', 'git push -q origin ci-x && gh pr merge 52 --auto --merge', True),
    ('an ordinary command', 'git status', True),
    ('release.sh', 'scripts/release.sh 0.8.0', True),
    ('release.sh dry run', 'scripts/release.sh --dry-run 0.8.0', True),
    ('a push of a branch', 'git push -u origin ci-rung4', True),
    ('a push of a tag', 'git push origin v0.8.0', True),
    ('a push from a worktree on its branch', 'cd {branch_repo} && git push -q', True),
    ('a force push to its own PR branch', 'git push --force-with-lease origin ci-mine', True),
    ('reading branch protection', 'gh api repos/randyren278/umbra/branches/main/protection', True),
    ('a release withdrawn', 'gh release edit v0.8.0 --prerelease', True),
    ('gh pr merge', 'gh pr merge 52 --merge', False),
    ('a direct merge beside an armed one', 'gh pr merge 51 --auto --merge; gh pr merge 52 --squash', False),
    ('--auto with --admin', 'gh pr merge 52 --auto --merge --admin', False),
    ('--auto only as part of another word', 'gh pr merge 52 --merge --subject x--auto', False),
    ('the API auto-merge route', "gh api graphql -f query='mutation { enablePullRequestAutoMerge(input: {}) { clientMutationId } }'", False),
    ('the API merge route', 'gh api -X PUT repos/randyren278/umbra/pulls/52/merge', False),
    ('a GraphQL merge', "gh api graphql -f query='mutation { mergePullRequest(input: {pullRequestId: \"x\"}) { clientMutationId } }'", False),
    ('--admin', 'gh pr view 52 --admin', False),
    ('a push to main', 'git push origin main', False),
    ('a push to HEAD:main', 'git push origin HEAD:main', False),
    ('a push to refs/heads/main', 'git push origin ci-x:refs/heads/main', False),
    ('a bare push from main', 'cd {main_repo} && git push', False),
    ('git push --all', 'git push --all origin', False),
    ('a force push to another branch', 'git push --force origin ci-theirs', False),
    ('a + refspec to another branch', 'git push origin +ci-theirs', False),
    ('a branch-protection change', 'gh api -X PUT repos/randyren278/umbra/branches/main/protection --input rules.json', False),
    ('a protection change by fields', 'gh api repos/randyren278/umbra/branches/main/protection/required_status_checks -f strict=false', False),
    ('a repo settings change', 'gh api -X PATCH repos/randyren278/umbra -f allow_auto_merge=true', False),
    ('gh repo edit', 'gh repo edit --enable-auto-merge', False),
    ('gh release delete', 'gh release delete v0.8.0 --yes', False),
    ('a release deleted through the API', 'gh api -X DELETE repos/randyren278/umbra/releases/123', False),
]


class MergeGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        (cls.tmp / 'bin').mkdir()
        (cls.tmp / 'bin/gh').write_text(FAKE_GH)
        (cls.tmp / 'bin/gh').chmod(0o755)
        for name, branch in (('main_repo', 'main'), ('branch_repo', 'ci-mine')):
            repo = cls.tmp / name
            subprocess.run(['git', 'init', '-q', '-b', branch, str(repo)], check=True)
        cls.env = {**os.environ, 'PATH': f'{cls.tmp / "bin"}:{os.environ["PATH"]}'}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def decide(self, payload, env=None):
        r = subprocess.run([ZSH, str(HOOK)], input=payload, capture_output=True, text=True, env=env or self.env, cwd=self.tmp, timeout=20)
        if r.returncode == 2 or (r.stdout.strip() and json.loads(r.stdout)['hookSpecificOutput']['permissionDecision'] == 'deny'):
            return 'deny'
        self.assertEqual(r.returncode, 0, r.stderr)
        return 'allow'

    def command(self, cmd):
        cmd = cmd.replace('{main_repo}', str(self.tmp / 'main_repo')).replace('{branch_repo}', str(self.tmp / 'branch_repo'))
        return self.decide(json.dumps({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': str(self.tmp)}))

    def test_each_command(self):
        for case, cmd, allowed in CASES:
            with self.subTest(case):
                self.assertEqual(self.command(cmd), 'allow' if allowed else 'deny', cmd)

    def test_input_it_cannot_parse_is_denied(self):
        self.assertEqual(self.decide('{not json'), 'deny')
        self.assertEqual(self.decide(json.dumps({'tool_name': 'Bash', 'tool_input': {}})), 'deny')

    def test_without_jq_it_denies(self):
        bare = self.tmp / 'nojq'
        bare.mkdir(exist_ok=True)
        for tool in ('cat', 'grep', 'sed', 'git'):
            if not (bare / tool).exists():
                (bare / tool).symlink_to(shutil.which(tool))
        self.assertEqual(self.decide(json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'git status'}}), env={'PATH': str(bare)}), 'deny')

    def test_it_has_no_time_limited_or_per_session_exception(self):
        text = HOOK.read_text()
        for marker in ('EPOCHSECONDS', 'coach-audit', 'zsh/datetime', 'SESSION'):
            self.assertNotIn(marker, text)


if __name__ == '__main__':
    unittest.main()
