# Latency on a local page, one CLI process per command

Measured by `python3 bench/latency_real.py` (20 runs after 2 warmups, M1 Pro, macOS 27.0.1, local 127.0.0.1 page with 60 links/buttons/inputs, six other builds running on the machine, so p95s are noisy). Real signed-in `read` calls in `activity.jsonl` took 0.9 to 2.1 s (median 1.2 s over 34 calls): that is the site's network and scripts, not Umbra.

### Daemon running, 0.7 s between runs (an agent's turn gap)

| command | p50 ms | p95 ms | min ms |
|---|---:|---:|---:|
| open | 31 | 77 | 27 |
| snapshot --interactive | 23 | 199 | 19 |
| read (scratch tab) | 52 | 115 | 44 |
| tabs (process start + socket round trip) | 18 | 40 | 17 |

### No daemon

| command | p50 ms | p95 ms | min ms |
|---|---:|---:|---:|
| one-shot read | 450 | 1819 | 316 |
| cold open (spawns the daemon) | 806 | 1230 | 532 |

### Where a one-shot `read` spends its time (timestamps in the process, 20 runs, median ms)

| stage | ms |
|---|---:|
| exec to main | 12 |
| registry, sites file, argument parsing | 4 |
| `NSApplication.shared` + activation policy (AppKit start) | 82 |
| `configuration()` (data store, preferences) | 53 |
| `WKWebView` creation | 41 |
| load of the page (web process launch, fetch, `didFinish`) | 101 |
| script, cookie flush, exit | 5 |

About 300 ms in all. Everything above 5 ms is AppKit or WebKit start-up; Umbra's own code (parse, lock, JSON, print, cookie persist) adds under 10 ms. Nothing in this path is an avoidable wait, so no latency change was made. Back to back daemon `read`s without a gap measured 113 ms against 52 ms with it, because the spare web process is made 0.5 s after a tab opens; that delay is left alone since it keeps the spare's start-up off the page being loaded.

### Spell checking (the one change)

Typing asked the system spell checker, candidate list and substitution services on every edit (670 `NSSpellServer ... timed out` lines in one daemon log). They are now off for every web view in the process through the argument defaults domain, which is never written to disk. This also stopped macOS rewriting typed text: before the change, pressing `"a" -- ` into a textarea produced `“a” — `; `tests/test_speed.py` covers it. The timeout lines could not be reproduced on a fixture, so no latency gain is claimed for it.
