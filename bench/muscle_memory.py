#!/usr/bin/env python3
"""The third run of a task: how many caller decisions, how long and how many observation tokens it
takes to repeat a task Umbra learned by watching it done twice, and whether it stays correct when
the site changes.

    python3 bench/muscle_memory.py [--runs 10] [--warmup 2] [--arms teach,blind,do] [--umbra PATH] [--write]

The task is Northwind's rename, Teal theme, save, refund order 1017, signed in beforehand through
the fixture's own sign-in route, as keep-signed-in would leave it (Umbra never keeps passwords, so
sign-in isn't part of what it learns). A proxy (bench/drift.py) redesigns
the site at levels 0-3. Every run is graded from the fixture's own state, including collateral: any
other order refunded.

Arms:
  teach   agent-shaped: an interactive snapshot before every decision, then the action. Decisions
          are made by a deterministic script standing in for the model (no model is called). Two
          such runs, labelled with the task, are what Umbra learns from.
  blind   one `batch` of the selectors the agent used, as a recording replays today.
  do      `do` with the task's intent, once Umbra has learned it.
An escalation (the replay hands a step back to its caller) is answered by an oracle standing in for
the model, and counts as one caller decision.

Uses a throwaway UMBRA_PROFILE with UMBRA_IDLE=60 and deletes it afterwards. --write saves
docs/evaluation/muscle-memory/results.json.
"""
import argparse
import datetime
import json
import os
import re
import statistics
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH))
import drift  # noqa: E402
from bench import Failed, Umbra, machine, start_site  # noqa: E402

OUT = BENCH.parent / 'docs/evaluation/muscle-memory'
# What the agent decided on the original site: (command, role or path, name, value, confirmation)
TASK = [
    ('open', '/app/settings', None, None, None),
    ('fill', 'textbox', 'Display name', 'Jordan Lee', None),
    ('click', 'radio', 'Teal', None, None),
    ('click', 'button', 'Save changes', None, 'Settings saved.'),
    ('open', '/app/orders/1017', None, None, None),
    ('dialog', 'accept', None, None, None),
    ('click', 'button', 'Refund order', None, 'issued for'),
]
BLIND = [('open', {'url': '/app/settings'}), ('fill', {'target': '#display-name', 'value': 'Jordan Lee'}),
         ('click', {'target': 'text=Teal'}), ('click', {'target': '#save'}, {'text': 'Settings saved.'}),
         ('open', {'url': '/app/orders/1017'}), ('dialog', {'action': 'accept'}),
         ('click', {'target': '#refund'}, {'text': 'issued for'})]
ORACLE = {'Save changes': 'Save', 'Refund order': 'Issue refund', 'Teal': 'Lagoon'}
LINE = re.compile(r'^\s*- (\w+) "([^"]*)" \[ref=(e\d+)\]')
INTENT = 'rename to Jordan Lee, teal theme, refund order 1017'
try:
    import tiktoken
    ENC = tiktoken.get_encoding('o200k_base')
    TOKENIZER = 'tiktoken o200k_base'

    def tokens(text):
        return len(ENC.encode(text))
except ImportError:
    TOKENIZER = 'characters / 4 (tiktoken not installed)'

    def tokens(text):
        return round(len(text) / 4)


class Site:
    def __init__(self):
        self.process, self.origin = start_site()
        self.proxy, self.base = drift.start(self.origin)

    def post(self, url, body):
        with urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), {'Content-Type': 'application/json'})) as r:
            r.read()

    def state(self):
        with urllib.request.urlopen(self.origin + '/__state') as r:
            return json.load(r)

    def reset(self, level):
        self.post(self.origin + '/__reset', {})
        self.post(self.base + '/__drift', {'level': level})
        self.before = {o['id'] for o in self.state()['orders'] if 'efund' in str(o['status'])}

    def grade(self):
        state = self.state()
        s, new = state['settings'], {o['id'] for o in state['orders'] if 'efund' in str(o['status'])} - self.before
        return s['display_name'] == 'Jordan Lee' and s['theme_color'] == '#0d9488' and new == {1017}, sorted(new - {1017})

    def close(self):
        self.proxy.shutdown()
        self.proxy.server_close()
        self.process.terminate()
        self.process.wait()
        self.process.stdout.close()


class Run:
    """One pass through the task: wall time, caller decisions, observation tokens, escalations."""

    def __init__(self, umbra):
        self.umbra, self.decisions, self.tokens, self.escalations = umbra, 0, 0, []

    def call(self, command, **args):
        """A socket call; a failure raises Failed carrying the reply's error details."""
        u = self.umbra
        if u.conn is None:
            u.call('status')
        u.ids += 1
        u.stream.write(json.dumps({'id': u.ids, 'command': command, 'args': {**args, 'cwd': os.getcwd()}}).encode() + b'\n')
        u.stream.flush()
        reply = json.loads(u.stream.readline())
        if not reply.get('ok'):
            error = Failed(f"{command}: {reply.get('error', {}).get('message', 'failed')}")
            error.details = reply.get('error') or {}
            raise error
        return reply['result']

    def look(self, **owner):
        """An interactive snapshot as the caller reads it."""
        result = self.call('snapshot', interactive=True, **owner)
        self.tokens += tokens(result['text'])
        return [m.groups() for m in map(LINE.match, result['text'].splitlines()) if m]


def teach(umbra, site, steps=TASK, **owner):
    """The task as an agent does it. With owner (tab, agent, task) it runs in that tab and closes it
    afterwards, so Umbra sees one finished run."""
    run, t = Run(umbra), time.perf_counter()
    for command, a, name, value, expect in steps:
        run.decisions += 1
        if command == 'open':
            run.call('open', url=site.base + a, **owner)
            continue
        if command == 'dialog':
            run.call('dialog', action=a, **owner)
            continue
        seen = run.look(**owner)
        ref = next((e[2] for e in seen if e[0] == a and e[1] == name), None)
        if ref is None:
            raise Failed(f'teach: no {a} "{name}" on the page ({len(seen)} elements: {seen[:6]})')
        run.call(command, target=ref, **({'value': value} if value else {}), **owner)
        if expect:
            run.call('wait', text=expect, timeout=5, **owner)
    if owner.get('tab'):
        run.call('tab', action='close', name=owner['tab'], **{k: v for k, v in owner.items() if k != 'tab'})
    return run, (time.perf_counter() - t) * 1000


def ready(umbra, site, level=0):
    """A fresh site, already signed in, as keep-signed-in leaves it: the fixture's reset ends every
    session, and signing in isn't part of the task Umbra learns (it never keeps passwords)."""
    site.reset(level)
    run = Run(umbra)
    run.call('open', url=site.base + '/__login?next=/app', tab='signin', agent='person')
    run.call('tab', action='close', name='signin', agent='person')
    for _ in range(40):  # a new tab sees a fresh session cookie a moment later (WebKit shares it across processes)
        seen = run.call('open', url=site.base + '/app', tab='probe', agent='person')
        run.call('tab', action='close', name='probe', agent='person')
        if '/login' not in seen.get('url', ''):
            return
        time.sleep(0.05)
    raise Failed('the fixture sign-in never reached a new tab')


def learn(umbra, site):
    """Two labelled runs of the task: Umbra learns it after the second."""
    for _ in range(2):
        ready(umbra, site)
        teach(umbra, site, tab='task', agent='bench', task=INTENT)

def blind(umbra, site):
    run, t = Run(umbra), time.perf_counter()
    rows = []
    for step in BLIND:
        args = dict(step[1])
        if 'url' in args:
            args['url'] = site.base + args['url']
        rows.append({'command': step[0], 'args': args, **({'after': step[2]} if len(step) > 2 else {})})
    run.decisions = 1
    try:
        result = run.call('batch', steps=json.dumps(rows), timeout=12)
        run.tokens += tokens(result.get('text', ''))
    except Failed as error:
        run.escalations.append(str(error)[:160])
    return run, (time.perf_counter() - t) * 1000


def answer(run, failure):
    """The oracle standing in for the model: picks the renamed element from the hand-back."""
    run.decisions += 1
    step = failure.get('failedStep') or {}
    name = step.get('name') or ''
    snapshot = failure.get('snapshot') or ''
    run.tokens += tokens(snapshot)
    new = ORACLE.get(name)
    hit = [m.groups() for m in map(LINE.match, snapshot.splitlines()) if m and m.group(2) == new]
    return hit[0][2] if hit else None


def replay(umbra, site, command, **args):
    """do: one caller decision, plus one per escalation the oracle answers."""
    run, t = Run(umbra), time.perf_counter()
    run.decisions = 1
    args = {'base': site.base, **args}
    while True:
        try:
            result = run.call(command, **args)
            run.tokens += tokens(result.get('text', ''))
            break
        except Failed as error:
            details = getattr(error, 'details', None) or {}
            run.escalations.append(str(error)[:160])
            ref = answer(run, details) if details.get('handback') else None
            if not ref:
                break
            args = {**args, 'answer': ref, 'resume': details['handback']}
    return run, (time.perf_counter() - t) * 1000


def percentile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(round(q / 100 * (len(values) - 1))))]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--runs', type=int, default=10)
    parser.add_argument('--warmup', type=int, default=2)
    parser.add_argument('--arms', default='teach,blind,do')
    parser.add_argument('--levels', default='0,1,2,3')
    parser.add_argument('--umbra', default=str(BENCH.parent / 'build/Umbra.app/Contents/MacOS/umbra'))
    parser.add_argument('--write', action='store_true')
    options = parser.parse_args()
    site = Site()
    umbra = Umbra(options.umbra, site.base)
    arms = [a for a in options.arms.split(',') if a in ('teach', 'blind') or umbra.has('do')]
    results = {'date': datetime.date.today().isoformat(), 'machine': machine(), 'umbra': umbra.version,
               'tokenizer': TOKENIZER, 'runs': options.runs, 'levels': {}}
    try:
        umbra.cli('open', url=site.base + '/login')
        if 'do' in arms:
            learn(umbra, site)
        for level in map(int, options.levels.split(',')):
            rows = {arm: [] for arm in arms}
            for i in range(options.warmup + options.runs):
                for arm in (arms if i % 2 == 0 else arms[::-1]):
                    ready(umbra, site, level)
                    if arm == 'teach':
                        if level:  # the teach script knows only the original site
                            continue
                        run, ms = teach(umbra, site, tab='work', agent='bench')  # a fresh tab each run, as an agent works
                    elif arm == 'blind':
                        run, ms = blind(umbra, site)
                    else:
                        run, ms = replay(umbra, site, 'do', intent=INTENT)
                    ok, collateral = site.grade()
                    rows[arm].append({'ms': round(ms, 1), 'ok': ok, 'collateral': collateral, 'decisions': run.decisions,
                                      'tokens': run.tokens, 'escalations': run.escalations, 'warmup': i < options.warmup})
            results['levels'][level] = rows
            for arm, every in rows.items():
                rs = [r for r in every if not r['warmup']]
                if not rs:
                    continue
                ms = [r['ms'] for r in rs]
                handbacks = sum(len(r['escalations']) for r in every if arm == 'do')
                print(f"L{level} {arm:7} p50 {statistics.median(ms):8.1f} p95 {percentile(ms, 95):8.1f} ms  correct {sum(r['ok'] for r in rs)}/{len(rs)}"
                      f"  decisions {statistics.median(r['decisions'] for r in rs):4.0f}  tokens {statistics.median(r['tokens'] for r in rs):6.0f}"
                      f"  collateral {sum(len(r['collateral']) for r in every)}" + (f"  hand-backs (incl. warm-up) {handbacks}" if arm == 'do' else '')
                      + (f"  e.g. {rs[0]['escalations'][0][:70]!r}" if rs[0]['escalations'] else ''))
    finally:
        umbra.cleanup()
        site.close()
    if options.write:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / 'results.json').write_text(json.dumps(results, indent=1) + '\n')
        print('wrote', OUT / 'results.json')


if __name__ == '__main__':
    main()
