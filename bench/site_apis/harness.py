"""Start campus.py first (python3 campus.py &). Fresh Claude Code and Codex sessions answer one cross-page question through Umbra MCP, on a profile
that has only signed in (browse) or one that explored and synced the site beforehand (synced).
Counts each session's tool calls and grades the answer. Throwaway profiles only, removed afterward.
    python3 harness.py CLIENT CONDITION RUN      one session: result-CLIENT-CONDITION-RUN.json
    python3 harness.py summary                   every result as summary.json: Umbra calls (a client's own
                                                 shell commands and tool search left out), page loads, time"""
import glob, hashlib, json, os, random, shutil, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).parent
BIN = os.environ.get('UMBRA', str(HERE.parents[1] / 'build/Umbra.app/Contents/MacOS/umbra'))
if sys.argv[1:] == ['summary']:
    rows = []
    for path in sorted(HERE.glob('result-*-*-*.json')):
        d = json.loads(path.read_text())
        calls = [t for t in d['tools'] if not t.startswith('/bin') and t != 'ToolSearch']
        rows.append({'client': d['client'], 'condition': d['condition'], 'run': int(d['run']), 'umbra_calls': len(calls),
                     'page_loads': sum(t.split('__')[-1] == 'open' for t in calls), 'seconds': d['seconds'], 'correct': d['correct']})
    (HERE / 'summary.json').write_text(json.dumps(rows, indent=1) + '\n')
    raise SystemExit(0)
client, condition, run = sys.argv[1], sys.argv[2], sys.argv[3]
info = json.load(open(HERE / 'campus.json'))
url = info['url']
name = f'eval-{condition}-{client}-{random.randint(10000, 99999)}'
agents = tempfile.mkdtemp()
env = dict(os.environ, UMBRA_PROFILE=name, UMBRA_IDLE='180', UMBRA_AGENTS=agents, UMBRA_UPDATES='off')

def umbra(*args):
    r = subprocess.run([BIN, *args], env=env, capture_output=True, text=True, timeout=600)
    if r.returncode: raise SystemExit(f'umbra {args} exited {r.returncode}: {r.stderr[-400:]}')
    return r.stdout

def cleanup():
    subprocess.run([BIN, 'stop'], env=env, capture_output=True)
    h = hashlib.sha256(f'umbra profile {name}'.encode()).hexdigest().upper()[:32]
    uuid = f'{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}'.lower()
    for p in [Path.home() / f'Library/WebKit/com.randyren.umbra/WebsiteDataStore/{uuid}', Path.home() / f'Downloads/Umbra/{name}']:
        shutil.rmtree(p, ignore_errors=True)
    for p in glob.glob(str(Path.home() / f'Library/Application Support/Umbra/*-{name}.*')):
        os.remove(p)
    shutil.rmtree(agents, ignore_errors=True)

prep = []
try:
    umbra('open', f'{url}/login', '--tab', 'setup')
    if condition == 'synced':
        t = time.monotonic()
        umbra('open', f'{url}/dashboard', '--tab', 'setup', '--until', "document.querySelector('#c a')")
        prep.append(umbra('explore', 'campus', '--tab', 'setup').strip())
        prep.append(umbra('sync', 'campus').strip())
        prep.append(umbra('sync', 'campus', 'courses_assignments', '--each', 'select id as course_id from campus_courses').strip())
        prep.append(f'prep took {time.monotonic() - t:.1f}s')
    umbra('tab', 'close', 'setup')
    prompt = (f"Using the Umbra browser tools, answer: which assignments on my Campus course site ({url}/dashboard, I'm already "
              "signed in) are due within the next 7 days, counting today? List course name, assignment and due date for each.")
    server = {'command': BIN, 'args': ['mcp'], 'env': {'UMBRA_PROFILE': name, 'UMBRA_IDLE': '180', 'UMBRA_AGENTS': agents, 'UMBRA_UPDATES': 'off'}}
    t = time.monotonic()
    if client == 'claude':
        cfg = Path(agents) / 'mcp.json'
        cfg.write_text(json.dumps({'mcpServers': {'umbra': server}}))
        r = subprocess.run(['claude', '-p', prompt, '--mcp-config', str(cfg), '--strict-mcp-config', '--output-format', 'stream-json', '--verbose',
                            '--disallowedTools', 'Bash', 'Edit', 'Write', 'Read', 'Grep', 'Glob', 'WebFetch', 'WebSearch', 'Agent', 'NotebookEdit', 'Skill'],
                           env=env, capture_output=True, text=True, timeout=900, cwd=agents, stdin=subprocess.DEVNULL)
        events = [json.loads(l) for l in r.stdout.splitlines() if l.startswith('{')]
        calls = [c['name'] for e in events if e.get('type') == 'assistant' for c in e['message']['content'] if c.get('type') == 'tool_use']
        answer = next((e.get('result', '') for e in events if e.get('type') == 'result'), r.stderr[-500:])
    else:
        e = lambda k, v: ['-c', f'mcp_servers.umbra.{k}={json.dumps(v)}']
        cmd = ['codex', 'exec', '--ephemeral', '--json', '--skip-git-repo-check', '--dangerously-bypass-approvals-and-sandbox', '-c', 'notify=[]', '-c', 'mcp_servers.node_repl.enabled=false', *e('command', BIN), *e('args', ['mcp'])]
        for k, v in server['env'].items(): cmd += e(f'env.{k}', v)
        cmd += ['--disable', 'browser_use', '--disable', 'computer_use', '-c', 'web_search="disabled"', prompt]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=900, cwd=agents, stdin=subprocess.DEVNULL)
        events = [json.loads(l) for l in r.stdout.splitlines() if l.startswith('{')]
        items = [ev['item'] for ev in events if ev.get('type') == 'item.completed' and 'item' in ev]
        calls = [i.get('tool') or i.get('command') or i.get('type') for i in items if i.get('type') in ('mcp_tool_call', 'command_execution', 'web_search')]
        answer = next((i.get('text', '') for i in reversed(items) if i.get('type') == 'agent_message'), r.stderr[-500:])
    seconds = time.monotonic() - t
    want = [a for _, a in info['expected']]
    found = [a for a in want if a.lower() in answer.lower()]
    result = {'client': client, 'condition': condition, 'run': run, 'calls': len(calls), 'tools': calls, 'seconds': round(seconds, 1),
              'correct': len(found) == len(want), 'found': found, 'answer': answer[-1500:], 'prep': prep}
    (HERE / f'result-{client}-{condition}-{run}.json').write_text(json.dumps(result, indent=1))
    print(json.dumps({k: result[k] for k in ('client', 'condition', 'run', 'calls', 'seconds', 'correct')}))
finally:
    cleanup()
