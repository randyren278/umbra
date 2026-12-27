<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/penumbra-header-dark.svg">
  <img src="assets/penumbra-header.svg" width="100%" alt="Umbra wordmark beside the Penumbra eclipse, with violet braille streamlines and one amber trail.">
</picture>

**An extremely fast, signed-in browser for agents on your Mac.** Umbra runs native WebKit in the background. Sign in once in Umbra's Accounts window, then use the same session from your shell or an MCP client.

[Install](#install) · [See a browsing session](#see-what-an-agent-sees) · [Benchmarks](#benchmarks) · [Commands](#commands) · [Safety](#safety)

## Install

**macOS 14 or later**, on Apple Silicon or Intel.

```sh
curl -fsSL https://raw.githubusercontent.com/randyren278/umbra/main/install.sh | sh
```

A fresh install puts Umbra in `~/Applications` and links `umbra` in `~/.local/bin`. Add that directory to your PATH if needed. The installer links the agent skill for Claude Code and Codex when it finds them. Use `umbra update` to upgrade an existing installation.

`umbra doctor` checks the install and your sites and names the fix for each problem it finds; `umbra doctor --report` adds a bug report without cookie values.

## Start browsing

Give each task a fresh tab name. `--new` protects a draft if that name is already in use. `--look` returns the page outline with the first reply.

```sh
umbra open https://example.com --new --tab reading --look
umbra markdown --main --tab reading
umbra tab close reading
```

Temporary tabs belong to the requests that opened them. A repair replays a saved task in its own tab, closes any popups it opened and leaves your selected tab alone. Canceling a repair while it waits for a reply keeps the saved instructions intact. Check the site before retrying because a request may already have reached it.

For signed-in work, open Umbra and add an account. Umbra keeps those sign-ins in its own store. If `keep-signed-in` is refreshing your session in a hidden page, an agent opening that site waits for the refresh to finish.

A person can take over a tab with `umbra handoff`. Taking over stops frame capture by `umbra record` on that tab. While the person is in control, Umbra rejects queued actions and new requests on that tab. A popup opened during review has the same protection until its window closes or the person hands back the parent tab. Use Umbra for background browsing and when you request it by name. Use your normal browser for pages you want to see on screen.

If a form opens a receipt in a new tab, `act --submit --look` previews it. If the preview is missing or payment is pending, check `umbra text --tab NAME` with the name after `opened tab` (`newTab` in JSON). Neither is evidence that the order failed.

If `read --cookie` exits with code 3, the page it reached was missing the required cookie. A redirect may have taken it to a different site. The read script didn’t run. Keep any `--until` condition read-only because Umbra evaluates it before the check. Check the site you requested in Accounts (`umbra sign-in`), then retry with the same guard. For a pending workflow, retry by resuming the same checkpoint with `--resume --resolve retry`.
If a site changes the option you asked for during `select`, Umbra stops. Take a new snapshot to see what the site selected before trying again.

To connect Codex, Claude Code, Claude Desktop or Cursor, print the MCP configuration:

```sh
umbra mcp --print-config
```

## Why Umbra

<!-- runtime-panel: why-umbra -->
<picture>
  <source media="(max-width: 600px)" srcset="assets/docs/why-umbra-mobile-cc34dc033d.svg">
  <img src="assets/docs/why-umbra-b2bdc3f5a3.svg" width="100%" alt="Native to your Mac: WebKit is already there. A small Swift app gives your agent direct browser commands. Sign in once. Keep going: Persistent accounts in Umbra’s own store. Your agents pick up the session across commands. Your screen stays yours: Browse invisibly in the background. Bring a page forward for sign-in or a human handoff. One session. Every tool: Shell, MCP, Python, TypeScript and Swift share live tabs. Bring Codex, Claude Code or Cursor. Agents that work together: Named tabs, ownership leases, bounded admission, deadlines and cancellation coordinate parallel work. Read less. Do more: Observe changes, extract typed records, batch checked steps and resume explicit checkpoints.">
</picture>
<!-- /runtime-panel -->

Python, TypeScript and Swift clients are single files in [sdk/](sdk/); each one's header shows how to use it.

## Benchmarks

<!-- runtime-panel: hero-benchmark -->
<picture>
  <source media="(max-width: 600px)" srcset="assets/docs/hero-benchmark-mobile-7caa78771c.svg">
  <img src="assets/docs/hero-benchmark-d9324ae960.svg" width="100%" alt="10× faster clicks than Playwright. CLICKS + DOM UPDATE: Umbra 1.52 ms; Playwright Chromium 16.02 ms (10.5×); Playwright WebKit 65.85 ms (43.3×). 100 clicks: 0.15 s in Umbra, 1.60 s in Playwright Chromium. ACCESSIBILITY SNAPSHOTS: Umbra 0.94 ms; Playwright Chromium 3.57 ms (3.8×); Playwright WebKit 4.41 ms (4.7×). 100 page reads: 0.09 s in Umbra, 0.36 s in Playwright Chromium.">
</picture>

*Local pages, over the daemon socket · 20-run medians · Apple M1 Pro. A CLI call costs more, and a real site adds its own load time.* [Every benchmark and its caveats](#full-benchmarks)

**50% fewer tokens than Playwright MCP** across a 27-state task with `observe`: cheaper agent runs, and more of the context window left for the work.
<!-- /runtime-panel -->

## See what an agent sees

A snapshot turns a page into a compact list of headings and controls. An agent can act on a ref such as `e1`, then snapshot again after navigation. The tab and its sign-in carry over between commands.

When several tasks are open, use `umbra script --tab orders 'return await umbra.text()'` to stay on the tab named `orders`. The same name applies to `umbra.act("here", …)`, `umbra.tab("select")` and `umbra.tab("close")` unless a step names another tab.

Against the Northwind Ops fixture (`python3 bench/site/server.py --port 8765`):

```console
$ umbra snapshot --interactive --scope main
Dashboard · Northwind Ops · http://127.0.0.1:8765/app
- heading "Dashboard" [level=1]
- heading "Recent orders" [level=2]
- link "Orders →" [ref=e1] → /app/orders

$ umbra click e1
clicked link "Orders →" (e1) → Orders · Northwind Ops · http://127.0.0.1:8765/app/orders
```

If a click times out, check the error. `No click sent` means Umbra was still waiting for the target. If the click may have taken effect, check for a receipt or a changed page before trying again.

## Opt-in low-memory sessions

Use declared API sessions for supported same-origin JSON routes without creating a browser. For browser tasks that can run without visibility-dependent rendering, opt a new tab into nonvisual mode:

```sh
umbra open example.com --new --tab reading --nonvisual
umbra dom read --tab reading
umbra dom find --tab reading --query urgent
umbra render --tab reading
```

Native input and capture switch the tab to full rendering on their own; `render` does it without reloading. [Memory results](#full-benchmarks)

## Commands

`umbra help` lists every command, `umbra help <command>` explains one, `umbra help sites` describes the sites file, and `umbra schema` gives every parameter as JSON.

## Safety

Open Umbra and choose **Activity** to see what agents ran. If a read stopped at a sign-in check, choose **Open Accounts** to review your sign-ins. A redirect can cause this even when you’re still signed in. Umbra won’t retry the read for you.

- An agent on a signed-in site can read, click and submit as you. Give it only the profiles you would trust it with; `--profile NAME` keeps a separate store.
- Umbra never types your passwords and never prints a cookie value. Anyone who can read your home folder can reuse the sessions in its store, as with any browser.
- `keepSession` and `keepSignedIn` keep cookies on disk and visit sites with them. Turn them on only where a site needs it, on a Mac you trust.
- If a page moves focus while an agent is typing, Umbra can stop partway through. Check what reached the field before retrying.
- For a scheduled job, run Umbra from a LaunchAgent with absolute paths, since launchd's PATH lacks `~/.local/bin`. Give the job its own `--profile` when it needs a separate identity, and debug the script against a throwaway profile first.
- A build under another bundle identifier gets an empty store, so every site signs out.

## Full benchmarks

<details>
<summary>Every panel, its caveats and raw results</summary>

<!-- runtime-panel: competitive-benchmarks -->
<picture>
  <source media="(max-width: 600px)" srcset="assets/docs/competitive-benchmarks-mobile-e46b9d7fb2.svg">
  <img src="assets/docs/competitive-benchmarks-d0d8b3ee78.svg" width="100%" alt="CLICKS + DOM UPDATE: Umbra 1.52 ms; Playwright Chromium 16.02 ms (10.5×); Playwright WebKit 65.85 ms (43.3×); ACCESSIBILITY SNAPSHOTS: Umbra 0.94 ms; Playwright Chromium 3.57 ms (3.8×); Playwright WebKit 4.41 ms (4.7×); CONTROLLED FORM FILLING: Umbra 1.27 ms; Playwright Chromium 2.13 ms (1.7×); Playwright WebKit 2.96 ms (2.3×); PNG SCREENSHOTS: Umbra 50.16 ms; Playwright Chromium 84.86 ms (1.7×); Playwright WebKit 57.12 ms (1.1×). Same local fixtures · 20-run medians · Apple M1 Pro · recorded 2026-10-13. Umbra daemon socket vs Playwright 1.62.1 drivers. Excludes fresh CLI/MCP overhead. Clicks include each tool’s actionability policy. STATEFUL MCP OBSERVATIONS: 50% fewer canonical result tokens vs Playwright MCP Chromium and WebKit; Umbra 12,491, Chromium 25,434, WebKit 25,211. Complete task prose, form state and actionable controls retained. 27 local states × 3 repeats per browser · median totals · o200k_base · 2026-10-23 UTC. Umbra opt-in observe deltas + full text on every state vs Playwright MCP 0.0.83 full snapshots. Initial/reset snapshots included. Canonical result JSON only; setup/actions excluded. Not total agent or billed tokens.">
</picture>
<!-- /runtime-panel -->

[Speed benchmarks](docs/evaluation/latency/results.json) · [Token benchmark, method and raw results](docs/evaluation/observation-tokens/results.json) · [CLI against socket latency](docs/evaluation/observation-tasks/latency.json)

The speed figures are local pages measured over the daemon socket. A CLI call costs more, and a real site adds its own load time.

<!-- runtime-panel: low-memory-comparison -->
<picture>
  <source media="(max-width: 600px)" srcset="assets/docs/low-memory-comparison-mobile-6b7638691b.svg">
  <img src="assets/docs/low-memory-comparison-d35328c3a4.svg" width="100%" alt="Matched local signed-in-like fixture, three reordered sessions per mode on M1 Pro. After ten task mixes, stock four-WebKit footprint was 371–379 MiB versus 75–76 MiB with three API views and one retained WebKit view. After ten native actions, stock was 438–443 MiB versus 221–222 MiB hybrid, a paired 49.3–50.1 percent reduction. All views retained. Native physical footprint includes client helpers, not summed RSS or globally deduplicated RAM. No live-site benchmark.">
</picture>
<!-- /runtime-panel -->

The hybrid keeps three supported API views and one live WebKit fallback. Measurements use the same signed-in-like local tasks on an M1 Pro, with new isolated profiles and all views retained. Physical footprint includes daemon and WebKit helpers; it is not summed RSS or globally deduplicated RAM. [Raw results](docs/evaluation/low-memory/results.json).

A nonvisual tab retains its WebKit view and JavaScript state. Native input and capture promote it automatically; `render` promotes explicitly without reloading. Promotion is sticky, and the offscreen window remains invisible. Animation frames may pause before promotion. Ordinary browser commands retain their existing defaults.

<!-- runtime-panel: low-memory-reads -->
<picture>
  <source media="(max-width: 600px)" srcset="assets/docs/low-memory-reads-mobile-059674e618.svg">
  <img src="assets/docs/low-memory-reads-a91871aace.svg" width="100%" alt="Separate matched read cohort with three sessions per mode. Candidate footprint: 20.1–20.2 MiB for three API views without WebKit; 68.2–71.4 MiB with a retained windowless JavaScript WebKit view; 225.2–228.0 MiB after native work. Across three candidate sessions, 90 API reads and 90 DOM read/find/link tasks passed without render-host promotion. Native and pixel work promoted once per session, preserving the same view and matching pixels. C3 equivalent reads also stayed windowless; no additional RAM reduction demonstrated. Not live-site measurements.">
</picture>
<!-- /runtime-panel -->

`api read` uses declared GET/HEAD routes. `dom read/find/links` reads bounded main-document structure without style, geometry or input; CSS-hidden text may be included. Native input, geometry and pixels need the full browser. These explicit contracts expand no-render task coverage; they do not demonstrate a further RAM reduction over efficient C3 reads.

</details>

[MIT](LICENSE) © 2026 Randy Ren
