# Test evidence

Every test run keeps and checks a record of what its daemons did, so a crash or a safety break
fails the test instead of disappearing with the throwaway profile.

## What the harness checks

`tests/test_umbra.py` creates every test profile (`new_profile()`) and remembers which test, or
which class in `setUpClass`, asked for it. Every suite that imports it gets these checks:

- **Daemon logs.** After each test, and again when the suite exits and its daemons have stopped,
  the profile's logs (`~/Library/Application Support/Umbra/*-<profile>.log`) are scanned. A line
  containing `Fatal error` (a Swift trap) or starting with `invariant:` fails the test that owns
  the profile. A line written after the last test, while a daemon stops for example, fails the run
  and names the owning test.
- **Cookie values.** `tests/server.py` gives every cookie value it sends a per-run prefix
  (`canary-<random>-`) and removes it from what its routes receive. If that prefix shows up in a
  command's stdout or stderr, or in a daemon log, the test fails (AGENTS.md safety rule 6). The
  message never repeats the value.
- **Leftovers.** After deleting a profile's store and files, cleanup watches them for 2 s. Anything
  that comes back, such as a late write or a launch agent, fails the run and names the owning test.

`tests/mcp_conformance.py` manages its own two profiles and makes the same daemon-log check
when it cleans up.

## Environment

| Variable | Set by | Effect |
|---|---|---|
| `UMBRA_EVIDENCE=DIR` | you or CI | Before a profile is deleted, its `daemon-<profile>.log` and `activity-<profile>.jsonl` are copied to `DIR/<suite>/<Class.test>/` (`DIR/mcp_conformance/<profile>/` for MCP). Upload DIR when a run fails. |
| `UMBRA_CHECK=1` | the harness, for every umbra it starts; `tests/run.sh` exports it | The daemon writes `invariant: …` to its log when an internal invariant breaks. The harness fails on those lines. |
| `UMBRA_TIME_SCALE=F` | `tests/test_explore.py` (0.2) for its deadline tests | Multiplies `explore`'s waits: the 30 s page-load cap, the 5 s settle, the 0.5 s pacing between pages, and the 60 s and 2 s deadline margins. The default is 1. The daemon reads it when it starts, so pass it to the command that starts the daemon. |

```sh
UMBRA_EVIDENCE=$(mktemp -d) python3 tests/test_explore.py
```
