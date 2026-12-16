#!/usr/bin/env python3
"""Whether CI already tested this tree green, so a push of it can skip the tests.

    python3 scripts/tested.py TREE    prints green=true or green=false (for GITHUB_OUTPUT), and why on stderr

A run whose tests all pass uploads an artifact named tested-<tree> (ci.yml's `record`). The tree, not the
commit: a merge commit or a tag of the very same files is the same test. A fork's run is never trusted,
since a fork's pull request can change its own CI.
"""
import importlib.util
import json
import os
import sys
from pathlib import Path

REPO = os.environ.get('GITHUB_REPOSITORY', 'randyren278/umbra')
spec = importlib.util.spec_from_file_location('ghread', Path(__file__).resolve().parent / 'ghread.py')
ghread = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ghread)


def api(path):
    r = ghread.read('api', path)  # a dropped connection or a 5xx is tried again, as land.py's reads are (#62)
    r.check_returncode()
    return json.loads(r.stdout)


def tests_passed(jobs):
    tests = [j for j in jobs if j['name'] == 'test' or j['name'].startswith('test (')]
    return bool(tests) and all(j['conclusion'] == 'success' for j in tests)


def proof(artifacts, jobs_of):
    """The id of a run in this repository that tested the tree green, from its tested-<tree> artifacts."""
    for artifact in artifacts:
        run = artifact.get('workflow_run') or {}
        if artifact['expired'] or not run.get('id') or run.get('head_repository_id') != run.get('repository_id'):
            continue
        if tests_passed(jobs_of(run['id'])):
            return run['id']
    return None


def green_run(tree):
    """The id of a run that tested this tree green, or None. CI's check job and scripts/release_gate.py ask this."""
    found = api(f'repos/{REPO}/actions/artifacts?name=tested-{tree}&per_page=20')['artifacts']
    return proof(found, lambda id: api(f'repos/{REPO}/actions/runs/{id}/jobs?per_page=100')['jobs'])


def main(tree):
    run = green_run(tree)
    print(f'tree {tree}: ' + (f'tested green by run {run}' if run else 'no green run has tested it'), file=sys.stderr)
    print(f'green={"true" if run else "false"}')
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        sys.exit(64)
    sys.exit(main(sys.argv[1]))
