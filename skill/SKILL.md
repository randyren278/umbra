---
name: umbra
description: Use for background web tasks such as course refreshes, authenticated reads, downloads, and unattended browser automation, or when the user explicitly requests Umbra. Requests to open, show, or preview a website or local HTML file for the user belong in their normal browser unless they name Umbra.
---

# Umbra: the browser for agents

`umbra` is a headless WebKit browser on this Mac. It's invisible while it works (no window, no Dock icon, never takes focus), signed in through its own cookie store, and keeps tabs alive between commands.

## Choose the browser

Use Umbra for background work: checking Canvas or Piazza, refreshing course data, reading authenticated pages, downloading files, and unattended automation. An explicit request to use Umbra also selects it.

When the user asks to open, show, or preview a website or local HTML file for them, use their normal browser or the browser they name. A bare "open this URL" is a visible browser request, even for a signed-in site. Do not satisfy it with an invisible Umbra tab or an Umbra handoff. If a task combines a background refresh with opening the result, do the refresh in Umbra and open the result in the normal browser. If that browser is unavailable, report the gap instead of silently substituting Umbra.

Keep background work inside Umbra's own session; do not borrow Safari's cookies or take over the user's screen to complete it. Sign-in and handoff below are for authentication or human steps within an Umbra task; they do not make Umbra the user's regular browser.

## The loop

```sh
umbra open example.com/login          # loads, waits, prints "Title · URL · HTTP 200"
umbra snapshot --interactive          # outline with refs:  - textbox "Email" [ref=e3]
umbra fill e3 me@example.com          # trusted typing (React-safe)
umbra click "text=Sign in"            # waits until clickable; follows the navigation
umbra snapshot --interactive          # refs change after navigation: snapshot again
```

When you already know several steps, send them as one `batch`: a target still missing once the page settles fails in about a second with the page to choose from, and a finished batch answers with the page's change.

An action's reply ends with `changed:` lines when the page changed (`+` appeared, with refs you can use at once; `-` gone; `~` text or state changed): after `hover` over a menu you get its items, after a click you get the new rows or dialog, so you rarely need another snapshot. An icon-only control named `"trash" (hint)` is named from its class, id or data attributes, not from the page's own label: check the row it sits in. `snapshot --boxes` adds `box=x,y,width,height` for each ref when position matters.

Targets are a ref from the latest snapshot (`e12`), `text=Visible text`, or a CSS selector. Wait for conditions instead of sleeping: `umbra wait --text Saved`, `--selector`, `--url`, `--gone`, `--idle`, `--js`.

## Quick reference

| Need | Command |
|---|---|
| Read the page | `snapshot --max N --depth N`, `snapshot --goal "trash for Mady's email"` (best matches with their row), `snapshot --main` (skips nav/footer; reports what), `observe --since BASELINE`, `text`, `markdown --main`, `links`, `get <t>`, `info` |
| Structured records | `extract <target> --kind table\|form\|list --limit N --text-max N`; check `truncated` |
| DOM event wait | `watch <target> --state text --equals Saved --duration 10` (matched=false on expiry) |
| Act | `click`, `fill`, `type`, `press Enter`, `select`, `check`, `hover`, `scroll`, `drag`, `upload <t> <file>`, `dialog accept` |
| See it | `screenshot [path] [--full] [--target t]`, `pdf <path>` |
| Debug | `console --level error`, `network --failed` |
| Script | `eval 'return …'` (page world, async) |
| Tabs | `tabs`, `tab new\|select\|close <name>`, `--tab NAME` on any command |
| Resources | `resources lean\|balanced\|visual [--reload --until JS]`; cookie-free `http <url> --max BYTES` |
| Coordinate work | `frames`, `frame <id> <operation> --args JSON`, `pointer click --x N --y N`; canvas semantics unavailable |
| Shared runtime | `lease --agent A --task T --tab NAME`, `tasks`, `cancel ID --agent A --task T`, `runtime` |
| Recovery | `batch JSON`, `workflow FILE --checkpoint FILE [--resume]`; no automatic uncertain-step retry |
| Inspect explicitly | `inspector [--stop]`, `record start\|stop\|status`, `diagnose --path FILE` |
| Files | `downloads` (page downloads land in ~/Downloads/Umbra/), `download <url> <file>` |
| One-shot in scripts | `fetch <api-url>`, `read <url> < script.js` (exit codes, no session needed) |
| Learned site APIs | after using a site in a tab: `learn SITE --tab NAME` (or `explore SITE --tab NAME` for the whole site), then `routes`, `call SITE ROUTE --params JSON [--records] [--fields F]` |
| Site data as SQL | `sync SITE [ROUTE] [--each SQL]`, `tables`, `query SQL`, `changes [SITE] --since 1d` |
| Learned forms | `learn-forms SITE --tab NAME`, `forms`, `act SITE ACTION --values JSON [--params JSON]` (preview), add `--submit` to send |
| React to changes | `trigger add NAME --url URL [--select CSS] --wake claude\|codex --prompt TEXT` (or `--route SITE/ROUTE --params JSON`, `--run CMD`) |

Every command has `umbra help <command>`. `umbra schema` is the parameter source; page commands accept `--tab`, all daemon commands accept agent/task/request/deadline metadata. `deadline` is absolute Unix seconds. [Runtime guide](../docs/runtime/README.md) and [persistent SDKs](../sdk/README.md) cover the details. Add `--json` for structured output. `umbra mcp` serves the same commands as MCP tools.

## Parallel work and recovery

Use a named tab for each task. With cooperating clients on one profile, acquire a lease and pass matching `--agent` and `--task` on every tab command. Different signed-in identities need separate profiles. Leases are daemon-local coordination labels, not authentication; same-user processes can supply them.

Give cancellable work a unique `--request`. `tasks` lists actual runtime IDs; `cancel ID` requires matching ownership. A timeout, cancelled call or lost socket does not prove an action did not happen. Check real state before repeating a submission; already-dispatched JavaScript can continue after cancellation and produce later side effects, while earlier actions cannot be rolled back.

For deltas, keep the returned `baseline`, apply `patch.start/delete/lines` to the previous snapshot lines and use identical scope/budgets. Keep reconstructed refs/url/title/truncated/depthLimited/doc with each token: absent delta metadata inherits from the requested baseline, while emitted values replace it, including false. Full/reset results replace the state; changed describes outline changes only. Navigation or eviction returns full content and metadata. Budgets count characters, not model tokens. `watch` needs observed DOM/input events; use `wait --js` for silent property changes.

Put each target tab in a batch/workflow step’s `args`; coordinators do not take top-level CLI `--tab`. Checkpoint `pending` means outcome uncertain. Resume refuses non-repeatable pending steps until explicitly resolved; use verified postconditions or an authorized retry. SDK repair callbacks observe and propose only; they never auto-execute or prove earlier dispatch did not occur.

Resource presets replace the tab’s blocked-resource rules until changed; task/lease completion does not restore them. With `--reload --until`, readiness failure restores prior rules, while cancellation can leave applied rules in place.

Use `frames` then an explicit frame ID for cross-origin DOM. Handles change on navigation; native frame input refuses unsupported geometry. Closed shadow roots and semantic canvas extraction are unsupported. Coordinates alone do not prove application success.

## Learned site APIs and triggers

When you will read the same signed-in data again (assignments, grades, an inbox), use the site once in a named tab, then `umbra learn SITE --tab NAME` on each page whose data you want, before navigating away (only the current page's requests are seen). It saves the JSON GETs that page made as routes; `umbra call SITE ROUTE --params '{"course_id": 123}'` then returns the same JSON in one request, with no page or snapshot. Over MCP each route is also a tool named `SITE_ROUTE`, listed when an MCP session starts: in a session that began before `learn`, use the `call` tool. Exit 3 from `call` means signed out. Exit 4 (not JSON) means signed out or the site changed, and exit 5 with HTTP 404 means it changed: check the sign-in, then use the site in a tab and `learn` again. Only reads are learned. `call --records` answers keyed rows instead of raw JSON, and `--fields name` keeps only what you need. Details: [docs/routes.md](../docs/routes.md).

To learn a whole site at once, open any signed-in page of it and run `umbra explore SITE --tab NAME`: it walks the site's own links in a scratch tab (links only, never clicks; it skips log-out, delete, pay and other action links) and learns every page's routes and forms. For questions across many pages ("what is due this week in all my courses?"), sync the data and ask SQL: `umbra sync SITE`, then `umbra sync SITE ROUTE --each "select id as course_id from SITE_courses"` for routes that need params, `umbra tables` to see the views and columns, and `umbra query "select …"`. `query` is read-only and needs no tab; `changes SITE --since 1d` lists rows added, changed or removed. Data is as fresh as the last sync, so sync first when the answer must be current. [docs/database.md](../docs/database.md), [docs/explore.md](../docs/explore.md).

A learned form makes a change one call: `umbra act SITE ACTION --values '{"field": "value"}'` fills it and previews, and `--submit` sends it, pressing only the learned button. Use `--submit` only when the user asked for that change; it acts as them. A preview stops the page from submitting itself, but a page's own autosave script can still save. `act` refuses credential-like field names (containing token, secret, passw, csrf, apikey and the like, or the word pass, pin, otp, auth, session, sid, mfa and the like); type those yourself. Exit 4 means the form or its button changed, or several forms match: `learn-forms` again or fill by hand. [docs/forms.md](../docs/forms.md).

When the user wants to hear about a change later ("tell me when a grade is posted"), add a trigger: `umbra trigger add grades --route canvas/courses_assignments --params '{"course_id": 123}' --wake AGENT --prompt "Summarize what changed"`, where AGENT is `claude` if you are Claude Code and `codex` if you are Codex (`--url URL --select CSS` watches a page, `--contains TEXT` waits for specific text, `--run CMD` runs any command). A launch agent checks every five minutes and starts that agent, locked down (it can read and answer, not act; the answer goes to the triggers log), with the new content in its prompt. `umbra trigger list` shows them, `umbra trigger remove NAME` stops one. A trigger runs unattended until removed, so add one only when the user asks for it.

## Sign-in and humans

- If the request gives you credentials for the site, sign in with them.
- `open` (and `reload`, `back`, `forward`) exits 3 with `signed out of <Site>: run umbra sign-in <Site>` when the page is the sign-in wall of a site in `sites.json`; over MCP the error's structured content carries `site` and `loginURL`. `umbra open URL --sign-in` (MCP: `open` with `sign-in: true`) instead shows the user that site's sign-in window, waits for them (up to `--timeout`, default 60 s: pass more), then opens the URL again. Opening a listed site's own login URL is never failed (that is how you sign in with credentials you were given): the result has `signInWall: true`, `site` and `loginURL`. A page on a site that isn't listed is never failed, but a visible password field adds `signInWall: true` to the result: treat it as signed out.
- Otherwise exit code 3, or a login page where you expected content, means signed out. Tell the user which site needs them, then run `umbra sign-in <SiteName>` (sites live in `~/.config/umbra/sites.json`) or `umbra sign-in https://site/login`. Umbra's window opens on that login page for them and the command returns once they're signed in (exit 0), or exits 3 if they close it. Never ask them to send you their password. For a site that isn't listed and that the user will need again, `umbra sign-in site.com --save Name` (or its login URL) finds its login page and adds it to the list as it signs them in (the Umbra app's Add Account does the same).
- A site that signs the user out again soon after they sign in (Canvas does when left idle) can be kept signed in: suggest `umbra keep-signed-in <SiteName>`, which installs a launch agent that visits it every 10 minutes and learns what each site needs (a plain request, loading its page so its JavaScript refreshes the session, or a reminder before a fixed-age session ends). Umbra notifies the user when a kept site signs out; `umbra keep-signed-in --json` shows each site's strategy, state and learned limits, and `umbra sign-in <Site>` signs in again.
- 2FA, CAPTCHA or consent screens mid-flow: `umbra handoff "Approve the Duo push" --until "location.pathname.startsWith('/app')"`. This shows the tab to the user, then hides it again.

## Rules

- If the request asks for an action (refund it, submit the form, post this), do it, then report what happened.
- If an action with consequences (purchases, posts, messages, submissions, refunds, deletions) is your own idea and not in the request, ask first.
- Never print or save cookie values or tokens. `umbra cookies` shows names only.
- Respect the site's pace. Use one tab per task, and don't hammer accounts (LinkedIn and Instagram reads are rate-limited in FIRST).
- Close your tab when the task is done: `umbra tab close NAME`. Every open tab holds a web process (hundreds of MB for a busy site). A tab nothing has used for 15 minutes closes by itself; after that, `open --tab NAME <url>` opens it again.
- If Umbra says a newer version is available (on stderr, or in its MCP instructions), tell the user once, and suggest `umbra update` or the Update button in Umbra's Accounts window. Don't run `umbra update` yourself unless they ask: it restarts Umbra under any other agent's work.
- For experiments and tests, use `--profile scratch-<name>` so the real signed-in store is untouched. Run `umbra --profile scratch-<name> stop` when done.

## Common mistakes

- Acting on refs from an old snapshot after the page changed. Snapshot again. If a re-render replaced the element but exactly one element still has its role, name and row, Umbra acts on that one and says `healed`; with two candidates or after a navigation it fails and you snapshot again. After a web-process crash the tab reloads itself and the next command reports `recovered`.
- `sleep 3` instead of `umbra wait …`.
- Using `read` without stdin in a script. Give it a script or `< /dev/null`.
- Expecting `read` to fail on a 404 page. It returns the page; `open` reports the HTTP status.
