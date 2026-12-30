# Working on Umbra

Umbra is a headless WebKit browser for agents on macOS: one daemon per profile, signed in.

## Safety
- The default profile is the owner's real signed-in store, used by live jobs. Run every Umbra command
  with `UMBRA_PROFILE=test-$RANDOM UMBRA_IDLE=60 UMBRA_AGENTS=$(mktemp -d)`; when done, `umbra stop`
  that profile and delete its files (`~/Library/Application Support/Umbra/*-<name>.*`, its WebKit store).
- Run `build/Umbra.app/Contents/MacOS/umbra`, never the installed app; never `make install`.
- Tests and manual checks visit loopback only (`127.0.0.1` or `localhost`). Never print, log or return a cookie value.

## Pull requests
- Branch from `origin/main` right after `git fetch origin`. Put worktrees in `.claude/worktrees/`, never beside the repo.
- End every commit message with the trailer `Agent: claude-code`.
- Run `make check-fast` (or `make check` on CI's pinned Xcode) before pushing.
- Label each one `agent` and exactly one `class:` (tests, lint, bugfix, feature or ci), then arm
  auto-merge: `gh pr merge N --auto --merge`. The gate's `verdict` check decides (scripts/merge_gate.py);
  never merge directly.
- For `class:feature`, and a `class:bugfix` that changes `tests/golden/`, run `python3 scripts/verifier.py N` after pushing so the `verifier` commit
  status is posted on the head commit; `gate/verdict` waits for it.
