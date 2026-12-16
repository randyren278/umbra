#!/usr/bin/env python3
"""One attempt of a build task by the local model (Qwen 4 through pi), fenced to the files it owns.

    scripts/qwen/run.py task NAME BRIEF [--write a,b/,c/*.py] [--minutes 10] [--hide a,b,re:X] [--resume SESSION]
    scripts/qwen/run.py verdict ATTEMPT pass|fail "what the check said" [--fixed-by-orchestrator N]
    scripts/qwen/run.py report

Run it from the lane's own worktree (scripts/lane.sh NAME COMMIT --owns PATHS): it fences the checkout it
lives in, and refuses one with no owned paths. --write narrows the lane's paths for this task. Ledger and
raw events go to $QWEN_STATE (default ~/.umbra-qwen).
"""
import hashlib, json, os, re, secrets, shutil, statistics, subprocess, sys, tempfile, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STATE = Path(os.environ.get('QWEN_STATE') or Path.home() / '.umbra-qwen')
RUNS = STATE / 'runs'
LEDGER = STATE / 'ledger.jsonl'
SERVER_LOG = Path.home() / '.pi/agent/flash-next/server.log'
SUPPORT = Path.home() / 'Library/Application Support/Umbra'
STORES = Path.home() / 'Library/WebKit/com.randyren.umbra/WebsiteDataStore'
DOWNLOADS = Path.home() / 'Downloads/Umbra'
PI = Path.home() / '.local/bin/pi'
SANDBOX = ['sandbox-exec', '-f', str(HERE / 'lane.sb')]
# A thinking model that stops thinking loops on tool calls; a fresh, narrower session restores it.
QUIET_TURNS, QUIET_TOKENS, REPEATS = 10, 16, 8
SILENT_S = 600  # a model streams tokens every second; ten minutes of nothing is a hung server


def ledger(record):
    STATE.mkdir(parents=True, exist_ok=True)
    with LEDGER.open('a') as f:
        f.write(json.dumps(record) + '\n')


def cleanup(profile, agents):
    for binary in (ROOT / 'build-dev/Umbra.app/Contents/MacOS/umbra', ROOT / 'build/Umbra.app/Contents/MacOS/umbra'):
        if binary.exists():
            subprocess.run([str(binary), 'stop'], env={**os.environ, 'UMBRA_PROFILE': profile}, capture_output=True, timeout=20)
    for path in SUPPORT.glob(f'*-{profile}.*'):
        path.unlink(missing_ok=True)
    h = hashlib.sha256(f'umbra profile {profile}'.encode()).hexdigest()[:32]
    shutil.rmtree(STORES / '-'.join((h[:8], h[8:12], h[12:16], h[16:20], h[20:])), ignore_errors=True)
    shutil.rmtree(DOWNLOADS / profile, ignore_errors=True)
    for plist in Path(agents).glob('*.plist'):
        subprocess.run(['launchctl', 'bootout', f'gui/{os.getuid()}/{plist.stem}'], capture_output=True)
    shutil.rmtree(agents, ignore_errors=True)


def owns():
    path = subprocess.run(['git', 'rev-parse', '--git-path', 'umbra-owns'], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    path = ROOT / path if path else None
    return [l for l in path.read_text().split('\n') if l] if path and path.exists() else []


def pattern(p):
    """A --write entry as a regex over absolute paths: dir/ is its subtree, * one segment, ** any."""
    out = re.sub(r'[.+?()\[\]{}|^$\\]', lambda m: '\\' + m.group(0), str(ROOT / p.rstrip('/')))
    out = out.replace('**', '\0').replace('*', '[^/]*').replace('\0', '.*')
    return f'^{out}(/.*)?$' if p.endswith('/') else f'^{out}$'


def owned(entry, lane):
    return any(entry == o or (o.endswith('/') and entry.startswith(o)) or re.match(pattern(o), str(ROOT / entry.rstrip('/'))) for o in lane)


def fence(attempt, write, hide):
    """lane.sb, plus: nothing under the checkouts is writable but the task's paths and build output; hidden paths unreadable."""
    trees = re.findall(r'^worktree (.+)$', subprocess.run(['git', 'worktree', 'list', '--porcelain'], cwd=ROOT, capture_output=True, text=True).stdout, re.M)
    build = ' '.join(f'(subpath "{ROOT / d}")' for d in ('build', 'build-dev', '.tmp')) + f' (regex #"^{ROOT}/(.+/)?__pycache__(/.*)?$") (literal "{ROOT}/tests/.times")'
    parents = {str(ROOT.joinpath(*Path(w.split('*')[0]).parts[:i])) for w in write for i in range(1, len(Path(w.split('*')[0]).parts))}
    rules = [(HERE / 'lane.sb').read_text(),
             '(deny file-write* ' + ' '.join(f'(subpath "{t}")' for t in trees) + ')',
             f'(allow file-write* {build} ' + ' '.join(f'(regex #"{pattern(p)}")' for p in write) + ' '.join(f' (literal "{d}")' for d in sorted(parents)) + ')',
             f'(deny file-write* (literal "{LEDGER}"))']
    if hide:
        rules.append('(deny file-read-data ' + ' '.join(f'(regex #"{h[3:]}")' if h.startswith('re:') else '(literal "{0}") (subpath "{0}")'.format(ROOT / h) for h in hide) + ')')
    path = RUNS / f'{attempt}.sb'
    path.write_text('\n'.join(rules) + '\n')
    return ['sandbox-exec', '-f', str(path)]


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
    tools, errors, blocked, denied, model_ms, tool_ms = {}, 0, 0, 0, 0, 0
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
            if 'Operation not permitted' in text:
                denied += 1
        if e.get('type') == 'message_end' and e['message'].get('role') == 'assistant':
            u = e['message'].get('usage') or {}
            for k in usage:
                usage[k] += u.get(k) or 0
            peak = max(peak, (u.get('input') or 0) + (u.get('cacheRead') or 0) + (u.get('output') or 0))
            model_ms += e['message'].get('durationMs') or 0
            last_stop = e['message'].get('stopReason')
    tps = [r['decode_tps'] for r in rows if r['output'] >= 64]
    pre = [r['prefill_tps'] for r in rows if r['prefill_tps'] and r['input'] - r['cached'] >= 512]
    return {'turns': turns, 'tools': tools, 'tool_errors': errors, 'guard_blocks': blocked, 'sandbox_denials': denied, 'usage': usage,
            'peak_context': peak, 'model_s': round(model_ms / 1000, 1), 'tool_s': round(tool_ms / 1000, 1),
            'stop': last_stop, 'requests': len(rows),
            'decode_tps_median': statistics.median(tps) if tps else None,
            'prefill_tps_median': statistics.median(pre) if pre else None,
            'ttft_s_median': statistics.median([r['ttft_s'] for r in rows]) if rows else None,
            'cache_hit': round(sum(r['cached'] for r in rows) / max(1, sum(r['input'] for r in rows)), 3)}


def watch(proc, out, minutes, started):
    """Copies pi's events to out and kills the attempt when it collapses; returns (events, updates, why)."""
    events, updates, quiet, calls, edited, why = [], 0, 0, {}, False, None
    heard = time.time()

    def clock():
        while proc.poll() is None:
            spent = time.time() - started
            if spent > 2 * minutes * 60:
                stop('over twice its budget')
            elif not edited and spent > max(minutes, 10) * 60:
                stop('no edit within its budget')
            elif time.time() - heard > SILENT_S:
                stop(f'no output for {SILENT_S} s')
            time.sleep(5)

    def stop(reason):
        nonlocal why
        if why is None:
            why = reason
            proc.kill()

    threading.Thread(target=clock, daemon=True).start()
    with out.open('w') as o:
        for line in proc.stdout:
            heard = time.time()
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get('type') == 'message_update':  # each repeats the whole message so far: megabytes a minute
                updates += 1
                continue
            events.append(e)
            o.write(json.dumps(e) + '\n')
            if e.get('type') == 'message_end' and e['message'].get('role') == 'assistant':
                quiet = quiet + 1 if ((e['message'].get('usage') or {}).get('reasoning') or 0) < QUIET_TOKENS else 0
                if quiet >= QUIET_TURNS:
                    stop(f'reasoning under {QUIET_TOKENS} tokens for {QUIET_TURNS} turns')
            if e.get('type') == 'tool_execution_start':
                edited = edited or e['toolName'] in ('write', 'edit')
                key = e['toolName'] + json.dumps(e.get('args'), sort_keys=True)
                calls[key] = calls.get(key, 0) + 1
                if calls[key] > REPEATS:
                    stop(f'the same {e["toolName"]} call {calls[key]} times')
    proc.wait()
    return events, updates, why


def task(name, brief, write, minutes, hide, resume):
    lane = owns()
    if not lane:
        sys.exit(f'run.py: {ROOT} owns no paths; make the lane with scripts/lane.sh NAME COMMIT --owns PATHS')
    write = write or lane
    outside = [w for w in write if not owned(w, lane)]
    if outside:
        sys.exit(f'run.py: --write {outside} is outside what the lane owns ({lane})')
    rows = [json.loads(l) for l in LEDGER.open()] if LEDGER.exists() else []
    if resume and any(r.get('session') == resume and r.get('killed') for r in rows):
        sys.exit('run.py: that session was killed; start a fresh one with a narrower brief')
    RUNS.mkdir(parents=True, exist_ok=True)
    attempt = f'{name}-a{1 + sum(1 for r in rows if r.get("task") == name and "attempt" in r)}'
    profile = f'qwen-{secrets.token_hex(3)}'
    agents = tempfile.mkdtemp(prefix='umbra-agents-')
    scratch = ROOT / '.tmp'  # the model's scratch: lane.sb denies /tmp, so TMPDIR points inside the worktree
    scratch.mkdir(exist_ok=True)
    exclude = Path(subprocess.run(['git', 'rev-parse', '--git-path', 'info/exclude'], cwd=ROOT, capture_output=True, text=True).stdout.strip())
    if not exclude.is_absolute():
        exclude = ROOT / exclude
    if '/.tmp/' not in (exclude.read_text().splitlines() if exclude.exists() else []):
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open('a') as f:
            f.write('/.tmp/\n')
    env_lines = '\n'.join(f'export {k}={v}' for k, v in {
        'UMBRA_PROFILE': profile, 'UMBRA_AGENTS': agents, 'UMBRA_IDLE': '60', 'UMBRA_CHECK': '1',
        'TMPDIR': scratch, 'TMP': scratch, 'TEMP': scratch, 'UMBRA_NOTIFY': 'log', 'UMBRA_UPDATES': 'off', 'UMBRA_WELCOME': '0', 'PYTHONDONTWRITEBYTECODE': '1',
        'PATH': f'{HERE / "bin"}:$PATH'}.items())  # the ps shim: the sandbox can't exec setuid /bin/ps
    agent = RUNS / f'{attempt}.agent'  # pi writes locks and trust into its agent dir, which the fence keeps read-only
    shutil.copytree(HERE / 'agent', agent)
    session_dir = RUNS / ('sessions-' + name if hide else 'sessions')  # a blind task can't read the others' sessions
    args = fence(attempt, write, hide) + [str(PI), '-p', '--model', 'local/qwen4', '--mode', 'json', '--no-extensions', '-e', str(HERE / 'guard.ts'),
                                          '--no-skills', '--no-mcp', '--no-prompt-templates', '--agent-dir', str(agent),
                                          '--session-dir', str(session_dir), '--name', attempt]
    if resume:
        args += ['--session', resume]
    offset = SERVER_LOG.stat().st_size if SERVER_LOG.exists() else 0
    started = time.time()
    with (RUNS / f'{attempt}.err').open('w') as err:
        proc = subprocess.Popen(args + [Path(brief).read_text()], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err, text=True,
                                env={**os.environ, 'TMPDIR': str(scratch), 'TMP': str(scratch), 'TEMP': str(scratch), 'QWEN_LANE_ROOT': str(ROOT), 'QWEN_LANE_ENV': env_lines, 'QWEN_LANE_WRITE': '\n'.join(pattern(p) for p in write)})
        events, updates, killed = watch(proc, RUNS / f'{attempt}.jsonl', minutes, started)
    wall = time.time() - started
    cleanup(profile, agents)
    text = ''
    if SERVER_LOG.exists():
        with SERVER_LOG.open('rb') as f:
            f.seek(offset)
            text = f.read().decode(errors='replace')
    metrics = server_metrics(text)
    (RUNS / f'{attempt}.server.json').write_text(json.dumps(metrics))
    changed = [l[3:] for l in subprocess.run(['git', 'status', '--porcelain', '--untracked-files=all'], cwd=ROOT, capture_output=True, text=True).stdout.split('\n') if l]
    outside = [p for p in changed if not any(re.match(pattern(w), str(ROOT / p.split(' -> ')[-1])) for w in write)]
    record = {'attempt': attempt, 'task': name, 'brief': str(brief), 'root': str(ROOT), 'head': subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip(),
              'write': write, 'hide': list(hide), 'resumed': bool(resume), 'session': next((e.get('id') for e in events if e.get('type') == 'session'), None),
              'started': round(started), 'wall_s': round(wall, 1), 'budget_min': minutes, 'killed': killed,
              'changed': changed, 'outside_write': outside, 'stream_updates': updates, **summarize(events, metrics)}
    ledger(record)
    print(json.dumps(record, indent=1))


def verdict(attempt, result, note, fixed=0):
    ledger({'verdict': attempt, 'task': attempt.rsplit('-a', 1)[0], 'pass': result == 'pass', 'note': note,
            'orchestrator_lines': fixed, 't': round(time.time())})


if __name__ == '__main__':
    a = sys.argv[1:]
    opt = lambda flag, default=None: a[a.index(flag) + 1] if flag in a else default
    if a[0] == 'task':
        task(a[1], a[2], [p for p in opt('--write', '').split(',') if p], int(opt('--minutes', 10)),
             [p for p in opt('--hide', '').split(',') if p], opt('--resume'))
    elif a[0] == 'verdict':
        verdict(a[1], a[2], a[3], int(opt('--fixed-by-orchestrator', 0)))
    elif a[0] == 'report':
        import runpy
        runpy.run_path(str(HERE / 'report.py'), run_name='__main__')
