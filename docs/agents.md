# Using Umbra from an agent

An agent can use Umbra through a skill, MCP, shell instructions or the [persistent SDKs](../sdk/README.md). They all drive the same live tabs, so you can mix them:

- **Agent skill** (Claude Code and Codex). [`skill/SKILL.md`](../skill/SKILL.md) teaches the loop, targets, waiting, sign-in, handoff and the rules. The agent then works through its shell tool.
- **MCP.** `umbra mcp` exposes the registry’s MCP-supported commands as tools. See `umbra mcp --print-config`.
- **SDKs.** Python, TypeScript and Swift reuse a bounded socket connection, enforce deadlines, preserve structured errors and use independent cancellation connections.
- **Plain instructions.** For any agent with a shell, paste the block below into `AGENTS.md`, `CLAUDE.md` or the system prompt.

## Install the skill

```sh
mkdir -p ~/.claude/skills ~/.codex/skills
ln -s "$PWD/skill" ~/.claude/skills/umbra    # Claude Code
ln -s "$PWD/skill" ~/.codex/skills/umbra     # Codex
```

Claude Code and Codex pick it up in new sessions for background web work or an explicit request to use Umbra. Course refreshes, authenticated reads, downloads and unattended automation run in Umbra. Requests to open, show or preview a website or local HTML file for the user use their normal browser or the browser they name, even when the site requires sign-in.

## Instructions for any agent

```markdown
## Background web tasks: use Umbra

`umbra` is a headless WebKit browser on this Mac. It's invisible, signed in to the user's
sites, and keeps tabs alive between commands. Use it for background web work or when
the user explicitly requests Umbra. Keep background tasks in its own session without
borrowing Safari's cookies or taking over the screen.

Requests to open, show or preview websites or local HTML files for the user belong in
their normal browser or the browser they name. A bare "open this URL" is a visible
browser request. Do not substitute an invisible Umbra tab or an Umbra handoff. If that
browser is unavailable, report the gap. For a mixed task, do the background work in
Umbra and open the result in the normal browser. Sign-in and handoff are for human
steps within an Umbra task, not ordinary page previews.

- Loop: `umbra open <url>`, then `umbra snapshot --interactive` (an outline with refs like
  e3), then act: `umbra click e4`, `umbra fill e3 "text"`, `umbra select e5 "Label"`,
  `umbra press Enter`. Snapshot again after anything that changes the page; refs reset
  after a navigation.
- Targets: a ref from the latest snapshot, `text=Visible text`, or a CSS selector.
- Wait for conditions, never sleep: `umbra wait --text Saved` (or --selector, --url, --gone, --idle).
- Read cheaply: `umbra text`, `umbra markdown --main`, `umbra get <target>`. Use
  `umbra screenshot shot.png` only when layout matters.
- Signed out (exit 3, or a login page where content should be): tell the user which site,
  then run `umbra sign-in <site>`; it returns once they've signed in. Never type their passwords.
- 2FA, CAPTCHA or consent: `umbra handoff "What the user should do" --until "<JS condition>"`.
- If the request asks for an action (refund it, submit the form), do it and report what
  happened. If a consequential action (purchase, post, message, submission, refund,
  deletion) is your own idea, ask first.
- Use a named tab and an explicit agent/task. Acquire `umbra lease --tab work --agent NAME
  --task TASK`, then pass matching labels on every command for that tab. Separate profiles
  separate signed-in identities; leases coordinate cooperating clients, not hostile processes.
- Use `observe --since BASELINE` for deltas with identical scope/budgets; apply its line patch
  to the previous snapshot and inherit omitted metadata from that exact baseline. Full/reset
  responses replace state. `--max` bounds characters, not model tokens. Use `extract` for
  typed table/form/list records and `watch` for event-driven DOM conditions.
- Give cancellable work a unique --request ID; `tasks` lists actual pending IDs. `cancel ID`
  requires the same agent/task. After timeout/cancellation, verify actual state before retrying
  side effects. Already-dispatched JavaScript can continue after cancellation; its actions cannot be rolled back.
- Add --json for structured output. `umbra help <command>` and `umbra schema` list parameters.
```

The [Northwind Ops fixture](../bench/README.md) supplies local workflow examples. The [runtime guide](runtime/README.md) explains limits, ownership, incremental observations and checkpoint recovery. Use [current test/evaluation evidence](evaluation/README.md) for claims about reliability or performance.

## Working well

- **Snapshot small.** `snapshot --interactive` keeps only elements with refs, plus headings. `--scope main` (or any ref, `text=` or selector) narrows it to the part that matters. That keeps the context window for the task.
- **Read before you act.** `text` and `markdown --main` are much cheaper than a screenshot, and they include content that isn't interactive, such as prices, statuses and table cells.
- **Trust the waits that are built in.** `open` waits for the page to load. `click` waits until its target is visible, enabled and not covered, and waits for any page it opens. Use `wait` only for content that arrives later, such as `wait --text "Settings saved"` after a save. `--text` matches case-sensitively.
<!-- umbra-figure: docs-agents-facts-1eafc4bf87 -->
<picture>
  <source media="(max-width: 600px)" srcset="../assets/docs/docs-agents-facts-1eafc4bf87-1-mobile-3882076324.svg">
  <img src="../assets/docs/docs-agents-facts-1eafc4bf87-1-434cca57d3.svg" width="100%" alt="Working well. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

- **One tab per task.** `open <url> --tab NAME` opens a named tab (created if new), and `--tab NAME` on any later command addresses it. Pop-ups (`target=_blank`, `window.open`) become tabs of their own, and the click that opened one reports its name. Close a tab when its task is done (`tab close NAME`): each holds a web process, and one nothing uses closes by itself only after 15 minutes.

</details>
<!-- /umbra-figure -->
- **Choose resource limits deliberately.** `resources lean` blocks images/fonts/media/trackers; `balanced` blocks trackers; `visual` restores full resources. Preset rules persist on the tab until changed; task/lease completion does not restore them. `--reload --until JS` falls back to prior rules on readiness failure; interruption can leave applied rules in place. Use cookie-free `http` for public text/JSON; signed-in `fetch` or `open` for authenticated/rendered pages.
- **Separate identity from task ownership.** Use different profiles for separate signed-in identities. Cooperating agents sharing a profile need explicit named tabs and matching leases; the current-tab pointer and cookies still belong to the profile. Cookies on `127.0.0.1` are shared across ports.
- **Dialogs don't block.** Alerts, confirms and prompts are accepted by default, and the reply of the click that raised one reports it. Run `dialog dismiss` first to decline the next one.
- **Debug with the page's own signals.** `console --level error` and `network --failed` show what went wrong on the page, not just that something did.

## When the user is needed

Signing in happens once per site, in a window, by the user: `umbra sign-in <SiteName>` for a site in [sites.json](sites.md) or `umbra sign-in https://site/login` for any other. The agent's part is to notice it's signed out (exit 3 from `read --cookie`, or a login form in a snapshot where content should be), say which site needs it, and run that command: the window opens on the login page and the command returns once the user is signed in. A site that is already signed in returns at once and is never shown.

Mid-task steps that need a person, such as a two-factor prompt, a CAPTCHA or a consent screen, go through `handoff`. It shows the tab in a window with the agent's message and returns when the user closes it or when the `--until` condition holds. Then the tab hides again and the agent carries on in the same tab.

## Give the agent its own profile

A profile is a separate cookie store with its own daemon. Keep agent work on its designated profile to avoid disturbing scheduled jobs. Any process running as your macOS user can choose another profile, so this is an operating convention rather than a sandbox:

```sh
umbra --profile agent sign-in https://canvas.example.edu/login
```

Then tell the agent to pass `--profile agent` on every command, or set `UMBRA_PROFILE=agent` in its environment (or in its MCP config; see `umbra mcp --print-config`).

## What an agent can and can't do here

- It acts as you. On a signed-in site the agent can read, click and submit as you would, so give it the profiles and sites you'd trust it with.
- It never sees cookie values. `cookies` prints names and expiry dates only, and nothing in Umbra exports a value.
- It can't sign in, pass two-factor prompts or solve CAPTCHAs on its own. Those stay with you, through `sign-in` and `handoff`. Umbra keeps the resulting session cookies.
- It cannot reach closed shadow roots. Use `frames`/`frame` for explicit cross-origin document work; IDs change on navigation. Transformed/zoomed/hidden/covered/offscreen native frame targets are refused.
- Canvas has no inferred semantics. `pointer` only delivers trusted coordinates; verify the application effect separately.
- Optional SDK repair callbacks return proposals after fresh observation. They do not execute a replacement or establish that a previous failed step was undispatched; never automatically repeat uncertain submissions.
