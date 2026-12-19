# Working on Umbra

Umbra is a headless WebKit browser for agents on macOS: one daemon per profile, signed in.

## Safety
- The default profile is the owner's real signed-in store, used by live jobs. Run every Umbra command
  with `UMBRA_PROFILE=test-$RANDOM UMBRA_IDLE=60 UMBRA_AGENTS=$(mktemp -d)`; when done, `umbra stop`
  that profile and delete its files (`~/Library/Application Support/Umbra/*-<name>.*`, its WebKit store).
- Run `build/Umbra.app/Contents/MacOS/umbra`, never the installed app; never `make install`.
- Tests and manual checks visit 127.0.0.1 only. Never print, log or return a cookie value.

## Pull requests
- Label each one `agent` and exactly one `class:` (tests, lint, bugfix, feature or ci), then arm
  auto-merge: `gh pr merge N --auto --merge`. The gate's `verdict` check decides (scripts/merge_gate.py);
  never merge directly.
