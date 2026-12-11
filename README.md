<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/penumbra-header-dark.svg">
  <img src="assets/penumbra-header.svg" width="100%" alt="Umbra wordmark beside the Penumbra eclipse, with violet braille streamlines and one amber trail.">
</picture>

**A signed-in browser for agents on your Mac.** Umbra runs native WebKit in the background. Sign in once in Umbra's Accounts window, then use the same session from your shell or an MCP client.

[Install](#install) · [See a browsing session](#see-what-an-agent-sees) · [Benchmarks](#benchmarks) · [Documentation](docs/README.md)

## Install

**macOS 14 or later**, on Apple Silicon or Intel.

```sh
curl -fsSL https://raw.githubusercontent.com/randyren278/umbra/main/install.sh | sh
```

A fresh install puts Umbra in `~/Applications` and links `umbra` in `~/.local/bin`. Add that directory to your PATH if needed. The installer links the agent skill for Claude Code and Codex when it finds them. Use `umbra update` to upgrade an existing installation. [Installation and update options](docs/install.md)

## Start browsing

```sh
umbra open https://example.com
umbra snapshot --interactive
umbra markdown --main
```

For signed-in work, open Umbra and add an account. Umbra keeps those sign-ins in its own store. A person can take over a tab with `umbra handoff`, then return it to the agent. Use Umbra for background browsing and when you request it by name. Use your normal browser for pages you want to see on screen. [Accounts and handoff](docs/sessions.md) · [Agent routing](docs/agents.md)

To connect Codex, Claude Code, Claude Desktop or Cursor, print the MCP configuration:

```sh
umbra mcp --print-config
```

[MCP setup](docs/mcp.md) · [Command reference](docs/commands.md)

## See what an agent sees

A snapshot turns a page into a compact list of headings and controls. An agent can act on a ref such as `e1`, then snapshot again after navigation. The tab and its sign-in carry over between commands.

From the [Northwind Ops fixture walkthrough](docs/walkthrough.md):

```console
$ umbra snapshot --interactive --scope main
Dashboard · Northwind Ops · http://127.0.0.1:8765/app
- heading "Dashboard" [level=1]
- heading "Recent orders" [level=2]
- link "Orders →" [ref=e1] → /app/orders

$ umbra click e1
clicked link "Orders →" (e1) → Orders · Northwind Ops · http://127.0.0.1:8765/app/orders
```

## In the Penumbra update

- The redesigned Accounts window opens after a short welcome on first launch or after an update.
- Activity shows up to 30 days of command history. Page habits can warm frequently used sites, and `umbra at-login on` starts the daemon at login.
- Add Account can find a sign-in page from a site name or address. Batches report what changed on the page.
- Automatic task learning and recipe replay are disabled by default after missing the repeat-task efficiency target.

[Release notes](https://github.com/randyren278/umbra/releases/tag/v0.5.1) · [Penumbra design guide](docs/design.md)

## Benchmarks

<!-- runtime-panel: competitive-benchmarks -->
<picture>
  <source media="(max-width: 600px)" srcset="assets/docs/competitive-benchmarks-mobile-e46b9d7fb2.svg">
  <img src="assets/docs/competitive-benchmarks-d0d8b3ee78.svg" width="100%" alt="CLICKS + DOM UPDATE: Umbra 1.52 ms; Playwright Chromium 16.02 ms (10.5×); Playwright WebKit 65.85 ms (43.3×); ACCESSIBILITY SNAPSHOTS: Umbra 0.94 ms; Playwright Chromium 3.57 ms (3.8×); Playwright WebKit 4.41 ms (4.7×); CONTROLLED FORM FILLING: Umbra 1.27 ms; Playwright Chromium 2.13 ms (1.7×); Playwright WebKit 2.96 ms (2.3×); PNG SCREENSHOTS: Umbra 50.16 ms; Playwright Chromium 84.86 ms (1.7×); Playwright WebKit 57.12 ms (1.1×). Same local fixtures · 20-run medians · Apple M1 Pro · recorded 2026-10-13. Umbra daemon socket vs Playwright 1.62.1 drivers. Excludes fresh CLI/MCP overhead. Clicks include each tool’s actionability policy. STATEFUL MCP OBSERVATIONS: 50% fewer canonical result tokens vs Playwright MCP Chromium and WebKit; Umbra 12,491, Chromium 25,434, WebKit 25,211. Complete task prose, form state and actionable controls retained. 27 local states × 3 repeats per browser · median totals · o200k_base · 2026-10-23 UTC. Umbra opt-in observe deltas + full text on every state vs Playwright MCP 0.0.83 full snapshots. Initial/reset snapshots included. Canonical result JSON only; setup/actions excluded. Not total agent or billed tokens.">
</picture>
<!-- /runtime-panel -->

[Speed benchmarks](docs/evaluation/latency/README.md) · [Token benchmark, method and raw results](docs/evaluation/observation-tokens/README.md) · [CLI against socket latency](docs/evaluation/observation-tasks/latency.md)

The speed figures are local pages measured over the daemon socket. A CLI call costs more, and a real site adds its own load time.

<!-- runtime-panel: low-memory-comparison -->
<picture>
  <source media="(max-width: 600px)" srcset="assets/docs/low-memory-comparison-mobile-6b7638691b.svg">
  <img src="assets/docs/low-memory-comparison-d35328c3a4.svg" width="100%" alt="Matched local signed-in-like fixture, three reordered sessions per mode on M1 Pro. After ten task mixes, stock four-WebKit footprint was 371–379 MiB versus 75–76 MiB with three API views and one retained WebKit view. After ten native actions, stock was 438–443 MiB versus 221–222 MiB hybrid, a paired 49.3–50.1 percent reduction. All views retained. Native physical footprint includes client helpers, not summed RSS or globally deduplicated RAM. No live-site benchmark.">
</picture>
<!-- /runtime-panel -->

The hybrid keeps three supported API views and one live WebKit fallback. Measurements use the same signed-in-like local tasks on an M1 Pro, with new isolated profiles and all views retained. Physical footprint includes daemon and WebKit helpers; it is not summed RSS or globally deduplicated RAM. [Results, methodology and reproduction](docs/evaluation/low-memory/README.md).

## Runtime and clients

<!-- runtime-panel: why-umbra -->
<picture>
  <source media="(max-width: 600px)" srcset="assets/docs/why-umbra-mobile-cc34dc033d.svg">
  <img src="assets/docs/why-umbra-b2bdc3f5a3.svg" width="100%" alt="Native to your Mac: WebKit is already there. A small Swift app gives your agent direct browser commands. Sign in once. Keep going: Persistent accounts in Umbra’s own store. Your agents pick up the session across commands. Your screen stays yours: Browse invisibly in the background. Bring a page forward for sign-in or a human handoff. One session. Every tool: Shell, MCP, Python, TypeScript and Swift share live tabs. Bring Codex, Claude Code or Cursor. Agents that work together: Named tabs, ownership leases, bounded admission, deadlines and cancellation coordinate parallel work. Read less. Do more: Observe changes, extract typed records, batch checked steps and resume explicit checkpoints.">
</picture>
<!-- /runtime-panel -->

[Shared runtime](docs/runtime/README.md) · [Persistent clients](sdk/README.md) · [Accounts and handoff](docs/sessions.md)

## Opt-in low-memory sessions

Use [declared API sessions](docs/api.md) for supported same-origin JSON routes without creating a browser. For browser tasks that can run without visibility-dependent rendering, opt a new tab into nonvisual mode:

```sh
umbra open example.com --new --tab reading --nonvisual
umbra dom read --tab reading
umbra dom find --tab reading --query urgent
umbra render --tab reading
```

The tab retains its WebKit view and JavaScript state. Native input and capture promote it automatically; `render` promotes explicitly without reloading. Promotion is sticky, and the offscreen window remains invisible. Animation frames may pause before promotion. Ordinary browser commands retain their existing defaults. [Modes, API contracts and limitations](docs/api.md).

<!-- runtime-panel: low-memory-reads -->
<picture>
  <source media="(max-width: 600px)" srcset="assets/docs/low-memory-reads-mobile-059674e618.svg">
  <img src="assets/docs/low-memory-reads-a91871aace.svg" width="100%" alt="Separate matched read cohort with three sessions per mode. Candidate footprint: 20.1–20.2 MiB for three API views without WebKit; 68.2–71.4 MiB with a retained windowless JavaScript WebKit view; 225.2–228.0 MiB after native work. Across three candidate sessions, 90 API reads and 90 DOM read/find/link tasks passed without render-host promotion. Native and pixel work promoted once per session, preserving the same view and matching pixels. C3 equivalent reads also stayed windowless; no additional RAM reduction demonstrated. Not live-site measurements.">
</picture>
<!-- /runtime-panel -->

`api read` uses declared GET/HEAD routes. `dom read/find/links` reads bounded main-document structure without style, geometry or input; CSS-hidden text may be included. Native input, geometry and pixels need the full browser. These explicit contracts expand no-render task coverage; they do not demonstrate a further RAM reduction over efficient C3 reads. [Read scope and fallback](docs/semantic.md) · [Benchmark limits](docs/evaluation/low-memory/README.md).

## Go deeper

[Explicit no-render reads](docs/semantic.md) · [Learned site APIs and triggers](docs/routes.md) · [Explore a site](docs/explore.md) · [Site data as SQL](docs/database.md) · [Learned forms](docs/forms.md) · [Runtime guide](docs/runtime/README.md) · [Workflow examples](docs/recipes.md) · [Accounts and handoff](docs/sessions.md) · [Architecture](docs/how-it-works.md) · [Security and limitations](docs/security.md) · [Testing and development](docs/development.md) · [FAQ](docs/faq.md)

[MIT](LICENSE) © 2026 Randy Ren
