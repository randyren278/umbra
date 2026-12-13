"""The errand done by a real model as the agent: the local Qwen 4 through pi, with only a shell and the
`umbra` CLI of this worktree's build, on the fixture shop (50 ms per request).

    python3 bench/compile/agent_arm.py [--repeats N] [--arms browse,compiled] [--bulk] [--out DIR]

--bulk pads every page as a real shop's are (site.py, COMPILE_BULK): ~450 links, a 21K-character snapshot.

- browse: the agent is told what Umbra's browser commands are and does the errand in a tab.
- compiled: the same request, and the agent is told compiled programs exist (`umbra programs`,
  `umbra run`). The program was compiled beforehand from a scripted browser run, as a scheduled
  recording or an earlier agent would leave it.
- learn: the browse arm, recorded without the agent knowing (its current tab is under `compile start`).
  Afterwards Umbra compiles whatever the agent did, and the program is replayed in a fresh daemon
  with other values: does an agent's own messy session (stale refs, probes, detours) compile into a
  program that works?

Each run is graded from the site's own ledger. What the model cost comes from pi's events and the
model server's log (scripts/qwen/run.py does the same for the build tasks).
"""
import json, os, statistics, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / 'scripts/qwen'))
from lane import Lane, REPO  # noqa: E402
from errands import ERRANDS  # noqa: E402
import run as qwen  # noqa: E402

TASK = ("On the shop at {base}, file a price match claim for my order DY-1042 (the email on it is randy@example.com): "
        "https://other.example/aw sells the same product for 459.00. Finish the claim (agree to the terms and submit), "
        "then tell me the claim id and the refund.")
BROWSE = """You have a shell. `umbra` is a headless browser CLI, already signed in to the shop. The loop:
  umbra open URL                 # loads the page in the current tab
  umbra snapshot --interactive   # the page's headings and controls, each with a ref like e3
  umbra fill e3 "text"           # type into a field (ref or CSS selector)
  umbra click e5                 # click (ref, CSS selector, or text=Visible text)
  umbra check e7                 # tick a checkbox
  umbra wait --text "Saved"      # wait for something instead of sleeping
  umbra text                     # the page's text
Refs change after the page changes: snapshot again. Use only umbra for the web."""
COMPILED = BROWSE + """
This shop's errands may already be compiled into programs, which run the site's own requests without
loading pages: `umbra programs` lists them with their parameters, and
  umbra run SITE NAME --params '{"name": "value"}'            # a dry run: shows what it would send
  umbra run SITE NAME --params '{"name": "value"}' --commit   # does it
Prefer a program when one fits the task."""


def one(arm, lane, n):
    lane.reset()
    if arm == 'learn':
        lane.umbra('tab', 'new', 'learn')
        lane.umbra('tab', 'select', 'learn')
        lane.umbra('compile', 'start', 'shop', '--tab', 'learn')
    prompt = (COMPILED if arm == 'compiled' else BROWSE) + '\n\nTask: ' + TASK.format(base=lane.base)
    env_lines = '\n'.join(f'export {k}={v}' for k, v in {
        'UMBRA_PROFILE': lane.profile, 'UMBRA_AGENTS': lane.agents, 'UMBRA_IDLE': '60', 'UMBRA_NOTIFY': 'log',
        'UMBRA_UPDATES': 'off', 'UMBRA_WELCOME': '0', 'UMBRA_SITES': lane.env['UMBRA_SITES'],
        'PATH': f'{REPO}/build/Umbra.app/Contents/MacOS:$PATH'}.items())
    name = f'agent-{arm}-{n}'
    out = qwen.RUNS / f'{name}.jsonl'
    offset = qwen.SERVER_LOG.stat().st_size
    args = qwen.SANDBOX + [str(qwen.PI), '-p', '--model', 'local/qwen4', '--mode', 'json', '--no-extensions', '-e', str(Path(qwen.HERE) / 'guard.ts'),
            '--no-skills', '--no-mcp', '--no-prompt-templates', '--no-context-files', '--tools', 'bash',
            '--agent-dir', str(Path(qwen.HERE) / 'agent'), '--session-dir', str(qwen.RUNS / 'agent-sessions'), '--name', name]
    t = time.monotonic()
    timed_out = False
    try:
        with out.open('w') as o:
            subprocess.run(args + [prompt], cwd=REPO, stdin=subprocess.DEVNULL, stdout=o, stderr=subprocess.DEVNULL, timeout=900,
                           env={**os.environ, 'QWEN_LANE_ROOT': str(REPO), 'QWEN_LANE_ENV': env_lines})
    except subprocess.TimeoutExpired:
        timed_out = True
    wall = time.monotonic() - t
    events = [e for e in map(json.loads, filter(None, out.read_text().splitlines())) if e.get('type') != 'message_update']
    out.write_text(''.join(json.dumps(e) + '\n' for e in events))
    with qwen.SERVER_LOG.open('rb') as f:
        f.seek(offset)
        rows = qwen.server_metrics(f.read().decode(errors='replace'))
    commands = [e['args'].get('command', '') for e in events if e.get('type') == 'tool_execution_start']
    umbra_calls = sum(c.count('umbra ') for c in commands)
    ledger = lane.ledger()
    want = {'kind': 'e1', 'order_id': 7311, 'competitor_url': 'https://other.example/aw', 'competitor_price': 459.0}
    final = next((m for m in reversed([e['message'] for e in events if e.get('type') == 'message_end'])
                  if m.get('role') == 'assistant'), {})
    answer = ' '.join(c.get('text', '') for c in final.get('content', []) if c.get('type') == 'text')
    learned = learn(lane, n) if arm == 'learn' else None
    return {'arm': arm, 'n': n, 'success': ledger == [want], 'learned': learned, 'claims': len(ledger), 'wall_s': round(wall, 1), 'timed_out': timed_out,
            'umbra_calls': umbra_calls, 'shell_calls': len(commands), 'answer': answer[-400:], **qwen.summarize(events, rows)}


def learn(lane, n):
    """Compiles what the agent did in tab learn, then runs it in a fresh daemon with other values."""
    stop = lane.umbra('compile', 'stop', f'learned-{n}', '--tab', 'learn', '--json', ok=False)
    lane.umbra('tab', 'close', 'learn', ok=False)
    out = {'compiled': stop.returncode == 0, 'compile_error': stop.stderr.strip()[-400:] or None}
    if stop.returncode != 0:
        return out
    got = json.loads(stop.stdout)
    out['params'] = sorted(p['name'] for p in got['params'])
    out['steps'] = [f"{s['method']} {s['path']}" for s in got['steps']]
    out['replay_kept'] = 'no replay is kept' not in got.get('text', '')
    lane.umbra('stop')
    lane.reset()
    values = {'number': 'DY-1042', 'email': 'randy@example.com', 'url': 'https://elsewhere.example/aw', 'price': '449.00'}
    t = time.monotonic()
    r = lane.umbra('run', 'shop', f'learned-{n}', '--params', json.dumps({k: values[k] for k in out['params'] if k in values}),
                   '--commit', '--json', ok=False)
    out['run_s'] = round(time.monotonic() - t, 3)
    out['run_exit'] = r.returncode
    out['run_error'] = r.stderr.strip()[-400:] or None
    want = {'kind': 'e1', 'order_id': 7311, 'competitor_url': values['url'], 'competitor_price': 449.0}
    out['scored'] = lane.ledger() == [want]
    out['healed'] = r.returncode == 0 and json.loads(r.stdout).get('healed', False)
    pages = [e['path'] for e in lane.log() if e['nav'] and e['path'] != '/robots.txt']
    out['pages_loaded'] = pages
    return out


def main():
    a = sys.argv[1:]
    repeats = int(a[a.index('--repeats') + 1]) if '--repeats' in a else 3
    arms = (a[a.index('--arms') + 1] if '--arms' in a else 'browse,compiled').split(',')
    out = Path(a[a.index('--out') + 1]) if '--out' in a else REPO / 'docs/evaluation/compile'
    out.mkdir(parents=True, exist_ok=True)
    bulk = '--bulk' in a
    if bulk:
        os.environ['COMPILE_BULK'] = '1'
    results = []
    with Lane() as lane:
        lane.umbra('open', lane.base + '/login', '--tab', 'w')
        if 'compiled' in arms:
            lane.umbra('compile', 'start', 'shop', '--tab', 'w')
            ERRANDS['e1'](lambda *x: lane.umbra(*x, '--tab', 'w'), lane.base)
            lane.wait_ledger(1)
            lane.umbra('compile', 'stop', 'price-match', '--tab', 'w')  # the name a person would give it
        lane.umbra('tab', 'close', 'w')
        for n in range(repeats):
            for arm in arms:
                r = one(arm, lane, n)
                results.append(r)
                print(json.dumps({k: r[k] for k in ('arm', 'n', 'success', 'wall_s', 'turns', 'umbra_calls', 'model_s', 'learned')}), flush=True)
    name = 'agent_arm' + ('' if arms == ['browse', 'compiled'] else '_' + '_'.join(arms)) + ('_bulk' if bulk else '')
    (out / f'{name}.json').write_text(json.dumps(results, indent=1))
    for arm in arms:
        rs = [r for r in results if r['arm'] == arm]
        med = lambda k: statistics.median(r[k] for r in rs)
        print(f"{arm}: {sum(r['success'] for r in rs)}/{len(rs)} succeeded; median wall {med('wall_s')} s, turns {med('turns')}, "
              f"umbra calls {med('umbra_calls')}, output tokens {statistics.median(r['usage']['output'] for r in rs)}")


if __name__ == '__main__':
    main()
