#!/usr/bin/env python3
"""The steps a recipe doesn't cover, made cheaper: a read in a new tab, the tokens of looking again
after an action, and the first command a shell sends to a daemon that is already running.

    python3 bench/cheaper_steps.py [--runs 20] [--warmup 2] [--umbra PATH] [--write]

new-tab read   open a new tab (default and --nonvisual) on a Northwind page, read its text, close it
look again     the Northwind settings flow; after each action, a full interactive snapshot against
               `observe --interactive --since last` (only what changed)
first command  `umbra tabs` through the CLI while the daemon is running (the at-login case)
Uses a throwaway UMBRA_PROFILE with UMBRA_IDLE=60 and deletes it afterwards. --write saves
docs/evaluation/muscle-memory/cheaper-steps.json.
"""
import argparse
import datetime
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH))
from bench import Umbra, machine, start_site  # noqa: E402
from muscle_memory import LINE, TOKENIZER, percentile, tokens  # noqa: E402

OUT = BENCH.parent / 'docs/evaluation/muscle-memory/cheaper-steps.json'


def summary(values):
    return {'p50': round(statistics.median(values), 1), 'p95': round(percentile(values, 95), 1), 'n': len(values)}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--runs', type=int, default=20)
    parser.add_argument('--warmup', type=int, default=2)
    parser.add_argument('--umbra', default=str(BENCH.parent / 'build/Umbra.app/Contents/MacOS/umbra'))
    parser.add_argument('--write', action='store_true')
    options = parser.parse_args()
    site, base = start_site()
    umbra = Umbra(options.umbra, base)
    out = {'date': datetime.date.today().isoformat(), 'machine': machine(), 'umbra': umbra.version, 'tokenizer': TOKENIZER}
    try:
        umbra.cli('open', url=base + '/login')
        umbra.call('open', url=base + '/__login?next=/app/settings')  # signed in, for the settings flow
        for mode in ('default', 'nonvisual'):
            times = []
            for i in range(options.warmup + options.runs):
                tab = f'r{i}'
                t = time.perf_counter()
                umbra.call('open', url=base + '/app', tab=tab, **({'nonvisual': True} if mode == 'nonvisual' else {}))
                text = umbra.call('text', tab=tab)['text']
                ms = (time.perf_counter() - t) * 1000
                umbra.call('tab', action='close', name=tab)
                assert 'Operations at a glance' in text, text[:200]
                if i >= options.warmup:
                    times.append(ms)
                time.sleep(0.6)  # as between an agent's turns: the next spare is ready
            out[f'newTabRead/{mode}'] = summary(times)
            print(f"new-tab read {mode:9} p50 {out[f'newTabRead/{mode}']['p50']:6.1f} p95 {out[f'newTabRead/{mode}']['p95']:6.1f} ms")
        full, delta = [], []
        for i in range(options.warmup + options.runs):
            umbra.call('open', url=base + '/app/settings', tab='main')
            umbra.call('observe', interactive=True, since='last', tab='main')
            els = [m.groups() for m in map(LINE.match, umbra.call('snapshot', interactive=True)['text'].splitlines()) if m]
            name = next(e[2] for e in els if e[1] == 'Display name')
            steps = [('fill', {'target': name, 'value': f'Jordan {i}'}), ('click', {'target': 'text=Teal'}), ('click', {'target': 'text=Save changes'})]
            for command, args in steps:
                umbra.call(command, **args)
                umbra.call('wait', text='Settings saved.', timeout=5) if args['target'] == 'text=Save changes' else None
                f = tokens(umbra.call('snapshot', interactive=True)['text'])
                d = tokens(umbra.call('observe', interactive=True, since='last', tab='main')['text'])
                if i >= options.warmup:
                    full.append(f)
                    delta.append(d)
        out['lookAgain'] = {'full': summary(full), 'delta': summary(delta), 'ratio': round(sum(full) / max(1, sum(delta)), 2)}
        print(f"look again: full p50 {out['lookAgain']['full']['p50']} tokens, delta p50 {out['lookAgain']['delta']['p50']} tokens, {out['lookAgain']['ratio']}x fewer in total")
        times = []
        for i in range(options.warmup + options.runs):
            t = time.perf_counter()
            subprocess.run([options.umbra, 'tabs'], env=umbra.env, capture_output=True, check=True)
            if i >= options.warmup:
                times.append((time.perf_counter() - t) * 1000)
        out['firstCommand/warmDaemon'] = summary(times)
        print(f"first command, warm daemon p50 {out['firstCommand/warmDaemon']['p50']} p95 {out['firstCommand/warmDaemon']['p95']} ms")
    finally:
        umbra.cleanup()
        site.terminate()
        site.wait()
        site.stdout.close()
    if options.write:
        OUT.write_text(json.dumps(out, indent=1) + '\n')
        print('wrote', OUT)


if __name__ == '__main__':
    main()
