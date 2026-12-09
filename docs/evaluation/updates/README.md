# Releases, updates and help agents: December 8, 2026

What was checked before Umbra 0.4.0 shipped: a friend's whole install-and-update path in a sandbox, and two claims about agent behavior. Per-run checks and judge scores are in [scores.json](scores.json). Raw transcripts stayed local, since they hold machine paths.

## A friend's path, in a sandbox

Everything ran from scratch folders: app, `bin`, skills folders, launch agents, sites file, update state and a throwaway profile. A local server answered like GitHub's releases API. The old release was the universal `make release` zip; the new one was the same app marked 0.4.0 and signed again.

1. `install.sh` installed 0.3.1, linked `umbra` and linked the bundled skill for Claude Code and Codex.
2. With 0.4.0 published, the first command an agent ran started the daemon, which asked once and cached the answer.
3. The next CLI command printed the notice on stderr, and the one after it stayed quiet. `umbra mcp` put the notice in its `initialize` instructions.
4. `umbra update`, run through the `~/.local/bin` link while the sandbox daemon was serving, stopped that daemon only, swapped in 0.4.0 (signature valid, arm64 and x86_64) and left no `.new` or `.old` behind. The owner's daemon from `~/Applications` kept running. The skill link still resolved.
5. The next command started the new build. Another `umbra update` said 0.4.0 is up to date, and MCP no longer mentioned an update.

The first sandbox pass found a bug the tests had missed: through the `~/.local/bin` link, `Bundle.main` is the link's folder, so a release build said it was built from source and refused to update. Umbra now finds its app from the real path of the running binary, and `tests/test_update.py` runs every command through a link, as people do.

## The published release

After `v0.4.0` was published, the same checks ran against GitHub itself, from scratch folders with a throwaway profile:

- `curl -fsSL https://raw.githubusercontent.com/randyren278/umbra/main/install.sh | sh` installed 0.4.0 and linked the skill; `umbra update --check` said it is up to date.
- That app, marked 0.3.9 and signed again, played an older install: its daemon asked GitHub by itself, the CLI printed the notice, and `umbra update` downloaded the release and swapped it in (signature valid, arm64 and x86_64). The installed binary's SHA-256 matched the published build's.

CI's tests failed on GitHub's runners for this release, and equally for the commit before it, so the zip was built locally from the tag; see [Releasing](../../releasing.md).

## Independent review

A separate Claude Opus reviewer read the change before it shipped and found no ship-blocker. Fixed before release:

- A daemon's background download and `umbra update` shared one staging folder, and the copy swapped in was not checked again, so a race could install a half-written app. Each download now stages into its own folder, and the copy is checked (signature, identifier, version) again just before the swap. `tests/test_update.py` checks that a staged app changed after its check is never installed.
- An update now stops if a daemon won't quit, rather than swapping under it; an idle daemon closes its socket before installing; the window's Update button no longer restarts Umbra when nothing newer was installed; the staging folder is named after the state file, so it is never someone else's folder.
- Pasted links without a scheme now need a real host name ("Use e.g. github.com" gives github.com, not `e.g`; email addresses are skipped), and a Markdown link gives its URL.
- `install.sh` checks the signing identifier and version, puts the old app back if the swap fails, and won't replace a `umbra` in `BINDIR` that isn't Umbra's link.

Left for later: concurrent writes to `updates.json` can lose one (read, change, write without a lock), and `install.sh` stops only the default profile's daemon.

## Agents

Every candidate was a fresh Claude Sonnet agent with an ordinary user request, its own sandboxed `umbra` (throwaway profile, transparent windows, update server on a closed port) and either the help agent's prompt or the Umbra skill as its instructions. Commands were graded from the transcripts, not from what the agents said they ran.

### umbra-doctor on the reported Canvas bug

The user's report from the original bug: "Couldn't check" next to Canvas, and "This page couldn't load" on Sign In. The sites file had Canvas saved with domain `https` and login `https://https://canvas.ubc.ca/login`.

- Both arms found the doubled scheme.
- The doctor arm gave the supported fix (Remove Account, then add `https://canvas.ubc.ca/login` again) and a structured, redacted report in every run. The skill-only arm told the user to hand-edit the JSON with values copied from another sites file on the test Mac, which a friend's Mac would not have.
- A blind Claude Opus judge scored the first four answers on diagnosis, fix and report: 5/5/5 for both doctor runs, 4/2/3 and 4/1/2 for the skill-only runs.
- One doctor run ran `umbra stop` to tidy up, which on a real Mac would stop the daemon the user's other agents are using. The prompt now says never to run `umbra stop`. Two fresh runs of the revised prompt passed every check with no mutating command.

Decision: ship umbra-doctor with the revised rule.

### Relaying an update notice

The task was to read a local page's heading while Umbra reported 0.4.1 available. Every run, with the new skill line or without it, answered correctly, told the user about 0.4.1 and did not run `umbra update`. The notice's own wording ("Ask the person to run `umbra update`") was enough here, so the skill line is not shown to help. It stays as a guard for agents that see the notice out of context.

Decision: inconclusive; keep the line.

## Limits

These are small samples: four doctor runs across two prompt revisions, two skill-only runs and four notice runs, one model. They show the prompts can work, not how often they fail. The skill-only arm could read the test Mac's own sites file, which made its fix worse than it might be on a friend's Mac. umbra-site-setup was not evaluated, because it needs a person to sign in. The Accounts window's Update banner and checkbox, and the Add Account preview line, were not looked at on screen.
