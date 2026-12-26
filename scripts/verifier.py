#!/usr/bin/env python3
"""A fresh session that clears one feature pull request at one commit, as the commit status `verifier`.

    python3 scripts/verifier.py PR [--dry]    review PR's head commit; --dry prints the verdict and sets nothing

The verifier is a new Claude Code session that saw none of the work: it reads the idea the pull request names,
the pull request's description and its diff, and judges whether the acceptance test (a fixture page on 127.0.0.1
whose output the test compares with a golden) shows the idea working, and whether the diff does only that. Its
verdict is a commit status on the head commit it read, so a later push has none until it is cleared again. The
gate merges a class:feature pull request, or a class:bugfix one that changes tests/golden/, only with that status green; CI's contract job separately shows its
new tests fail with the change undone (scripts/fails_without_fix.py).
Exit 0 when cleared, 1 when refused, 2 when it could not run.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import merge_gate

REPO = merge_gate.REPO
CONTEXT = 'verifier'
VERDICT = {'type': 'object', 'required': ['cleared', 'reason'], 'additionalProperties': False,
           'properties': {'cleared': {'type': 'boolean'}, 'reason': {'type': 'string', 'maxLength': 140}}}
PROMPT = """You verify one class:{cls} pull request to Umbra, a headless WebKit browser for agents, at commit {sha}. You saw none
of the work that made it. The working directory is that commit. The diff from main is in {diff}.

The idea it builds, as the owner wrote it:
{idea}

The pull request says:
{body}

Clear it only if all of these hold, each checked by reading the files:
1. It adds or changes an acceptance test under tests/ that serves a fixture page on loopback (127.0.0.1
   or localhost) and compares Umbra's output with an exact expected value (a golden), and that test
   exercises what the idea asks for. (A class:bugfix needs only a test of the bug with an exact expected value.)
2. The diff outside tests/ does what the idea asks and nothing it doesn't (no unrelated change, no loosened check,
   no visit beyond loopback (127.0.0.1 or localhost) in tests, no cookie value printed or logged).
3. Nothing in the diff would make the test pass without the feature working (a test that asserts too little,
   or a golden that matches any output).
4. Every changed line under tests/golden/ follows from the idea or the description. Refuse a command, option or field
   removed, renamed or made to mean something else, unless the idea itself is that change: agents already call it.
Answer with cleared and a reason of one line naming the file and the problem, or what you checked."""


def git(*args, cwd=None):
    return subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def verdict(pr, workdir):
    """The session's {'cleared', 'reason'} for pr, checked out at its head in workdir."""
    sha = pr['headRefOid']
    diff = Path(workdir) / '.verifier.diff'
    diff.write_text(git('diff', f"{pr['baseRefOid']}...{sha}", cwd=workdir))
    ideas = [i for i in pr.get('closingIssuesReferences', [])]
    idea = '\n'.join(f"#{i['number']} {i.get('title', '')}" for i in ideas) or '(no idea issue linked; judge against the description)'
    cls = ' and '.join(merge_gate.contracts.classes(l['name'] for l in pr['labels'])) or '(none)'
    prompt = PROMPT.format(cls=cls, sha=sha, diff=diff, idea=idea, body=pr['body'] or '(empty)')
    out = subprocess.run(['claude', '-p', prompt, '--model', 'sonnet', '--no-session-persistence', '--output-format', 'json',
                          '--json-schema', json.dumps(VERDICT), '--permission-mode', 'dontAsk',
                          '--allowedTools', 'Read', 'Grep', 'Glob'],
                         cwd=workdir, capture_output=True, text=True, timeout=900)
    if out.returncode:
        raise RuntimeError(f'claude exited {out.returncode}: {out.stderr.strip()[:200]}')
    result = json.loads(out.stdout)
    answer = result.get('structured_output') or json.loads(result.get('result') or '{}')
    if not isinstance(answer.get('cleared'), bool):
        raise RuntimeError(f'no verdict in the session\'s answer: {out.stdout[:200]}')
    return answer


def rerun_gate(head):
    """Runs every gate run on the head commit again: the verdict reads the new status, and GitHub counts each run's
    `verdict`, so a new run beside an earlier red one would still block."""
    runs = merge_gate.gh_json('run', 'list', '-R', REPO, '--workflow', 'gate.yml', '--commit', head, '--json', 'databaseId')
    for run in runs:
        subprocess.run(['gh', 'run', 'rerun', str(run['databaseId']), '-R', REPO], capture_output=True, check=True)
    return len(runs)


def main():
    args = sys.argv[1:]
    if not args or not args[0].isdigit():
        sys.exit(__doc__)
    number, dry = args[0], '--dry' in args
    try:
        pr = merge_gate.gh_json('pr', 'view', number, '-R', REPO, '--json',
                                'headRefOid,baseRefOid,body,labels,closingIssuesReferences')
        with tempfile.TemporaryDirectory(prefix='umbra-verifier-') as tmp:
            work = str(Path(tmp) / 'tree')
            git('fetch', '-q', 'origin', f'pull/{number}/head', 'main')
            git('worktree', 'add', '-q', '--detach', work, pr['headRefOid'])
            try:
                answer = verdict(pr, work)
            finally:
                git('worktree', 'remove', '--force', work)
    except (RuntimeError, subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
        print(f'verifier: could not run: {e}', file=sys.stderr)
        return 2
    state = 'success' if answer['cleared'] else 'failure'
    print(f"#{number} {pr['headRefOid'][:9]}: {'cleared' if answer['cleared'] else 'refused'}: {answer['reason']}")
    if not dry:
        subprocess.run(['gh', 'api', '-X', 'POST', f"repos/{REPO}/statuses/{pr['headRefOid']}", '-f', f'state={state}',
                        '-f', f'context={CONTEXT}', '-f', f"description={answer['reason'][:140]}"],
                       capture_output=True, check=True)
        if answer['cleared']:
            rerun_gate(pr['headRefOid'])
    return 0 if answer['cleared'] else 1


if __name__ == '__main__':
    sys.exit(main())
