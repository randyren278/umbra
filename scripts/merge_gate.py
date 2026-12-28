#!/usr/bin/env python3
"""The merge gate's judgements that are not tests: whether a change loosens a check, and whether auto-merge pauses.

    python3 scripts/merge_gate.py hold --base B --head H    `held` and why, or `clear`
    python3 scripts/merge_gate.py pause [--enforce]          `paused` and why, or `clear`, from main's record
    python3 scripts/merge_gate.py shadow N [--map MAP]       hold and the selected suites for the last N merged PRs
    python3 scripts/merge_gate.py verdict --base B --head H [--map MAP] [--json OUT] [--pr N] [--enforce]
                                                             all three for one change: what the gate does
    python3 scripts/merge_gate.py after RUN [--shadow]       after main's run RUN: nothing, its one re-run, or a revert
    python3 scripts/merge_gate.py compare [--since DATE]     each merged pull request's recorded verdict beside what happened

after: a push to main whose run fails runs once more (a failure a re-run clears is a flake). Failing again, the
pull request it merged is reverted by a pull request titled "Revert ...", which goes through the gate like any
other, and an issue labelled corpus asks for the bug's replayable entry in tests/corpus/bugs.json. --shadow
prints the revert and the issue instead of opening them.

hold: a change is held, not merged, when it loosens a check: loosened.py's rules (a removed test or
assertion, an added skip, a raised limit, a grown baseline or allow list, a CI job or step removed or made
skippable), a bug taken out of tests/corpus/bugs.json or newly marked masked, or any change to what the gate
itself decides with (GATE). A change to an expected output (tests/golden/) is held too, except in a class:feature or
class:bugfix change, which waits for the verifier to clear it instead. A held change is one line in the daily outcome
report.

pause: auto-merge stops at 2 events in the last 50 merged pull requests. An event is a merged revert, or a push
to main whose run fails again after its one re-run. At the target rate (0.5%, one in 200) one event in 50 happens
22% of the time and says nothing; two happen 2.6% of the time, so they mean a rate several times the target.
December's record (87 pull requests, 7 real failures on main between 9 and 12 Dec, 15 flaky jobs a re-run
cleared) would have paused on 10 Dec. An event stops counting once tests/corpus/bugs.json has a bug whose
`event` names it (the run id or the revert's number): the corpus replay then shows the tier catches it.
verdict --pr N also reads the pull request: a class:feature change, or a class:bugfix one that changes an expected
output, waits for the verifier's green status on its head commit (scripts/verifier.py); and a branch revert-M whose change is exactly #M's merge undone (scripts/merge_gate.py after opens it)
merges past a hold and a pause, since it only restores what passed the gate. A held change is the owner's
to merge past the red check: agents open pull requests as the owner, who can't approve their own, so no review
can say it was the owner who looked.

Exit 0 once decided; with --enforce, 1 when the decision is not to merge (CI's `verdict` check goes red); 2 when
the change or GitHub can't be read.
"""
import argparse
import json
import math
import re
import subprocess
import tempfile
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import contracts
import ghread
import loosened

REPO = 'randyren278/umbra'
MERGE = 'merge once the selected suites pass'
GATE = {
    'scripts/merge_gate.py': 'what the gate holds and when it pauses',
    'scripts/loosened.py': 'what counts as loosening a check',
    'scripts/contracts.py': "what each class's label promises",
    'scripts/fails_without_fix.py': "how a bugfix's test is judged",
    'scripts/verify.py': 'which suites each feature needs to pass',
    'scripts/tested.py': "whether a tree's tests ran",
    'scripts/ghread.py': 'how the gate reads GitHub',
    'scripts/affected.py': 'which tests a change runs',
    'scripts/corpus.py': 'how the bug corpus is replayed',
    'scripts/verifier.py': 'what clears a feature',
    'scripts/release_gate.py': 'when main may be released',
    'scripts/ci_time.py': 'how slow a CI run may be before it fails',
    '.github/workflows/gate.yml': 'when the verdict runs',
    '.github/workflows/after-merge.yml': 'what happens after a merge breaks main',
    '.claude/hooks/merge-guard.sh': 'which merge, push and settings commands agents may run',
    '.claude/settings.json': 'which hooks guard every clone',
    'AGENTS.md': 'what agents may do',
}
GOLDEN = 'tests/golden/'
VERIFIED = ('feature', 'bugfix')  # the classes whose expected outputs the verifier judges, not the owner
CONTRACT_WAIT = 50 * 60  # CI's contract job runs up to 40 minutes after check
CORPUS = 'tests/corpus/bugs.json'
WINDOW, EVENTS, TARGET = 50, 2, 0.005


def corpus_loosened(old, new):
    try:
        was = {b['id']: b for b in json.loads(old or '[]')}
        now = {b['id']: b for b in json.loads(new or '[]')}
    except (ValueError, TypeError, KeyError):
        raise loosened.Unreadable(f'{CORPUS} does not parse')
    why = [f'takes bug {i} out of the corpus' for i in sorted(set(was) - set(now))]
    return why + [f'marks bug {i} masked, so no tier has to catch it' for i in sorted(set(was) & set(now))
                  if now[i].get('masked') and not was[i].get('masked')]


def goldens(change):
    return [path for path in sorted(change) if path.startswith(GOLDEN)]


def hold(change, cls=None):
    """change: {path: (old, new)}. The reasons a change of class cls is held; empty when clear."""
    why = loosened.judge(change)
    why += [f'changes {GATE[path]}: touches {path}' for path in sorted(change) if path in GATE]
    if cls not in VERIFIED:
        why += [f'changes an expected output: touches {path}' for path in goldens(change)]
    if CORPUS in change:
        why += corpus_loosened(*change[CORPUS])
    return why


def chance_of_at_least(k, n, p):
    return 1 - sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k))


def gh_json(*args):
    r = ghread.read(*args)
    if r.returncode:
        raise RuntimeError(f'gh {" ".join(args[:3])}: {r.stderr.strip()[:200]}')
    return json.loads(r.stdout)


def events(merged, runs, resolved):
    """The events among the last WINDOW merged pull requests not yet in the corpus."""
    window = merged[:WINDOW]
    since = window[-1]['mergedAt'] if window else ''
    found = [f"revert #{p['number']}" for p in window if p['title'].startswith('Revert ') and str(p['number']) not in resolved]
    found += [f"main run {r['databaseId']} failed after its re-run" for r in runs
              if r['createdAt'] >= since and r['conclusion'] == 'failure' and r['attempt'] >= 2 and str(r['databaseId']) not in resolved]
    return found


def pause(merged, runs, corpus):
    resolved = {str(b['event']) for b in corpus if b.get('event')}
    found = events(merged, runs, resolved)
    return found if len(found) >= EVENTS else []


def after_action(run):
    """What a finished push run on main calls for: nothing, its one re-run, or a revert."""
    if run['conclusion'] != 'failure':
        return 'nothing'
    return 'rerun' if run['attempt'] < 2 else 'revert'


def revert_texts(pr, run_url):
    """The revert pull request's title and body, and the corpus issue's, for the merged pull request pr."""
    title = f"Revert \"{pr['title']}\""
    body = (f"#{pr['number']} merged and main's run failed twice: {run_url}\n\n"
            'Opened by scripts/merge_gate.py after. It merges through the gate like any other pull request.')
    issue = (f"Corpus: #{pr['number']} broke main",
             f"{run_url} failed twice after #{pr['number']} merged; the gate's selected tests let it through.\n\n"
             f"Add the bug to tests/corpus/bugs.json with `event` set to the revert's number, its patch and a "
             f"detector, so the corpus replay shows the tier now catches it (scripts/corpus.py check).")
    return title, body, issue


def contract_change(base, head, change, jobs):
    """What scripts/contracts.py reads, from the local change (loosened.gather) and CI's jobs on the head."""
    mb = run_git('merge-base', base, head)
    watched = [*contracts.BASELINES, contracts.FEATURES]
    old = {p: change[p][0] if p in change else loosened.show(mb, p) for p in watched}
    new = {p: change[p][1] if p in change else loosened.show(head, p) for p in watched}
    return {'files': {p: 'modified' for p in change}, 'base': old, 'head': new, 'jobs': jobs,
            'patches': {p: run_git('diff', mb, head, '--', p) for p in change if not p.endswith('.json')}}


def contract_jobs(cls, sha, wait=CONTRACT_WAIT, every=30, now=time.monotonic, sleep=time.sleep):
    """CI's jobs on the head; for a bugfix or feature, once its contract job has finished (or the wait runs out)."""
    start = now()
    while True:
        jobs = contracts.jobs(sha)
        if cls not in ('bugfix', 'feature') or jobs.get('contract') or now() - start >= wait:
            return jobs
        sleep(every)


def run_git(*args):
    return subprocess.run(['git', *args], capture_output=True, text=True, check=True).stdout.strip()


def after(run_id, shadow):
    run = gh_json('run', 'view', str(run_id), '-R', REPO, '--json', 'conclusion,attempt,headSha,event,headBranch,url')
    action = after_action(run) if run['event'] == 'push' and run['headBranch'] == 'main' else 'nothing'
    if action == 'rerun':
        subprocess.run(['gh', 'run', 'rerun', str(run_id), '-R', REPO, '--failed'], check=True)
    if action != 'revert':
        return print(f'after: {action}')
    sha = run['headSha']
    pulls = gh_json('api', f'repos/{REPO}/commits/{sha}/pulls')
    pr = next((p for p in pulls if p.get('merged_at')), None)
    if not pr:
        return print(f'after: {sha[:9]} merged no pull request; nothing to revert')
    title, body, (issue_title, issue_body) = revert_texts(pr, run['url'])
    if shadow:
        return print(f'after (shadow): would open "{title}" and the issue "{issue_title}"')
    branch = f"revert-{pr['number']}"
    run_git('switch', '-c', branch, 'origin/main')
    parents = len(run_git('rev-list', '--parents', '-n', '1', sha).split()) - 1
    run_git('revert', '--no-edit', *(['-m', '1'] if parents > 1 else []), sha)
    run_git('push', 'origin', branch)
    url = subprocess.run(['gh', 'pr', 'create', '-R', REPO, '--head', branch, '--title', title, '--body', body,
                          '--label', 'agent', '--label', 'class:bugfix'], capture_output=True, text=True, check=True).stdout.strip()
    number = url.rsplit('/', 1)[-1]
    # A token's pull request starts no run: CI and the gate are dispatched on its branch, whose head they check.
    subprocess.run(['gh', 'workflow', 'run', 'CI', '-R', REPO, '--ref', branch], check=True)
    subprocess.run(['gh', 'workflow', 'run', 'gate.yml', '-R', REPO, '--ref', branch, '-f', f'pr={number}'], check=True)
    subprocess.run(['gh', 'pr', 'merge', number, '-R', REPO, '--auto', '--merge'], check=True)
    subprocess.run(['gh', 'issue', 'create', '-R', REPO, '--title', issue_title, '--body', issue_body, '--label', 'corpus'], check=True)
    print(f'after: opened "{title}"')


def clean_revert(base, head, merged, cwd=None):
    """Whether the change from base to head is exactly merged undone: its patch id is that of merged's diff reversed."""
    def patch_id(a, b):
        diff = subprocess.run(['git', 'diff', '--no-color', a, b], cwd=cwd, capture_output=True, text=True, check=True).stdout
        out = subprocess.run(['git', 'patch-id', '--stable'], cwd=cwd, input=diff, capture_output=True, text=True, check=True).stdout
        return out.split()[0] if out.strip() else None
    start = subprocess.run(['git', 'merge-base', base, head], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()
    undone = patch_id(start, head)
    return undone is not None and undone == patch_id(merged, f'{merged}^1')


def decide(held, paused, cls, verified, revert, unmet=None, golden=False):
    """The gate's decision. A revert that only undoes a merge (it restores what passed the gate) clears a hold and
    a pause; every other change meets its class's contract (scripts/contracts.py), and a feature, or
    a bugfix that changes an expected output (golden), also needs the verifier's clearance."""
    if revert:
        return 'merge: a clean revert'
    if held:
        return 'hold'
    if paused:
        return 'pause'
    if cls not in contracts.CLASSES:
        return 'unmet: needs exactly one class: label'
    if unmet:
        return f'unmet: {unmet}'
    if (cls == 'feature' or golden) and not verified:
        return 'wait for the verifier'
    return MERGE


def disagreement(cls, decision, main_after):
    """How the gate's verdict and what happened differ, or ''. A held class:ci change is the owner's either way."""
    if decision.startswith('merge') and main_after == 'failure after its re-run':
        return 'the gate would have merged what broke main'
    if decision == 'hold' and cls != 'ci':
        return 'the gate would have held what merged'
    return ''


def compare(since):
    """Rows of (pull request, class, the gate's decision and suites, main's run after the merge, disagreement)."""
    merged = gh_json('pr', 'list', '-R', REPO, '--state', 'merged', '--limit', '200', '--search', f'merged:>={since}',
                     '--json', 'number,title,headRefName,headRefOid,mergeCommit,labels')
    rows = []
    for p in sorted(merged, key=lambda p: p['number']):
        cls = next((l['name'][6:] for l in p['labels'] if l['name'].startswith('class:')), '?')
        runs = gh_json('run', 'list', '-R', REPO, '--workflow', 'gate.yml', '--branch', p['headRefName'], '--limit', '20',
                       '--json', 'databaseId,headSha,conclusion')
        run = next((r for r in runs if r['headSha'] == p['headRefOid'] and r['conclusion'] in ('success', 'failure')), None)
        verdict = {}
        if run:
            with tempfile.TemporaryDirectory() as tmp:
                got = subprocess.run(['gh', 'run', 'download', str(run['databaseId']), '-R', REPO, '-n', 'gate-verdict', '-D', tmp],
                                     capture_output=True)
                if got.returncode == 0:
                    verdict = json.loads((Path(tmp) / 'gate-verdict.json').read_text())
        after = gh_json('run', 'list', '-R', REPO, '--workflow', 'CI', '--commit', p['mergeCommit']['oid'], '--event', 'push',
                        '--json', 'conclusion,status,attempt')
        main_after = 'none'
        if after:
            main_after = after[0]['conclusion'] or after[0]['status']
            if main_after == 'failure':  # as pause counts it: a failure is the change's once its one re-run fails too
                main_after = 'failure after its re-run' if after[0]['attempt'] >= 2 else 'failure, not re-run'
        decision = verdict.get('decision', 'no verdict recorded')
        suites = verdict.get('suites', '')
        picked = suites if suites in ('ALL', '') else f'{len(suites)} suites'
        rows.append((p['number'], cls, decision, picked, main_after, disagreement(cls, decision, main_after), p['title'][:50]))
    return rows


def recent():
    """The last WINDOW merged pull requests, newest first, and main's recent push runs, from GitHub."""
    merged = gh_json('pr', 'list', '-R', REPO, '--state', 'merged', '--limit', str(WINDOW), '--json', 'number,title,mergedAt')
    merged.sort(key=lambda p: p['mergedAt'], reverse=True)
    runs = gh_json('run', 'list', '-R', REPO, '--branch', 'main', '--event', 'push', '--limit', '200',
                   '--json', 'databaseId,conclusion,attempt,createdAt')
    return merged, runs


def select(map_path, base, head):
    """scripts/affected.py's suites for the change, or ALL (with no map, every suite runs)."""
    if not map_path or not Path(map_path).exists():
        return 'ALL'
    out = subprocess.run([sys.executable, str(Path(__file__).parent / 'affected.py'), 'select', map_path, '--base', base, '--head', head],
                         capture_output=True, text=True, check=True).stdout.split()
    return 'ALL' if out == ['ALL'] else out


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = parser.add_subparsers(dest='what', required=True)
    h = sub.add_parser('hold')
    h.add_argument('--base', required=True)
    h.add_argument('--head', required=True)
    sub.add_parser('pause').add_argument('--enforce', action='store_true')
    v = sub.add_parser('verdict')
    v.add_argument('--base', required=True)
    v.add_argument('--head', required=True)
    v.add_argument('--map')
    v.add_argument('--json')
    v.add_argument('--pr', type=int)
    v.add_argument('--enforce', action='store_true')
    a = sub.add_parser('after')
    a.add_argument('run', type=int)
    a.add_argument('--shadow', action='store_true')
    c = sub.add_parser('compare')
    c.add_argument('--since', default='2026-12-17')
    s = sub.add_parser('shadow')
    s.add_argument('n', type=int)
    s.add_argument('--map')
    args = parser.parse_args()
    try:
        if args.what == 'hold':
            why = hold(loosened.gather(args.base, args.head))
            print('held' if why else 'clear')
            for line in why:
                print(f'- {line}')
        elif args.what == 'pause':
            why = pause(*recent(), json.loads(Path(CORPUS).read_text()) if Path(CORPUS).exists() else [])
            print('paused' if why else 'clear')
            for line in why:
                print(f'- {line}')
            print(f'({EVENTS} events in the last {WINDOW} merged pull requests pause; at the {TARGET:.1%} target that '
                  f'happens {chance_of_at_least(EVENTS, WINDOW, TARGET):.1%} of the time)')
            if args.enforce and why:
                return 1
        elif args.what == 'verdict':
            change = loosened.gather(args.base, args.head)
            paused = pause(*recent(), json.loads(Path(CORPUS).read_text()) if Path(CORPUS).exists() else [])
            suites = select(args.map, args.base, args.head)
            cls, verified, revert, unmet = '?', False, False, None
            held = hold(change)
            if args.pr:
                p = gh_json('pr', 'view', str(args.pr), '-R', REPO, '--json', 'labels,headRefName,headRefOid')
                named = contracts.classes(l['name'] for l in p['labels'])
                cls = named[0] if len(named) == 1 else '?'
                held = hold(change, cls)
                status = gh_json('api', f"repos/{REPO}/commits/{p['headRefOid']}/status")['statuses']
                verified = any(x['context'] == 'verifier' and x['state'] == 'success' for x in status)
                if m := re.fullmatch(r'revert-(\d+)', p['headRefName']):
                    undone = gh_json('pr', 'view', m[1], '-R', REPO, '--json', 'mergeCommit')['mergeCommit']
                    revert = bool(undone) and clean_revert(args.base, args.head, undone['oid'])
                if cls != '?' and not (revert or held or paused):
                    jobs = contract_jobs(cls, p['headRefOid'])
                    unmet = contracts.check(cls, contract_change(args.base, args.head, change, jobs))
            decision = decide(held, paused, cls, verified, revert, unmet, bool(goldens(change))) if args.pr else decide(held, paused, 'ci', True, revert)
            record = {'base': run_git('rev-parse', args.base), 'head': run_git('rev-parse', args.head), 'decision': decision, 'held': held, 'paused': paused, 'suites': suites}
            if args.json:
                Path(args.json).write_text(json.dumps(record, indent=1) + '\n')
            print(f"gate: {decision}; {'ALL' if suites == 'ALL' else f'{len(suites)} suites'}")
            for line in held + paused:
                print(f'- {line}')
            if decision == 'hold':
                print("It loosens a check, so it is the owner's to merge past this check, or to close.")
            if args.enforce and not decision.startswith('merge'):
                return 1
        elif args.what == 'compare':
            rows = compare(args.since)
            for row in rows:
                print('\t'.join(f'#{x}' if i == 0 else str(x) for i, x in enumerate(row)))
            off = [r for r in rows if r[5]]
            print(f'{len(rows)} merged since {args.since}; the gate and what happened differ on {len(off)}')
        elif args.what == 'after':
            after(args.run, args.shadow)
        else:
            merged = gh_json('pr', 'list', '-R', REPO, '--state', 'merged', '--limit', str(args.n),
                             '--json', 'number,title,mergeCommit,baseRefOid,headRefOid')
            for p in merged:
                sha = p['mergeCommit']['oid']
                base = subprocess.run(['git', 'rev-parse', f'{sha}^1'], capture_output=True, text=True).stdout.strip()
                try:
                    why = hold(loosened.gather(base, sha))
                except loosened.Unreadable as e:
                    why = [f"can't read the change: {e}"]
                picked = select(args.map, base, sha)
                suites = 'ALL' if picked == 'ALL' else f'{len(picked)} suites'
                print(f"#{p['number']}\t{'held' if why else 'clear'}\t{suites}\t{why[0] if why else ''}\t{p['title'][:60]}")
    except loosened.Unreadable as e:
        print(f"held\n- can't decide, so held: {e}")
        if getattr(args, 'enforce', False):
            return 1
    except (subprocess.CalledProcessError, RuntimeError) as e:
        print(f'merge_gate: could not read the change or GitHub: {e}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
