# Changelog

All notable changes to Umbra are recorded here. Versions follow [Semantic Versioning](https://semver.org).

## 0.7.1 - 2026-12-12

### Added

- **Compiled errands (experimental).** `compile start SITE` records a tab while an errand runs with ordinary commands, and `compile stop NAME` compiles the site's own requests into a program: each field of each write becomes a parameter, a constant, a cookie, a value from an earlier answer, a fresh timestamp or UUID, or a signature recomputed from the site's own key. `run SITE NAME --params JSON` replays it from a scratch tab on the site's origin, without rendering the errand's pages. Without `--commit` it sends no write and lists each one with every field bound to its source. `programs` lists them, and each is an MCP tool, dry run by default. A step answered differently than when it was recorded stops the run before any later write; a program broken by a site change before it sent a write is replayed in the browser and compiled again. A run exits 3 when the site has signed you out, and 64 for a parameter the program does not take. No cookie value, token, password or key is stored in a program or shown in its output. See [compile](docs/compile/RESULTS.md).

### Changed

- **Add Account** is a panel in the Accounts window, in Umbra's theme, instead of a sheet. It finds a site's sign-in page from its home page rather than a built-in list, suggests the sites your agents use (the ones whose sign-in stopped an agent first), and shows a problem in place.
- Home shows a banner when an agent was stopped at the sign-in page of a site you haven't added, with **Sign In** and **Not Now**.

### Removed

- The Passwords & Passkeys button and its View menu item.

### Fixed

- After **Done** on a site's sign-in page, the accounts list comes back at once instead of after the sign-in check.

## 0.7.0 - 2026-12-11

### Added

- A Settings page, behind the gear at the foot of the Accounts window's sidebar, holds **Check for Updates** and **Install updates automatically**, which used to sit in the sidebar. It shows the version and when Umbra last checked, and a check's answer appears on the page.
- A light theme, and a choice in Settings: Match System, Light or Dark. The welcome follows it too.
- The Accounts window resizes and goes full screen (the green button, or View > Enter Full Screen, ⌃⌘F). Its page keeps a reading width, centered, and the eclipse keeps its place beside the words at any size.

### Changed

- The Accounts window is the welcome's world: the braille field behind every page, the sidebar as tinted glass over it and the cards as panes. The eclipse sits large beside Home's words and glides into the corner of Habits and Activity when you switch to them.
- The welcome plays in the Accounts window's size and place. On a key press its words fade, the eclipse glides into Home's eclipse, and once the two fields are the same picture the window takes over and its page rises in over the field. With Reduce Motion it crossfades.
- **Sign In** is a quiet outline, in the field's violet only for an account Umbra was keeping signed in that has signed out. A site's sign-in page sits in a pane over the field, in Umbra's frame.
- New account rows and new live tabs arrive dot by dot, in the field's dither; Home's counts count to their new value.
- Pages rise in when you switch to them; an account's status, and Home's headline, crossfade when they change.
- The Accounts window costs little to keep open: the field redraws 12 times a second while no agent works (24 while one does) from dot data worked out once per size, holds still while you're in another app, and stops when the window is closed or covered.

### Fixed

- The sidebar's status kept what it said when the Accounts window opened; it now follows the agents while the window is open.

## 0.6.0 - 2026-12-11

### Added

- **Site APIs.** `learn` saves the JSON requests a page made as routes, `call` replays them with the browser's session, and each route is an MCP tool named `SITE_ROUTE`. `explore SITE` learns a whole site's routes and forms from one page. It follows same-host links in a scratch tab at a person's pace, and never clicks or opens action, sign-in or file links. Learned routes know their records (path, key, field types), so `call --records [--fields]` returns typed rows. See [routes](docs/routes.md) and [explore](docs/explore.md).
- **Learned forms.** `learn-forms`, `forms` and `act` make a form one call: `act` fills it with native input and shows a preview, and `--submit` sends it. A form is identified by its page, action, method, submit button and fields. Its controls are found again by name before each step, only the learned button is pressed, and a preview refuses the page's own navigations. See [forms](docs/forms.md).
- **A local database of synced sites.** `sync` stores route records in `records-<profile>.sqlite`. `query` runs read-only SQL over them, `tables` lists each view's host and sync age, and `changes` reads the change log. Query answers name the views, host and sync age they came from. See [database](docs/database.md).
- **Triggers.** `trigger` runs a command when a page or route changes, or wakes Claude Code or Codex locked down. A launch agent checks every five minutes. A route trigger of rows fires on rows added, changed or removed, and passes only those rows.
- **Keeping each site signed in the way it needs.** `keep-signed-in` picks a strategy per site: `ping`, `render`, `sso` or `remind`. It learns each site's idle limit and session lifetime without storing a cookie value, and posts one macOS notification when a site signs out. See [sessions](docs/sessions.md#keeping-sessions-alive).
- `open --sign-in` signs in to a listed site and resumes. `open`, `reload`, `back` and `forward` exit 3 on a listed site's sign-in wall. Opening a site's own login page is flagged with `signInWall`, `site` and `loginURL` instead of failing.
- `snapshot --goal` and `--main` show only the part of a page an agent needs. `UMBRA_MCP_TOOLS=core` gives agents a smaller tool list.
- Snapshots name icon-only controls and show elements that are clickable only through a script listener. Actions report what they changed, after waiting for the short timers the action made the page set.

### Changed

- A stale ref heals to the one element that still matches it, and a tab reloads after its web process crashes.
- Web views no longer spell check or substitute text, so typed text arrives exactly as sent.
- MCP structured content carries the text too, since Claude Code shows a model only that. `query`, `changes` and `tables` are marked read-only, and `act` is marked destructive.

### Removed

- Task learning and recipe replay, disabled since 0.5.0, are gone: the `do` and `recipe` commands, their hooks on every command and the Learned page.

### Fixed

- A same-site keep-alive check queued behind another could crash the daemon.
- Reading a session's expiry before the cookie store had loaded said signed out.
- `drag` could hang on macOS 15 waiting for a WebKit completion that never ran; Umbra now waits for it at most a second.
- A cancelled `fill` could still type a key or two after the cancel was answered, on a slow Mac. WebKit says its key events are delivered while a key can still be with the input method, so Umbra now also counts the keydowns each frame receives: typing waits for the page to have each key before sending the next, and a cancel's answer waits for keys already sent (at most a second, as before).

## 0.5.2 - 2026-12-10

### Added

- A **Check for Updates** button in the Accounts window's sidebar asks GitHub for a new release right away, whenever it last asked. A newer release brings up the Update banner on Home; otherwise the button says this Umbra is up to date.

### Changed

- The README and docs carry the Penumbra style through every diagram, and CI no longer fails on two timing-sensitive daemon tests.

## 0.5.1

The first published release of the Penumbra update includes the changes listed in 0.5.0 below.

### Fixed

- Private API browser tabs leave the ordinary profile store untouched even after the spare-tab warmup delay.
- Account discovery that finishes after a sign-in request expires cannot save an account or open a prompt.

## 0.5.0

### Added

- The Penumbra redesign brings a new icon, a light and dark Accounts window, and a braille eclipse that shows when agents are working.
- Activity keeps up to 30 days of command history. Page habits can warm the sites you often use, and `at-login on` can keep the daemon ready.
- Add Account can find the login page from a site's name or address.
- A prewarmed tab reduces the cost of opening a new tab. Batches return the page's changes.

### Changed

- The first time you open Umbra after installing or updating, the braille eclipse fades in before the Accounts window. Press a key or click to continue. Set `UMBRA_WELCOME=0` to skip it.
- Opening the Accounts window asks GitHub for a new release unless it asked within the last hour, so the Update banner doesn't wait for the daemon's daily check.
- A `batch` or `workflow` step whose target is missing fails once the page has settled (loaded, no fetch or XHR under way, no DOM change for 1 s; 3 s at most) instead of after a fixed 0.15 s. A target the page renders a moment after a click (a 700 ms timer) is found again, as before fail-fast; a step that needs longer still takes a `before` condition or its own `timeout`.

### Fixed

- Sign-in link discovery starts at the site’s home page when it links to a shared provider. Page warming skips likely one-time links, and habits omit path segments that look like tokens.
- The spare tab follows `block --all`. Launch agents are written off the main thread. The Add Account sheet waits for a whole address before looking it up; a site whose home page redirects to another host starts its sign-in at the home page; okta.com, auth0.com, login.microsoft.com and hosts with a trailing dot count as shared sign-in pages. Warming habits never opens sign-out or delete-style pages. The Activity log holds at most 10,000 commands. The hero animation stops while the window is hidden and follows Reduce Motion as it changes.

### Deprecated

- Automatic task learning and recipe replay are disabled in the regular app and agent tools after missing the repeat-task efficiency target.

## 0.4.1 - 2026-12-09

### Fixed

- After a handoff on a screen shorter than the tab (1024×768), the tab kept the handoff window's height: Umbra noted the tab's size after giving the window a title bar, which AppKit fits to the screen.
- keep-signed-in on a Mac where no web view had used the store yet read cookies before WebKit had loaded them, and said signed out.
- A screenshot or PDF whose deadline passed while it was being encoded no longer writes the file; nothing a request does after its deadline takes effect.
- A cancelled `fill` no longer leaves keys arriving after the cancel: the fallback types one key at a time, and a cancel's answer waits for input already sent.
- install.sh updates Umbra where it is (the copy `umbra` runs, `/Applications` or `~/Applications`) instead of adding a copy in `~/Applications`, stops every profile's daemon of the old copy, downloads nothing when already current, and moves agent skill links from an untouched old clone to the installed app.

### Changed

- CI runs on four macOS runners at once (about 8 minutes, from about 25) and passes on GitHub's runners again.

## 0.4.0 - 2026-12-09

### Added

- Install from GitHub Releases with one line (`install.sh`); releases are universal (Apple Silicon and Intel) and carry the agent skill inside the app.
- `umbra update` installs the latest release in place after checking its sha256, signature and version; `--check` only asks, `--auto on|off` (or the Accounts window's checkbox) lets an idle daemon install new releases.
- A release build checks for a new release once a day and says so in the Accounts window (with an Update button), in the MCP server's instructions and once a day on the CLI's stderr. `UMBRA_UPDATES=off` turns this off.
- A Claude Code plugin with two help agents: umbra-doctor and umbra-site-setup.

An install made from a clone never checks for releases: run the install script once to move to releases (sign-ins stay, since they belong to the app's identifier).

### Fixed

- Add Account and `sign-in --save` read the link out of a messy paste: a scheme typed twice (`https://https://…`), no scheme, quotes, brackets or surrounding words. A doubled scheme used to save the site with the domain `https`, so it never loaded or checked. The dialog shows the site it will add as you type.

## 0.3.1 - 2026-10-23

### Fixed

- The Accounts window, Dock and About panel load Umbra's bundled icon directly, so macOS's cached icon cannot keep showing the older gold artwork after an upgrade.

## 0.3.0 - 2026-10-23

### Changed

- The bundled app icon now matches the blue/violet artwork. Asset validation rejects stale icon sources or packaged icon bytes.
- The sign-in window is a way to sign in, not a way to browse. It lists each site and whether it is signed in without loading any page. For a site it can check, it shows the login page only to sign in and closes it the moment the sign-in lands, before the signed-in site renders; a one-off URL or an added account's first sign-in stays open until Done.
- The daemon shows the sign-in window, so other commands keep working while a person signs in; `umbra sign-in` no longer stops the daemon. Opening Umbra.app shows the window even while the daemon runs (macOS hands the launch to it). The window comes with a Dock icon and a menu bar; Quit closes the window and leaves the daemon running.
<!-- umbra-figure: changelog-facts-4c9eb1aa75 -->
<picture>
  <source media="(max-width: 600px)" srcset="assets/docs/changelog-facts-4c9eb1aa75-1-mobile-dafd76abee.svg">
  <img src="assets/docs/changelog-facts-4c9eb1aa75-1-d2cd69b02d.svg" width="100%" alt="Changed. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

- `umbra sign-in <sites>` returns once every named site is signed in, at once (with no window) if they already are; exit 3 if the window is closed first, 2 after `--timeout` (default 900 seconds). With no sites it opens the window and returns at once.

</details>
<!-- /umbra-figure -->
- `sign-in` is an MCP tool, and a signed-out error tells the model to call it.
- A site with both `cookie` and `probe` counts as signed in only when the probe passes too, so a session the site ended while its cookie stayed opens the login page instead of being reported as signed in. The old cookie is never deleted: a sign-in counts when the cookie gets a new value. A probe that answers 503, 429 or the like can't tell, so a named sign-in exits 4 and opens nothing.

### Added

- Shared runtime scheduling, tab ownership, deadlines and cancellation; incremental observations, typed DOM extraction, checked batches and resumable workflow checkpoints. See the [runtime guide](docs/runtime/README.md).
- The sign-in window, redrawn for macOS 26: one Liquid Glass card of sites with each site's own logo, a status column (Signed in, Signed out, or Couldn't check with its reason), and Keep Signed In, Check Again and Sign Out… in each row's … menu. A login page opens under a toolbar with Done or a back button. On macOS 14 and 15 the same layout draws without glass.
<!-- umbra-figure: changelog-facts-b933b0146f -->
<picture>
  <source media="(max-width: 600px)" srcset="assets/docs/changelog-facts-b933b0146f-1-mobile-0e352d1caf.svg">
  <img src="assets/docs/changelog-facts-b933b0146f-1-a6ace894a4.svg" width="100%" alt="Added. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

- `keepSignedIn` in `sites.json`, Keep Signed In in each site's … menu in the window, and `umbra keep-signed-in [site ...] [--off]`: a launch agent (`com.randyren.umbra.keep-signed-in`) visits the marked sites every 10 minutes, and on wake for a visit missed while the Mac slept, so a site that ends idle sessions on its side, like Canvas, keeps you signed in. It implies `keepSession`, and each run logs one line per site to `~/Library/Application Support/Umbra/keep-signed-in.log`.

</details>
<!-- /umbra-figure -->
- `umbra sign-out <site>`, and a Sign Out button in the window: deletes the site's cookies from the profile's store.
- Add Account in the window, and `umbra sign-in <login URL> --save NAME`: a pasted login link becomes a site in `sites.json`. During its first sign-in Umbra learns the cookie it sets (a session-like one that appeared after the login page loaded), so from then on the site is checked like the others, and agents can use it.
<!-- umbra-figure: changelog-facts-bf11f49228 -->
<picture>
  <source media="(max-width: 600px)" srcset="assets/docs/changelog-facts-bf11f49228-1-mobile-8a024286c2.svg">
  <img src="assets/docs/changelog-facts-bf11f49228-1-c034134329.svg" width="100%" alt="Added. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

- The agent eval runs Codex too (`eval.py run-codex`, with `process.py` reading each run's transcript): GPT-6 Sol in Codex completed 14 of 14 tasks with the skill in its prompt and 14 of 14 as installed, with zero critical failures. Results are in `docs/evaluation/regression/RESULTS.md` and `docs/evaluation/regression/scores.json`.

</details>
<!-- /umbra-figure -->
- `umbra mcp --print-config` prints the line for Codex.
- README diagrams in the artwork's style, each with a phone layout: the loop, why WebKit, the sign-in window, handoff, profiles, how it works, and two drawn from data by `assets/charts.py` (the eval scoreboard and the speed chart).

### Fixed

- The sign-in window showed sites as signed out when they were signed in: a site with no cookie or probe, such as Wealthsimple, had no status and its Sign In opened the site signed in (it is now asked by its login page, loaded out of sight: a site that moves it on into itself is signed in, and never opens), and a window left open or shown again kept its first results (it now checks every time it is shown).
- A sign-in that rested on a session-only cookie was gone after the daemon next exited, unless the site had `keepSession`: the window now sets `keepSession` for it, before `umbra sign-in` answers, and the daemon writes cookies to disk every five minutes.
- A named `umbra sign-in` used the daemon's sites file rather than the caller's for what it learned or kept.
<!-- umbra-figure: changelog-facts-9eb8f30145 -->
<picture>
  <source media="(max-width: 600px)" srcset="assets/docs/changelog-facts-9eb8f30145-1-mobile-f3807ad5c0.svg">
  <img src="assets/docs/changelog-facts-9eb8f30145-1-802681abec.svg" width="100%" alt="Fixed. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

- `keep-signed-in` and the window say why a check couldn't tell (`HTTP 503`, no answer in 20 seconds, offline).

</details>
<!-- /umbra-figure -->
- A load whose web process stops answering (seen on GitHub's runners when several tabs start at once: the request never left and scripts got no answer) no longer hangs until the command's timeout. After two silent checks the watchdog ends that process and retries the load in a new one, up to twice, then reports exit 4.

## 0.2.0 - 2026-10-13

Umbra becomes a browser agents can drive step by step. The 0.1 one-shot commands keep their contract.

### Added

- A per-profile daemon (`umbra serve`) that keeps tabs alive between commands. It starts on first use, listens on a unix socket that only your user can open (one JSON object per line), and exits after 15 idle minutes (`UMBRA_IDLE`). `status` and `stop` manage it.
- Tabs that pages see as visible: each `WKWebView` lives in a transparent, click-through window off screen with occlusion detection off, so `visibilityState`, `requestAnimationFrame` and `IntersectionObserver` behave as they do on screen. No Dock icon, and the daemon never takes focus.
- Session commands: `open` (alias `goto`), `back`, `forward`, `reload`, `tabs`, `tab select|new|close`, `wait` (`--selector`, `--text`, `--url`, `--js`, `--gone`, `--idle`, `--ms`), `eval`, `block`, `viewport` (with `--mobile`), `downloads`. Pop-ups become tabs.
- `snapshot`: an accessibility-style outline with stable element refs (`e5`), with `--interactive` and `--scope`. It covers open shadow roots and same-origin iframes and marks cross-origin ones. It runs in an isolated JavaScript world the page can't see.
- Thirteen actions with trusted native input: `click`, `fill`, `type`, `press`, `select`, `check`, `uncheck`, `hover`, `scroll`, `drag`, `upload`, `dialog`, `focus`. They take a ref, `text=…` or a CSS selector, and wait until the target is actionable. Plus `get` for a quick read of one element.
- Capture and observe: `screenshot` (viewport, `--full`, or one element), `pdf`, `text`, `markdown` (`--main`), `html`, `links`, `console`, `network`, `info`.
- `handoff`: shows a tab to the person for 2FA, a CAPTCHA or consent, and hides it again when they're done or an `--until` condition holds.
- `umbra mcp`: a stdio MCP server whose 41 tools are the commands, driving the same tabs as the CLI. It returns screenshots as images, sends progress for long calls, and marks read-only and file-writing tools. `umbra mcp --print-config` prints setup for Claude Code, Claude Desktop and Cursor.
- `--json` and `--profile NAME` on every command; `umbra help <command>` and `umbra schema`, generated from one command registry.
- `skill/SKILL.md`, a Claude Code skill; `llms.txt`; docs for MCP and agents.
- `bench/`: the Northwind Ops test app, 15 graded agent tasks, a benchmark against Playwright, and an agent eval (`bench/eval/`) in which fresh agents passed all 14 unattended tasks.
- Tests for the daemon and session commands, and for MCP conformance, with an invisibility check after every daemon command.

### Changed

- `read`, `fetch` and `download` go through the profile's daemon when one is running, and share its session.
- `umbra sign-in` stops the profile's daemon before it opens its window.
- `make install` and `make uninstall` stop a running daemon first.
- JSON output keeps slashes unescaped and sorts keys.

## 0.1.0 - 2026-10-12

The first public release.

### Added

- `umbra read <url>`: loads a page off screen, runs JavaScript from stdin as the body of an async function, and prints the result. With an empty script it prints the page's HTML. `--cookie NAME` exits 3 when the session is missing. `--until JS` waits for an expression to become true across redirects and self-submitting forms, and `--wait` adds a fixed pause.
- `umbra fetch <url>`: an in-page `fetch()` from a same-origin page (`--from`, default `/robots.txt`) that carries the browser's cookies. Prints the body, and exits 5 on a non-2xx status.
- `umbra download <url> <file>`: a WebKit download that carries the session, written to a hidden `.umbra-part` file and renamed into place when complete.
- `umbra sign-in [site or URL ...]`: one window with a tab per site and a live green check once each one is signed in.
- `umbra cookies [domain]`: lists cookie names, domains and expiry dates, never values.
- `umbra --version`.
- Sites in `~/.config/umbra/sites.json` (or `$UMBRA_SITES`) with `cookie` or `probe` checks, and `keepSession` to keep session-only cookies between runs.
- `UMBRA_PROFILE=<name>` for separate cookie stores and locks.
- Runs on one profile take turns through a lock file.
- Sites see Safari's user agent, built from the installed Safari version.
- Exit codes: 0, 2 (timeout or script error), 3 (signed out), 4 (load failed), 5 (HTTP error), 64 (usage), 78 (bad sites file).
- `make build`, `make install`, `make uninstall`, `make test`, `make release`, `make icon` and `make help`, with `APPDIR` and `BINDIR` overrides.
- The eclipse artwork (app icon, banner, diagram and social preview), generated by `assets/build.py`.
