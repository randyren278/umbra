"""Golden files for what agents see: `umbra schema`, `umbra help` (overall and per command) and the
MCP tools/list answer. A renamed parameter, a changed default or a reworded help string fails here
with a unified diff, so it becomes a reviewed change. None of these start a daemon or load a page.

    python3 tests/test_golden.py [-v]
    UMBRA_UPDATE_GOLDEN=1 python3 tests/test_golden.py     rewrite tests/golden/ from this build
"""
import difflib
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
UMBRA = os.environ.get('UMBRA') or str(REPO / 'build/Umbra.app/Contents/MacOS/umbra')
GOLDEN = REPO / 'tests/golden'
UPDATE = os.environ.get('UMBRA_UPDATE_GOLDEN') == '1'
PROFILE = 'golden-' + secrets.token_hex(4)
SUPPORT = Path.home() / 'Library/Application Support/Umbra'
STORES = Path.home() / 'Library/WebKit/com.randyren.umbra/WebsiteDataStore'
TMP = Path(tempfile.mkdtemp(prefix='umbra-golden-'))
# Only what a fresh install has: no sites, no learned routes, no experiments, every tool listed.
ENV = {**{k: v for k, v in os.environ.items() if not k.startswith('UMBRA_')}, 'UMBRA_PROFILE': PROFILE,
       'UMBRA_SITES': str(TMP / 'no-sites.json'), 'UMBRA_UPDATES': 'off', 'UMBRA_IDLE': '60', 'UMBRA_AGENTS': str(TMP)}


def umbra(*args, input=None):
    result = subprocess.run([UMBRA, *args], input=input, capture_output=True, text=True, env=ENV, cwd=TMP, timeout=30)
    assert result.returncode == 0, f'umbra {" ".join(args)}: exit {result.returncode}\n{result.stderr}'
    return result.stdout


def normalized(text):
    return text.replace(str(TMP), '$TMP').replace(str(Path.home()), '~').replace(PROFILE, '$PROFILE')


def schema():
    return json.loads(umbra('schema'))


def tools():
    messages = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                 'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'golden', 'version': '1'}}},
                {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}]
    out = umbra('mcp', input=''.join(json.dumps(m) + '\n' for m in messages))
    return next(m for m in map(json.loads, out.splitlines()) if m.get('id') == 2)['result']['tools']


def cleanup():
    for path in SUPPORT.glob(f'*-{PROFILE}.*'):
        path.unlink(missing_ok=True)
    h = hashlib.sha256(f'umbra profile {PROFILE}'.encode()).hexdigest()[:32]
    shutil.rmtree(STORES / '-'.join((h[:8], h[8:12], h[12:16], h[16:20], h[20:])), ignore_errors=True)
    shutil.rmtree(TMP, ignore_errors=True)


class GoldenTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        cleanup()

    def assertGolden(self, name, text):
        text = normalized(text)
        path = GOLDEN / name
        if UPDATE:
            GOLDEN.mkdir(exist_ok=True)
            path.write_text(text)
            return
        want = path.read_text() if path.exists() else ''
        if text != want:
            diff = ''.join(difflib.unified_diff(want.splitlines(True), text.splitlines(True), f'tests/golden/{name}', 'this build'))
            self.fail(f'{name} changed; if that is intended, run UMBRA_UPDATE_GOLDEN=1 python3 tests/test_golden.py '
                      f'and review the diff:\n{diff}')

    def test_schema(self):
        self.assertGolden('schema.json', json.dumps(schema(), indent=1, sort_keys=True, ensure_ascii=False) + '\n')

    def test_help(self):
        names = [c['name'] for c in schema()['commands']] + ['mcp', 'schema', 'serve', 'sites', 'update']
        pages = [f'$ umbra help\n{umbra("help")}'] + [f'$ umbra help {name}\n{umbra("help", name)}' for name in names]
        self.assertGolden('help.txt', '\n'.join(pages))

    def test_help_lists_every_command_by_its_whole_name(self):
        listed = [line.split()[0] for line in umbra('help').split('Session (a daemon', 1)[1].split('\nAlso:')[0].splitlines()[1:] if line.strip()]
        self.assertEqual(listed, [c['name'] for c in schema()['commands']])

    def test_mcp_tools(self):
        self.assertGolden('mcp-tools.json', json.dumps(tools(), indent=1, sort_keys=True, ensure_ascii=False) + '\n')


if __name__ == '__main__':
    unittest.main()
