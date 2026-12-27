"""End-to-end tests for Umbra's daemon and session commands, against 127.0.0.1 servers.

Black-box: only the CLI, the files Umbra writes, the process list and the window server.
Every daemon runs under a throwaway profile and is stopped when its test ends. After every
session command the daemon's on-screen windows must be fully transparent and off every display,
and the daemon must not have become the frontmost app. The one-shot suites (read, fetch,
download) run a second time here with a daemon already running, since one-shots then go
through it.

    python3 tests/test_daemon.py [-v] [-k PATTERN] [Class.test_name ...]
"""
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_umbra as base
from server import Server

lister = None  # tests/windows.swift, compiled and started on first use


def window_report(pids):
    global lister
    if lister is None:
        binary = base.TMP / 'windows'
        subprocess.run(['xcrun', 'swiftc', '-Onone', '-o', str(binary), str(base.REPO / 'tests/windows.swift')],
                       check=True, capture_output=True, timeout=300)
        lister = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        base.children.append(lister)
    lister.stdin.write(' '.join(map(str, pids)) + '\n')
    lister.stdin.flush()
    return json.loads(lister.stdout.readline())


def shown(pids):
    """The windows that are up where a person would see them: opaque on a display, or transparent there under UMBRA_UNSEEN."""
    return [w for w in window_report(pids)['windows'] if w['onscreen'] and w['visibleArea'] > 0 and (w['alpha'] > 0 or not base.GUI)]


def windows_seen(pids):
    """For a failure message: the pids asked about and each window's title, onscreen, alpha and visibleArea."""
    seen = [{k: w.get(k) for k in ('title', 'onscreen', 'alpha', 'visibleArea')} for w in window_report(pids)['windows']]
    return f'asked about pids {pids}; windows: {seen}'


def quit_app(pid):
    """Sends the app Quit, as the Dock or Command-Q does."""
    window_report([])  # starts the helper
    lister.stdin.write(f'quit {pid}\n')
    lister.stdin.flush()
    return json.loads(lister.stdout.readline())['sent']


def press(pid, title):
    """Presses the app's button with this title, as a person would; None without the Accessibility permission."""
    window_report([])
    lister.stdin.write(f'press {pid} {title}\n')
    lister.stdin.flush()
    answer = json.loads(lister.stdout.readline())
    return answer['pressed'] if answer['trusted'] else None


def press_when_shown(pid, title, within=10):
    """press(), tried until the button is there: a loaded runner showed the sign-in window's Done button after
    the first look, and the test failed with "no Done button" (#97, #103)."""
    deadline = time.monotonic() + within
    while (pressed := press(pid, title)) is False and time.monotonic() < deadline:
        time.sleep(0.25)
    return pressed


def texts(pid):
    """The static texts and buttons of the app's windows, in order, as (role, text); None without the Accessibility permission."""
    window_report([])
    lister.stdin.write(f'texts {pid}\n')
    lister.stdin.flush()
    answer = json.loads(lister.stdout.readline())
    return [tuple(item) for item in answer['items']] if answer['trusted'] else None


def pick(pid, label, item):
    """Opens the pull-down button with this accessibility label and picks the menu item, as a person
    would: (picked, whether the item had a checkmark), or None without the Accessibility permission."""
    window_report([])
    lister.stdin.write(f'pick {pid} {label}\t{item}\n')
    lister.stdin.flush()
    answer = json.loads(lister.stdout.readline())
    return (answer['picked'], answer['checked']) if answer['trusted'] else None


def front_pid():
    """The frontmost app's pid, as LaunchServices reports it."""
    asn = subprocess.run(['lsappinfo', 'front'], capture_output=True, text=True, timeout=10).stdout.strip()
    info = subprocess.run(['lsappinfo', 'info', '-only', 'pid', asn], capture_output=True, text=True, timeout=10).stdout
    found = re.search(r'pid"?\s*=\s*(\d+)', info)
    return int(found.group(1)) if found else None


def daemon_pids(name):
    return [pid for pid, owner in base.daemons().items() if owner == name]


known = {}  # profile -> its daemon pid, rechecked with ps only once that process is gone


def daemon_of(name):
    if not (known.get(name) and base.alive(known[name])):
        known[name] = next(iter(daemon_pids(name)), None)
    return [known[name]] if known[name] else []


def is_umbra(pid):
    command = subprocess.run(['ps', '-o', 'comm=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()
    return command.endswith('/umbra')


def wait_for(condition, timeout, step=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(step)
    return condition()


def socket_file(name):
    return base.LOCKS / f'daemon-{name}.sock'


class Guarded:
    """Checks, after each command, that the profile's daemon stayed invisible and in the background."""

    def setUp(self):
        super().setUp()
        self.front = front_pid()

    def tearDown(self):
        # Stopped in the background: the next test has its own profile, and cleanup waits for all.
        # Draining it closes its pipes, which the open-file limit (256 over ssh) would otherwise run out of.
        threading.Thread(target=base.spawn('stop', profile=self.profile).communicate, daemon=True).start()
        super().tearDown()

    def umbra(self, *args, guard=True, settle=0, **kwargs):
        result = super().umbra(*args, **kwargs)
        if guard:
            self.assertInvisible(kwargs.get('profile', self.profile), ' '.join(map(str, args[:2]))[:60], settle)
        return result

    def assertInvisible(self, profile, after='', settle=0):
        """Settle: seconds the window server may take to hide a window the command showed (handoff)."""
        # A subtest, so a violation fails the test without hiding what the rest of it checks.
        with self.subTest(invisible=after):
            pids = daemon_of(profile)
            if pids:
                def shown():
                    return [w for w in window_report(pids)['windows'] if w['onscreen'] and (w['alpha'] or w['visibleArea'])]
                if settle:
                    wait_for(lambda: not shown(), settle)
                self.assertEqual(shown(), [], 'an Umbra window can be seen')
            front = front_pid()
            # The person may switch apps while the suite runs; Umbra itself must never come forward.
            self.assertTrue(front == self.front or front not in pids, f'the daemon (pid {front}) became the frontmost app')

    def assertBackground(self):
        """Under UMBRA_UNSEEN, even with its sign-in or handoff window up, the daemon stays behind the person's app, with no Dock icon."""
        if base.GUI:
            return
        for pid in daemon_of(self.profile):
            self.assertNotEqual(front_pid(), pid, 'the daemon became the frontmost app')
            self.assertNotEqual(app_type(pid), 'Foreground', 'the daemon showed a Dock icon')


class SessionCase(Guarded, base.UmbraCase):
    def status(self, profile=None):
        """The daemon's status as JSON, or None when no daemon runs for the profile."""
        r = self.umbra('status', '--json', profile=profile or self.profile)
        self.assertExit(r, 0)
        return None if r.text.startswith('no daemon running') else json.loads(r.out)

    def json(self, *args, **kwargs):
        r = self.umbra(*args, '--json', **kwargs)
        self.assertExit(r, 0)
        return json.loads(r.out)


# MARK: One-shots through a running daemon

class ThroughDaemon(Guarded):
    """Runs a one-shot test class again, with this profile's daemon already running."""

    def setUp(self):
        super().setUp()
        self.assertExit(self.umbra('tabs'), 0)  # the first session command starts the daemon
        self.daemon = daemon_pids(self.profile)
        self.assertEqual(len(self.daemon), 1)

    def tearDown(self):
        try:
            self.assertEqual(daemon_pids(self.profile), self.daemon, 'the daemon should have served every run')
        finally:
            super().tearDown()


class ReadThroughDaemon(ThroughDaemon, base.ReadTests):
    pass


class FetchThroughDaemon(ThroughDaemon, base.FetchTests):
    pass


class DownloadThroughDaemon(ThroughDaemon, base.DownloadTests):
    pass


class SessionThroughDaemon(ThroughDaemon, base.SessionTests):
    @unittest.skip('a running daemon is a live browser: session-only cookies last as long as it does '
                   '(test_session_cookies_live_as_long_as_the_daemon checks that instead)')
    def test_session_cookies_are_dropped_without_keep_session(self):
        pass

    def assertKeptExpiry(self, shown, now):
        self.assertEqual(shown, 'session', 'kept only when the daemon exits')

    def test_session_cookies_live_as_long_as_the_daemon(self):
        for keep in [False, True]:
            with self.subTest(keepSession=keep):
                profile, sites = base.new_profile(), self.sites(keep)
                self.assertExit(self.umbra('tabs', profile=profile, sites=sites), 0)  # its daemon reads this sites file
                self.sign_in('/login-session', sites, profile)
                cookies, _ = self.sent_next_run(sites, profile)
                self.assertEqual(cookies.get('sess'), 'SESSVALUE-9f2c', 'sent while the same daemon lives')
                listed = self.umbra('cookies', '127.0.0.1', profile=profile, sites=sites)
                self.assertIn('sess\t127.0.0.1\tsession\n', listed.text)
                self.assertExit(self.umbra('stop', profile=profile, sites=sites), 0)
                self.assertTrue(wait_for(lambda: not daemon_pids(profile), 6))
                cookies, _ = self.sent_next_run(sites, profile)  # a one-shot now: no daemon
                self.assertEqual(cookies.get('sess'), 'SESSVALUE-9f2c' if keep else None, 'after the daemon stopped')


# MARK: Daemon lifecycle

class LifecycleTests(SessionCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        srv.route('/page')(lambda h: h.reply(200, f'<title>page {h.req.query.get("n", "")}</title>'))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def test_status_and_stop_without_a_daemon(self):
        for command in ['status', 'stop']:
            with self.subTest(command):
                r = self.umbra(command)
                self.assertExit(r, 0)
                self.assertEqual(r.text, f'no daemon running for profile {self.profile}\n')
        self.assertEqual(daemon_pids(self.profile), [], 'status and stop must not start a daemon')

    def test_the_first_session_command_starts_the_daemon(self):
        self.assertIsNone(self.status())
        r = self.umbra('tabs')
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'no tabs\n')
        pids = daemon_pids(self.profile)
        self.assertEqual(len(pids), 1)
        status = self.status()
        self.assertEqual((status['pid'], status['profile'], status['tabs']), (pids[0], self.profile, []))
        self.assertTrue(socket_file(self.profile).exists())

    def test_starting_the_daemon_never_takes_focus(self):
        # Regression (16c35ab): a daemon started by `open` made itself the active app at launch.
        for first in [['open', self.srv.url('/page')], ['tabs']]:
            with self.subTest(first[0]):
                profile = base.new_profile()
                before = front_pid()
                self.assertExit(self.umbra(*first, profile=profile, guard=False), 0)
                [pid] = daemon_pids(profile)
                for _ in range(10):  # activation lands a moment after launch
                    front = front_pid()
                    self.assertNotEqual(front, pid, 'the daemon became the frontmost app')
                    time.sleep(0.1)
                # Focus may move to an app that isn't ours: the one in front quits (ChatGPT, Finder took over) or
                # another app raises itself (MATLAB's crash reporter, 2026-12-19). No Umbra process may take it.
                if front != before:
                    self.assertFalse(is_umbra(front), f'focus moved from {before} to an umbra process, {front}')
                base.stop_daemons([profile])

    def test_stop(self):
        self.assertExit(self.umbra('open', self.srv.url('/page')), 0)
        pid = self.status()['pid']
        r = self.umbra('stop')
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'stopped\n')
        self.assertTrue(wait_for(lambda: not base.alive(pid), 6), 'the daemon is still running')
        self.assertFalse(socket_file(self.profile).exists())
        self.assertIsNone(self.status())

    def test_an_idle_daemon_exits(self):
        # UMBRA_IDLE=3, checked by a 15 s timer: the daemon goes between 3 and about 18 s after its last command.
        # Its idle time starts as it replies, somewhere between the command starting and the CLI exiting.
        sent = time.monotonic()
        self.assertExit(self.umbra('tabs', env={'UMBRA_IDLE': '3'}), 0)
        last = time.monotonic()
        [pid] = daemon_pids(self.profile)
        gone = wait_for(lambda: not base.alive(pid) and time.monotonic(), 25, step=0.1)
        self.assertTrue(gone, 'the idle daemon did not exit within 25 s')
        self.assertGreaterEqual(gone - sent, 3)
        self.assertLessEqual(gone - last, 3 + 15 + 2.5)
        self.assertFalse(socket_file(self.profile).exists())

    def test_an_idle_daemon_waits_for_a_client_that_has_connected(self):
        # Regression: the idle check counted only requests in flight, so a daemon could exit between
        # accepting a client and running its request: "Umbra's daemon closed the connection".
        self.assertExit(self.umbra('tabs', env={'UMBRA_IDLE': '2'}), 0)
        [pid] = daemon_pids(self.profile)
        with socket.socket(socket.AF_UNIX) as client:
            client.connect(str(socket_file(self.profile)))
            time.sleep(5)  # past the idle limit, checked every second
            self.assertTrue(base.alive(pid), 'the daemon exited with a client connected')
            client.sendall(b'{"id": 1, "command": "tabs", "args": {}}\n')
            client.settimeout(10)
            reply = json.loads(client.makefile().readline())
        self.assertTrue(reply['ok'], reply)
        self.assertTrue(wait_for(lambda: not base.alive(pid), 10), 'the daemon stayed up after the client left')

    def test_sigterm_shuts_down_cleanly(self):
        self.assertExit(self.umbra('open', self.srv.url('/page')), 0)
        [pid] = daemon_pids(self.profile)
        os.kill(pid, signal.SIGTERM)
        self.assertTrue(wait_for(lambda: not base.alive(pid), 6), 'the daemon ignored SIGTERM')
        self.assertFalse(socket_file(self.profile).exists(), 'SIGTERM left the socket behind')
        self.assertIsNone(self.status())

    def test_a_stale_socket_is_recovered(self):
        self.assertExit(self.umbra('open', self.srv.url('/page')), 0)
        [pid] = daemon_pids(self.profile)
        os.kill(pid, signal.SIGKILL)
        self.assertTrue(wait_for(lambda: not base.alive(pid), 5))
        self.assertTrue(socket_file(self.profile).exists(), 'kill -9 should leave the socket file behind')
        self.assertIsNone(self.status())
        r = self.umbra('open', self.srv.url('/page?n=2'))
        self.assertExit(r, 0)
        self.assertIn('page 2', r.text)
        [again] = daemon_pids(self.profile)
        self.assertNotEqual(again, pid)
        self.assertEqual(self.status()['pid'], again)

    def test_concurrent_first_commands_start_one_daemon(self):
        procs = [base.spawn('open', '--tab', name, self.srv.url(f'/page?n={name}'), profile=self.profile)
                 for name in ['a', 'b']]
        for proc in procs:
            out, err = proc.communicate(timeout=60)
            self.assertEqual(proc.returncode, 0, err)
        # Both clients may start a daemon; the one that loses the race for the lock bows out.
        self.assertTrue(wait_for(lambda: len(daemon_pids(self.profile)) == 1, 5), base.daemons())
        time.sleep(0.5)
        self.assertEqual(len(daemon_pids(self.profile)), 1, base.daemons())
        tabs = {tab['tab']: tab['title'] for tab in self.json('tabs')['tabs']}
        self.assertEqual(tabs, {'a': 'page a', 'b': 'page b'})

    def diagnose(self, pid, tab, started):
        """What happened when a client gave up: did its request reach the server, does its page answer,
        does the daemon, and what is its main thread doing."""
        env = base.environment(self.profile, None, None)
        arrived = [(r.query.get('n'), round(r.t - started, 2)) for r in self.srv.requests('/page')]
        page = subprocess.run([base.UMBRA, 'eval', '--tab', tab, '--timeout', '5',
                               'return [document.readyState, location.href, document.title]'],
                              env=env, capture_output=True, text=True, timeout=20)
        status = subprocess.run([base.UMBRA, 'tabs', '--json'], env=env, capture_output=True, text=True, timeout=20)
        sample = subprocess.run(['sample', str(pid), '2', '-mayDie'], capture_output=True, text=True, timeout=30)
        main = sample.stdout.split('Thread_')[1][:4000] if 'Thread_' in sample.stdout else sample.stdout[:2000]
        return (f'/page requests (n, seconds after the opens): {arrived}\n'
                f'eval in {tab}: exit {page.returncode} {page.stdout.strip()} {page.stderr.strip()[-300:]}\n'
                f'tabs exit {status.returncode}: {status.stdout[:1500]} {status.stderr[-300:]}\nmain thread:\n{main}')

    def test_a_load_whose_web_process_stops_answering_moves_to_a_new_one(self):
        # A page script that holds its process for a minute stands in for a stuck web process
        # (seen on CI when several start at once: the request never leaves, scripts get no answer).
        served = []

        def stuck_once(h):
            served.append(h.req)
            h.reply(200, '<title>stuck</title><script>const t = Date.now(); while (Date.now() - t < 60000);</script>'
                    if len(served) == 1 else '<title>fresh</title>')
        self.srv.route('/stuck-once')(stuck_once)
        r = self.umbra('open', self.srv.url('/stuck-once'), '--json')
        self.assertExit(r, 0)
        self.assertEqual(json.loads(r.out)['title'], 'fresh')
        self.assertEqual(len(served), 2)
        self.assertLess(r.elapsed, 40)

    def test_five_concurrent_clients(self):
        self.assertExit(self.umbra('tabs'), 0)
        [pid] = daemon_pids(self.profile)
        started = time.monotonic()
        procs = [base.spawn('open', '--tab', f'c{n}', self.srv.url(f'/page?n={n}'), profile=self.profile) for n in range(5)]
        for n, proc in enumerate(procs):
            try:
                out, err = proc.communicate(timeout=75)  # past open's own 60 s, so its answer shows
            except subprocess.TimeoutExpired:
                self.fail(f'{proc.args[1:4]} gave no answer in 75 s\n{self.diagnose(pid, f"c{n}", started)}')
            if proc.returncode != 0:
                self.fail(f'{proc.args[1:4]} exited {proc.returncode}: {err.decode()}\n{self.diagnose(pid, f"c{n}", started)}')
        script = 'await new Promise(r => setTimeout(r, 300)); return location.search'
        procs = [base.spawn('eval', '--tab', f'c{n}', script, profile=self.profile) for n in range(5)]
        for n, proc in enumerate(procs):
            out, err = proc.communicate(timeout=60)
            self.assertEqual((proc.returncode, out), (0, f'?n={n}\n'.encode()), err)
        self.assertEqual(sorted(tab['tab'] for tab in self.json('tabs')['tabs']), [f'c{n}' for n in range(5)])
        self.assertEqual(daemon_pids(self.profile), [pid])

    def test_a_daemon_serves_only_its_own_profile(self):
        other = base.new_profile()
        self.assertExit(self.umbra('open', self.srv.url('/page?n=a')), 0)
        self.assertIsNone(self.status(other))
        r = self.umbra('tabs', profile=other)
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'no tabs\n')
        self.assertNotEqual(self.status(other)['pid'], self.status()['pid'])
        self.assertEqual([tab['title'] for tab in self.json('tabs')['tabs']], ['page a'])
        base.stop_daemons([other])

    def test_the_profile_flag_selects_the_profile_before_anything_else(self):
        # Regression (e6f3d13): --profile was applied after the environment was read, so the
        # default profile's daemon started. UMBRA_IDLE=2 bounds the damage should it regress.
        before = {pid for pid, name in base.daemons().items() if name == ''}
        r = self.umbra('--profile', self.profile, 'open', self.srv.url('/page?n=flag'), env={'UMBRA_PROFILE': '', 'UMBRA_IDLE': '2'})
        started = [pid for pid, name in base.daemons().items() if name == '' and pid not in before]
        for pid in started:
            os.kill(pid, signal.SIGKILL)  # never leave a daemon on the real store
        self.assertEqual(started, [], 'the default profile\'s daemon started')
        self.assertExit(r, 0)
        status = self.status()
        self.assertEqual(status['profile'], self.profile)
        self.assertEqual(daemon_pids(self.profile), [status['pid']])
        self.assertTrue((base.LOCKS / f'daemon-{self.profile}.log').exists(), 'the daemon should log to its own file')
        flagged = self.umbra('--profile', self.profile, 'status', '--json', env={'UMBRA_PROFILE': ''})
        self.assertEqual(json.loads(flagged.out)['pid'], status['pid'])


# MARK: Session commands

PAGE_A = """<!doctype html><title>Page A</title><p id=marker>alpha</p><div id=spinner>loading</div>
<a id=dl href="/files/report.bin" download="report.txt">report</a>
<a id=blank href="/b?from=blank" target=_blank>pop-up</a>
<script>
window.pageGlobal = 'from page';
setTimeout(() => {
  document.getElementById('spinner').remove();
  const late = document.createElement('p');
  late.id = 'late';
  late.textContent = 'late arrival';
  document.body.append(late);
  history.pushState({}, '', '/a?step=2');
}, 500);
</script>"""

# Page A, changing when the test lets /release answer instead of 500 ms after it loads: a wait the test
# starts is certain to start before the change, however slow the machine.
PAGE_HELD = PAGE_A.replace('setTimeout(() => {', 'fetch("/release").then(() => {').replace('}, 500);', '});')
assert PAGE_HELD != PAGE_A and 'setTimeout' not in PAGE_HELD

REPORT = os.urandom(64 << 10)

# What the page sees: its visibility, and whether ten animation frames arrive within 2 s.
VISIBLE = ('return [document.visibilityState, await new Promise(done => { let n = 0; '
           'const frame = () => ++n === 10 ? done(true) : requestAnimationFrame(frame); '
           'requestAnimationFrame(frame); setTimeout(() => done(false), 2000) })]')


class SessionCommandTests(SessionCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        srv.page('/a', PAGE_A)
        srv.page('/a-held', PAGE_HELD)
        srv.page('/review', '<script>window.sent=0</script><button id=send onclick="window.sent++">Send</button>')
        cls.release = threading.Event()  # answers /release; on its own after 10 s, so a failed test holds nothing

        @srv.route('/release')
        def release(h):
            cls.release.wait(10)
            h.reply(200, 'go', 'text/plain')
        srv.page('/b', '<title>Page B</title>')
        srv.page('/files/report.bin', REPORT, ctype='application/octet-stream')
        srv.page('/hop', '<title>hop</title><script>setTimeout(() => location.assign("/b?hopped"), 300)</script>')
        srv.page('/cookie', '<title>cookie</title>', headers=[('Set-Cookie', 'sid=COOKIEVALUE-5e1f; Path=/; Max-Age=600')])
        srv.page('/probe', 'ok', ctype='text/plain')
        srv.route('/stall')(lambda h: h.stall())
        srv.page('/busy', '<title>busy</title><script>let n = 0; const t = setInterval(() => '
                          '{ fetch("/probe?n=" + n++); if (n === 8) clearInterval(t) }, 100)</script>')
        cls.visits = {}

        @srv.route('/count')
        def count(h):
            cls.visits[h.req.query['k']] = cls.visits.get(h.req.query['k'], 0) + 1
            h.reply(200, f'<title>count {cls.visits[h.req.query["k"]]}</title>')

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def open(self, url, *flags, **kwargs):
        r = self.umbra('open', url, *flags, **kwargs)
        self.assertExit(r, 0)
        return r

    def eval(self, script, *flags, **kwargs):
        r = self.umbra('eval', script, *flags, **kwargs)
        self.assertExit(r, 0)
        return r.text.rstrip('\n')

    def test_open_a_url(self):
        url = self.srv.url('/a')
        r = self.open(url)
        self.assertEqual(r.text, f'Page A · {url} · HTTP 200\n')
        info = self.json('open', self.srv.url('/b'))
        self.assertEqual((info['tab'], info['title'], info['url'], info['status']), ('main', 'Page B', self.srv.url('/b'), 200))

    def test_open_a_file_path(self):
        page = self.tmp / 'local page.html'
        page.write_text('<title>From disk</title><p>file</p>')
        info = self.json('open', str(page))
        self.assertEqual(info['title'], 'From disk')
        self.assertEqual(info['url'], page.as_uri())

    def test_open_a_data_url(self):
        info = self.json('open', 'data:text/html,<title>Inline</title>')
        self.assertEqual(info['title'], 'Inline')

    def test_open_a_bare_host_and_port(self):
        for host in ['localhost', '127.0.0.1']:
            with self.subTest(host):
                info = self.json('open', f'{host}:{self.srv.port}/b')
                self.assertEqual((info['title'], info['url']), ('Page B', f'http://{host}:{self.srv.port}/b'))

    def test_open_new_skips_a_name_already_in_use(self):
        self.open(self.srv.url('/b?original'), '--tab', 'tab-2')
        self.eval('document.body.innerHTML = "<textarea></textarea>"')
        self.json('fill', 'textarea', 'Draft pending')
        opened = self.json('open', self.srv.url('/b?new'), '--new', '--agent', 'reader')['tab']
        self.assertNotEqual(opened, 'tab-2')
        self.assertEqual([(t['tab'], t['url'], t['current']) for t in self.json('tabs')['tabs']],
                         [('tab-2', self.srv.url('/b?original'), False), (opened, self.srv.url('/b?new'), True)])
        self.json('tab', 'close', opened, '--agent', 'reader')
        self.assertEqual(self.eval('return document.querySelector("textarea").value', '--tab', 'tab-2'), 'Draft pending')

    def test_anonymous_tab_skips_consecutive_explicit_names(self):
        for name in ('tab-3', 'tab-4'):
            self.json('tab', 'new', name)
        new = self.json('tab', 'new')['tab']
        self.assertNotIn(new, ['tab-3', 'tab-4'])
        self.assertEqual([t['tab'] for t in self.json('tabs')['tabs']], ['tab-3', 'tab-4', new])

    def test_popup_is_distinct_from_an_explicitly_named_opener(self):
        self.open(self.srv.url('/a'), '--tab', 'tab-2')
        self.eval('window.open("/b"); return true')
        popup = wait_for(lambda: [t for t in self.json('tabs')['tabs'] if t['title'] == 'Page B'], 5)
        self.assertTrue(popup)
        self.assertNotEqual(popup[0]['tab'], 'tab-2')
        self.assertEqual(self.eval('return document.title', '--tab', popup[0]['tab']), 'Page B')
        self.assertEqual(self.eval('return document.title', '--tab', 'tab-2'), 'Page A')

    def test_open_in_a_new_tab(self):
        self.open(self.srv.url('/a'))
        info = self.json('open', self.srv.url('/b'), '--new')
        self.assertNotEqual(info['tab'], 'main')
        tabs = self.json('tabs')['tabs']
        self.assertEqual([(t['tab'], t['title'], t['current']) for t in tabs],
                         [('main', 'Page A', False), (info['tab'], 'Page B', True)])

    def test_open_until(self):
        info = self.json('open', self.srv.url('/hop'), '--until', 'document.title == "Page B"')
        self.assertEqual((info['title'], info['url']), ('Page B', self.srv.url('/b?hopped')))
        r = self.umbra('open', self.srv.url('/a'), '--until', 'window.never === true', '--timeout', '1')
        self.assertTimedOut(r, 1)

    def test_back_forward_and_reload(self):
        k = os.urandom(4).hex()
        self.open(self.srv.url(f'/count?k={k}'))
        self.open(self.srv.url('/b'))
        self.assertEqual(self.json('back')['title'], 'count 1')
        self.assertEqual(self.json('forward')['title'], 'Page B')
        self.assertEqual(self.json('back')['url'], self.srv.url(f'/count?k={k}'))
        self.assertEqual(self.json('reload')['title'], 'count 2')
        self.assertEqual(self.visits[k], 2)

    def test_a_page_left_behind_is_not_kept_frozen_in_memory(self):
        # No back-forward cache: going back loads the page again (from the HTTP cache) rather than
        # thawing the old one, which would have stayed in memory all along.
        self.open(self.srv.url('/b'))
        self.eval('window.left = "still here"')
        self.open(self.srv.url('/a'))
        self.json('back')
        self.assertEqual(self.eval('return String(window.left)'), 'undefined')

    def test_back_with_nowhere_to_go_exits_4(self):
        self.open(self.srv.url('/b'))
        r = self.umbra('back')
        self.assertExit(r, 4)
        self.assertSays(r)

    def test_navigation_without_a_tab_exits_64(self):
        for command in ['back', 'forward', 'reload', 'eval']:
            with self.subTest(command):
                r = self.umbra(command, *(['return 1'] if command == 'eval' else []))
                self.assertExit(r, 64)
                self.assertSays(r)

    def test_tabs(self):
        self.assertEqual(self.umbra('tabs').text, 'no tabs\n')
        self.open(self.srv.url('/a'))
        self.assertEqual(self.json('tab', 'new', 'extra')['tab'], 'extra')
        self.assertEqual([(t['tab'], t['current']) for t in self.json('tabs')['tabs']], [('main', False), ('extra', True)])
        self.assertIn('* extra', self.umbra('tabs').text)
        self.assertEqual(self.json('tab', 'select', 'main')['title'], 'Page A')
        self.assertEqual(self.eval('return document.title'), 'Page A', 'commands act on the selected tab')
        self.assertEqual(self.umbra('tab', 'close', 'extra').text, 'closed extra\n')
        self.assertEqual([t['tab'] for t in self.json('tabs')['tabs']], ['main'])
        for args in [['new', 'main'], ['select', 'nosuch'], ['close', 'nosuch'], ['bogus']]:
            with self.subTest(args):
                r = self.umbra('tab', *args)
                self.assertExit(r, 64)
                self.assertSays(r)

    def test_commands_take_a_tab_by_name(self):
        self.open(self.srv.url('/a'), '--tab', 'left')
        self.open(self.srv.url('/b'), '--tab', 'right')
        self.assertEqual(self.eval('return document.title', '--tab', 'left'), 'Page A')
        self.assertEqual(self.eval('return document.title', '--tab', 'right'), 'Page B')
        r = self.umbra('eval', 'return 1', '--tab', 'nosuch')
        self.assertExit(r, 64)

    def test_eval_a_number_json_cannot_hold(self):
        # NaN and Infinity have no JSON form; the reply once made the daemon abort instead of answering.
        self.open(self.srv.url('/a'))
        for script, value in [('return NaN', None), ('return -Infinity', None), ('return [1, NaN]', [1, None]),
                              ('return parseFloat("x")', None)]:
            with self.subTest(script):
                self.assertEqual(self.json('eval', script)['value'], value)
        self.assertEqual([self.eval(s) for s in ['return NaN', 'return -Infinity', 'return Infinity']], ['NaN', '-Infinity', 'Infinity'])
        self.assertEqual(self.eval('return 6 * 7'), '42')  # the daemon is still there

    def test_eval(self):
        self.open(self.srv.url('/a'))
        self.assertEqual(self.eval('return window.pageGlobal'), 'from page')
        self.assertEqual(self.eval('await new Promise(r => setTimeout(r, 200)); return 6 * 7'), '42')
        self.assertEqual(self.eval('return {a: [1, "two"], b: "/x"}'), '{"a":[1,"two"],"b":"/x"}')
        self.assertEqual(self.json('eval', 'return [1, true, null]')['value'], [1, True, None])
        for args in [['-'], []]:
            with self.subTest(stdin=args):
                r = self.umbra('eval', *args, input='return document.title + "!"')
                self.assertExit(r, 0)
                self.assertEqual(r.text, 'Page A!\n')
        r = self.umbra('eval', 'throw new Error("kaboom")')
        self.assertExit(r, 2)
        self.assertSays(r, 'kaboom')

    def test_wait(self):
        k = os.urandom(3).hex()
        conditions = [['--selector', '#late'], ['--text', 'late arrival'], ['--url', 'step=2'], ['--url', r'/step=\d$/'],
                      ['--js', 'window.pageGlobal && document.querySelector("#late") !== null'], ['--gone', '#spinner']]
        for condition in conditions:
            with self.subTest(condition):
                self.release.clear()
                asked = len(self.srv.requests('/release'))
                self.open(self.srv.url(f'/a-held?k={k}'))
                self.srv.wait_for('/release', count=asked + 1)  # the page waits on the test
                waiting = base.spawn('wait', *condition, '--timeout', '10', '--json', profile=self.profile)
                # However slow the machine, the page can't change until the test says so: a wait that answers now is wrong.
                exited = wait_for(lambda: waiting.poll() is not None, 1)
                self.release.set()
                out, err = waiting.communicate(timeout=30)
                self.assertFalse(exited, f'returned before the page changed: {out!r} {err!r}')
                self.assertEqual(waiting.returncode, 0, err)
                self.assertEqual(json.loads(out)['url'], self.srv.url('/a?step=2'))
        r = self.umbra('wait', '--ms', '300')
        self.assertExit(r, 0)
        self.assertGreaterEqual(r.elapsed, 0.3)

    def test_wait_for_network_idle(self):
        self.open(self.srv.url('/busy'))
        self.assertExit(self.umbra('wait', '--idle', '--timeout', '20'), 0)
        probes = self.srv.requests('/probe')
        self.assertGreaterEqual(len(probes), 8)
        self.assertGreaterEqual(time.monotonic() - probes[-1].t, 0.4, 'returned while requests were still going')

    def test_wait_times_out_and_needs_a_condition(self):
        self.open(self.srv.url('/a'))
        for condition in [['--selector', '#never'], ['--text', 'never'], ['--url', 'never'], ['--gone', '#marker'], ['--js', 'false']]:
            with self.subTest(condition):
                self.assertTimedOut(self.umbra('wait', *condition, '--timeout', '1'), 1)
        r = self.umbra('wait')
        self.assertExit(r, 64)
        self.assertSays(r)

    def test_a_page_download_lands_in_the_profile_downloads_folder(self):
        self.open(self.srv.url('/a'))
        self.eval('document.getElementById("dl").click()')
        done = wait_for(lambda: [d for d in self.json('downloads')['downloads'] if d['state'] == 'complete'], 15, step=0.2)
        self.assertTrue(done, 'the download never completed')
        path = Path(done[0]['path'])
        self.assertEqual(path, base.DOWNLOADS / self.profile / 'report.txt')
        self.assertEqual(path.read_bytes(), REPORT)
        self.assertEqual(done[0]['bytes'], len(REPORT))

    def pdf_text(self, path):
        self.assertEqual(path.read_bytes()[:4], b'%PDF')
        return subprocess.run(['xcrun', 'swift', '-', str(path)], input=(
            'import Foundation\nimport PDFKit\n'
            'let file = URL(fileURLWithPath: CommandLine.arguments[1])\n'
            'print(PDFDocument(url: file)?.string ?? "")\n'
        ), capture_output=True, text=True, check=True, timeout=120).stdout

    def test_print_button_downloads_pdf(self):
        self.srv.page('/receipt', '<title>Store receipt</title><p>Receipt 735291</p>'
                      '<button onclick="window.print()">Print</button>')
        url = self.srv.url('/receipt')
        before = len(self.srv.requests())
        self.open(url)
        expected = []
        for name in ['Store receipt.pdf', 'Store receipt 2.pdf']:
            click = self.json('click', 'button')
            self.assertEqual((click['receipt']['downloads'], click['receipt']['complete']), (1, True))
            path = base.DOWNLOADS / self.profile / name
            entry = {'url': url, 'path': str(path), 'bytes': path.stat().st_size, 'state': 'complete'}
            self.assertEqual(click['downloads'], [entry])
            expected.append(entry)
            self.assertEqual(self.json('downloads')['downloads'], expected)
        self.assertIn('735291', self.pdf_text(Path(expected[0]['path'])))
        self.assertEqual([(r.method, r.path) for r in self.srv.requests()[before:]], [('GET', '/receipt')])

    def test_print_loop_on_load_saves_once(self):
        self.srv.page('/loop', '''<title>Ticket.pdf</title><p>Admission</p><script>
            onload = () => {
                window.print();
                if (location.hash) { window.finished = true; return; }
                fetch('/release').then(() => {
                    for (let i = 0; i < 6; i++) {
                        history.replaceState({}, '', '#copy' + i);
                        window.print();
                    }
                    location.reload();
                });
            };
        </script>''')
        self.release.clear()
        try:
            url = self.srv.url('/loop')
            self.open(url)
            first = wait_for(lambda: self.json('downloads')['downloads'], 15)
            path = base.DOWNLOADS / self.profile / 'Ticket.pdf'
            self.assertEqual(first, [{'url': url, 'path': str(path), 'bytes': path.stat().st_size, 'state': 'complete'}])
        finally:
            self.release.set()
        self.json('wait', '--js', 'window.finished && location.hash === "#copy5"')
        self.assertEqual(self.json('downloads')['downloads'], first)
        self.assertEqual(list(path.parent.glob('*.pdf')), [path])

    def test_click_without_print(self):
        self.open(self.srv.url('/review'))
        click = self.json('click', '#send')
        self.assertEqual((click['element'], click['trusted']), ('button "Send"', True))
        self.assertEqual((click['receipt']['downloads'], click['receipt']['complete']), (0, True))
        self.assertNotIn('downloads', click)
        self.assertNotIn('downloading', click)
        self.assertEqual(self.eval('return window.sent'), '1')
        self.assertEqual(self.json('downloads')['downloads'], [])
        self.assertEqual(self.umbra('downloads').text, 'no downloads\n')

    def pdfs(self):
        return sorted((base.DOWNLOADS / self.profile).glob('*.pdf'))

    def test_print_then_navigate(self):
        """A cross-site page that arrives during the print (UMBRA_FAULTS=slow-print holds it a second) is not saved."""
        @self.srv.route('/arriving')
        def arriving(h):
            time.sleep(0.4)
            h.reply(200, '<title>Next</title><p>Receipt 991234</p>')
        there = self.srv.url('/arriving', host='localhost')
        self.srv.page('/leave', '<title>Receipt</title><p>Receipt 583142</p><button onclick="'
                      f"location.href='{there}'; setTimeout(() => print(), 100)"
                      '">Print</button>')
        url = self.srv.url('/leave')
        self.assertExit(self.umbra('open', url, env={'UMBRA_FAULTS': 'slow-print=1'}), 0)
        click = self.json('click', 'button')
        failed = [{'url': url, 'state': 'failed', 'error': 'page changed before the PDF could be saved'}]
        self.assertEqual(click['downloads'], failed)
        self.assertEqual(self.eval('return document.title'), 'Next')
        self.assertEqual(self.json('downloads')['downloads'], failed)
        self.assertEqual(self.pdfs(), [])

    def test_print_that_never_ends_fails(self):
        self.srv.page('/stuck', '<title>Stuck</title><button onclick="print(); window.after = 1">Print</button>')
        url = self.srv.url('/stuck')
        # The first print would start 8 s in, during the second: it must not end that one.
        self.assertExit(self.umbra('open', url, env={'UMBRA_FAULTS': 'slow-print=8'}), 0)
        for _ in range(2):
            click = self.json('click', 'button')
            self.assertEqual(click['downloads'], [{'url': url, 'state': 'failed', 'error': 'the PDF took too long'}])
        self.assertEqual(self.eval('return window.after'), '1')
        self.assertEqual(self.pdfs(), [])

    def test_prints_never_overlap(self):
        """WebKit reports the end of each print 9 s late (UMBRA_FAULTS=late-print=9), after its time ran out."""
        self.srv.page('/late', '<title>Late</title><button onclick="print()">Print</button>')
        self.assertExit(self.umbra('open', self.srv.url('/late'), env={'UMBRA_FAULTS': 'late-print=9'}), 0)
        start = time.monotonic()
        errors = [self.json('click', 'button')['downloads'][0]['error'] for _ in range(2)]
        self.assertEqual(errors, ['the PDF took too long', 'an earlier print has not ended'])
        time.sleep(max(0, start + 12 - time.monotonic()))
        self.assertEqual(self.json('click', 'button')['downloads'][0]['error'], 'the PDF took too long')
        self.assertEqual(self.pdfs(), [])

    def test_timed_out_click_grants_no_print(self):
        self.srv.page('/granted', '<title>Granted</title><button>Send</button>')
        self.assertExit(self.umbra('open', self.srv.url('/granted'), env={'UMBRA_FAULTS': 'slow-print=3'}), 0)
        self.eval('setTimeout(() => { print(); setTimeout(() => { print(); window.finished = 1 }, 500) }, 500)')
        time.sleep(1)
        self.assertExit(self.umbra('click', 'button', '--timeout', '1'), 2)
        self.json('wait', '--js', 'window.finished')
        self.assertEqual(len(self.json('downloads')['downloads']), 1)
        self.assertEqual(len(self.pdfs()), 1)

    def test_click_waits_out_an_earlier_print(self):
        self.srv.page('/early', '<title>Early</title><p>Ticket</p><button onclick="window.sent = 1">Send</button>')
        self.assertExit(self.umbra('open', self.srv.url('/early'), env={'UMBRA_FAULTS': 'slow-print=2'}), 0)
        self.eval('setTimeout(() => print(), 500)')
        time.sleep(1)
        click = self.json('click', 'button')
        self.assertNotIn('downloads', click)
        self.assertNotIn('downloading', click)
        self.assertEqual(self.eval('return window.sent'), '1')
        self.assertEqual([d['state'] for d in self.json('downloads')['downloads']], ['complete'])

    def test_print_saves_what_was_swapped_in(self):
        self.srv.page('/swap', '''<title>Shop</title><style>.paper { display: none } @media print { .paper { display: block } }</style>
            <p>Catalogue 118</p><button onclick="const old = document.body.innerHTML;
            document.body.innerHTML = '<p>Receipt 640217</p><p class=paper>Paper 77</p>'; print();
            document.body.innerHTML = old">Print</button>''')
        self.open(self.srv.url('/swap'))
        saved, = self.json('click', 'button')['downloads']
        text = self.pdf_text(Path(saved['path']))
        self.assertIn('640217', text)
        self.assertIn('Paper 77', text)
        self.assertNotIn('Catalogue', text)
        self.assertIn('Catalogue 118', self.eval('return document.body.innerText'))

    def test_iframe_print_saves_the_frame(self):
        self.srv.page('/frame-print', '<title>Parent</title><p>Parent 118</p><iframe srcdoc="<p>Ticket 640217</p>"></iframe>'
                      '<button onclick="frames[0].print()">Print ticket</button>')
        self.open(self.srv.url('/frame-print'))
        saved, = self.json('click', 'button')['downloads']
        text = self.pdf_text(Path(saved['path']))
        self.assertIn('640217', text)
        self.assertNotIn('118', text)

    def test_popup_print_is_reported_by_the_opener(self):
        self.srv.page('/pop', '<title>Shop</title><button onclick="window.open(\'/pop-receipt\')">Print</button>')
        self.srv.page('/pop-receipt', '<title>Pop receipt</title><p>Receipt 640217</p><script>onload = () => print()</script>')
        self.open(self.srv.url('/pop'))
        click = self.json('click', 'button')
        self.assertIn('newTab', click)
        saved, = click['downloads']
        self.assertEqual((saved['state'], saved['url']), ('complete', self.srv.url('/pop-receipt')))
        self.assertIn('640217', self.pdf_text(Path(saved['path'])))
        self.assertEqual(self.json('downloads')['downloads'], [saved])
        self.assertEqual(self.json('downloads', '--tab', click['newTab'])['downloads'], [saved])

    def test_popup_that_prints_its_opener(self):
        self.srv.page('/shop', '<title>Shop</title><p>Receipt 640217</p><button onclick="window.open(\'/tools\')">Tools</button>')
        self.srv.page('/tools', '<title>Tools</title><p>Tools 118</p><button onclick="opener.print()">Print</button>')
        self.open(self.srv.url('/shop'))
        popup = self.json('click', 'button')['newTab']
        saved, = self.json('click', 'button', '--tab', popup)['downloads']
        self.assertEqual((saved['state'], saved['url']), ('complete', self.srv.url('/shop')))
        text = self.pdf_text(Path(saved['path']))
        self.assertIn('640217', text)
        self.assertNotIn('118', text)
        for tab in ['main', popup]:
            self.assertEqual(self.json('downloads', '--tab', tab)['downloads'], [saved])

    def test_nested_popup_print_is_reported_by_the_first_click(self):
        self.srv.page('/outer', '<title>Shop</title><button onclick="window.open(\'/middle\')">Print</button>')
        self.srv.page('/middle', '''<title>Middle</title><script>onload = () => {
            const w = window.open(''); w.document.write('<title>Inner</title><p>Receipt 640217</p>'); w.document.close();
            w.print(); w.close(); window.close() }</script>''')
        self.open(self.srv.url('/outer'))
        saved, = self.json('click', 'button')['downloads']
        self.assertEqual(saved['state'], 'complete')
        self.assertIn('640217', self.pdf_text(Path(saved['path'])))
        self.assertEqual(self.json('downloads')['downloads'], [saved])
        self.assertEqual(len(self.json('tabs')['tabs']), 1)

    def test_popup_that_prints_and_closes_itself(self):
        self.srv.page('/brief', '''<title>Shop</title><button onclick="const w = window.open('');
            w.document.write('<title>Brief</title><p>Receipt 640217</p>'); w.document.close(); w.print(); w.close()">Print</button>''')
        self.open(self.srv.url('/brief'))
        saved, = self.json('click', 'button')['downloads']
        self.assertEqual(saved['state'], 'complete')
        self.assertIn('640217', self.pdf_text(Path(saved['path'])))
        self.assertEqual(self.json('downloads')['downloads'], [saved])
        self.assertEqual(len(self.json('tabs')['tabs']), 1)

    def test_popups_share_one_print(self):
        self.srv.page('/many', '''<title>Shop</title><button onclick="for (let i = 0; i < 4; i++) {
            const w = window.open(''); w.document.write('<p>Copy ' + i); w.document.close(); w.print(); w.close() }
            window.finished = 1">Print</button>''')
        self.open(self.srv.url('/many'))
        self.assertEqual(len(self.json('click', 'button')['downloads']), 1)
        self.json('wait', '--js', 'window.finished')
        self.assertEqual(len(self.json('downloads')['downloads']), 1)
        self.assertEqual(len(self.pdfs()), 1)

    def test_act_submit_renews_the_print(self):
        self.srv.page('/act-print', '<title>Order</title><form aria-label=Order onsubmit="print(); return false">'
                      '<label>Item <input name=item required></label><button>Order</button></form>')
        self.open(self.srv.url('/act-print'))
        for count in [1, 2]:
            done = self.json('act', 'here', 'order', '--values', '{"item":"lamp"}', '--submit')
            self.assertTrue(done['submitted'])
            self.assertEqual([d['state'] for d in self.json('downloads')['downloads']], ['complete'] * count)

    def test_scratch_popup_does_not_print(self):
        self.srv.page('/scratch-pop', '<title>Scratch</title>')
        self.open(self.srv.url('/b'))  # without a daemon, a read opens no popups
        read = self.umbra('read', self.srv.url('/scratch-pop'), input=(
            "const w = open(''); if (!w) return 'refused'; w.document.write('<p>Copy'); w.document.close();"
            "w.print(); w.close(); return 'printed'"))
        self.assertExit(read, 0)
        self.assertEqual(read.text, 'printed\n')
        self.assertEqual(self.pdfs(), [])

    def test_scratch_read_does_not_print(self):
        self.open(self.srv.url('/b'))
        read = self.umbra('read', self.srv.url('/review'), input='window.print(); return window.sent')
        self.assertExit(read, 0)
        self.assertEqual(read.text, '0\n')
        self.assertEqual(self.json('downloads')['downloads'], [])
        self.assertEqual(list((base.DOWNLOADS / self.profile).glob('*.pdf')), [])

    def test_a_target_blank_link_opens_a_tab(self):
        self.open(self.srv.url('/a'))
        self.eval('document.getElementById("blank").click()')
        popped = wait_for(lambda: [t for t in self.json('tabs')['tabs'] if t['url'].endswith('/b?from=blank') and t['title']], 10, 0.2)
        self.assertTrue(popped, self.json('tabs'))
        self.assertEqual(popped[0]['title'], 'Page B')
        self.assertEqual(len(self.json('tabs')['tabs']), 2)

    def test_script_act_here_never_sends_the_other_order_during_handoff(self):
        for name in ['review', 'other']:
            self.srv.page('/' + name + '-order', f'<form aria-label=Order method=post action=/send-{name}>'
                          '<label>Size <select name=size><option value="">Pick</option>'
                          '<option value=l>Large</option></select></label><button>Order</button></form>')
            self.srv.page('/send-' + name, '<title>Ordered</title>')
            self.open(self.srv.url('/' + name + '-order'), '--tab', name)
        self.release.clear()
        try:
            self.eval('fetch("/release").then(() => window.done = true); return true', '--tab', 'review')
            handoff = base.spawn('handoff', 'Review order', '--tab', 'review', '--until', 'window.done',
                                 '--timeout', '15', profile=self.profile)
            self.assertTrue(wait_for(lambda: shown(daemon_of(self.profile)), 5))
            refused = self.umbra('script', '--tab', 'review',
                                 'await umbra.act("here", "order", {values:{size:"l"}, submit:true})',
                                 '--timeout', '5', guard=False, timeout=8)
            self.assertIsNone(handoff.poll())
        finally:
            self.release.set()
        _, err = handoff.communicate(timeout=10)
        self.assertEqual(handoff.returncode, 0, err)
        self.assertInvisible(self.profile, 'handoff ended', settle=3)
        self.assertEqual(self.srv.requests('/send-other'), [])
        self.assertEqual(self.srv.requests('/send-review'), [])
        self.assertNotEqual(refused.code, 0)
        self.assertSays(refused, 'under human control')

    def test_handoff_that_is_already_done_returns_at_once_and_hides_again(self):
        self.open(self.srv.url('/a'))
        before = front_pid()
        r = self.umbra('handoff', 'nothing to do', '--until', 'true', '--timeout', '10', settle=1)
        self.assertExit(r, 0)
        self.assertLess(r.elapsed, 5)
        self.assertIn('Page A', r.text)
        if not is_umbra(before):  # when an Umbra holds the front (a bug the guard reports), there is nothing to restore
            self.assertEqual(front_pid(), before, 'the app that was in front should be in front again')
        self.assertEqual(self.eval(VISIBLE), '["visible",true]', 'the tab must look visible to its page again')

    @unittest.skipUnless(base.window_server(), 'no window server (not in an Aqua session)')
    def test_a_handoff_that_times_out_hides_its_window_again(self):
        # Also proves the guard can see a window: a handoff really shows one, for a moment.
        self.open(self.srv.url('/a'))
        for until in [['--until', 'false'], []]:
            with self.subTest(until=until):
                proc = base.spawn('handoff', 'look', *until, '--timeout', '2', profile=self.profile)
                pids = daemon_of(self.profile)
                seen = wait_for(lambda: shown(pids), 5)
                self.assertBackground()
                out, err = proc.communicate(timeout=30)
                self.assertTrue(seen, 'the handoff window never showed')
                self.assertEqual(proc.returncode, 2, err)
                self.assertInvisible(self.profile, 'handoff timed out', settle=3)  # 1 s was short under 3 full suites at once
                self.assertEqual(self.eval(VISIBLE), '["visible",true]')

    def assertAnsweredOrQueued(self, proc, request):
        def ready():
            return proc.poll() is not None or any(item['request'] == request and item['state'] == 'queued'
                                                 for item in self.json('tasks', guard=False)['pending'])
        self.assertTrue(wait_for(ready, 4), request)

    def assertHandoffRefusesClick(self, cancel):
        owner = ['--agent', 'alice', '--task', 'review']
        tab = ['--tab', 'draft', *owner]
        self.open(self.srv.url('/b'), '--tab', 'other')
        self.open(self.srv.url('/review'), *tab)
        self.json('lease', *tab)
        handoff = base.spawn('handoff', 'Review draft', *tab, '--request', 'review', '--timeout', '6', profile=self.profile)
        self.assertTrue(wait_for(lambda: shown(daemon_of(self.profile)), 5), 'the handoff window never showed')
        click = base.spawn('click', '#send', *tab, '--request', 'send', '--timeout', '12', profile=self.profile)

        # On the old daemon the click queues. End the handoff with that click still live to expose a late send.
        self.assertAnsweredOrQueued(click, 'send')
        self.assertEqual(self.eval('return document.title', '--tab', 'other', guard=False), 'Page B')
        during = click.poll()
        self.assertIsNone(handoff.poll())
        if cancel:
            self.assertTrue(self.json('cancel', 'review', *owner, guard=False)['wasRunning'])
        _, end_error = handoff.communicate(timeout=10)
        _, click_error = click.communicate(timeout=15)
        self.assertEqual(handoff.returncode, 2, end_error)
        self.assertRegex(end_error, b'cancelled' if cancel else b'deadline|timed out')
        self.assertInvisible(self.profile, 'handoff ended', settle=3)
        self.assertEqual(self.eval('return window.sent', *tab), '0', 'the old click sent the draft')
        self.assertEqual(during, 1, click_error)
        self.assertIn(b'under human control', click_error)
        self.assertIn(b'snapshot', click_error)
        self.assertExit(self.umbra('click', '#send', *tab), 0)
        self.assertEqual(self.eval('return window.sent', *tab), '1')

    def test_click_during_handoff_does_not_fire_after_timeout(self):
        self.assertHandoffRefusesClick(cancel=False)

    def test_click_during_handoff_does_not_fire_after_cancel(self):
        self.assertHandoffRefusesClick(cancel=True)

    def test_click_queued_behind_handoff_runs_only_if_already_done(self):
        def submit(request, state, *args):
            proc = base.spawn(*args, '--request', request, '--timeout', '20', profile=self.profile)
            self.assertTrue(wait_for(lambda: any(item['request'] == request and item['state'] == state
                                                 for item in self.json('tasks')['pending']), 5), request)
            return proc

        for until in ['true', 'false']:
            with self.subTest(until=until):
                self.open(self.srv.url(f'/review?until={until}'))
                block = submit('block', 'running', 'wait', '--js', 'false')
                handoff = submit('review', 'queued', 'handoff', 'Review draft', '--until', until)
                click = submit('send', 'queued', 'click', '#send')
                self.assertTrue(self.json('cancel', 'block', guard=False)['wasRunning'])
                block.communicate(timeout=5)
                self.assertEqual(block.returncode, 2)
                if until == 'false':
                    self.assertTrue(wait_for(lambda: shown(daemon_of(self.profile)), 5))
                    self.assertTrue(self.json('cancel', 'review', guard=False)['wasRunning'])
                _, end_error = handoff.communicate(timeout=8)
                _, click_error = click.communicate(timeout=8)
                self.assertInvisible(self.profile, 'queued handoff ended', settle=3)
                if until == 'true':
                    self.assertEqual(handoff.returncode, 0, end_error)
                    self.assertEqual(click.returncode, 0, click_error)
                    self.assertEqual(self.eval('return window.sent'), '1')
                else:
                    self.assertEqual(handoff.returncode, 2, end_error)
                    self.assertEqual(self.eval('return window.sent'), '0', 'the queued click sent the draft')
                    self.assertEqual(click.returncode, 1, click_error)
                    self.assertIn(b'under human control', click_error)
                    self.assertIn(b'snapshot', click_error)

    def test_interrupting_one_observer_cannot_let_a_queued_batch_read_during_handoff(self):
        self.open(self.srv.url('/a'), '--tab', 'other', env={'UMBRA_ACTIVE': '1'})
        self.open(self.srv.url('/review'), '--tab', 'review')
        self.release.clear()
        self.eval('fetch("/release").then(() => window.ready = true); return true', '--tab', 'other')

        def pending(command, state):
            return any(item['command'] == command and item['state'] == state for item in self.json('tasks')['pending'])

        waiting = base.spawn('events', 'review', '--kind', 'url', '--wait', '20', '--timeout', '25',
                             profile=self.profile)
        try:
            self.assertTrue(wait_for(lambda: pending('events', 'running'), 5))
            # The first event read finishes synchronously while handoff checks its condition.
            # This leaves the read on review pending when the old observer is interrupted.
            steps = [{'command': 'wait', 'args': {'tab': 'other', 'js': 'window.ready'}},
                     {'command': 'events', 'args': {'target': 'other'}},
                     {'command': 'events', 'args': {'target': 'review'}}]
            batch = base.spawn('batch', json.dumps(steps), '--timeout', '22', profile=self.profile)
            self.assertTrue(wait_for(lambda: pending('wait', 'running'), 5))
            handoff = base.spawn('handoff', 'Review', '--tab', 'review', '--request', 'handoff',
                                 '--until', 'false', '--timeout', '15', profile=self.profile)
            self.assertTrue(wait_for(lambda: pending('handoff', 'queued'), 5))
        finally:
            self.release.set()
        self.assertTrue(wait_for(lambda: shown(daemon_of(self.profile)), 5))
        self.assertTrue(self.json('cancel', 'handoff', guard=False)['wasRunning'])
        handoff.communicate(timeout=6)
        _, waiter_error = waiting.communicate(timeout=25)
        _, error = batch.communicate(timeout=23)
        self.assertInvisible(self.profile, 'handoff cancelled', settle=3)
        self.assertEqual(waiting.returncode, 1, waiter_error)
        self.assertNotEqual(batch.returncode, 0)
        self.assertIn(b'under human control', error)

    def test_handoff_interrupts_observers_of_its_tab_only(self):
        self.open(self.srv.url('/review'), '--tab', 'review')
        self.open(self.srv.url('/review'), '--new', '--tab', 'other')
        self.release.clear()
        self.eval('fetch("/release").then(() => window.done = true); return true', '--tab', 'review')
        waiting = base.spawn('events', 'review', '--kind', 'url', '--wait', '12', '--request', 'previous',
                             '--timeout', '17', profile=self.profile)
        try:
            self.assertTrue(wait_for(lambda: any(item['request'] == 'previous' and item['state'] == 'running'
                                                 for item in self.json('tasks')['pending']), 5))
            handoff = base.spawn('handoff', 'Review order', '--tab', 'review', '--until', 'window.done',
                                 '--timeout', '15', profile=self.profile)
            self.assertTrue(wait_for(lambda: shown(daemon_of(self.profile)), 5))
            later = self.umbra('events', 'review', guard=False)
            other = self.json('events', 'other', guard=False)
            interrupted = wait_for(lambda: waiting.poll() is not None, 2)
            self.assertIsNone(handoff.poll())
        finally:
            self.release.set()
            if waiting.poll() is None:
                self.umbra('cancel', 'previous', guard=False)
        _, err = handoff.communicate(timeout=10)
        _, waiter_error = waiting.communicate(timeout=5)
        self.assertEqual(handoff.returncode, 0, err)
        self.assertInvisible(self.profile, 'handoff ended', settle=3)
        self.assertIn('cursor', self.json('events', 'review'))
        self.assertIn('cursor', other)
        self.assertExit(later, 1)
        self.assertSays(later, 'under human control')
        self.assertTrue(interrupted)
        self.assertEqual(waiting.returncode, 1, waiter_error)
        self.assertIn(b'under human control', waiter_error)

    def test_script_refusal_during_handoff_omits_the_page(self):
        self.open(self.srv.url('/review'), '--tab', 'draft')
        self.release.clear()
        try:
            self.eval('document.querySelector("#send").textContent = "Review copy"; '
                      'fetch("/release").then(() => window.done = true); return true', '--tab', 'draft')
            handoff = base.spawn('handoff', 'Review draft', '--tab', 'draft', '--until', 'window.done',
                                 '--timeout', '15', profile=self.profile)
            self.assertTrue(wait_for(lambda: shown(daemon_of(self.profile)), 5))
            refused = self.umbra('script', '--tab', 'draft', 'await umbra.click("#send")',
                                 '--timeout', '5', guard=False, timeout=8)
            self.assertIsNone(handoff.poll())
        finally:
            self.release.set()
        _, err = handoff.communicate(timeout=10)
        self.assertEqual(handoff.returncode, 0, err)
        self.assertInvisible(self.profile, 'handoff condition met', settle=3)
        self.assertEqual(self.eval('return window.sent', '--tab', 'draft'), '0')
        self.assertIn('Review copy', self.umbra('observe', '--tab', 'draft').text)
        self.assertNotEqual(refused.code, 0)
        self.assertSays(refused, 'under human control', 'snapshot')
        self.assertNotIn('page:', refused.err)
        self.assertNotIn('Review copy', refused.err + refused.text)

    def test_act_here_during_handoff_cannot_wait_for_a_slot_then_submit(self):
        self.srv.page('/checkout', '<form method=post action=/review-order aria-label="Order">'
                      '<label>Size <select name=size><option value="">Pick</option><option value=l>Large</option></select></label>'
                      '<button>Order</button></form>')
        self.srv.page('/review-order', '<title>Ordered</title>')
        self.open(self.srv.url('/checkout'), env={'UMBRA_ACTIVE': '1'})
        self.assertEqual(self.json('runtime')['limits']['active'], 1)
        order = ['act', 'here', 'order', '--values', '{"size":"l"}', '--submit', '--timeout', '15']
        handoff = base.spawn('handoff', 'Review order', '--request', 'review', '--timeout', '12', profile=self.profile)
        self.assertTrue(wait_for(lambda: shown(daemon_of(self.profile)), 5))
        act = base.spawn(*order, '--request', 'order', profile=self.profile)
        self.assertAnsweredOrQueued(act, 'order')
        during = act.poll()
        self.assertTrue(self.json('cancel', 'review', guard=False)['wasRunning'])
        _, end_error = handoff.communicate(timeout=8)
        _, act_error = act.communicate(timeout=18)
        self.assertEqual(handoff.returncode, 2, end_error)
        self.assertInvisible(self.profile, 'handoff cancelled', settle=3)
        self.assertEqual(self.srv.requests('/review-order'), [], 'the refused order was submitted')
        self.assertEqual(during, 1, act_error)
        self.assertIn(b'under human control', act_error)
        self.assertIn(b'snapshot', act_error)
        self.assertTrue(self.json(*order)['submitted'])
        self.assertEqual([r.method for r in self.srv.requests('/review-order')], ['POST'])

    def test_cancelled_initial_handoff_check_cannot_take_over_later(self):
        self.open(self.srv.url('/review'))
        self.release.clear()
        asked = len(self.srv.requests('/release'))
        until = "(await fetch('/release').catch(() => {}), window.checked = true, false)"
        handoff = base.spawn('handoff', 'Review draft', '--until', until, '--request', 'review',
                             '--timeout', '15', profile=self.profile)
        try:
            self.srv.wait_for('/release', count=asked + 1, timeout=5)
            self.assertTrue(self.json('cancel', 'review', guard=False)['wasRunning'])
        finally:
            self.release.set()
        _, err = handoff.communicate(timeout=8)
        self.assertEqual(handoff.returncode, 2, err)
        self.assertExit(self.umbra('wait', '--js', 'window.checked', '--timeout', '5'), 0)
        self.assertExit(self.umbra('click', '#send'), 0)
        self.assertEqual(self.eval('return window.sent'), '1')

    def test_handoff_does_not_reopen_a_popup_closed_during_its_initial_check(self):
        self.open(self.srv.url('/a'), '--tab', 'parent')
        self.eval('window.child = window.open("/b")', '--tab', 'parent')
        popup = wait_for(lambda: [t for t in self.json('tabs')['tabs'] if t['title'] == 'Page B'], 5)
        self.assertTrue(popup)
        self.release.clear()
        asked = len(self.srv.requests('/release'))
        handoff = base.spawn('handoff', 'Review', '--tab', popup[0]['tab'], '--timeout', '9',
                             '--until', "(await fetch('/release'), false)", profile=self.profile)
        try:
            self.srv.wait_for('/release', count=asked + 1, timeout=5)
            self.eval('window.child.close()', '--tab', 'parent', guard=False)
            self.assertTrue(wait_for(lambda: len(self.json('status', guard=False)['tabs']) == 1, 3))
        finally:
            self.release.set()
        _, err = handoff.communicate(timeout=12)
        self.assertEqual(handoff.returncode, 4, err)
        self.assertIn(b'closed', err)
        self.assertInvisible(self.profile, 'popup closed')

    def test_form_discovery_keeps_its_tab_until_it_finishes(self):
        self.srv.page('/before-order', '<title>Delivery</title><form aria-label=Order method=post action=/placed>'
                      '<label>Size <select name=size><option value="">Pick</option><option value=l>Large</option></select></label>'
                      '<button>Order</button></form><img src=/release>')
        self.srv.page('/placed', '<title>Ordered</title>')
        self.open(self.srv.url('/a'), '--tab', 'parent')
        self.release.clear()
        asked = len(self.srv.requests('/release'))
        try:
            self.eval('window.child = window.open("/before-order")', '--tab', 'parent')
            self.srv.wait_for('/release', count=asked + 1, timeout=5)
            popup, = [t['tab'] for t in self.json('tabs')['tabs'] if t['tab'] != 'parent']
            act = base.spawn('act', 'here', 'order', '--values', '{"size":"l"}', '--submit', '--tab', popup,
                             '--request', 'order', '--timeout', '15', profile=self.profile)
            self.assertTrue(wait_for(lambda: any(j['request'] == 'order' and j['state'] == 'running'
                                                 for j in self.json('tasks')['pending']), 4))
            # Even a read must not replace the order's hold while it waits for the page.
            downloads = base.spawn('downloads', '--tab', popup, '--request', 'files',
                                   '--timeout', '18', profile=self.profile)
            self.assertAnsweredOrQueued(downloads, 'files')
            result = self.umbra('handoff', 'Review', '--tab', popup, '--timeout', '3',
                                '--until', '(window.checks = (window.checks || 0) + 1, window.checks > 1)', guard=False)
            self.assertIsNone(act.poll())
        finally:
            self.release.set()
        _, err = act.communicate(timeout=18)
        _, files_err = downloads.communicate(timeout=20)
        self.assertEqual(downloads.returncode, 0, files_err)
        self.assertExit(result, 1)
        self.assertSays(result, 'busy')
        self.assertEqual(act.returncode, 0, err)
        self.assertEqual([r.method for r in self.srv.requests('/placed')], ['POST'])

    def test_popup_close_during_navigation_rejects_queued_lease_before_name_reuse(self):
        self.open(self.srv.url('/a'), '--tab', 'opener')
        self.eval('window.child = window.open("/a"); return !!window.child', '--tab', 'opener')
        self.json('wait', '--tab', 'opener', '--timeout', '5', '--js',
                  'child.location.pathname === "/a" && child.document.readyState === "complete"')
        popup, = [row['tab'] for row in self.json('tabs')['tabs'] if row['tab'] != 'opener']

        previous = len(self.srv.requests('/release'))
        self.release.clear()
        lease = None
        opening = base.spawn('open', self.srv.url('/release'), '--tab', popup, '--timeout', '20',
                             profile=self.profile)
        try:
            self.assertTrue(wait_for(lambda: len(self.srv.requests('/release')) > previous, 5))
            lease = base.spawn('lease', '--tab', popup, '--agent', 'first', '--request', 'claim',
                               '--timeout', '15', profile=self.profile)
            self.assertTrue(wait_for(lambda: any(job['request'] == 'claim' and job['state'] == 'queued'
                                                 for job in self.json('tasks')['pending']), 5))
            # The opener can close its popup while a tab close command would wait behind open.
            self.eval('window.child.close(); return true', '--tab', 'opener')
            self.assertTrue(wait_for(lambda: opening.poll() is not None, 5))
        finally:
            self.release.set()
            _, open_error = opening.communicate(timeout=10)
            if lease is not None:
                _, lease_error = lease.communicate(timeout=16)
        self.assertEqual(opening.returncode, 4, open_error)
        self.assertIn(b'closed', open_error)
        replacement = self.umbra('open', self.srv.url('/a'), '--new', '--tab', popup, '--agent', 'second')
        self.assertExit(replacement, 0)
        self.assertEqual(lease.returncode, 64, lease_error)
        self.assertIn(b'closed', lease_error)

    def test_form_discovery_reports_the_popup_closed_while_loading(self):
        self.srv.page('/order-close', '<form aria-label=Order method=post action=/lost-order>'
                      '<input name=item><button>Order</button></form><img src=/release>')
        self.open(self.srv.url('/a'), '--tab', 'parent')
        self.release.clear()
        asked = len(self.srv.requests('/release'))
        try:
            self.eval('window.child = window.open("/order-close")', '--tab', 'parent')
            self.srv.wait_for('/release', count=asked + 1, timeout=5)
            popup, = [t['tab'] for t in self.json('tabs')['tabs'] if t['tab'] != 'parent']
            act = base.spawn('act', 'here', 'order', '--values', '{"item":"apple"}', '--submit', '--tab', popup,
                             '--request', 'order', '--timeout', '8', profile=self.profile)
            self.assertTrue(wait_for(lambda: any(j['request'] == 'order' and j['state'] == 'running'
                                                 for j in self.json('tasks')['pending']), 4))
            self.eval('window.child.close()', '--tab', 'parent')
            _, err = act.communicate(timeout=10)
        finally:
            self.release.set()
        self.assertEqual(act.returncode, 4, err)
        self.assertIn(b'closed', err)
        self.assertEqual(self.srv.requests('/lost-order'), [])

    def test_form_discovery_rechecks_a_lease_acquired_while_queued(self):
        self.srv.page('/delivery', '<form aria-label=Delivery><input name=item><button>Order</button></form>')
        self.open(self.srv.url('/delivery'), '--tab', 'shop', env={'UMBRA_ACTIVE': '1'})
        wait = base.spawn('wait', '--js', 'false', '--tab', 'shop', '--timeout', '15',
                          '--request', 'hold', profile=self.profile)
        self.assertTrue(wait_for(lambda: any(j['request'] == 'hold' and j['state'] == 'running'
                                             for j in self.json('tasks')['pending']), 4))
        lease = base.spawn('lease', '--agent', 'alice', '--tab', 'shop', '--request', 'take', profile=self.profile)
        self.assertAnsweredOrQueued(lease, 'take')
        act = base.spawn('act', 'here', 'unknown', '--tab', 'shop', '--agent', 'bob',
                         '--request', 'read', profile=self.profile)
        self.assertAnsweredOrQueued(act, 'read')
        self.assertTrue(self.json('cancel', 'hold')['wasRunning'])
        wait.communicate(timeout=6)
        _, lease_err = lease.communicate(timeout=8)
        _, err = act.communicate(timeout=10)
        self.assertEqual(lease.returncode, 0, lease_err)
        self.assertEqual(act.returncode, 64, err)
        self.assertIn(b'leased', err)
        self.assertNotIn(b'delivery', err.lower())

    def test_handoff_refuses_changes_to_all_tabs_from_another_tab(self):
        self.open(self.srv.url('/a'), '--tab', 'other', env={'UMBRA_ACTIVE': '1'})
        self.open(self.srv.url('/review'), '--tab', 'draft')
        handoff = base.spawn('handoff', 'Review', '--tab', 'draft', '--request', 'review',
                             '--timeout', '12', profile=self.profile)
        self.assertTrue(wait_for(lambda: shown(daemon_of(self.profile)), 5))
        block = base.spawn('block', 'scripts', '--all', '--tab', 'other', '--request', 'block',
                           '--timeout', '15', profile=self.profile)
        self.assertAnsweredOrQueued(block, 'block')
        self.assertTrue(self.json('cancel', 'review', guard=False)['wasRunning'])
        handoff.communicate(timeout=6)
        _, err = block.communicate(timeout=12)
        self.assertEqual(handoff.returncode, 2)
        self.assertInvisible(self.profile, 'handoff cancelled', settle=3)
        self.assertEqual(self.json('block', '--tab', 'draft')['blocked'], [])
        self.assertEqual(block.returncode, 1, err)
        self.assertIn(b'under human control', err)
        self.assertEqual(self.json('block', 'scripts', '--tab', 'other')['blocked'], ['scripts'])

    def test_batch_started_during_handoff_cannot_send_after_handback(self):
        self.open(self.srv.url('/a'), '--tab', 'other', env={'UMBRA_ACTIVE': '1'})
        self.open(self.srv.url('/review'), '--tab', 'draft')
        handoff = base.spawn('handoff', 'Review', '--tab', 'draft', '--request', 'review',
                             '--timeout', '12', profile=self.profile)
        self.assertTrue(wait_for(lambda: shown(daemon_of(self.profile)), 5))
        steps = [{'command': 'wait', 'args': {'tab': 'other', 'js': 'true'}},
                 {'command': 'click', 'args': {'tab': 'draft', 'target': '#send'}}]
        batch = base.spawn('batch', json.dumps(steps), '--timeout', '18', profile=self.profile)
        self.assertTrue(wait_for(lambda: batch.poll() is not None or any(j['command'] == 'wait' and j['state'] == 'queued'
                                  for j in self.json('tasks', guard=False)['pending']), 5))
        self.assertTrue(self.json('cancel', 'review', guard=False)['wasRunning'])
        handoff.communicate(timeout=6)
        _, err = batch.communicate(timeout=20)
        self.assertEqual(handoff.returncode, 2)
        self.assertInvisible(self.profile, 'handoff cancelled', settle=3)
        self.assertEqual(self.eval('return window.sent', '--tab', 'draft'), '0')
        self.assertNotEqual(batch.returncode, 0)
        self.assertIn(b'handoff', err)
        self.assertExit(self.umbra('batch', json.dumps(steps)), 0)
        self.assertEqual(self.eval('return window.sent', '--tab', 'draft'), '1')

    def test_batch_cannot_click_a_popup_created_during_a_later_handoff(self):
        start = threading.Event()

        @self.srv.route('/handback-start')
        def show_popup(h):
            h.reply(200 if start.wait(15) else 408)

        self.srv.page('/handback-parent', '''<title>Parent</title><script>
            fetch('/handback-start').then(r => r.ok && window.open('/handback-popup'));
            </script>''')
        self.srv.page('/handback-popup', '''<title>Popup</title>
            <button id=send onclick="window.sent = true">Send</button>
            <script>window.sent = false; window.opener.popupReady = true;</script>''')
        self.open(self.srv.url('/handback-parent'))
        self.release.clear()
        self.open(self.srv.url('/a-held'), '--tab', 'other')
        # The third tab doesn't exist when this batch starts.
        steps = [{'command': 'wait', 'args': {'tab': 'other', 'selector': '#late', 'timeout': 15}},
                 {'command': 'click', 'args': {'tab': 'tab-3', 'target': '#send'}}]
        batch = base.spawn('batch', json.dumps(steps), profile=self.profile)
        try:
            self.assertTrue(wait_for(lambda: any(row['command'] == 'wait' and row['state'] == 'running'
                                                 for row in self.json('tasks')['pending']), 3))
            handoff = base.spawn('handoff', 'inspect the popup', '--tab', 'main', '--until', 'window.popupReady',
                                 '--timeout', '6', profile=self.profile)
            self.assertTrue(wait_for(lambda: shown(daemon_of(self.profile)), 3))
            start.set()
            handoff.communicate(timeout=10)
            self.assertEqual(handoff.returncode, 0)
            self.assertIsNone(batch.poll(), 'the wait must outlast the handoff')
        finally:
            start.set()
            self.release.set()
            _, err = batch.communicate(timeout=20)
        self.assertInvisible(self.profile, 'popup handed back', settle=2)
        self.assertEqual(self.eval('return window.sent', '--tab', 'tab-3'), 'false')
        self.assertNotEqual(batch.returncode, 0)
        self.assertIn(b'handoff', err)
        self.assertExit(self.umbra('click', '#send', '--tab', 'tab-3'), 0)
        self.assertEqual(self.eval('return window.sent', '--tab', 'tab-3'), 'true')

    def test_batch_can_continue_after_its_own_completed_handoff(self):
        self.open(self.srv.url('/review'), '--tab', 'draft')
        steps = [{'command': 'handoff', 'args': {'tab': 'draft', 'message': 'Review',
                                                'until': '(window.checks = (window.checks || 0) + 1, window.checks > 1)'}},
                 {'command': 'click', 'args': {'tab': 'draft', 'target': '#send'}}]
        result = self.json('batch', json.dumps(steps), '--timeout', '12', guard=False)
        self.assertTrue(result['completed'])
        self.assertInvisible(self.profile, 'review completed', settle=3)
        self.assertEqual(self.json('eval', 'return [window.checks > 1, window.sent]', '--tab', 'draft')['value'], [True, 1])

    def test_cancelling_a_form_while_waiting_for_discovery_never_submits(self):
        self.srv.page('/order-held', '<form aria-label=Order method=post action=/after-cancel>'
                      '<label>Size <select name=size><option value="">Pick</option><option value=l>Large</option></select></label>'
                      '<button>Order</button></form><img src=/release>')
        self.srv.page('/after-cancel', '<title>Placed</title>')
        self.open(self.srv.url('/a'), '--tab', 'parent')
        self.release.clear()
        asked = len(self.srv.requests('/release'))
        try:
            self.eval('window.child = window.open("/order-held")', '--tab', 'parent')
            self.srv.wait_for('/release', count=asked + 1, timeout=5)
            popup, = [t['tab'] for t in self.json('tabs')['tabs'] if t['tab'] != 'parent']
            act = base.spawn('act', 'here', 'order', '--values', '{"size":"l"}', '--submit', '--tab', popup,
                             '--request', 'order', '--timeout', '15', profile=self.profile)
            self.assertTrue(wait_for(lambda: any(j['request'] == 'order' and j['state'] == 'running'
                                                 for j in self.json('tasks')['pending']), 4))
            self.assertTrue(self.json('cancel', 'order')['wasRunning'])
            _, err = act.communicate(timeout=6)
            self.assertEqual(act.returncode, 2, err)
        finally:
            self.release.set()
        # Observe from the opener so the check itself cannot interrupt a late continuation.
        self.assertExit(self.umbra('wait', '--js', "window.child.document.readyState == 'complete'", '--tab', 'parent'), 0)
        self.assertEqual(self.eval('return window.child.document.querySelector("select")?.value', '--tab', 'parent'), '')
        self.assertEqual(self.srv.requests('/after-cancel'), [])

    def test_a_recording_does_not_prevent_handoff_or_capture_the_review(self):
        self.open(self.srv.url('/a'))
        frames = self.tmp / 'frames'
        self.json('record', 'start', '--path', str(frames), '--fps', '2', '--seconds', '30')
        self.assertTrue(wait_for(lambda: self.json('record', 'status')['frames'] > 0, 5))
        self.json('handoff', 'Review', '--until', 'true', '--timeout', '5')
        self.assertFalse(self.json('record', 'status')['finished'])

        handoff = base.spawn('handoff', 'Review', '--request', 'review', '--timeout', '12', profile=self.profile)
        try:
            self.assertTrue(wait_for(lambda: shown(daemon_of(self.profile)), 5))
            manifest = frames / 'recording.json'
            self.assertTrue(wait_for(lambda: json.loads(manifest.read_text())['finished'], 4))
            self.assertIsNone(handoff.poll())
            self.assertTrue(self.json('cancel', 'review', guard=False)['wasRunning'])
        finally:
            handoff.communicate(timeout=15)
        self.assertNotEqual(handoff.returncode, 0)
        self.assertInvisible(self.profile, 'recording tab handed back', settle=3)
        self.assertTrue(self.json('record', 'status')['finished'])

    def test_a_brief_handoff_stops_recording_before_its_next_frame(self):
        self.open(self.srv.url('/a'))
        frames = self.tmp / 'frames'
        self.json('record', 'start', '--path', str(frames), '--fps', '0.1', '--seconds', '30')
        self.assertTrue(wait_for(lambda: self.json('record', 'status')['frames'] == 1, 5))
        self.json('handoff', 'Review', '--until', '(window.checks = (window.checks || 0) + 1, window.checks > 1)',
                  '--timeout', '5', guard=False)
        self.assertInvisible(self.profile, 'brief review completed', settle=3)
        result = self.json('record', 'status')
        self.assertTrue(result['finished'])
        self.assertEqual(result['frames'], 1)
        self.assertEqual(result['reason'], 'handoff')

    def test_a_queued_form_cannot_claim_a_popup_opened_by_a_read(self):
        self.srv.page('/held-order', '<form action=/placed aria-label=Order><input name=item><button>Order</button></form>')
        self.srv.page('/placed', 'Placed')
        self.srv.page('/read-slip', 'Receipt')
        self.open(self.srv.url('/held-order'), '--tab', 'shop', env={'UMBRA_ACTIVE': '2'})
        self.json('learn-forms', 'shop')
        launch, finish = threading.Event(), threading.Event()

        @self.srv.route('/start-read')
        def start(h):
            launch.wait(12)
            h.reply(body='Order')

        @self.srv.route('/finish-read')
        def end(h):
            finish.wait(15)
            h.reply(body='OK')

        previous = len(self.srv.requests('/read-slip'))
        placed = len(self.srv.requests('/placed'))
        wait = base.spawn('wait', '--js', 'false', '--tab', 'shop', '--timeout', '22',
                          '--request', 'hold', profile=self.profile)
        read = base.spawn('read', self.srv.url('/start-read'), '--timeout', '25', '--request', 'check',
                          input="window.open('/read-slip'); await fetch('/finish-read'); return 'done'",
                          profile=self.profile)
        act = None
        try:
            self.srv.wait_for('/start-read', timeout=6)
            self.assertTrue(wait_for(lambda: self.json('runtime')['active'] == 2, 4))
            # The first tab is shop, the second is the read. The popup does not exist when act queues.
            act = base.spawn('act', 'shop', 'order', '--values', '{"item":"apple"}', '--submit', '--tab', 'tab-3',
                             '--request', 'order', '--timeout', '15', profile=self.profile)
            self.assertTrue(wait_for(lambda: any(j['request'] == 'order' and j['state'] == 'queued'
                                                 for j in self.json('tasks')['pending']), 4))
            launch.set()
            self.srv.wait_for('/read-slip', count=previous + 1, timeout=6)
            self.assertIn('tab-3', [t['tab'] for t in self.status()['tabs']])
            self.json('cancel', 'hold')
            _, err = act.communicate(timeout=9)
            self.assertEqual(act.returncode, 1, err)
            self.assertIn(b'temporary', err)
            self.assertEqual(len(self.srv.requests('/placed')), placed)
        finally:
            launch.set()
            finish.set()
            for proc, name in [(wait, 'hold'), (act, 'order')]:
                if proc is not None and proc.poll() is None:
                    self.umbra('cancel', name)
                    proc.communicate(timeout=8)
            read.communicate(timeout=12)
        self.assertEqual(read.returncode, 0)
        self.assertEqual([t['tab'] for t in self.status()['tabs']], ['shop'])

    def test_reclaim_keeps_a_popup_until_its_read_finishes(self):
        self.assertEqual(self.json('tabs')['tabs'], [])  # Use a running daemon.
        self.srv.page('/read-copy', 'Receipt')
        finish = threading.Event()

        @self.srv.route('/checking-copy')
        def check(h):
            finish.wait(18)
            h.reply(body='OK')

        opened, previous = len(self.srv.requests('/a')), len(self.srv.requests('/read-copy'))
        read = base.spawn('read', self.srv.url('/a'), '--timeout', '60',
                          input="const copy = window.open('/read-copy'); await fetch('/checking-copy'); return !copy.closed",
                          profile=self.profile)
        try:
            self.srv.wait_for('/a', count=opened + 1)  # Apart, so a stall names the page that was late.
            self.srv.wait_for('/read-copy', count=previous + 1)
            time.sleep(5.5)  # Critical reclamation considers clean tabs idle after five seconds.
            self.json('runtime', '--reclaim')
            self.assertEqual(len(self.status()['tabs']), 2)
        finally:
            finish.set()
            output, error = read.communicate(timeout=12)
        self.assertEqual(read.returncode, 0, error)
        self.assertIn(b'true', output)
        self.assertEqual(self.status()['tabs'], [])

    def test_only_the_reader_can_use_its_temporary_tab(self):
        self.open(self.srv.url('/a'), '--tab', 'read-work')
        self.release.clear()
        previous = len(self.srv.requests('/release'))
        read = base.spawn('read', self.srv.url('/release'), '--request', 'article', '--timeout', '8',
                          profile=self.profile)
        try:
            self.srv.wait_for('/release', count=previous + 1, timeout=5)
            tab, = [t['tab'] for t in self.status()['tabs']
                    if t['tab'].startswith('read-') and t['tab'] != 'read-work']
            listen = self.umbra('events', tab)
            change = self.umbra('block', 'scripts', '--all', '--tab', 'read-work')
            ordinary = self.umbra('wait', '--tab', 'read-work', '--ms', '2', '--timeout', '2')
            wait = self.umbra('wait', '--tab', tab, '--ms', '2', '--timeout', '2')
        finally:
            self.release.set()
            output, error = read.communicate(timeout=12)
        self.assertExit(ordinary, 0)
        self.assertEqual(read.returncode, 0, error)
        self.assertIn(b'go', output)
        for attempt in (listen, change, wait):
            self.assertExit(attempt, 1)
            self.assertSays(attempt, 'temporary')
        self.assertNotIn(tab, [t['tab'] for t in self.status()['tabs']])

    def test_handoff_cannot_interrupt_a_temporary_read_tab(self):
        self.open(self.srv.url('/a'))
        self.release.clear()
        previous = len(self.srv.requests('/release'))
        read = base.spawn('read', self.srv.url('/release'), '--request', 'reading', '--timeout', '10',
                          profile=self.profile)
        try:
            self.srv.wait_for('/release', count=previous + 1, timeout=5)
            tab, = [t['tab'] for t in self.status()['tabs'] if t['tab'].startswith('read-')]
            attempt = self.umbra('handoff', 'Review', '--tab', tab, '--until', 'true', '--timeout', '3')
        finally:
            self.release.set()
            output, error = read.communicate(timeout=15)
        self.assertExit(attempt, 1)
        self.assertSays(attempt, 'temporary')
        self.assertEqual(read.returncode, 0, error)
        self.assertIn(b'go', output)

    def test_handoff_does_not_take_a_tab_held_by_an_active_form(self):
        page = '<form action=/done aria-label="Order"><input name=item><button>Order</button></form>'
        self.srv.page('/order', page)
        self.open(self.srv.url('/order'))
        self.json('learn-forms', 'shop')
        release = threading.Event()

        @self.srv.route('/order')
        def held(h):
            release.wait(12)
            h.reply(body=page)

        asked = len(self.srv.requests('/order'))
        act = base.spawn('act', 'shop', 'order', '--values', '{"item":"apple"}', '--request', 'order',
                         '--timeout', '18', profile=self.profile)
        try:
            self.srv.wait_for('/order', count=asked + 1, timeout=5)
            result = self.umbra('handoff', 'Review', '--tab', 'act-shop', '--timeout', '4', guard=False)
            self.assertIsNone(act.poll())
        finally:
            release.set()
        _, err = act.communicate(timeout=15)
        self.assertExit(result, 1)
        self.assertSays(result, 'busy')
        self.assertEqual(act.returncode, 0, err)
        self.assertEqual(self.eval('return document.querySelector("input").value', '--tab', 'act-shop'), 'apple')

    def test_handoff_preserves_the_agents_viewport_and_form(self):
        self.open(self.srv.url('/a'))
        self.umbra('viewport', '640', '480')
        self.eval('document.body.innerHTML = `<input id="draft" value="keep me">`; window.before = [innerWidth, innerHeight]')
        proc = base.spawn('handoff', 'inspect the page', '--timeout', '2', profile=self.profile)
        self.assertTrue(wait_for(lambda: shown(daemon_of(self.profile)), 5))
        proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 2)
        self.assertInvisible(self.profile, 'handoff ended', settle=1)
        self.assertEqual(self.eval('return [innerWidth, innerHeight, draft.value]'), '[640,480,"keep me"]')

    def test_a_handoff_on_a_short_screen_gives_back_the_whole_viewport(self):
        """A handoff window fits the screen; on a 1024×768 display (UMBRA_FAULTS=short-screen) the tab still gets
        back the viewport it had, not the shorter one the window took (corpus I08)."""
        self.assertExit(self.umbra('open', self.srv.url('/a'), env={'UMBRA_FAULTS': 'short-screen'}), 0)
        self.umbra('viewport', '1280', '900')
        proc = base.spawn('handoff', 'inspect the page', '--timeout', '2', profile=self.profile)
        self.assertTrue(wait_for(lambda: shown(daemon_of(self.profile)), 5))
        proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 2)
        self.assertInvisible(self.profile, 'handoff ended', settle=1)
        self.assertEqual(self.eval('return [innerWidth, innerHeight]'), '[1280,900]')

    def test_handoff_popups_are_visible_and_hide_with_the_parent(self):
        start = {'value': False}
        self.srv.route('/human-popup-start')(lambda h: h.reply(200, json.dumps(start['value']), 'application/json'))
        self.srv.page('/human-popup-parent', '''<title>Parent</title><script>
            const timer = setInterval(async () => {
                if (await (await fetch('/human-popup-start')).json()) { clearInterval(timer); window.open('/b'); }
            }, 100);
            </script>''')
        self.open(self.srv.url('/human-popup-parent'))
        proc = base.spawn('handoff', 'inspect the popup', '--timeout', '6', profile=self.profile)
        if not wait_for(lambda: shown(daemon_of(self.profile)), 3):
            self.fail(f'no window shown in 3 s; {windows_seen(daemon_of(self.profile))}')
        start['value'] = True
        if not wait_for(lambda: len(shown(daemon_of(self.profile))) >= 2, 3):
            self.fail(f'fewer than 2 windows shown in 3 s; {windows_seen(daemon_of(self.profile))}; '
                      f'requests for /b: {len(self.srv.requests("/b"))}')
        out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 2, err)
        self.assertInvisible(self.profile, 'parent handoff timed out', settle=2)

    def test_pages_believe_they_are_visible(self):
        self.open(self.srv.url('/a'))
        self.assertEqual(self.eval(VISIBLE), '["visible",true]')
        self.json('open', self.srv.url('/b'), '--new')
        self.assertEqual(self.eval(VISIBLE), '["visible",true]')

    def test_cookies_show_names_never_values(self):
        self.open(self.srv.url('/cookie'))
        r = self.umbra('cookies')
        self.assertExit(r, 0)
        self.assertNotIn('COOKIEVALUE', r.text)
        self.assertRegex(r.text, r'(?m)^sid\t127\.0\.0\.1\t\d{4}-\d\d-\d\dT')
        listed = self.json('cookies', '127.0.0.1')['cookies']
        self.assertEqual([(c['name'], c['domain']) for c in listed], [('sid', '127.0.0.1')])
        self.assertEqual(set(listed[0]), {'name', 'domain', 'expires'})
        self.assertEqual(self.json('cookies', 'example.com')['cookies'], [])

    def test_one_shots_leave_no_tabs_behind(self):
        self.assertExit(self.umbra('tabs'), 0)
        for args, code in [(['read', self.srv.url('/a')], 0), (['read', self.srv.url('/stall'), '--timeout', '1'], 2),
                           (['fetch', self.srv.url('/b')], 0), (['fetch', self.srv.url('/stall'), '--timeout', '1'], 2)]:
            with self.subTest(args):
                before = self.json('tabs')['tabs']
                self.assertExit(self.umbra(*args, input='return 1'), code)
                self.assertEqual(self.json('tabs')['tabs'], before, 'a one-shot left its scratch tab open')

    def test_status_reports_the_daemon(self):
        self.open(self.srv.url('/a'))
        time.sleep(1.5)
        status = self.status()
        self.assertGreaterEqual(status['uptime'], 1, 'uptime counts from the daemon\'s start')
        self.assertEqual((status['profile'], status['idleLimit']), (self.profile, 60))
        self.assertEqual([t['title'] for t in status['tabs']], ['Page A'])
        self.assertIn(f'profile {self.profile}', self.umbra('status').text)


@unittest.skipUnless(base.GUI, 'native browser input needs UMBRA_TEST_GUI=1')
class HumanBrowserTests(SessionCase):
    def setUp(self):
        super().setUp()
        self.srv = Server()
        self.done = False
        self.confirm = False
        self.file = False
        self.srv.route('/human-done')(lambda h: h.reply(200, 'true' if self.done else 'false', 'application/json'))
        self.srv.route('/human-confirm')(lambda h: h.reply(200, json.dumps(self.confirm), 'application/json'))
        self.srv.route('/human-file')(lambda h: h.reply(200, json.dumps(self.file), 'application/json'))
        self.srv.page('/human-event', 'ok')
        self.srv.page('/human', '''<title>Native browser test</title>
            <style>body{margin:0;font:20px system-ui;background:#f5f4ef;color:#252724}
            header{padding:48px;background:#e6ece3}article{padding:48px;height:9000px}
            p{max-width:560px;line-height:1.6}</style>
            <header><h1>A page for people, too.</h1><p>Scroll, zoom, and reload with native browser controls.</p></header>
            <article><h2>Native WebKit scrolling</h2><p>The page stays in the same WebKit view when control passes between a person and an agent.</p><input value="A draft to keep"><input id=upload type=file></article>
            <script>
            addEventListener('wheel', e => fetch('/human-event?wheel=' + e.isTrusted + '&delta=' + e.deltaY + '&height=' + document.scrollingElement.scrollHeight + '&client=' + innerHeight), {passive:true});
            addEventListener('scroll', () => fetch('/human-event?y=' + scrollY), {passive:true});
            addEventListener('resize', () => fetch('/human-event?width=' + innerWidth));
            setInterval(async () => { window.done = await (await fetch('/human-done')).json() }, 200);
            let asked = false;
            setInterval(async () => {
                if (!asked && await (await fetch('/human-confirm')).json()) {
                    asked = true; fetch('/human-event?confirmed=' + confirm('Keep control of this page?'));
                }
            }, 200);
            let choosing = false;
            setInterval(async () => {
                if (!choosing && await (await fetch('/human-file')).json()) {
                    choosing = true; upload.focus(); fetch('/human-event?fileReady=true');
                }
            }, 200);
            </script>''')

    def tearDown(self):
        super().tearDown()
        self.srv.close()

    def native(self, command):
        window_report([])
        lister.stdin.write(command + '\n')
        lister.stdin.flush()
        answer = json.loads(lister.stdout.readline())
        if not answer['trusted']:
            self.skipTest('native input needs Accessibility permission')
        self.assertTrue(answer['sent'])

    def test_native_scroll_shortcuts_and_handoff_cleanup(self):
        self.json('open', self.srv.url('/human'))
        before = self.json('eval', 'return [innerWidth, innerHeight]')['value']
        proc = base.spawn('handoff', 'Native browser test', '--until', 'window.done', '--timeout', '30', profile=self.profile)
        [pid] = daemon_of(self.profile)
        windows = wait_for(lambda: shown([pid]), 5)
        self.assertTrue(windows)
        self.assertTrue(wait_for(lambda: front_pid() == pid, 5))
        window = max(windows, key=lambda w: w['visibleArea'])
        x, y, width, height = window['bounds']
        self.native(f'scroll {pid} {x + width / 2} {y + height / 2} -180')
        self.assertTrue(wait_for(lambda: any(r.query.get('wheel') == 'true' for r in self.srv.requests('/human-event')), 5))
        # OS natural-scroll preferences can invert a synthetic device's direction.
        self.native(f'scroll {pid} {x + width / 2} {y + height / 2} 180')
        self.assertTrue(wait_for(lambda: any(int(r.query.get('y', 0)) > 0 for r in self.srv.requests('/human-event')), 5), [r.query for r in self.srv.requests('/human-event')])
        self.native(f'key {pid} 27')  # Command-minus, through the responder chain
        self.assertTrue(wait_for(lambda: any(int(r.query.get('width', 0)) > width for r in self.srv.requests('/human-event')), 5))
        self.native(f'key {pid} 15')  # Command-R
        self.assertTrue(wait_for(lambda: len(self.srv.requests('/human')) >= 2, 5))
        self.assertTrue(wait_for(lambda: ('AXButton', 'Reload') in (texts(pid) or []), 5))
        self.assertTrue(press(pid, 'Reload'))
        self.assertTrue(wait_for(lambda: len(self.srv.requests('/human')) >= 3, 5))
        if directory := os.environ.get('UMBRA_BROWSER_EVIDENCE'):
            Path(directory).mkdir(parents=True, exist_ok=True)
            subprocess.run(['screencapture', '-x', '-o', '-l', str(window['id']), str(Path(directory) / 'browser.png')], check=True)
        self.confirm = True
        self.assertTrue(wait_for(lambda: ('AXButton', 'Cancel') in (texts(pid) or []), 5))
        self.assertTrue(press(pid, 'Cancel'))
        self.assertTrue(wait_for(lambda: any(r.query.get('confirmed') == 'false' for r in self.srv.requests('/human-event')), 5))
        self.file = True
        self.assertTrue(wait_for(lambda: any(r.query.get('fileReady') == 'true' for r in self.srv.requests('/human-event')), 5))
        self.native(f'key {pid} 49 plain')  # Space opens the focused file input
        self.assertTrue(wait_for(lambda: ('AXButton', 'Cancel') in (texts(pid) or []), 5))
        self.assertTrue(press(pid, 'Cancel'))
        self.done = True
        out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, err)
        self.assertInvisible(self.profile, 'human finished', settle=2)
        self.assertEqual(self.json('eval', 'return [innerWidth, innerHeight]')['value'], before)


class RestingTabTests(SessionCase):
    """A tab no command uses rests: hidden after a third of UMBRA_IDLE, as a background tab is, and
    closed after all of it, so the tabs agents leave behind don't pile up in a daemon that never idles."""

    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        srv.page('/a', '<title>A</title><h1>Resting</h1><p style="color:#c03">text that must render</p>'
                       '<script>window.seen = []; addEventListener("visibilitychange", () => seen.push(document.visibilityState))</script>')
        srv.page('/b', '<title>B</title>')
        srv.route('/stall')(lambda h: h.stall())

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def tabs(self):
        return [t['tab'] for t in self.status()['tabs']]  # status keeps the daemon in use, not any tab

    def keep_another_agents_tab(self):
        """Opens `kept` on a page that never answers, so the daemon holds it busy and only time on the
        other tabs passes however slow the machine is; the daemon rests tabs after UMBRA_IDLE=4."""
        asked = len(self.srv.requests('/stall'))  # the server's log is the class's, not this test's
        kept = base.spawn('--tab', 'kept', 'open', self.srv.url('/stall'), '--timeout', '60', profile=self.profile, env={'UMBRA_IDLE': '4'})
        self.addCleanup(kept.kill)
        self.srv.wait_for('/stall', count=asked + 1)

    def test_a_tab_left_unused_closes_and_says_so(self):
        self.keep_another_agents_tab()
        self.assertExit(self.umbra('--tab', 'main', 'open', self.srv.url('/a')), 0)  # main is now the current tab
        self.assertTrue(wait_for(lambda: self.tabs() == ['kept'], 15, step=0.5), self.tabs())
        r = self.umbra('eval', 'return 1')
        self.assertExit(r, 64)
        self.assertSays(r, 'no open tab')  # the current tab closed: commands never fall to another agent's tab
        r = self.umbra('--tab', 'main', 'eval', 'return 1')
        self.assertExit(r, 64)
        self.assertSays(r, 'main closed after 4 seconds unused')
        self.assertEqual(self.json('--tab', 'main', 'open', self.srv.url('/b'))['title'], 'B')

    def test_selecting_a_tab_that_closed_unused_says_it_closed(self):
        self.keep_another_agents_tab()
        self.assertExit(self.umbra('--tab', 'main', 'open', self.srv.url('/a')), 0)
        self.assertTrue(wait_for(lambda: self.tabs() == ['kept'], 15, step=0.5), self.tabs())
        r = self.umbra('tab', 'select', 'main')
        self.assertExit(r, 64)
        self.assertSays(r, 'main closed after 4 seconds unused')

    def test_a_tab_stays_open_while_a_command_runs_on_it(self):
        self.assertExit(self.umbra('--tab', 'slow', 'open', self.srv.url('/a'), env={'UMBRA_IDLE': '2'}), 0)
        r = self.umbra('--tab', 'slow', 'wait', '--ms', '6000')
        self.assertExit(r, 0)
        self.assertEqual(self.tabs(), ['slow'])

    def test_popups_rest_too(self):
        self.assertExit(self.umbra('open', self.srv.url('/a'), env={'UMBRA_IDLE': '4'}), 0)
        self.assertExit(self.umbra('eval', 'window.open("/b")'), 0)
        self.assertEqual(len(wait_for(lambda: len(self.tabs()) == 2 and self.tabs(), 5, 0.2)), 2)

        def popup_gone():
            self.assertExit(self.umbra('eval', 'return 1'), 0)
            return self.tabs() == ['main']
        self.assertTrue(wait_for(popup_gone, 15, step=0.5), self.tabs())

    @unittest.skipUnless(base.window_server(), 'no window server (not in an Aqua session)')
    def test_a_resting_tab_is_hidden_until_the_next_command(self):
        self.assertExit(self.umbra('open', self.srv.url('/a'), env={'UMBRA_IDLE': '9'}), 0)
        before, after = self.tmp / 'before.png', self.tmp / 'after.png'
        self.assertExit(self.umbra('screenshot', str(before)), 0)
        pids = daemon_of(self.profile)
        hidden = wait_for(lambda: self.tabs() and not [w for w in window_report(pids)['windows'] if w['onscreen']], 8, 0.5)
        self.assertTrue(hidden, 'the unused tab was never hidden')
        self.assertEqual(self.eval_text('return [document.visibilityState, seen]'), '["visible",["hidden","visible"]]',
                         'the page saw itself hidden, and visible again before the command ran')
        self.assertEqual(self.eval_text(VISIBLE), '["visible",true]', 'animation frames come again')
        self.assertExit(self.umbra('screenshot', str(after)), 0)
        self.assertEqual(after.read_bytes(), before.read_bytes(), 'the woken tab renders as before')

    def eval_text(self, script):
        r = self.umbra('eval', script)
        self.assertExit(r, 0)
        return r.text.rstrip('\n')


class AttendedTabTests(SessionCase):
    """A tab on a site kept signed in looks attended, resting or not: some sites sign you out after
    minutes with no keystroke, mouse move or scroll in an open page (Air Canada after 15), and an
    agent's tab has none of its own."""

    @classmethod
    def setUpClass(cls):
        cls.srv = srv = Server()
        # Signs out after 12 s without input, checked as Air Canada's ac_SSO_util_activity.js does. Umbra nudges a kept
        # tab every 3.75 s here (UMBRA_IDLE=30): 12 s outlasts one late or skipped nudge; 8 s left 0.5 s for it.
        srv.page('/account', '<title>Account</title><script>let last = Date.now();'
                             ' onkeydown = onmousemove = onscroll = () => { last = Date.now() };'
                             ' setInterval(() => { if (Date.now() - last > 12000) location.replace("/logout?from=" + location.hostname) }, 500)</script>')
        srv.page('/logout', '<title>Signed out</title>')

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def test_a_kept_sites_tab_never_idles_out_but_another_sites_does(self):
        sites = base.write_sites([{'name': 'Kept', 'domain': '127.0.0.1', 'login': self.srv.url('/account'),
                                   'cookie': 'sess', 'keepSignedIn': True}])
        env = {'UMBRA_IDLE': '30'}  # tabs rest (hidden) after 10 s and close after 30 s; housekeeping every 7.5 s
        self.assertExit(self.umbra('--tab', 'kept', 'open', self.srv.url('/account'), sites=sites, env=env), 0)
        self.assertExit(self.umbra('--tab', 'other', 'open', self.srv.url('/account', 'localhost'), sites=sites, env=env), 0)
        self.srv.wait_for('/logout', timeout=20)
        time.sleep(26 - 12)  # past the kept tab's rest, and two of its 12 s windows; it closes unused at 30 s
        self.assertEqual([r.query for r in self.srv.requests('/logout')], [{'from': 'localhost'}],
                         'only the tab on a site not kept signed in may sign out')


def app_type(pid):
    """How the system runs a process: Foreground (Dock icon), UIElement, or BackgroundOnly."""
    asn = subprocess.run(['lsappinfo', 'find', f'pid={pid}'], capture_output=True, text=True, timeout=10).stdout.strip()
    info = subprocess.run(['lsappinfo', 'info', asn], capture_output=True, text=True, timeout=10).stdout
    found = re.search(r'type="(\w+)"', info)
    return found.group(1) if found else None


@unittest.skipUnless(base.window_server(), 'no window server (not in an Aqua session): skipping the sign-in window')
class SignInWindowTests(SessionCase):
    """The window signs a person in and then gets out of the way: a site that is signed in is
    never loaded, so the window can't be used to browse it."""

    @classmethod
    def setUpClass(cls):
        # Logos are cached for every profile: start without the test hosts' entries, so each run asks afresh.
        for host in ['127.0.0.1', 'localhost']:
            (base.LOGOS / host).unlink(missing_ok=True)
        cls.srv = srv = Server()
        signed = [('Set-Cookie', 'sess=on; Path=/; Max-Age=3600')]
        # A single-page app with no cookie or probe in the sites file: signed in, its login page moves on to
        # /app/home by script; signed out, it asks for a password. /app-signin signs in by script, but only
        # where a person can see the page, as only a person would. It tells /seen what it saw (#37).
        srv.route('/app')(lambda h: h.reply(200, '<title>App</title><script>setTimeout(() => location.replace("/app/home"), 300)</script>'
                                            if h.req.cookies.get('sess') == 'on' else '<title>Log in</title><input type=password>'))
        srv.page('/app/home', '<title>Home</title>')
        # Each load also reports later changes and, every 3 s, what it sees now, tagged with its own id: a page that
        # turns visible late (the window's notice came after its script ran) tells apart from one that never does
        # though its window is on screen (#37). Only the first answer decides whether it signs in.
        srv.page('/app-signin', '<title>Log in</title><input type=password><script>'
                                'const load = Math.random().toString(36).slice(2, 8), seen = (why) =>'
                                ' fetch("/seen?visibility=" + document.visibilityState + "&load=" + load + "&why=" + why);'
                                ' seen("load"); addEventListener("visibilitychange", () => seen("change")); setInterval(() => seen("now"), 3000);'
                                ' if (document.visibilityState == "visible")'
                                ' setTimeout(async () => { await fetch("/set"); location = "/app/home" }, 800)</script>')
        srv.page('/seen', 'ok', ctype='text/plain')
        srv.page('/set', '<title>set</title>', headers=signed)
        # A sign-in by script (XHR), then the site moves on to its feed four seconds later.
        srv.page('/login-xhr', '<title>Log in</title><script>setTimeout(async () => { await fetch("/set");'
                               ' setTimeout(() => location = "/feed", 4000) }, 300)</script>')
        srv.page('/feed', '<title>feed</title>')
        # A sign-in by redirect, as single sign-on ends: the cookie comes with a 302 to the home page.
        srv.page('/login-redirect', '<title>Log in</title><script>setTimeout(() => location = "/do-login", 300)</script>')
        srv.route('/do-login')(lambda h: h.redirect('/home', headers=signed))
        srv.page('/home', '<title>home</title><script>fetch("/home-ran")</script>')
        srv.page('/home-ran', 'ran')
        srv.route('/api/me')(lambda h: h.reply(200 if h.req.cookies.get('sess') == 'on' else 401, '{}', 'application/json'))
        srv.page('/set-stale', '<title>stale</title>', headers=[('Set-Cookie', 'sess=stale; Path=/; Max-Age=3600')])
        srv.page('/login-never', '<title>Log in</title>')
        # UMBRA_TEST_LOGIN_NEVER_DELAY=3 replays #78: the page reaches the server later than a 2 s deadline.
        srv.delays['/login-never'] = float(os.environ.get('UMBRA_TEST_LOGIN_NEVER_DELAY', 0))
        # An account Umbra doesn't know yet: a visitor cookie as the page loads, then a sign-in by script.
        srv.page('/login-learn', '<title>Log in</title><script>setTimeout(() => fetch("/do-auth").then(() => location = "/welcome"), 1000)</script>',
                 headers=[('Set-Cookie', 'visitor_session=anon; Path=/; Max-Age=3600')])
        srv.page('/welcome', '<title>Welcome</title>')
        # A login page that sets a session-like cookie of its own while nobody signs in.
        srv.page('/login-guest', '<title>Log in</title><script>setTimeout(() => fetch("/guest"), 800)</script>')
        srv.page('/guest', 'ok', headers=[('Set-Cookie', 'guest_session=g; Path=/; Max-Age=3600')])
        srv.route('/api/flaky')(lambda h: h.reply(503, 'busy', 'text/plain'))
        srv.page('/do-auth', 'ok', headers=[('Set-Cookie', 'app_session=yes; Path=/; Max-Age=3600; HttpOnly'),
                                            ('Set-Cookie', 'csrftoken=t; Path=/; Max-Age=3600')])
        # Sign-ins whose cookie is session-only (no expiry): by script, as /login-xhr and /login-learn sign in.
        srv.page('/login-brief', '<title>Log in</title><script>setTimeout(() => fetch("/set-brief"), 300)</script>')
        srv.page('/set-brief', 'ok', headers=[('Set-Cookie', 'sess=on; Path=/')])
        srv.page('/login-plain', '<title>Log in</title><script>setTimeout(() => fetch("/do-auth-brief").then(() => location = "/home-plain"), 1000)</script>',
                 headers=[('Set-Cookie', 'visitor_session=anon; Path=/; Max-Age=3600')])
        srv.page('/do-auth-brief', 'ok', headers=[('Set-Cookie', 'app_session=yes; Path=/; HttpOnly'),
                                                  ('Set-Cookie', 'csrftoken=t; Path=/; Max-Age=3600')])
        srv.page('/home-plain', '<title>Welcome</title>')
        # A sign-in that doesn't stick: the site forgets the session, so its home page goes back to the login.
        srv.page('/login-nostick', '<title>Log in</title><script>setTimeout(() => fetch("/do-auth-nostick").then(() => location = "/home-nostick"), 300)</script>')
        srv.page('/do-auth-nostick', 'ok', headers=[('Set-Cookie', 'nostick_session=x; Path=/; Max-Age=3600')])
        homes = []
        srv.route('/home-nostick')(lambda h: homes.append(1) or (h.reply(200, '<title>Home</title>') if len(homes) == 1 else h.redirect('/login-nostick')))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        super().setUp()
        self.sites = base.write_sites([
            {'name': 'Xhr', 'domain': '127.0.0.1', 'login': self.srv.url('/login-xhr'), 'cookie': 'sess'},
            {'name': 'Probe', 'domain': 'localhost', 'login': self.srv.url('/login-redirect', 'localhost'), 'probe': '/api/me'},
            {'name': 'Never', 'domain': '127.0.0.1', 'login': self.srv.url('/login-never'), 'cookie': 'never'},
            {'name': 'Both', 'domain': '127.0.0.1', 'login': self.srv.url('/login-xhr'), 'cookie': 'sess', 'probe': '/api/me'},
        ])
        self.mark = len(self.srv.log)  # the server is shared: this test's requests come after

    def run_umbra(self, *args, **kwargs):
        r = self.umbra(*args, sites=self.sites, guard=False, timeout=90, **kwargs)
        self.assertBackground()
        return r

    def requests(self, path=None):
        return [r for r in self.srv.log[self.mark:] if path is None or r.path == path]

    def logins(self):
        return [r.path for r in self.requests() if r.path.startswith('/login')]

    STATUSES = {'Signed in', 'Signed out', 'Not checked', "Couldn't check", 'Checking…'}

    def row(self, pid, name):
        """What the window shows for a site: (its status, whether its Sign In button shows), or None while it isn't listed."""
        items = texts(pid)
        if items is None:
            self.skipTest('reading the window needs the Accessibility permission for this terminal')
        if ('AXStaticText', name) not in items:
            return None
        start = items.index(('AXStaticText', name))
        end = next((i for i in range(start, len(items)) if items[i][1] == f'More for {name}'), len(items))
        cells = items[start:end]
        statuses = [text for role, text in cells if role == 'AXStaticText' and text in self.STATUSES]
        self.assertEqual(len(statuses), 1, f'{name} should show one status: {cells}')
        return statuses[0], ('AXButton', 'Sign In') in cells

    def assertShows(self, pid, name, status, sign_in, timeout=10):
        wait_for(lambda: self.row(pid, name) == (status, sign_in), timeout, step=0.2)
        self.assertEqual(self.row(pid, name), (status, sign_in), f'{name} in the window: (status, Sign In shows)')

    def pick(self, pid, label, item):
        """Whether the menu item had a checkmark when picked."""
        picked = pick(pid, label, item)
        if picked is None:
            self.skipTest('the menu needs the Accessibility permission for this terminal')
        self.assertTrue(picked[0], f'no {item} in the menu {label}')
        return picked[1]

    def test_a_sign_in_by_script_closes_the_page_before_the_site_moves_on(self):
        r = self.run_umbra('sign-in', 'Xhr')
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'Xhr: signed in\n')
        time.sleep(5)  # past the moment the page would have gone to its feed
        self.assertEqual(self.requests('/feed'), [], 'the signed-in site was loaded')
        self.assertInvisible(self.profile, 'sign-in done', settle=3)
        [pid] = daemon_pids(self.profile)
        self.assertEqual(app_type(pid), 'BackgroundOnly', 'no Dock icon once the window is gone')

    def test_a_sign_in_by_script_is_seen_when_the_store_sends_no_change_notice(self):
        """macOS 15's cookie store sent no change notice for a cookie set by script (UMBRA_FAULTS=no-cookie-notices
        forces it): the window still sees the sign-in before the site moves on (corpus I03)."""
        r = self.run_umbra('sign-in', 'Xhr', '--timeout', '20', env={'UMBRA_FAULTS': 'no-cookie-notices'})
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'Xhr: signed in\n')
        time.sleep(5)  # past the moment the page would have gone to its feed
        self.assertEqual(self.requests('/feed'), [], 'the sign-in was seen only once the site moved on')

    def test_sign_in_popup_keeps_its_opener_and_can_close_itself(self):
        self.srv.page('/login-popup', '''<title>Sign in</title><input type=password><script>
            addEventListener('message', async e => {
                if (e.origin === location.origin && e.data === 'authorized') await fetch('/set');
            });
            setTimeout(() => window.open('/provider-popup'), 400);
            </script>''')
        self.srv.page('/provider-popup', '''<title>Provider</title><script>
            fetch('/popup-receipt?opener=' + !!window.opener).then(() => {
                if (window.opener) { window.opener.postMessage('authorized', location.origin); window.close(); }
            });
            </script>''')
        self.srv.page('/popup-receipt', 'ok')
        self.sites.write_text(json.dumps([{'name': 'Popup', 'domain': '127.0.0.1',
                                          'login': self.srv.url('/login-popup'), 'cookie': 'sess'}]))
        r = self.run_umbra('sign-in', 'Popup', '--timeout', '6')
        self.assertExit(r, 0)
        self.assertEqual([r.query for r in self.requests('/popup-receipt')], [{'opener': 'true'}])
        self.assertInvisible(self.profile, 'popup login finished', settle=2)

    def test_a_probed_site_is_checked_before_its_page_shows(self):
        r = self.run_umbra('sign-in', 'Probe')
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'Probe: signed in\n')
        self.assertTrue(self.requests('/home'), 'the sign-in never reached the home page')
        time.sleep(1)
        self.assertEqual(self.requests('/home-ran'), [], 'the signed-in page was rendered')
        self.assertEqual([q.cookies.get('sess') for q in self.requests('/api/me')][-1], 'on')
        self.assertInvisible(self.profile, 'sign-in done', settle=3)

    def test_signed_in_sites_are_never_loaded(self):
        for host in ['127.0.0.1', 'localhost']:
            self.assertExit(self.run_umbra('open', self.srv.url('/set', host)), 0)
        before = len(self.requests())
        r = self.run_umbra('sign-in', 'Xhr', 'Probe')
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'Xhr: signed in\nProbe: signed in\n')
        self.assertLess(r.elapsed, 15)
        self.assertInvisible(self.profile, 'already signed in')
        # Opening Umbra: the window lists the sites, and still loads none of them.
        r = self.run_umbra('sign-in')
        self.assertExit(r, 0)
        [pid] = daemon_pids(self.profile)
        if base.GUI:
            self.assertTrue(wait_for(lambda: app_type(pid) == 'Foreground', 5), 'the window should come with a Dock icon')
        self.assertTrue(wait_for(lambda: shown([pid]), 5), 'the sign-in window never showed')
        time.sleep(2)
        self.assertEqual(self.logins(), [], 'a login page was loaded for a signed-in site')
        # Only the probe reaches a signed-in site with its session; the window's logo lookup goes without cookies.
        icons = {'/apple-touch-icon.png', '/favicon.ico'}
        self.assertEqual({r.path for r in self.requests()[before:] if not (r.path in icons and not r.cookies)} - {'/api/me'}, set(),
                         'only the probe may reach a signed-in site')
        self.assertExit(self.run_umbra('tabs'), 0)  # agents keep working while the window is up

    def test_a_session_the_site_ended_is_signed_in_again(self):
        # The cookie is still there, but the site no longer accepts it: the probe tells.
        self.assertExit(self.run_umbra('open', self.srv.url('/set-stale')), 0)
        r = self.run_umbra('sign-in', 'Both')
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'Both: signed in\n')
        self.assertEqual(self.logins(), ['/login-xhr'], 'the dead session should have opened the login page')
        self.assertEqual([q.cookies.get('sess') for q in self.requests('/api/me')], ['stale'],
                         'the stale cookie is checked once; the sign-in counts when its value changes')
        r = self.run_umbra('sign-in', 'Both')
        self.assertExit(r, 0)
        self.assertEqual(self.logins(), ['/login-xhr'], 'signed in now: no page')
        time.sleep(5)
        self.assertEqual(self.requests('/feed'), [])

    def test_a_script_checked_session_waits_for_real_auth_after_the_cookie_changes(self):
        self.srv.page('/login-rendered', '''<title>Log in</title><script>
          setTimeout(async () => {
            await fetch('/set');
            if ((await fetch('/after-fresh-probe')).ok) await fetch('/set-verified');
          }, 200);
        </script>''')
        self.srv.page('/set-verified', 'ok', headers=[('Set-Cookie', 'verified=on; Path=/; Max-Age=3600')])
        fresh = threading.Event()
        self.srv.route('/after-fresh-probe')(lambda h: h.reply(200 if fresh.wait(20) else 504, ''))

        @self.srv.route('/api/verified')
        def verified(h):
            signed = h.req.cookies.get('verified') == 'on'
            if h.req.cookies.get('sess') == 'on' and not signed:
                fresh.set()
            h.reply(200 if signed else 401, '{}', 'application/json')

        self.sites = base.write_sites([{'name': 'Rendered', 'domain': '127.0.0.1',
                                      'login': self.srv.url('/login-rendered'), 'cookie': 'sess',
                                      'probe': '/home', 'probeScript': "return (await fetch('/api/verified')).ok;"}])
        self.assertExit(self.run_umbra('open', self.srv.url('/set-stale')), 0)
        r = self.run_umbra('sign-in', 'Rendered')
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'Rendered: signed in\n')
        self.assertTrue(self.requests('/login-rendered'), 'a stale cookie must not skip sign-in')
        checks = self.requests('/api/verified')
        self.assertTrue(any(q.cookies.get('sess') == 'on' and q.cookies.get('verified') != 'on' for q in checks),
                        'a fresh cookie must not close the page before authenticated verification')
        self.assertEqual(checks[-1].cookies.get('verified'), 'on')
        self.assertInvisible(self.profile, 'script-checked sign-in done', settle=3)

    def save(self, link, name, landing, *flags):
        """`sign-in LINK --save NAME` as a person does it: the window opens the login page, the page signs
        in by script and moves on to LANDING, and the person clicks Done. Returns (exit, stdout, stderr)."""
        landed = len(self.srv.requests(landing))  # the server is the class's: earlier tests may have opened it too
        proc = base.spawn('sign-in', link, '--save', name, *flags, profile=self.profile, sites=self.sites)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.srv.wait_for(landing, count=landed + 1)
        time.sleep(0.5)
        [pid] = daemon_pids(self.profile)
        pressed = press_when_shown(pid, 'Done')
        if pressed is None:
            self.skipTest('pressing Done needs the Accessibility permission for this terminal')
        self.assertTrue(pressed, 'no Done button')
        out, err = proc.communicate(timeout=60)
        return proc.returncode, out.decode(), err.decode()

    def golden(self, name, text):
        text = text.replace(f':{self.srv.port}', ':$PORT').replace(str(self.sites), '$SITES')
        path = base.REPO / 'tests/golden' / name
        if os.environ.get('UMBRA_UPDATE_GOLDEN') == '1':
            path.write_text(text)
        self.assertEqual(text, path.read_text(), f'UMBRA_UPDATE_GOLDEN=1 rewrites tests/golden/{name}')

    def test_an_added_account_learns_its_sign_in_cookie(self):
        self.sites = base.write_sites([{'name': 'Xhr', 'domain': '127.0.0.1', 'login': self.srv.url('/login-xhr'), 'cookie': 'sess'}])
        r = self.run_umbra('sign-in', self.srv.url('/login-learn', 'localhost'), '--save', 'Xhr')
        self.assertExit(r, 64)  # a name already taken
        self.assertSays(r, 'Xhr')
        code, out, err = self.save(self.srv.url('/login-learn', 'localhost'), 'Learnt', '/welcome')
        self.assertEqual(code, 0, err)
        self.golden('sign-in-save.txt', out)
        saved = json.loads(self.sites.read_text())
        self.assertEqual(saved[1], {'name': 'Learnt', 'domain': 'localhost', 'login': self.srv.url('/login-learn', 'localhost'),
                                    'cookie': 'app_session'})
        self.assertEqual(saved[0]['name'], 'Xhr', 'the other sites stay as they were')
        self.assertInvisible(self.profile, 'window closed', settle=3)
        # From now on it is checked like any site: signed in, so nothing opens.
        r = self.run_umbra('sign-in', 'Learnt')
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'Learnt: signed in\n')
        self.assertEqual(self.logins(), ['/login-learn'])

    def test_a_save_reports_what_it_saved_and_that_the_sign_in_stuck(self):
        self.sites = base.write_sites([])
        code, out, err = self.save(self.srv.url('/login-learn', 'localhost'), 'Learnt', '/welcome', '--json')
        self.assertEqual(code, 0, err)
        value = json.loads(out)
        self.assertEqual(value['saved'], {'name': 'Learnt', 'domain': 'localhost', 'login': self.srv.url('/login-learn', 'localhost'),
                                          'cookie': 'app_session'})
        self.assertEqual((value['sessionOnly'], value['keepSession']), (False, False))
        self.assertEqual(value['page'], {'host': 'localhost', 'path': '/welcome', 'onSite': True, 'offLogin': True,
                                         'passwordField': False, 'signedIn': True})
        self.assertNotIn('Welcome', json.dumps(value['page']), 'host, path and booleans only: never the page text')

    def test_a_session_only_cookie_is_saved_with_keep_session(self):
        self.sites = base.write_sites([])
        code, out, err = self.save(self.srv.url('/login-plain'), 'Plain', '/home-plain')
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r'is session-only: keepSession is on for Plain in .*, so the sign-in outlives Umbra quitting')
        self.assertEqual(json.loads(self.sites.read_text())[0].get('keepSession'), True)

    def test_a_sign_in_that_didnt_stick_says_to_sign_in_again(self):
        self.sites = base.write_sites([])
        code, out, err = self.save(self.srv.url('/login-nostick'), 'Nostick', '/home-nostick')
        self.assertEqual(code, 3, out)
        self.golden('sign-in-save-stuck.txt', err)
        self.assertIn("umbra sign-in 'Nostick'", err)
        [saved] = json.loads(self.sites.read_text())
        self.assertEqual(saved['name'], 'Nostick', 'the site stays in the sites file')

    def test_a_mangled_paste_is_saved_as_its_clean_link(self):
        self.sites = base.write_sites([])
        paste = '[log in](https://https://' + self.srv.url('/login-learn', 'localhost').removeprefix('http://') + '?utm_source=mail&utm_medium=x)'
        code, out, err = self.save(paste.replace('https://https://', 'http://http://'), 'Pasted', '/welcome', '--json')
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['saved']['login'], self.srv.url('/login-learn', 'localhost'))
        self.assertEqual(json.loads(self.sites.read_text())[0]['login'], self.srv.url('/login-learn', 'localhost'))

    def test_done_shows_the_sites_at_once_while_the_check_runs(self):
        # With no cookie learned, the check watches the login page for seconds; the window must not
        # sit empty meanwhile.
        self.sites = base.write_sites([])
        self.srv.page('/login-slow', '<title>Sign in</title><input type=password>')
        proc = base.spawn('sign-in', self.srv.url('/login-slow'), '--save', 'Slow', profile=self.profile, sites=self.sites)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.srv.wait_for('/login-slow')
        time.sleep(0.5)
        [pid] = daemon_pids(self.profile)
        pressed = press_when_shown(pid, 'Done')
        if pressed is None:
            self.skipTest('pressing Done needs the Accessibility permission for this terminal')
        self.assertTrue(pressed, 'no Done button')
        self.assertTrue(wait_for(lambda: ('AXStaticText', 'Checking…') in (texts(pid) or []), 1.5), texts(pid))
        proc.communicate(timeout=30)

    def test_an_account_added_by_its_address_starts_at_its_sign_in(self):
        # The person types the site's address: Umbra opens the sign-in its home page links to, or the
        # home page when that is where signing in starts. The domain is always the site's.
        idp = self.srv.url('/idp/authorize?client=shop', 'localhost')
        self.srv.page('/idp/authorize', '<title>Sign in</title><input type=password>')
        self.srv.page('/account/login', '<title>Log in</title><input type=password>')
        home = '<title>Shop</title><a href="/pricing">Pricing</a><a href="/join">Sign up</a><a href="/help/login">Help logging in</a>'
        cases = [
            # (case, home page, login saved, the page the window opens, requests for it: the search's and the
            # window's; the search loads a sign-in link once, to start at the home page if it is gone)
            ('a sign-in link', lambda h: h.reply(200, home + '<a class=nav href="/account/login"><span>Log in</span></a>'), '/account/login', '/account/login', 2),
            ('a sign-in on another host', lambda h: h.reply(200, home + f'<a href="{idp}" aria-label="Sign in"></a>'), idp, '/idp/authorize', 2),
            ('a home page that redirects to single sign-on', lambda h: h.redirect(idp), '/', '/idp/authorize', 2),
            ('a home page that is the sign-in', lambda h: h.reply(200, '<form><input name=u><input type="password"></form>'), '/', '/', 2),
            ('no sign-in link', lambda h: h.reply(200, home), '/', '/', 2),
        ]
        for i, (case, route, login, opened, times) in enumerate(cases):
            with self.subTest(case):
                self.sites = base.write_sites([])
                self.srv.route('/')(route)
                self.mark = len(self.srv.log)
                # Nobody signs in: the case ends once the window has asked for its page, not after a fixed time.
                # A 3 s --timeout was the whole request's deadline, so a loaded machine ran out of it searching.
                proc = base.spawn('sign-in', self.srv.url('/'), '--save', 'Shop', '--request', f'add-{i}',
                                  profile=self.profile, sites=self.sites)
                wait_for(lambda: len(self.requests(opened)) >= times, 30)
                self.run_umbra('cancel', f'add-{i}')
                proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 2)
                login = login if login.startswith('http') else self.srv.url(login)
                self.assertEqual(json.loads(self.sites.read_text()), [{'name': 'Shop', 'domain': '127.0.0.1', 'login': login}])
                self.assertEqual(len(self.requests(opened)), times, 'the window opens the page saved')
                self.assertEqual(self.requests('/pricing') + self.requests('/join'), [], 'only the sign-in link is followed')
                self.assertExit(self.run_umbra('stop'), 0)
        del self.srv.routes['/']

    def test_the_callers_sites_file_counts_not_the_daemons(self):
        self.assertExit(self.run_umbra('tabs'), 0)  # the daemon starts with self.sites
        other = base.write_sites([{'name': 'Other', 'domain': '127.0.0.1', 'login': self.srv.url('/login-xhr'), 'cookie': 'sess'}])
        self.assertExit(self.run_umbra('open', self.srv.url('/set')), 0)
        r = self.umbra('sign-in', 'Other', sites=other, guard=False)
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'Other: signed in\n')
        r = self.umbra('sign-out', 'Typo', sites=other)
        self.assertExit(r, 64)
        self.assertSays(r, 'Typo', 'Other')
        r = self.umbra('sign-out', 'Other', sites=other)
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'signed out of Other (1 cookie removed)\n')

    def test_a_check_that_cant_tell_opens_nothing_and_keeps_the_session(self):
        # The probe answers 503: the session may well be fine, so it is neither shown nor deleted.
        self.sites = base.write_sites([{'name': 'Flaky', 'domain': '127.0.0.1', 'login': self.srv.url('/login-xhr'),
                                        'cookie': 'sess', 'probe': '/api/flaky'}])
        self.assertExit(self.run_umbra('open', self.srv.url('/set')), 0)
        r = self.run_umbra('sign-in', 'Flaky', '--timeout', '10')
        self.assertExit(r, 4)
        self.assertSays(r, 'Flaky', "couldn't tell")
        self.assertEqual(self.logins(), [], 'nothing should open')
        self.assertIn('sess\t127.0.0.1', self.run_umbra('cookies', '127.0.0.1').text, 'the session must survive')
        self.assertInvisible(self.profile, 'nothing opened')

    def test_closing_an_added_account_without_a_sign_in_learns_nothing(self):
        self.sites = base.write_sites([])
        proc = base.spawn('sign-in', self.srv.url('/login-guest'), '--save', 'Shop', profile=self.profile, sites=self.sites)
        self.srv.wait_for('/guest')
        time.sleep(0.5)
        [pid] = daemon_pids(self.profile)
        self.assertTrue(quit_app(pid))
        out, err = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 3, err)
        self.assertIn('no sign-in cookie appeared for Shop', err.decode())
        self.assertEqual(json.loads(self.sites.read_text()), [{'name': 'Shop', 'domain': '127.0.0.1', 'login': self.srv.url('/login-guest')}])

    def test_quit_ends_a_handoff_but_not_the_daemon(self):
        self.assertExit(self.run_umbra('open', self.srv.url('/welcome')), 0)
        [pid] = daemon_pids(self.profile)
        proc = base.spawn('handoff', 'look', '--timeout', '60', profile=self.profile, sites=self.sites)
        self.assertTrue(wait_for(lambda: shown([pid]), 10))
        self.assertTrue(quit_app(pid))  # Command-Q in the handoff window, as the Dock or menu sends it
        out, err = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(daemon_pids(self.profile), [pid], 'Quit must not stop the daemon')
        self.assertInvisible(self.profile, 'handoff ended', settle=3)

    def test_with_no_sites_yet_the_window_opens_empty(self):
        self.sites = base.write_sites([])
        r = self.run_umbra('sign-in')
        self.assertExit(r, 0)
        self.assertEqual(r.text, "Umbra's sign-in window is open\n")
        [pid] = daemon_pids(self.profile)
        self.assertTrue(wait_for(lambda: shown([pid]), 5), 'the sign-in window never showed')
        if base.GUI:
            self.assertTrue(wait_for(lambda: app_type(pid) == 'Foreground', 5))

    def test_a_request_that_times_out_hands_the_window_to_the_next(self):
        self.assertExit(self.run_umbra('open', self.srv.url('/welcome')), 0)
        never = base.spawn('sign-in', 'Never', '--timeout', '12', profile=self.profile, sites=self.sites)
        self.assertTrue(wait_for(lambda: self.requests('/login-never'), 8))
        xhr = base.spawn('sign-in', 'Xhr', '--timeout', '40', '--request', 'auth-xhr',
                         profile=self.profile, sites=self.sites)
        self.assertTrue(wait_for(lambda: any(item['request'] == 'auth-xhr'
                                            for item in self.json('tasks', guard=False)['pending']), 5))
        self.assertIsNone(never.poll(), 'the second request arrived after the first expired')
        self.assertEqual(self.logins(), ['/login-never'])
        out, err = never.communicate(timeout=30)
        self.assertEqual(never.returncode, 2, err)
        out, err = xhr.communicate(timeout=40)
        self.assertEqual((xhr.returncode, out.decode()), (0, 'Xhr: signed in\n'), err)
        self.assertInvisible(self.profile, 'both done', settle=3)

    def test_a_check_that_answers_after_the_request_expired_opens_nothing(self):
        """The account check answers 4 s late (UMBRA_FAULTS=slow-check=4), after a 2 s sign-in request has
        expired: the window must not open the site's login page for a request no one waits on (corpus I10)."""
        self.assertExit(self.run_umbra('open', self.srv.url('/welcome'), env={'UMBRA_FAULTS': 'slow-check=4'}), 0)
        r = self.run_umbra('sign-in', 'Never', '--timeout', '2')
        self.assertSignInDeadline(r, 'Never')
        time.sleep(4)  # past the late answer
        self.assertEqual(self.logins(), [], 'a request that had expired opened its login page')

    def assertSignInDeadline(self, result, name):
        self.assertExit(result, 2)
        # If the client runs out of delivery grace first, it cannot include the daemon's site name.
        if result.err.strip() != 'request deadline elapsed while waiting for daemon reply':
            self.assertSays(result, name)
            self.assertRegex(result.err, 'request deadline|no sign-in within')

    def test_request_deadline_hides_its_named_sign_in_prompt(self):
        self.assertExit(self.run_umbra('open', self.srv.url('/set')), 0)
        # The prompt must be showing before the deadline starts: a first waiter opens it, and the deadlined
        # request joins the showing prompt, so its 2 s never include the window's load.
        first = base.spawn('sign-in', 'Never', '--timeout', '30', '--request', 'auth-first',
                           '--agent', 'auth-agent', '--task', 'auth-task', profile=self.profile, sites=self.sites)
        self.assertTrue(wait_for(lambda: self.requests('/login-never'), 20), 'the prompt never loaded its login page')
        deadlined = base.spawn('sign-in', 'Never', '--timeout', '20',
                               '--agent', 'auth-agent', '--task', 'auth-task', '--request', 'auth-deadline',
                               '--deadline', str(time.time() + 2), profile=self.profile, sites=self.sites)
        self.assertTrue(wait_for(lambda: any(item['request'] == 'auth-deadline'
                                            for item in self.json('tasks', guard=False)['pending']), 5))
        self.assertExit(self.run_umbra('cancel', 'auth-first', '--agent', 'auth-agent', '--task', 'auth-task'), 0)
        out, err = deadlined.communicate(timeout=30)
        self.assertSignInDeadline(base.Result(deadlined.returncode, out, err, 0), 'Never')
        out, err = first.communicate(timeout=30)
        self.assertEqual(first.returncode, 2, err)
        self.assertEqual(self.logins(), ['/login-never'])
        self.assertInvisible(self.profile, 'request deadline', settle=3)
        self.assertIn('sess\t127.0.0.1', self.run_umbra('cookies', '127.0.0.1').text, 'cancellation keeps authentication')

    def test_request_deadline_during_auth_check_never_opens_a_late_prompt(self):
        def delayed(h):
            time.sleep(2)
            h.reply(401, '{}', 'application/json')
        self.srv.route('/api/cancel-slow')(delayed)
        self.sites = base.write_sites([{'name': 'Slow', 'domain': '127.0.0.1',
                                        'login': self.srv.url('/login-never'), 'probe': '/api/cancel-slow'}])
        self.assertExit(self.run_umbra('runtime'), 0)
        r = self.run_umbra('sign-in', 'Slow', '--timeout', '20', '--request', 'auth-slow',
                           '--deadline', str(time.time() + 0.5))
        self.assertSignInDeadline(r, 'Slow')
        time.sleep(3)  # the asynchronous auth check has now answered
        self.assertEqual(self.logins(), [], 'a finished request must never open its login page')
        self.assertInvisible(self.profile, 'deadline during auth check', settle=3)

    def test_cancel_named_sign_in_advances_only_its_waiter(self):
        never = base.spawn('sign-in', 'Never', '--timeout', '20', '--request', 'auth-never',
                           '--agent', 'auth-agent', '--task', 'auth-task', profile=self.profile, sites=self.sites)
        self.assertTrue(wait_for(lambda: self.requests('/login-never'), 5))
        xhr = base.spawn('sign-in', 'Xhr', '--timeout', '20', '--request', 'auth-xhr',
                         profile=self.profile, sites=self.sites)
        self.assertTrue(wait_for(lambda: any(item['request'] == 'auth-xhr'
                                            for item in self.json('tasks', guard=False)['pending']), 5))
        self.assertExit(self.run_umbra('cancel', 'auth-never', '--agent', 'auth-agent', '--task', 'auth-task'), 0)
        out, err = never.communicate(timeout=5)
        self.assertEqual(never.returncode, 2, err)
        self.assertIn('cancelled', err.decode())
        out, err = xhr.communicate(timeout=8)
        self.assertEqual((xhr.returncode, out.decode()), (0, 'Xhr: signed in\n'), err)
        self.assertInvisible(self.profile, 'cancelled waiter advanced', settle=3)

    def test_cancel_one_of_two_waiters_preserves_the_shared_prompt(self):
        first = base.spawn('sign-in', 'Never', '--timeout', '20', '--request', 'auth-first',
                           profile=self.profile, sites=self.sites)
        self.assertTrue(wait_for(lambda: self.requests('/login-never'), 5))
        second = base.spawn('sign-in', 'Never', '--timeout', '20', '--request', 'auth-second',
                            profile=self.profile, sites=self.sites)
        self.assertTrue(wait_for(lambda: len(self.json('tasks', guard=False)['pending']) == 2, 5))
        self.assertExit(self.run_umbra('cancel', 'auth-first'), 0)
        first.communicate(timeout=5)
        self.assertEqual(first.returncode, 2)
        [pid] = daemon_pids(self.profile)
        self.assertTrue(wait_for(lambda: shown([pid]), 5), 'the remaining waiter still needs the prompt')
        self.assertIsNone(second.poll())
        self.assertEqual([item['request'] for item in self.json('tasks', guard=False)['pending']], ['auth-second'])
        self.assertExit(self.run_umbra('cancel', 'auth-second'), 0)
        second.communicate(timeout=5)
        self.assertEqual(second.returncode, 2)
        self.assertInvisible(self.profile, 'last shared waiter cancelled', settle=3)

    def test_mcp_cancellation_hides_only_its_named_sign_in_prompt(self):
        mcp = base.spawn('mcp', profile=self.profile, sites=self.sites, stdin=subprocess.PIPE)
        def send(message):
            mcp.stdin.write((json.dumps(message) + '\n').encode())
            mcp.stdin.flush()
        send({'jsonrpc': '2.0', 'id': 'init', 'method': 'initialize',
              'params': {'protocolVersion': '2025-06-18'}})
        send({'jsonrpc': '2.0', 'id': 'sign-in', 'method': 'tools/call',
              'params': {'name': 'sign-in', 'arguments': {'sites': ['Never'], 'timeout': 20,
                        'request': 'auth-mcp', 'agent': 'mcp-agent', 'task': 'auth-task'}}})
        self.assertTrue(wait_for(lambda: self.requests('/login-never'), 5))
        send({'jsonrpc': '2.0', 'method': 'notifications/cancelled', 'params': {'requestId': 'sign-in'}})
        self.assertTrue(wait_for(lambda: not self.json('tasks', guard=False)['pending'], 5))
        self.assertInvisible(self.profile, 'MCP sign-in cancelled', settle=3)
        mcp.stdin.close()
        mcp.stdin = None
        out, err = mcp.communicate(timeout=10)
        self.assertEqual(mcp.returncode, 0, err)
        self.assertEqual([json.loads(line)['id'] for line in out.splitlines()], ['init'],
                         'a cancelled MCP call must not emit a late result')

    def test_cancel_named_waiter_preserves_the_persons_account_window(self):
        self.assertExit(self.run_umbra('sign-in'), 0)
        never = base.spawn('sign-in', 'Never', '--timeout', '20', '--request', 'auth-pinned',
                           profile=self.profile, sites=self.sites)
        self.assertTrue(wait_for(lambda: self.requests('/login-never'), 5))
        self.assertExit(self.run_umbra('cancel', 'auth-pinned'), 0)
        never.communicate(timeout=5)
        self.assertEqual(never.returncode, 2)
        [pid] = daemon_pids(self.profile)
        self.assertTrue(shown([pid]), 'the account window belongs to the person who opened it')

    def test_no_sign_in_in_time_hides_the_window_again(self):
        self.assertExit(self.run_umbra('open', self.srv.url('/welcome')), 0)
        r = self.run_umbra('sign-in', 'Never', '--timeout', '8')
        self.assertSignInDeadline(r, 'Never')
        self.assertEqual(self.logins(), ['/login-never'])
        self.assertInvisible(self.profile, 'sign-in timed out', settle=3)
        [pid] = daemon_pids(self.profile)
        self.assertEqual(app_type(pid), 'BackgroundOnly')

    def test_sign_out_removes_only_that_sites_cookies(self):
        for host in ['127.0.0.1', 'localhost']:
            self.assertExit(self.run_umbra('open', self.srv.url('/set', host)), 0)
        r = self.run_umbra('sign-out', 'Xhr')
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'signed out of Xhr (1 cookie removed)\n')
        self.assertEqual(self.run_umbra('cookies', '127.0.0.1').text, '')
        self.assertIn('sess\tlocalhost', self.run_umbra('cookies', 'localhost').text)

    def test_showing_the_window_again_checks_every_site_again(self):
        self.assertExit(self.run_umbra('sign-in'), 0)
        [pid] = daemon_pids(self.profile)
        for name in ['Xhr', 'Probe', 'Never', 'Both']:
            self.assertShows(pid, name, 'Signed out', True)
        # Signed in outside the window, by an agent: the window can't know until it checks again.
        for host in ['127.0.0.1', 'localhost']:
            self.assertExit(self.run_umbra('open', self.srv.url('/set', host)), 0)
        self.assertExit(self.run_umbra('sign-in'), 0)
        for name in ['Xhr', 'Probe', 'Both']:
            self.assertShows(pid, name, 'Signed in', False)
        self.assertShows(pid, 'Never', 'Signed out', True)

    def returning(self):
        """A kept site that was signed in and whose own session has since ended, while the identity provider its login
        page goes through (another host) still knows the person: loading the login page signs them in again."""
        self.srv.page('/login-idp', '<title>idp</title>', headers=[('Set-Cookie', 'idp=on; Path=/; Max-Age=3600')])
        self.srv.route('/login-sso')(lambda h: h.redirect(self.srv.url('/sso-authorize', 'localhost')))
        self.srv.route('/sso-authorize')(lambda h: h.redirect(self.srv.url('/sso-callback')) if h.req.cookies.get('idp') == 'on'
                                         else h.reply(200, '<title>Log in</title><input type=password>'))
        self.srv.route('/sso-callback')(lambda h: h.redirect('/home', headers=[('Set-Cookie', 'sess=on; Path=/; Max-Age=3600')]))
        self.srv.page('/lapse', '<title>lapsed</title>', headers=[('Set-Cookie', 'sess=; Path=/; Max-Age=0')])
        self.sites = base.write_sites([{'name': 'Kept', 'domain': '127.0.0.1', 'login': self.srv.url('/login-sso'), 'cookie': 'sess',
                                        'probe': '/api/me', 'keepSignedIn': True}])
        self.assertExit(self.run_umbra('open', self.srv.url('/login-idp', 'localhost')), 0)
        self.assertExit(self.run_umbra('open', self.srv.url('/set')), 0)
        self.assertExit(self.run_umbra('keep-signed-in'), 0)

    def test_a_lapsed_session_its_login_page_brings_back_shows_signed_in(self):
        # Regression: the window said Signed out, and its Sign In opened a page that was already signed in.
        self.returning()
        self.assertExit(self.run_umbra('open', self.srv.url('/lapse')), 0)
        self.assertExit(self.run_umbra('sign-in'), 0)
        [pid] = daemon_pids(self.profile)
        self.assertTrue(wait_for(lambda: self.requests('/sso-callback'), 20), 'the window called it signed out without asking the login page')
        self.assertShows(pid, 'Kept', 'Signed in', False, timeout=30)

    def test_a_session_nothing_brings_back_shows_signed_out(self):
        self.returning()
        self.assertExit(self.run_umbra('open', self.srv.url('/lapse')), 0)
        self.srv.page('/idp-over', '<title>over</title>', headers=[('Set-Cookie', 'idp=; Path=/; Max-Age=0')])
        self.assertExit(self.run_umbra('open', self.srv.url('/idp-over', 'localhost')), 0)
        self.assertExit(self.run_umbra('sign-in'), 0)
        [pid] = daemon_pids(self.profile)
        self.assertShows(pid, 'Kept', 'Signed out', True, timeout=30)
        self.assertEqual(len(self.requests('/login-sso')), 1, 'the login page is asked once')

    def test_a_site_the_person_signed_out_of_is_not_signed_in_again(self):
        self.returning()
        self.assertExit(self.run_umbra('sign-out', 'Kept'), 0)
        self.assertExit(self.run_umbra('sign-in'), 0)
        [pid] = daemon_pids(self.profile)
        self.assertShows(pid, 'Kept', 'Signed out', True, timeout=30)
        self.assertEqual(self.requests('/login-sso'), [], 'a sign-out was undone through the identity provider')

    def test_a_site_with_no_check_is_asked_through_its_login_page(self):
        self.sites = base.write_sites([{'name': 'App', 'domain': '127.0.0.1', 'login': self.srv.url('/app')}])
        self.assertExit(self.run_umbra('sign-in'), 0)
        [pid] = daemon_pids(self.profile)
        self.assertShows(pid, 'App', 'Signed out', True)
        self.assertExit(self.run_umbra('open', self.srv.url('/set')), 0)
        self.assertExit(self.run_umbra('sign-in'), 0)  # shown again: checked again
        self.assertShows(pid, 'App', 'Signed in', False)

    def test_a_signed_in_site_with_no_check_never_opens(self):
        # The window said such a site wasn't signed in, and its Sign In showed the site, signed in.
        self.sites = base.write_sites([{'name': 'App', 'domain': '127.0.0.1', 'login': self.srv.url('/app')}])
        self.assertExit(self.run_umbra('open', self.srv.url('/set')), 0)
        r = self.run_umbra('sign-in', 'App')
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'App: signed in\n')
        self.assertInvisible(self.profile, 'already signed in')

    def test_a_sign_in_page_keeps_running_while_another_app_covers_it(self):
        if not base.GUI:
            self.skipTest('a covering window needs the GUI run (UMBRA_TEST_GUI=1)')
        binary = base.TMP / 'cover'
        subprocess.run(['xcrun', 'swiftc', '-Onone', '-o', str(binary), str(base.REPO / 'tests/cover.swift')],
                       check=True, capture_output=True, timeout=300)
        # A QR-code or single-sign-on page: it polls on a timer, and notes every visibility change.
        self.srv.page('/occl', '<title>Log in</title><input type=password><script>'
                      'const say = why => fetch("/seen?visibility=" + document.visibilityState + "&why=" + why);'
                      'say("load"); document.addEventListener("visibilitychange", () => say("change")); setInterval(() => say("tick"), 200)</script>')
        self.sites = base.write_sites([{'name': 'Occl', 'domain': '127.0.0.1', 'login': self.srv.url('/occl')}])
        proc = base.spawn('sign-in', 'Occl', profile=self.profile, sites=self.sites)
        try:
            self.assertTrue(wait_for(lambda: [r for r in self.requests('/seen') if r.query.get('visibility') == 'visible'], 20),
                            'the page was never visible')
            time.sleep(1)
            cover = subprocess.Popen([str(binary), '3'], stdout=subprocess.PIPE, text=True)
            try:
                cover.stdout.readline()
                time.sleep(0.5)  # WebKit hears of the cover within 0.3 s
                first = len(self.requests('/seen'))
                time.sleep(2)
                during = self.requests('/seen')[first:]
            finally:
                cover.kill()
                cover.wait(10)
        finally:
            proc.kill()
            proc.communicate(timeout=10)
        seen = [(r.query.get('why'), r.query.get('visibility')) for r in during]
        self.assertEqual([s for s in seen if s[1] != 'visible'], [], f'the page was told it is hidden; it saw {seen}')
        # about 10 ticks in 2 s; a hidden, throttled page gives about 2. 5 still catches throttling and leaves room for a loaded runner
        self.assertGreaterEqual(len(during), 5, f'the page ticked {len(during)} times in 2 s covered: expected about 10')

    def test_a_site_with_no_check_closes_its_page_once_it_lets_the_person_in(self):
        self.sites = base.write_sites([{'name': 'App', 'domain': '127.0.0.1', 'login': self.srv.url('/app-signin')}])
        try:
            r = self.run_umbra('sign-in', 'App')  # no Done: the page moves on to /app/home and closes
        except subprocess.TimeoutExpired:
            # Which step stalled (#37): the page never signing in (not visible as its script ran: no /set), or the
            # window not deciding the person is in after /app/home.
            seen = [f"{r.query.get('load')} {r.query.get('why')} {r.query.get('visibility')}" for r in self.requests('/seen')]
            self.fail(f'sign-in never answered; the page saw visibility {seen}; requests: {self.requests()}; '
                      f'windows shown: {shown(daemon_pids(self.profile))}')
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'App: signed in\n')
        self.assertTrue(self.requests('/app/home'))
        self.assertInvisible(self.profile, 'window closed', settle=3)

    def test_a_session_only_sign_in_cookie_gets_keep_session(self):
        site = {'name': 'Brief', 'domain': '127.0.0.1', 'login': self.srv.url('/login-brief'), 'cookie': 'sess'}
        self.sites = base.write_sites([site])
        r = self.run_umbra('sign-in', 'Brief')
        self.assertExit(r, 0)
        self.assertEqual(r.text, 'Brief: signed in\n')
        self.assertEqual(json.loads(self.sites.read_text()), [{**site, 'keepSession': True}], 'saved by the time sign-in answers')

    def test_keep_signed_in_from_the_more_menu(self):
        site = {'name': 'Kept', 'domain': '127.0.0.1', 'login': self.srv.url('/login-never'), 'cookie': 'sess'}
        self.sites = base.write_sites([site])
        self.addCleanup(base.bootout, self.profile)
        plist = base.AGENTS / f'{base.agent_label(self.profile)}.plist'
        self.assertExit(self.run_umbra('sign-in'), 0)
        [pid] = daemon_pids(self.profile)
        command = subprocess.run(['ps', '-E', '-ww', '-o', 'command=', '-p', str(pid)], capture_output=True, text=True).stdout
        agents = re.findall(r' UMBRA_AGENTS=(\S+)', command)  # only this variable: the rest of the environment stays out of the log
        self.assertEqual(agents, [str(base.AGENTS)], 'the daemon installs the agent: it must have the test folder')
        self.assertShows(pid, 'Kept', 'Signed out', True)
        self.assertFalse(self.pick(pid, 'More for Kept', 'Keep Signed In'), 'not kept yet: no checkmark')
        self.assertTrue(wait_for(lambda: plist.exists() and base.agent_loaded(self.profile), 10), 'the launch agent never loaded')
        self.assertEqual(json.loads(self.sites.read_text()), [{**site, 'keepSignedIn': True}])
        self.assertFalse((Path.home() / 'Library/LaunchAgents' / plist.name).exists(), 'UMBRA_AGENTS was ignored')
        self.assertTrue(self.pick(pid, 'More for Kept', 'Keep Signed In'), 'kept: the item has a checkmark')
        self.assertTrue(wait_for(lambda: not plist.exists(), 10), 'the launch agent stayed')
        self.assertFalse(base.agent_loaded(self.profile))
        self.assertEqual(json.loads(self.sites.read_text()), [site])

    def choose_removal(self, pid, name, button):
        self.pick(pid, f'More for {name}', 'Remove Account…')
        prompt = f'Remove {name} from Umbra?'
        self.assertTrue(wait_for(lambda: ('AXStaticText', prompt) in texts(pid), 5), 'confirmation did not name the account')
        self.assertTrue(any('Your current sign-in and website data stay in Umbra.' in text for _, text in texts(pid)))
        self.assertTrue(press(pid, button), f'could not press {button} in the confirmation')
        self.assertTrue(wait_for(lambda: ('AXStaticText', prompt) not in texts(pid), 5), 'confirmation did not close')

    def test_remove_account_keeps_website_data_and_only_removes_its_own_schedule(self):
        first = {'name': 'First', 'domain': '127.0.0.1', 'login': self.srv.url('/login-never'), 'cookie': 'sess'}
        second = {'name': 'Second', 'domain': 'localhost', 'login': self.srv.url('/login-never', 'localhost'),
                  'cookie': 'sess', 'keepSession': True, 'metadata': {'note': 'preserve this field'}}
        self.sites = base.write_sites([first, second])
        self.addCleanup(base.bootout, self.profile)
        plist = base.AGENTS / f'{base.agent_label(self.profile)}.plist'
        for site in (first, second):
            self.assertExit(self.run_umbra('open', self.srv.url('/set', site['domain'])), 0)
        self.assertExit(self.run_umbra('keep-signed-in', 'First', 'Second'), 0)
        self.assertExit(self.run_umbra(), 0)  # the app bundle opens Accounts with no arguments
        [pid] = daemon_pids(self.profile)
        self.assertShows(pid, 'First', 'Signed in', False)
        self.assertShows(pid, 'Second', 'Signed in', False)

        before = self.sites.read_bytes()
        self.choose_removal(pid, 'First', 'Cancel')
        self.assertEqual(self.sites.read_bytes(), before)
        self.assertShows(pid, 'First', 'Signed in', False)

        self.choose_removal(pid, 'First', 'Remove Account')
        self.assertTrue(wait_for(lambda: self.row(pid, 'First') is None, 5))
        self.assertEqual(json.loads(self.sites.read_text()), [{**second, 'keepSignedIn': True}])
        self.assertShows(pid, 'Second', 'Signed in', False)
        self.assertTrue(plist.exists())
        self.assertTrue(base.agent_loaded(self.profile))
        visits = self.run_umbra('keep-signed-in')
        self.assertExit(visits, 0)
        self.assertEqual(len(visits.text.splitlines()), 1)
        self.assertIn('Second: signed in', visits.text)
        self.assertExit(self.run_umbra('sign-in', 'First'), 64)
        self.assertShows(pid, 'Second', 'Signed in', False)
        self.assertIn('sess\t', self.run_umbra('cookies', first['domain']).text)

        self.choose_removal(pid, 'Second', 'Remove Account')
        self.assertTrue(wait_for(lambda: not plist.exists(), 10))
        self.assertFalse(base.agent_loaded(self.profile))
        self.assertEqual(json.loads(self.sites.read_text()), [])
        self.assertTrue(wait_for(lambda: any('No accounts yet' in text for _, text in texts(pid)), 5))
        self.assertIn('sess\t', self.run_umbra('cookies', second['domain']).text)
        self.assertTrue(quit_app(pid))
        self.assertTrue(wait_for(lambda: not shown([pid]), 5))
        self.assertExit(self.run_umbra(), 0)
        self.assertTrue(wait_for(lambda: any('No accounts yet' in text for _, text in texts(pid)), 5))

    def test_remove_account_uses_the_file_where_the_row_came_from(self):
        site = {'name': 'First', 'domain': '127.0.0.1', 'login': self.srv.url('/login-never'), 'cookie': 'sess'}
        original = base.write_sites([site])
        self.sites = original.with_suffix('.link.json')
        self.sites.symlink_to(original.name)
        other = base.write_sites([site, {**site, 'name': 'Second'}])
        self.addCleanup(base.bootout, self.profile)
        self.assertExit(self.run_umbra('sign-in'), 0)
        self.assertExit(self.umbra('sign-in', sites=other, guard=False), 0)
        self.assertExit(self.umbra('keep-signed-in', 'Second', sites=other, guard=False), 3)
        self.assertTrue(base.agent_loaded(self.profile))
        [pid] = daemon_pids(self.profile)
        self.assertShows(pid, 'First', 'Signed out', True)
        self.assertShows(pid, 'Second', 'Signed out', True)
        conflict = self.umbra('sign-in', 'First', '--timeout', '3', sites=other, guard=False)
        self.assertExit(conflict, 1)
        self.assertIn('A different account named First is already open', conflict.err)

        self.choose_removal(pid, 'First', 'Remove Account')
        self.assertTrue(wait_for(lambda: self.row(pid, 'First') is None, 5))
        self.assertTrue(self.sites.is_symlink())
        self.assertEqual(json.loads(original.read_text()), [])
        self.assertEqual(json.loads(other.read_text()), [site, {**site, 'name': 'Second', 'keepSignedIn': True}])
        self.assertTrue(base.agent_loaded(self.profile))


if __name__ == '__main__':
    base.main()
