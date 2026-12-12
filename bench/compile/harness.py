"""The decision harness for docs/compile/SPEC.md, "This week's experiment": one throwaway profile
records every fixture errand into a program, a fresh daemon replays each with `run --commit`
(P-score), the E1 browser and compiled arms are timed against the network floor, and the decision
table picks the verdict. Writes DIR/results.json and DIR/README.md and prints the README.

    python3 bench/compile/harness.py [--repeats N] [--out DIR]
"""
import argparse, json, statistics, subprocess, sys, time, urllib.request
from http.cookiejar import CookieJar
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from lane import Lane, REPO  # noqa: E402
from errands import ERRANDS, RERUN  # noqa: E402

DELAY = 0.05  # the fixture answers every request 50 ms late
MODEL_S = 3.5  # docs/evaluation/regression/RESULTS.md, opus-skill: 28 s median wall over 8 median tool calls
P_SCORE, IDIOT_MAX = 5, 10
EXPECT_E1_BROWSER = {'kind': 'e1', 'order_id': 7311, 'competitor_url': 'https://shop.example/aw',
                     'competitor_price': 499.99}


def record(lane, name):
    lane.umbra('compile', 'start', 'shop', '--tab', 'w')
    ERRANDS[name](lambda *a: lane.umbra(*a, '--tab', 'w'), lane.base)
    lane.wait_ledger(1)
    got = lane.json('compile', 'stop', name, '--tab', 'w')
    return {'compiled': bool(got.get('ok')), 'steps': [s['path'] for s in got.get('steps', [])]}


def p_score(lane, name, compiled):
    out = {'compiled': compiled['compiled'], 'scored': False, 'exit': None, 'wall_s': None, 'error': None}
    if not compiled['compiled']:
        out['error'] = compiled.get('error', 'no program')
        return out
    values, expected = RERUN[name]
    lane.reset()
    t = time.monotonic()
    r = lane.umbra('run', 'shop', name, '--params', json.dumps(values), '--commit', '--json', ok=False)
    out['wall_s'] = round(time.monotonic() - t, 3)
    out['exit'] = r.returncode
    pages = [e['path'] for e in lane.log() if e['nav'] and e['path'] != '/robots.txt']
    out['scored'] = lane.ledger() == [expected] and not pages
    if not out['scored']:
        out['error'] = (r.stdout or r.stderr).strip()[-500:] or f'exit {r.returncode}'
    return out


def browser_arm(lane):
    lane.reset()
    count = 0

    def call(*a):
        nonlocal count
        count += 1
        lane.umbra(*a, '--tab', 'w')

    t = time.monotonic()
    ERRANDS['e1'](call, lane.base)
    wall = time.monotonic() - t
    landed = lane.wait_ledger(1) == [EXPECT_E1_BROWSER]
    return wall, count, landed


def compiled_arm(lane):
    lane.reset()
    t = time.monotonic()
    lane.umbra('run', 'shop', 'e1', '--params', json.dumps(RERUN['e1'][0]), '--commit')
    return time.monotonic() - t, lane.ledger() == [RERUN['e1'][1]]


def nonce_median(lane, samples=5):
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    opener.open(lane.base + '/login', timeout=10).read()  # a signed-in session, so /api/nonce answers 200, not 401
    times = []
    for _ in range(samples):
        t = time.monotonic()
        opener.open(lane.base + '/api/nonce', timeout=10).read()
        times.append(time.monotonic() - t)
    return times, statistics.median(times)


def decide(p, idiot):
    if p >= P_SCORE and idiot <= IDIOT_MAX:
        return 'Build it for real: deopt, auto-recompile, MCP tools per program'
    if p == 4:
        return 'Ship reads-plus-simple-writes only; report which protection blocks the rest'
    return 'The web can be driven, not compiled. Kill writes; keep routes'


def honest_limits():
    text = (REPO / 'docs/compile/SPEC.md').read_text()
    return text.split('### Honest limits, known before starting')[1].split('## Build plan')[0].strip()


def machine():
    def cmd(*a):
        return subprocess.run(a, capture_output=True, text=True, cwd=REPO).stdout.strip()
    return {'commit': cmd('git', 'rev-parse', '--short', 'HEAD'), 'date': datetime.now().isoformat(timespec='seconds'),
            'macos': cmd('sw_vers', '-productVersion'), 'model': cmd('sysctl', '-n', 'hw.model')}


def measure(lane, repeats):
    lane.umbra('open', lane.base + '/login', '--tab', 'w')
    compiled = {}
    for name in ERRANDS:
        lane.reset()
        try:
            compiled[name] = record(lane, name)
        except Exception as e:
            compiled[name] = {'compiled': False, 'steps': [], 'error': str(e)}
        print(f"record {name}: compiled={compiled[name]['compiled']} steps={compiled[name]['steps']}", flush=True)
    lane.umbra('stop')  # a new daemon: nothing from the recording but the program remains
    lane.harness('/__rotate', 'POST')
    scores = {}
    for name in ERRANDS:
        try:
            scores[name] = p_score(lane, name, compiled[name])
        except Exception as e:
            scores[name] = {'compiled': compiled[name]['compiled'], 'scored': False, 'exit': None,
                           'wall_s': None, 'error': str(e)}
        print(f"score {name}: scored={scores[name]['scored']} exit={scores[name]['exit']} wall={scores[name]['wall_s']}", flush=True)
    browser, browser_ok, compiled_, compiled_ok, count = [], [], [], [], None
    for attempt in [None] + list(range(repeats)):  # one warm-up of each, then the repeats, arms alternating
        try:
            w, count, ok = browser_arm(lane)
        except Exception as e:
            w, ok = None, False
            print(f'browser repeat failed: {e}', flush=True)
        if attempt is not None:
            browser.append(w), browser_ok.append(ok)
        try:
            w, ok = compiled_arm(lane)
        except Exception as e:
            w, ok = None, False
            print(f'compiled repeat failed: {e}', flush=True)
        if attempt is not None:
            compiled_.append(w), compiled_ok.append(ok)
    samples, nonce = nonce_median(lane)
    return {'compiled': compiled, 'scores': scores, 'timing': {
        'repeats': repeats, 'browser_walls': browser, 'compiled_walls': compiled_,
        'browser_ledger_ok': browser_ok, 'compiled_ledger_ok': compiled_ok, 'commands': count,
        'nonce_samples': samples, 'nonce_median_s': nonce}}


def floor_of(steps, nonce_median_s):
    return len(steps) * DELAY + nonce_median_s - DELAY


def summarize(m):
    e1_steps = m['compiled']['e1']['steps']
    floor = floor_of(e1_steps, m['timing']['nonce_median_s'])

    def med(xs):
        xs = [x for x in xs if x is not None]
        return statistics.median(xs) if xs else None

    bw, cw = med(m['timing']['browser_walls']), med(m['timing']['compiled_walls'])
    p = sum(1 for n in ('p1', 'p2', 'p3', 'p4', 'p5', 'p6') if m['scores'][n]['scored'])
    return {'floor_s': floor, 'browser_median_s': bw, 'compiled_median_s': cw,
            'idiot_index': cw / floor if cw and floor else None,
            'browser_over_floor': bw / floor if bw and floor else None,
            'agent_model': {'per_command_s': MODEL_S, 'commands': m['timing']['commands'],
                            'model_s': m['timing']['commands'] * MODEL_S,
                            'browser_plus_model_s': (bw or 0) + m['timing']['commands'] * MODEL_S,
                            'note': 'model, not a measurement (opus-skill arm of docs/evaluation/regression/RESULTS.md)'},
            'p_score': p, 'decision': decide(p, (cw / floor) if cw and floor else float('inf'))}


def readme(m, s, meta):
    lines = ['# Compile the web: decision run', '',
             f"{meta['date']}, {meta['macos']} on {meta['model']}, Umbra {meta['commit']}, "
             f"{m['timing']['repeats']} timing repeats.", '', '## Method', '',
             'One throwaway profile (Lane), the fixture shop answering every request 50 ms late.',
             '- Each errand P1-P6 and E1 recorded once (`compile start`, its scripted browser commands',
             '  in tab w, `compile stop`), then `umbra stop`: a fresh daemon keeps only the programs.',
             '- P-score: after a key rotation, each program replayed with `run --commit` and the RERUN',
             '  values; it scores when the ledger is exactly the RERUN entry and the site log shows no',
             '  navigation (except /robots.txt) to any page.',
             '- Timing (E1 only): browser = the scripted commands, compiled = one `run --commit`,',
             '  alternating, after one warm-up each. Floor = the compiled program\'s critical path',
             f"  ({len(m['compiled']['e1']['steps'])} requests) x 50 ms plus one measured loopback GET minus its delay;",
             '  not timed as a whole. Idiot index = compiled median / floor.',
             '- agent_model_s is a model, not a measurement: browser command count x 3.5 s, the',
             '  opus-skill arm of docs/evaluation/regression/RESULTS.md (28 s median wall, 8 median calls).',
             '', '## Compiles and P-score', '', '| Errand | compiled | scored | exit | wall (s) | error |',
             '|---|---|---|---|---|---|']
    for name in ERRANDS:
        sc = m['scores'][name]
        err = (sc.get('error') or '').replace('\n', ' ')[:80]
        lines.append(f"| {name} | {sc['compiled']} | {sc['scored']} | {sc['exit']} | {sc['wall_s']} | {err} |")
    am = s['agent_model']
    fmt = lambda x: f'{x:.2f}' if x is not None else '-'
    lines += ['', '## Timing (E1)', '',
              '| Arm | median wall (s) | / floor |', '|---|---|---|',
              f"| browser | {fmt(s['browser_median_s'])} | {fmt(s['browser_over_floor'])} |",
              f"| compiled | {fmt(s['compiled_median_s'])} | {fmt(s['idiot_index'])} |",
              f"| floor | {fmt(s['floor_s'])} | 1 |",
              f"| agent_model_s (modeled) | {fmt(am['browser_plus_model_s'])} | {fmt((am['browser_plus_model_s'] or 0) / s['floor_s'])} |", '',
              f"Browser arm issued {am['commands']} Umbra commands; {am['model_s']:.0f} s of them are modeled model time.",
              '', '## Decision', '',
              f"P-score {s['p_score']}/6, idiot index {fmt(s['idiot_index'])} (limit {IDIOT_MAX}).", '',
              f"**Decision: {s['decision']}.**", '', '## Honest limits (from SPEC.md)', '', honest_limits(), '']
    return '\n'.join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--repeats', type=int, default=5)
    ap.add_argument('--out', default=str(REPO / 'docs/evaluation/compile'))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    with Lane() as lane:
        m = measure(lane, a.repeats)
    s = summarize(m)
    meta = machine()
    (out / 'results.json').write_text(json.dumps({'measurements': m, 'summary': s, 'machine': meta}, indent=1) + '\n')
    text = readme(m, s, meta)
    (out / 'README.md').write_text(text)
    print(text)


if __name__ == '__main__':
    main()