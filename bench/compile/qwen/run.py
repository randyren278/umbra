#!/usr/bin/env python3
"""Runs one attempt of a build task on the local model (Qwen 4 through pi) and records what it cost.

    run.py task T1 briefs/T1.md [--resume SESSION] [--minutes 60] [--hide a,b]   one attempt; prints its id
                                    (--hide: worktree paths the sandbox won't let it read)
    run.py verdict ATTEMPT pass|fail "what the acceptance check said" [--fixed-by-orchestrator N]
    run.py report                                                    ledger -> metrics table (markdown)

Each attempt runs in this worktree behind guard.ts with its own throwaway Umbra profile, which is
stopped and deleted afterwards (AGENTS.md rule 1). Raw pi events go to runs/ (not committed); one
summary line per attempt goes to ledger.jsonl. The model server's own log is read from the byte offset
it had when the attempt started, so its TTFT and decode figures are exactly this attempt's requests.
"""
import hashlib, json, os, re, secrets, shutil, statistics, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RUNS = HERE / 'runs'
LEDGER = HERE / 'ledger.jsonl'
SERVER_LOG = Path.home() / '.pi/agent/flash-next/server.log'
SUPPORT = Path.home() / 'Library/Application Support/Umbra'
STORES = Path.home() / 'Library/WebKit/com.randyren.umbra/WebsiteDataStore'
DOWNLOADS = Path.home() / 'Downloads/Umbra'
PI = Path.home() / '.local/bin/pi'
SANDBOX = ['sandbox-exec', '-f', str(Path(__file__).resolve().parent / 'lane.sb')]


def ledger(record):
    with LEDGER.open('a') as f:
        f.write(json.dumps(record) + '\n')


def cleanup(profile, agents):
    """Stops the lane profile's daemon and deletes everything it made (AGENTS.md rule 1)."""
    for binary in (ROOT / 'build-dev/Umbra.app/Contents/MacOS/umbra', ROOT / 'build/Umbra.app/Contents/MacOS/umbra'):
        if binary.exists():
            subprocess.run([str(binary), 'stop'], env={**os.environ, 'UMBRA_PROFILE': profile}, capture_output=True, timeout=20)
    for path in SUPPORT.glob(f'*-{profile}.*'):
        path.unlink(missing_ok=True)
    h = hashlib.sha256(f'umbra profile {profile}'.encode()).hexdigest()[:32]
    shutil.rmtree(STORES / '-'.join((h[:8], h[8:12], h[12:16], h[16:20], h[20:])), ignore_errors=True)
    shutil.rmtree(DOWNLOADS / profile, ignore_errors=True)
    for plist in Path(agents).glob('*.plist'):
        label = plist.stem
        subprocess.run(['launchctl', 'bootout', f'gui/{os.getuid()}/{label}'], capture_output=True)
    shutil.rmtree(agents, ignore_errors=True)


def server_metrics(text):
    done = [m.groupdict() for m in re.finditer(
        r'Done · request (?P<n>\d+) · input (?P<input>[\d,]+) · cached (?P<cached>[\d,]+) · output (?P<output>[\d,]+).*?'
        r'TTFT (?P<ttft>[\d.]+)s · (?P<tps>[\d.]+) tok/s', text)]
    prefill = [m.groupdict() for m in re.finditer(r'TTFT of request (?P<n>\d+): (?P<ttft>[\d.]+) ms: own prefill (?P<prefill>[\d.]+)', text)]
    num = lambda s: int(s.replace(',', ''))
    rows = [{'input': num(d['input']), 'cached': num(d['cached']), 'output': num(d['output']), 'ttft_s': float(d['ttft']),
             'decode_tps': float(d['tps'])} for d in done]
    by_n = {p['n']: float(p['prefill']) for p in prefill}
    for d, row in zip(done, rows):
        ms = by_n.get(d['n'])
        fresh = row['input'] - row['cached']
        row['prefill_tps'] = round(fresh / (ms / 1000), 1) if ms and fresh > 0 else None
    return rows


def summarize(events, rows):
    tools, errors, blocked, model_ms, tool_ms = {}, 0, 0, 0, 0
    usage = {'input': 0, 'output': 0, 'cacheRead': 0, 'reasoning': 0}
    peak, turns, last_stop = 0, 0, None
    for e in events:
        if e.get('type') == 'turn_start':
            turns += 1
        if e.get('type') == 'tool_execution_end':
            tools[e['toolName']] = tools.get(e['toolName'], 0) + 1
            tool_ms += e.get('durationMs') or 0
            text = json.dumps(e.get('result'))
            if 'refused by the lane guard' in text:
                blocked += 1
            elif e.get('isError'):
                errors += 1
        if e.get('type') == 'message_end' and e['message'].get('role') == 'assistant':
            m = e['message']
            for k in usage:
                usage[k] += (m.get('usage') or {}).get(k) or 0
            u = m.get('usage') or {}
            peak = max(peak, (u.get('input') or 0) + (u.get('cacheRead') or 0) + (u.get('output') or 0))
            model_ms += m.get('durationMs') or 0
            last_stop = m.get('stopReason')
    tps = [r['decode_tps'] for r in rows if r['output'] >= 64]
    pre = [r['prefill_tps'] for r in rows if r['prefill_tps'] and r['input'] - r['cached'] >= 512]
    return {'turns': turns, 'tools': tools, 'tool_errors': errors, 'guard_blocks': blocked, 'usage': usage,
            'peak_context': peak, 'model_s': round(model_ms / 1000, 1), 'tool_s': round(tool_ms / 1000, 1),
            'stop': last_stop, 'requests': len(rows),
            'decode_tps_median': statistics.median(tps) if tps else None,
            'prefill_tps_median': statistics.median(pre) if pre else None,
            'ttft_s_median': statistics.median([r['ttft_s'] for r in rows]) if rows else None,
            'cache_hit': round(sum(r['cached'] for r in rows) / max(1, sum(r['input'] for r in rows)), 3)}


def blind(attempt, hide):
    """lane.sb plus read denials for the worktree paths in `hide`: a held-out task can't see the key."""
    rules = ' '.join(f'(regex #"{h[3:]}")' if h.startswith('re:') else '(literal "{0}") (subpath "{0}")'.format(ROOT / h) for h in hide)
    path = RUNS / f'{attempt}.sb'
    path.write_text((HERE / 'lane.sb').read_text() + f'\n;; held out from this task\n(deny file-read-data {rules})\n')
    return ['sandbox-exec', '-f', str(path)]


def task(name, brief, resume=None, minutes=60, hide=()):
    RUNS.mkdir(exist_ok=True)
    n = 1 + sum(1 for line in LEDGER.open() if json.loads(line).get('task') == name and 'attempt' in json.loads(line)) if LEDGER.exists() else 1
    attempt = f'{name}-a{n}'
    profile = f'qwen-{secrets.token_hex(3)}'
    agents = tempfile.mkdtemp(prefix='umbra-agents-')
    env_lines = '\n'.join(f'export {k}={v}' for k, v in {
        'UMBRA_PROFILE': profile, 'UMBRA_AGENTS': agents, 'UMBRA_IDLE': '60', 'UMBRA_CHECK': '1',
        'UMBRA_NOTIFY': 'log', 'UMBRA_UPDATES': 'off', 'UMBRA_WELCOME': '0',
        'PATH': f'{HERE / "bin"}:$PATH'}.items())  # the ps shim: the sandbox can't exec setuid /bin/ps
    message = Path(brief).read_text()
    session_dir = RUNS / ('sessions-' + attempt if hide else 'sessions')  # a blind task can't read the others' sessions
    args = (blind(attempt, hide) if hide else SANDBOX) + [str(PI), '-p', '--model', 'local/qwen4', '--mode', 'json', '--no-extensions', '-e', str(HERE / 'guard.ts'),
            '--no-skills', '--no-mcp', '--no-prompt-templates', '--agent-dir', str(HERE / 'agent'), '--session-dir', str(session_dir), '--name', attempt]
    if resume:
        args += ['--session', resume]
    offset = SERVER_LOG.stat().st_size if SERVER_LOG.exists() else 0
    out, err = RUNS / f'{attempt}.jsonl', RUNS / f'{attempt}.err'
    started = time.time()
    timed_out = False
    try:
        with out.open('w') as o, err.open('w') as e:
            subprocess.run(args + [message], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=o, stderr=e, timeout=minutes * 60,
                           env={**os.environ, 'QWEN_LANE_ROOT': str(ROOT), 'QWEN_LANE_ENV': env_lines})
    except subprocess.TimeoutExpired:
        timed_out = True
    wall = time.time() - started
    cleanup(profile, agents)
    events, updates = [], 0
    for line in out.read_text().splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get('type') == 'message_update':  # each repeats the whole message so far: megabytes a minute
            updates += 1
            continue
        events.append(event)
    out.write_text(''.join(json.dumps(e) + '\n' for e in events))
    session = next((e.get('id') for e in events if e.get('type') == 'session'), None)
    text = ''
    if SERVER_LOG.exists():
        with SERVER_LOG.open('rb') as f:
            f.seek(offset)
            text = f.read().decode(errors='replace')
    rows = server_metrics(text)
    (RUNS / f'{attempt}.server.json').write_text(json.dumps(rows))
    diff = subprocess.run(['git', 'diff', '--shortstat'], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    untracked = subprocess.run(['git', 'ls-files', '--others', '--exclude-standard'], cwd=ROOT, capture_output=True, text=True).stdout.split()
    record = {'attempt': attempt, 'task': name, 'brief': str(brief), 'resumed': bool(resume), 'session': session,
              'started': round(started), 'wall_s': round(wall, 1), 'timed_out': timed_out,
              'diff': diff, 'untracked': untracked, 'stream_updates': updates, **summarize(events, rows)}
    ledger(record)
    print(json.dumps(record, indent=1))


def verdict(attempt, result, note, fixed=0):
    ledger({'verdict': attempt, 'task': attempt.rsplit('-a', 1)[0], 'pass': result == 'pass', 'note': note,
            'orchestrator_lines': fixed, 't': round(time.time())})


def report():
    rows = [json.loads(line) for line in LEDGER.open()]
    verdicts = {r['verdict']: r for r in rows if 'verdict' in r}
    print('| Attempt | Wall | Turns | Tool calls | Errors | Blocks | Out tok | Peak ctx | Decode tok/s | Prefill tok/s | Cache | Verdict |')
    print('|---|---|---|---|---|---|---|---|---|---|---|---|')
    for r in rows:
        if 'attempt' not in r:
            continue
        v = verdicts.get(r['attempt'])
        print(f"| {r['attempt']} | {r['wall_s'] / 60:.1f} min | {r['turns']} | {sum(r['tools'].values())} | {r['tool_errors']} | "
              f"{r['guard_blocks']} | {r['usage']['output']:,} | {r['peak_context']:,} | {r['decode_tps_median'] or '-'} | "
              f"{r['prefill_tps_median'] or '-'} | {r['cache_hit']:.0%} | {('pass' if v['pass'] else 'fail') if v else '-'} |")


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[0] == 'task':
        resume = a[a.index('--resume') + 1] if '--resume' in a else None
        minutes = int(a[a.index('--minutes') + 1]) if '--minutes' in a else 60
        hide = a[a.index('--hide') + 1].split(',') if '--hide' in a else ()
        task(a[1], a[2], resume, minutes, hide)
    elif a[0] == 'verdict':
        fixed = int(a[a.index('--fixed-by-orchestrator') + 1]) if '--fixed-by-orchestrator' in a else 0
        verdict(a[1], a[2], a[3], fixed)
    elif a[0] == 'report':
        report()
