#!/usr/bin/env python3
"""The feature map, tests/features.json: which commands each feature owns and which suites test it.

    python3 scripts/verify.py              check the map (make check runs this)
    python3 scripts/verify.py FEATURE...   run those features' suites (tests/run.sh --only)

The map holds when every registry command (tests/golden/schema.json) belongs to exactly one feature,
every suite it names exists, and every suite belongs to some feature."""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def suites(root):
    return {p.stem for p in (root / 'tests').glob('test_*.py')} | {'mcp_conformance', 'smoke'}


def problems(root, features):
    commands = [c['name'] for c in json.loads((root / 'tests/golden/schema.json').read_text())['commands']]
    owners = {}
    for feature, entry in features.items():
        for command in entry['commands']:
            owners.setdefault(command, []).append(feature)
    found = [f'{c}: no feature owns it' for c in commands if c not in owners]
    found += [f'{c}: owned by {", ".join(fs)}; one feature only' for c, fs in owners.items() if len(fs) > 1]
    found += [f'{c}: not a command' for c in owners if c not in commands]
    known = suites(root)
    named = {t for entry in features.values() for t in entry['tests']}
    found += [f'{feature}: {t} is not a suite' for feature, entry in features.items() for t in entry['tests'] if t not in known]
    found += [f'{s}: no feature lists this suite' for s in sorted(known - named)]
    return found


def main(args):
    features = json.loads((ROOT / 'tests/features.json').read_text())
    if not args:
        found = problems(ROOT, features)
        for line in found:
            print(f'tests/features.json: {line}')
        print(f'verify: {len(features)} features, {len(found)} problems', file=sys.stderr)
        return 1 if found else 0
    unknown = [a for a in args if a not in features]
    if unknown:
        print(f'no feature named {", ".join(unknown)}; one of: {", ".join(features)}', file=sys.stderr)
        return 64
    tests = list(dict.fromkeys(t for a in args for t in features[a]['tests']))
    # A feature whose suites open no browser says how many may run at once ("lanes"); any other named with it runs them all in turn.
    os.environ.setdefault('UMBRA_LANES', str(min(features[a].get('lanes', 1) for a in args)))
    os.execvp(str(ROOT / 'tests/run.sh'), [str(ROOT / 'tests/run.sh'), '--only', *tests])


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
