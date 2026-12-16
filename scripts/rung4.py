#!/usr/bin/env python3
"""Rung 4's scorecard, from GitHub and git only: agents merge their own pull requests in every class, and Randy
clicks only for the constitution. Exit 0 only when every row holds.

    python3 scripts/rung4.py [--days 7] [--bar 20] [--record FILE] [--facts FILE]

Rows:
  every class merges itself   tests, lint, bugfix, feature and ci (plumbing) are on in .github/auto-merge.json, and
                              no failure since has turned one off (scripts/trust.py)
  first try                   the last BAR agent merges, across classes, were all first-try clean: no send-back, no
                              revert, no human commit (scripts/trust.py's verdict); each class's streak is shown
  Randy's clicks              merges in the last DAYS that land.py didn't make (it marks its own: an armed
                              auto-merge, or its "landed by scripts/land.py" comment), by kind: constitution
                              (scripts/constitution.py) or not, and whether he changed anything first (a commit
                              without the agent trailer). Holds at zero clicks outside the constitution
  red means a real break      every red CI run on main or an agent branch in the last DAYS has a cause: fixed by a
                              later push of new code (a real break), a revert, or an issue naming the run. A run
                              named in an issue labeled flake is a flake. Holds at no untraced run and no flake
  time to green               main's latest green run against the ratchet's ceiling (scripts/ci_time.py)
  coach interventions         each send-back in the last DAYS, and the check that came out of it: a pull request
                              or comment saying "check for #N", or "no check for #N" with why. Holds when each has one
--record saves what it read; --facts judges a saved or planted record instead of GitHub.
"""
import argparse
import datetime
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = 'randyren278/umbra'
OWNER = REPO.split('/')[0]  # land.py's mark counts only from the owner's login: anyone may comment on a public repo
CLASSES = ('tests', 'lint', 'bugfix', 'feature', 'ci')
LANDED = 'landed by scripts/land.py at'


def module(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f'{name}.py')
    found = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(found)
    return found


def every_class(f):
    trust = module('trust')
    states = {c: trust.auto_merge(c, f['table'][c], f['on'])[0] for c in CLASSES}
    off = [c for c, s in states.items() if s != 'on']
    return not off, ', '.join(f'{c} {s}' for c, s in states.items())


def first_try(f, bar):
    merged = sorted((p for p in f['prs'] if p['merged_at']), key=lambda p: p['merged_at'])[-bar:]
    bad = [f'#{p["number"]} {"; ".join(f["verdicts"][str(p["number"])])}' for p in merged if f['verdicts'][str(p['number'])]]
    streaks = ', '.join(f'{c} {f["table"][c]["streak"]}' for c in CLASSES)
    if len(merged) < bar:
        return False, f'only {len(merged)} agent merges, the bar is {bar}; streaks: {streaks}'
    return not bad, f'last {bar}: {len(merged) - len(bad)} clean{"; not: " + ", ".join(bad) if bad else ""}; streaks: {streaks}'


def clicks(f):
    mine = [m for m in f['merges'] if not m['landed']]
    other = [m for m in mine if not m['constitution']]
    detail = ', '.join(f'#{m["number"]} {"constitution" if m["constitution"] else "other"}{" (changed first)" if m["changed"] else ""}'
                       for m in mine)
    return not other, f'{len(mine)} click(s), {len(other)} outside the constitution: {detail or "none"}'


def red(f):
    untraced = [r for r in f['red'] if not r['cause']]
    flakes = [r for r in f['red'] if r['cause'] == 'flake']
    shown = ', '.join(f'{r["id"]} {r["branch"]}: {r["cause"] or "untraced"}' for r in f['red'])
    return not untraced and not flakes, f'{len(f["red"])} red, {len(untraced)} untraced, {len(flakes)} flake(s): {shown or "none"}'


def time_to_green(f):
    t = f['time']
    if t['latest'] is None:
        return False, 'no green main run with its tests to time'
    return t['latest'] <= t['ceiling'], f'latest {t["latest"] / 60:.1f} min, ceiling {t["ceiling"] / 60:.1f} min'


def interventions(f):
    missing = [s for s in f['sent_back'] if not s['check']]
    shown = ', '.join(f'#{s["number"]}: {s["check"] or "no check named"}' for s in f['sent_back'])
    return not missing, f'{len(f["sent_back"])} sent back: {shown or "none"}'


def rows(f, bar):
    return [('every class merges itself', *every_class(f)), ('first try', *first_try(f, bar)), ("Randy's clicks", *clicks(f)),
            ('red means a real break', *red(f)), ('time to green', *time_to_green(f)), ('coach interventions', *interventions(f))]


def api(path):
    out = subprocess.run(['gh', 'api', '--paginate', '--slurp', path], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def flat(pages, key=None):
    return [x for page in pages for x in (page[key] if key else page)]


def cause(run, runs, text, flaky):
    """Why a red run went red, or None: a flake named in an issue, an issue or comment naming it, or new code that fixed it."""
    if str(run['id']) in flaky:
        return 'flake'
    if str(run['id']) in text:
        return 'named'
    later = [r for r in runs if r['head_branch'] == run['head_branch'] and r['created_at'] > run['created_at'] and r['conclusion'] == 'success']
    if any(r['head_sha'] != run['head_sha'] for r in later):
        return 'fixed by a later push'
    return None


def gather(days):
    trust, constitution, ci_time = module('trust'), module('constitution'), module('ci_time')
    since = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')
    prs, _ = trust.classed_prs()
    table, verdicts = trust.judge(prs, trust.main_reverts())
    merges = []
    for pr in flat(api(f'repos/{REPO}/pulls?state=closed&per_page=100')):
        if not pr['merged_at'] or pr['merged_at'] < since:
            continue
        n = pr['number']
        events = flat(api(f'repos/{REPO}/issues/{n}/events?per_page=100'))
        comments = flat(api(f'repos/{REPO}/issues/{n}/comments?per_page=100'))
        commits = flat(api(f'repos/{REPO}/pulls/{n}/commits?per_page=100'))
        subprocess.run(['git', 'fetch', '-q', 'origin', f'pull/{n}/head'], check=True)
        try:
            loosens = constitution.judge(constitution.gather(pr['base']['sha'], pr['head']['sha']))
        except constitution.Unreadable as e:
            loosens = [str(e)]
        merges.append({'number': n, 'constitution': bool(loosens),
                       'landed': any(e['event'] == 'auto_merge_enabled' for e in events) or any(LANDED in c['body'] for c in comments if (c.get('user') or {}).get('login') == OWNER),
                       'changed': any(not trust.AGENT.search(c['commit']['message']) for c in commits if c['commit']['committer']['date'] >= trust.TRAILERS)})
    issues = [i for i in flat(api(f'repos/{REPO}/issues?state=all&since={since}&per_page=100'))]
    notes = flat(api(f'repos/{REPO}/issues/comments?since={since}&per_page=100'))
    text = '\n'.join([i.get('body') or '' for i in issues] + [c['body'] or '' for c in notes])
    flaky = '\n'.join(i.get('body') or '' for i in issues if 'flake' in {label['name'] for label in i['labels']})
    agent = {p['head']['ref'] for p in flat(api(f'repos/{REPO}/pulls?state=all&per_page=100')) if 'agent' in {l['name'] for l in p['labels']}}
    runs = [r for r in flat(api(f'repos/{REPO}/actions/workflows/ci.yml/runs?created=>={since[:10]}&per_page=100'), 'workflow_runs')
            if r['head_branch'] == 'main' or r['head_branch'] in agent]
    reverted = {sha for _, sha in trust.main_reverts()}
    red = [{'id': r['id'], 'branch': r['head_branch'], 'cause': 'reverted' if r['head_sha'] in reverted else cause(r, runs, text, set(re.findall(r'\d{8,}', flaky)))}
           for r in runs if r['conclusion'] == 'failure']
    recent = ci_time.recent_main()
    sent_back = []
    for p in prs:
        if p['sent_back_at'] and p['sent_back_at'] >= since:
            n = p['number']
            said = re.search(rf'(?i)\b(no )?check for #{n}\b[^\n]*', text)
            sent_back.append({'number': n, 'check': said[0] if said else None})
    return {'on': trust.turned_on(), 'table': table, 'verdicts': {str(k): v[0] for k, v in verdicts.items()},
            'prs': [{'number': p['number'], 'cls': p['cls'], 'merged_at': p['merged_at']} for p in prs],
            'merges': merges, 'red': red, 'sent_back': sent_back,
            'time': {'latest': recent[0] if recent else None, 'ceiling': ci_time.ceiling(json.loads(ci_time.LIMITS.read_text())['cap'], recent)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--days', type=int, default=7)
    parser.add_argument('--bar', type=int, default=20)
    parser.add_argument('--record')
    parser.add_argument('--facts')
    args = parser.parse_args()
    facts = json.loads(Path(args.facts).read_text()) if args.facts else gather(args.days)
    if args.record:
        Path(args.record).write_text(json.dumps(facts, indent=1, default=list))
    found = rows(facts, args.bar)
    for name, holds, detail in found:
        print(f'{"ok  " if holds else "FAIL"}  {name:26} {detail}')
    print(f'rung 4: {"every row holds" if all(h for _, h, _ in found) else f"{sum(not h for _, h, _ in found)} of {len(found)} rows fail"}')
    return 0 if all(h for _, h, _ in found) else 1


if __name__ == '__main__':
    sys.exit(main())
