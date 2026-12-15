"""No test reaches GitHub. engage() puts tests/offline/gh, which refuses, first on PATH, removes every
GitHub token and points gh at an empty config, so even the real gh by its full path has no login.
tests/run.sh does the same for every suite; a suite that loads a script calling gh also calls engage()
itself, for a direct `python3 tests/SUITE.py` (test_offline.py checks that it does)."""
import atexit
import os
import shutil
import tempfile
from pathlib import Path

FAKE = Path(__file__).resolve().parent / 'offline'
TOKENS = ('GH_TOKEN', 'GITHUB_TOKEN', 'GH_ENTERPRISE_TOKEN', 'GITHUB_ENTERPRISE_TOKEN')


def engage():
    for name in TOKENS:
        os.environ.pop(name, None)
    os.environ['GH_CONFIG_DIR'] = tempfile.mkdtemp(prefix='gh-offline-')
    atexit.register(shutil.rmtree, os.environ['GH_CONFIG_DIR'], True)
    if not os.environ['PATH'].startswith(f'{FAKE}{os.pathsep}'):
        os.environ['PATH'] = f'{FAKE}{os.pathsep}{os.environ["PATH"]}'
