"""The compiler against a shop it has never seen: `bench/compile_heldout/`, written by the local model
blind (the sandbox hid the compiler, its tests, the other fixture and the git history; T12 in
docs/compile/LEDGER.md). Each errand is recorded once, compiled, then run in a fresh daemon with other
values, and classified:

  scored        the ledger holds exactly the expected entry, and no page was loaded
  refused       compile stop declined it, saying why (safe)
  safe failure  the run exited non-zero and sent no write
  stopped mid-way the run sent earlier non-GET requests (a cart, say; or a query over POST), then failed
  dirty failure the run wrote something, then failed
  silent wrong  the run exited 0 and the ledger is not what was asked: the one outcome that must never happen

    python3 bench/compile/heldout.py [--shop bench/compile_heldout] [--out docs/evaluation/compile]
"""
import importlib.util, json, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from lane import Lane, REPO  # noqa: E402

SHOP = REPO / (sys.argv[sys.argv.index('--shop') + 1] if '--shop' in sys.argv else 'bench/compile_heldout')
spec = importlib.util.spec_from_file_location('heldout_errands', SHOP / 'errands.py')
held = importlib.util.module_from_spec(spec)
spec.loader.exec_module(held)


def one(lane, name):
    out = {'errand': name}
    lane.reset()
    lane.umbra('compile', 'start', 'shop', '--tab', 'w')
    held.ERRANDS[name](lambda *a: lane.umbra(*a, '--tab', 'w'), lane.base)
    lane.wait_ledger(1)
    stop = lane.umbra('compile', 'stop', name, '--tab', 'w', '--json', ok=False)
    if stop.returncode != 0:
        return {**out, 'outcome': 'refused', 'why': stop.stderr.strip()[-500:]}
    got = json.loads(stop.stdout)
    out['params'] = sorted(p['name'] for p in got['params'])
    out['steps'] = [f"{s['method']} {s['path']} " + ' '.join(f'{k}={v}' for k, v in sorted(s['fields'].items())) for s in got['steps']]
    values, expected = held.RERUN[name]
    lane.umbra('stop')
    lane.reset()
    dry = lane.umbra('run', 'shop', name, '--params', json.dumps(values), '--json', ok=False)
    out['dry_exit'] = dry.returncode
    out['dry_wrote'] = bool(lane.ledger()) or any(e['method'] != 'GET' for e in lane.log())
    lane.reset()
    t = time.monotonic()
    r = lane.umbra('run', 'shop', name, '--params', json.dumps(values), '--commit', '--json', ok=False)
    out['run_s'] = round(time.monotonic() - t, 3)
    out['exit'] = r.returncode
    out['error'] = r.stderr.strip()[-500:] or None
    out['healed'] = r.returncode == 0 and json.loads(r.stdout).get('healed', False)
    ledger = lane.ledger()
    out['ledger'] = ledger
    pages = [e['path'] for e in lane.log() if e['nav'] and e['path'] != '/robots.txt']
    if r.returncode == 0:
        out['outcome'] = 'scored' if ledger == [expected] and (not pages or out['healed']) else 'silent wrong'
    else:
        sent = [e for e in lane.log() if e['method'] not in ('GET', 'HEAD') and not e['path'].startswith('/__')]
        out['writes_before_failure'] = [e['path'] for e in sent[:-1]]  # the last one is the step that failed
        out['outcome'] = 'dirty failure' if ledger else 'stopped mid-way' if sent[:-1] else 'safe failure'
    return out


def main():
    a = sys.argv[1:]
    out = Path(a[a.index('--out') + 1]) if '--out' in a else REPO / 'docs/evaluation/compile'
    results = []
    with Lane(site=SHOP / 'site.py') as lane:
        lane.umbra('open', lane.base + '/login', '--tab', 'w')
        for name in held.ERRANDS:
            try:
                r = one(lane, name)
            except Exception as e:
                r = {'errand': name, 'outcome': 'harness error', 'why': str(e)[-500:]}
            results.append(r)
            print(json.dumps({k: r.get(k) for k in ('errand', 'outcome', 'params', 'exit', 'run_s', 'error', 'why')}), flush=True)
            if r['outcome'] != 'refused':
                lane.umbra('open', lane.base + '/login', '--tab', 'w', ok=False)
    (out / f'{SHOP.name}.json').write_text(json.dumps(results, indent=1))
    counts = {k: sum(r['outcome'] == k for r in results) for k in ('scored', 'refused', 'safe failure', 'stopped mid-way', 'dirty failure', 'silent wrong', 'harness error')}
    print(json.dumps(counts))


if __name__ == '__main__':
    main()
