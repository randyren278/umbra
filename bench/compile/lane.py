"""A throwaway Umbra profile and the fixture site, for the compile harness: everything they make is
deleted on exit (AGENTS.md rule 1). `with Lane() as lane: lane.umbra('open', lane.base + '/p1/profile')`."""
import hashlib, json, os, secrets, shutil, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
UMBRA = os.environ.get('UMBRA') or str(REPO / 'build/Umbra.app/Contents/MacOS/umbra')
SUPPORT = Path.home() / 'Library/Application Support/Umbra'
STORES = Path.home() / 'Library/WebKit/com.randyren.umbra/WebsiteDataStore'


class Failed(Exception):
    pass


class Lane:
    def __init__(self, delay_ms=50, site=HERE / 'site.py'):
        self.profile = 'compile-' + secrets.token_hex(4)
        self.agents = tempfile.mkdtemp(prefix='umbra-agents-')
        self.env = {**os.environ, 'UMBRA_PROFILE': self.profile, 'UMBRA_AGENTS': self.agents, 'UMBRA_IDLE': '60',
                    'UMBRA_CHECK': '1', 'UMBRA_NOTIFY': 'log', 'UMBRA_UPDATES': 'off', 'UMBRA_WELCOME': '0',
                    'UMBRA_SITES': str(Path(self.agents) / 'no-sites.json')}
        self.site = None if site is None else subprocess.Popen(  # None: real sites only (bench/compile/real.py)
            [sys.executable, str(site)], stdout=subprocess.PIPE, text=True,
            env={**os.environ, 'COMPILE_DELAY_MS': str(delay_ms)})  # COMPILE_BULK passes through
        self.base = self.site.stdout.readline().strip() if self.site else None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def umbra(self, *args, ok=True, timeout=60):
        r = subprocess.run([UMBRA, *args], env=self.env, capture_output=True, text=True, timeout=timeout)
        if ok and r.returncode != 0:
            raise Failed(f'umbra {" ".join(args)} exited {r.returncode}: {r.stderr.strip()[-600:]}')
        return r

    def json(self, *args, **kw):
        return json.loads(self.umbra(*args, '--json', **kw).stdout)

    def harness(self, path, method='GET'):
        return json.loads(urllib.request.urlopen(urllib.request.Request(self.base + path, method=method)).read())

    def ledger(self):
        return self.harness('/__ledger')

    def log(self):
        return self.harness('/__log')

    def reset(self):
        self.harness('/__reset', 'POST')

    def wait_ledger(self, n, timeout=10):
        deadline = time.monotonic() + timeout
        while len(self.ledger()) < n and time.monotonic() < deadline:
            time.sleep(0.05)
        return self.ledger()

    def close(self):
        subprocess.run([UMBRA, 'stop'], env=self.env, capture_output=True, timeout=20)
        if self.site:
            self.site.kill()
            self.site.wait()
        for path in SUPPORT.glob(f'*-{self.profile}.*'):
            path.unlink(missing_ok=True)
        h = hashlib.sha256(f'umbra profile {self.profile}'.encode()).hexdigest()[:32]
        shutil.rmtree(STORES / '-'.join((h[:8], h[8:12], h[12:16], h[16:20], h[20:])), ignore_errors=True)
        shutil.rmtree(Path.home() / 'Downloads/Umbra' / self.profile, ignore_errors=True)
        shutil.rmtree(self.agents, ignore_errors=True)
