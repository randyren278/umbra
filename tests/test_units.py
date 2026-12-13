"""The unit tier: tests/unit/main.swift's properties of Umbra's pure functions (routes, records,
argument parsing, explore's link checks, credential checks, the SQL authorizer), compiled with
Sources/*.swift minus main.swift, unoptimized, as test_transport_pressure.py does with
daemon_reply.swift. No app build, no daemon, no page: about 15 s.

    python3 tests/test_units.py [-v]
    python3 tests/test_units.py --print [PROPERTY ...]   compile, run once, print its report
    python3 tests/test_units.py --build PATH             compile to PATH and stop
    UMBRA_UNITS=PATH python3 tests/test_units.py         run PATH instead of compiling (tests/mutate.py)
"""
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SUPPORT = Path.home() / 'Library/Application Support/Umbra'
PROFILE = 'unit-' + secrets.token_hex(4)  # the SQL property opens this profile's records database
TMP = Path(tempfile.mkdtemp(prefix='umbra-units-'))
BINARY = Path(os.environ.get('UMBRA_UNITS') or TMP / 'units')


def build(binary=BINARY):
    """Compiles the unit binary; main.swift's registry lines become loadRegistry(), so the tier
    always parses the commands the app has."""
    lines = [line for line in (REPO / 'Sources/main.swift').read_text().splitlines() if re.match(r'registry \+?= ', line)]
    assert lines, 'Sources/main.swift no longer fills the registry with `registry = …`'
    (TMP / 'loaded_registry.swift').write_text('func loadRegistry() {\n' + '\n'.join(lines) + '\n}\n')
    sources = [str(p) for p in sorted((REPO / 'Sources').glob('*.swift')) if p.name != 'main.swift']
    jobs = os.cpu_count() or 8
    return subprocess.run(['xcrun', 'swiftc', '-Onone', '-j', str(jobs), '-swift-version', '5', '-o', str(binary),
                           *sources, str(TMP / 'loaded_registry.swift'), str(REPO / 'tests/unit/main.swift')],
                          capture_output=True, text=True, timeout=300)


def run(*properties, **env):
    return subprocess.run([str(BINARY), *properties], capture_output=True, text=True, timeout=120,
                          env={**os.environ, 'UMBRA_PROFILE': PROFILE, 'UMBRA_SITES': str(TMP / 'no-sites.json'),
                               'UMBRA_UPDATES_STATE': str(TMP / f'updates-{os.getpid()}.json'), **env})


def cleanup():
    for path in SUPPORT.glob(f'*-{PROFILE}.*'):
        path.unlink(missing_ok=True)
    shutil.rmtree(TMP, ignore_errors=True)


class UnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('UMBRA_UNITS'):
            return
        start = time.monotonic()
        built = build()
        if built.returncode:
            raise AssertionError('the unit tier does not compile:\n' + built.stderr[-4000:])
        print(f'\nunit tier compiled in {time.monotonic() - start:.1f}s', file=sys.stderr)

    @classmethod
    def tearDownClass(cls):
        cleanup()

    def test_properties_hold_and_outputs_do_not_depend_on_the_hash_seed(self):
        # Two seeds of inputs; the second process also hashes deterministically, so a result that
        # follows dictionary order gives a different digest.
        first = run(SEED='1')
        second = run(SEED='2', SWIFT_DETERMINISTIC_HASHING='1')
        for result in (first, second):
            print(result.stdout, file=sys.stderr)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        digests = [re.search(r'^digest (\w+)$', r.stdout, re.M).group(1) for r in (first, second)]
        self.assertEqual(digests[0], digests[1], 'a result depends on the hash seed')
        self.assertTrue((SUPPORT / f'records-{PROFILE}.sqlite').exists(), 'the SQL property opened no unit- database')


if __name__ == '__main__':
    if sys.argv[1:2] == ['--build'] and len(sys.argv) == 3:
        Path(sys.argv[2]).resolve().parent.mkdir(parents=True, exist_ok=True)
        built = build(Path(sys.argv[2]).resolve())
        cleanup()
        sys.exit(built.stderr[-4000:] if built.returncode else 0)
    if sys.argv[1:2] == ['--print']:
        try:
            built = build()
            if built.returncode:
                sys.exit(built.stderr)
            result = run(*sys.argv[2:])
            print(result.stdout + result.stderr, end='')
            sys.exit(result.returncode)
        finally:
            cleanup()
    unittest.main()
