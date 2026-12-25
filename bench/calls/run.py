"""How many model calls, and how long, an errand takes a real agent: headless Claude Code with a shell that
may only run `umbra`, before (an older build and its skill) and after (this tree's).

    python3 bench/calls/run.py --before APP SKILL [--repeats 5] [--tasks lookup,branch] [--dev] [--model M] [--out FILE]

APP is the older build and SKILL the instructions it shipped. Each run gets its own daemon, throwaway profile and shop on
127.0.0.1; arms alternate, three runs at a time. A run is right only if the shop's ledger and the answer both are.
"""
import concurrent.futures, json, os, random, statistics, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(HERE), str(REPO / 'bench/compile')]
import lane as lanes
from tasks import DEV, FRESH, TASKS

NOTE = '\n\nThe person\'s request follows. The shop is {base} and they are signed in there. `umbra` is on your PATH; it is the only command you may run, and shell loops and pipes are refused.'


def body(skill):
    return Path(skill).read_text().split('---', 2)[2]


def errand(arm, app, skill, name, n, model):
    ask, right = {**DEV, **TASKS, **FRESH}[name]
    lanes.UMBRA = str(Path(app) / 'Contents/MacOS/umbra')  # both arms' stop and setup use the arm's own build
    with Arm(app) as lane:
        if name == 'repeat':  # someone did this errand before, with other values, while Umbra recorded it
            lane.umbra('open', lane.base + '/match', '--tab', 'w')
            lane.umbra('compile', 'start', 'shop', '--tab', 'w')
            for target, value in (('[name=order]', '5002'), ('[name=url]', 'https://else.example/x'), ('[name=price]', '9.50')):
                lane.umbra('fill', target, value, '--tab', 'w')
            lane.umbra('click', 'text=Check claim', '--tab', 'w')
            lane.umbra('check', '[name=agree]', '--tab', 'w')
            lane.umbra('click', 'text=File claim', '--tab', 'w')
            lane.umbra('compile', 'stop', 'price-match', '--tab', 'w')
            lane.umbra('tab', 'close', 'w')
            lane.reset()
        env = {**lane.env, 'PATH': f'{Path(app) / "Contents/MacOS"}:/usr/bin:/bin:{os.environ["PATH"]}'}
        t = time.monotonic()
        with tempfile.TemporaryDirectory(prefix='umbra-calls-') as cwd:
            try:
                got = subprocess.run(['claude', '-p', ask, '--model', model, '--output-format', 'stream-json', '--verbose', '--setting-sources', '',
                                      '--strict-mcp-config', '--disable-slash-commands', '--no-session-persistence', '--tools', 'Bash',
                                      '--allowedTools', 'Bash(umbra:*)', '--max-budget-usd', '1',
                                      '--append-system-prompt', body(skill) + NOTE.format(base=lane.base)],
                                     cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300).stdout
            except subprocess.TimeoutExpired as late:
                got = (late.stdout or b'').decode()
        wall = time.monotonic() - t
        events = [json.loads(l) for l in got.splitlines() if l.startswith('{')]
        end = next((e for e in events if e.get('type') == 'result'), {})
        said = [e['message'] for e in events if e.get('type') == 'assistant']
        commands = [b['input'].get('command', '') for m in said for b in m['content'] if b['type'] == 'tool_use']
        refused = len(end.get('permission_denials') or [])
        usage = end.get('usage') or {}
        answer, ledger = end.get('result') or '', lane.ledger()
        return {'arm': arm, 'task': name, 'n': n, 'right': bool(right(answer, ledger)), 'model_calls': len({m['id'] for m in said}), 'wall_s': round(wall, 1),
                'model_s': round(end.get('duration_api_ms', 0) / 1000, 1), 'tool_calls': len(commands), 'refused': refused,
                'tokens_in': sum(usage.get(k, 0) for k in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')),
                'tokens_out': usage.get('output_tokens', 0), 'cost_usd': round(end.get('total_cost_usd', 0), 4),
                'commands': [c.replace(lane.base, 'BASE') for c in commands], 'answer': answer[-500:].replace(lane.base, 'BASE'), 'ledger': ledger}


class Arm(lanes.Lane):
    """A Lane on the bench's shop, whose commands run the arm's own build."""

    def __init__(self, app):
        super().__init__(site=HERE / 'shop.py')
        self.binary = str(Path(app) / 'Contents/MacOS/umbra')
        self.env['UMBRA_UNSEEN'] = '1'

    def umbra(self, *args, ok=True, timeout=60):
        r = subprocess.run([self.binary, *args], env=self.env, capture_output=True, text=True, timeout=timeout)
        if ok and r.returncode != 0:
            raise lanes.Failed(f'umbra {" ".join(args)} exited {r.returncode}: {r.stderr.strip()[-600:]}')
        return r


def summary(rows):
    keys = ('model_calls', 'wall_s', 'model_s', 'tokens_in', 'tokens_out', 'cost_usd')
    out = {}
    for arm in ('before', 'after'):
        mine = [r for r in rows if r['arm'] == arm]
        names = sorted({r['task'] for r in mine})
        # Each errand counts once, by its median, so a long one doesn't decide the total by its spread.
        out[arm] = {'right': f"{sum(r['right'] for r in mine)}/{len(mine)}",
                    **{k: round(statistics.mean(statistics.median(r[k] for r in mine if r['task'] == t) for t in names), 4) for k in keys}} if mine else {}
    return out


def main():
    a = sys.argv[1:]
    value = lambda flag, default: a[a.index(flag) + 1] if flag in a else default
    i = a.index('--before')
    arms = {'before': (a[i + 1], a[i + 2]), 'after': (REPO / 'build/Umbra.app', REPO / 'skill/SKILL.md')}
    pool = DEV if '--dev' in a else {**TASKS, **FRESH}
    names = value('--tasks', ','.join(pool)).split(',')
    model, repeats = value('--model', 'claude-sonnet-5-6'), int(value('--repeats', '5'))
    jobs = [(arm, *arms[arm], t, n, model) for n in range(repeats) for t in names for arm in value('--arms', 'before,after').split(',')]
    random.Random(7).shuffle(jobs)
    rows = []
    with concurrent.futures.ProcessPoolExecutor(3) as runs:  # processes: lane.py keeps the build's path in a global
        for done in concurrent.futures.as_completed([runs.submit(errand, *j) for j in jobs]):
            r = done.result()
            rows.append(r)
            print(f"{r['arm']:6} {r['task']:12} {'right' if r['right'] else 'WRONG'} calls {r['model_calls']:2} wall {r['wall_s']:5} refused {r['refused']}", flush=True)
    rows.sort(key=lambda r: (r['task'], r['arm'], r['n']))
    result = {'model': model, 'repeats': repeats, 'summary': summary(rows), 'fresh': summary([r for r in rows if r['task'] in FRESH]), 'runs': rows}
    Path(value('--out', '/dev/null')).write_text(json.dumps(result, indent=1) + '\n')
    print(json.dumps(result['summary'], indent=1))


if __name__ == '__main__':
    main()
