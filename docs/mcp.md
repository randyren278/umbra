# Umbra over MCP

`umbra mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) server on stdio. Its tools are Umbra's commands. Each call goes to the profile's daemon, which it starts on first use, so an MCP client and the `umbra` CLI drive the same live tabs. An agent can open a page through MCP, and you can look at the same tab from a terminal with `umbra snapshot`.

## Set it up

```sh
umbra mcp --print-config
```

This prints the setup for Claude Code, Codex, Claude Desktop and Cursor, filled in with the full path of the `umbra` you ran it with. After `make install` that path is `~/Applications/Umbra.app/Contents/MacOS/umbra`.

**Claude Code** (add `--scope user` to use it in every project):

```sh
claude mcp add umbra -- ~/Applications/Umbra.app/Contents/MacOS/umbra mcp
```

**Codex** (every project):

```sh
codex mcp add umbra -- ~/Applications/Umbra.app/Contents/MacOS/umbra mcp
```

**Claude Desktop** (`~/Library/Application Support/Claude/claude_desktop_config.json`) and **Cursor** (`~/.cursor/mcp.json`) take the same block. Use the absolute path that `--print-config` prints, since these files don't expand `~`:

```json
{
  "mcpServers" : {
    "umbra" : {
      "args" : [
        "mcp"
      ],
      "command" : "/Users/you/Applications/Umbra.app/Contents/MacOS/umbra"
    }
  }
}
```

### Choosing a profile

Without `UMBRA_PROFILE`, the server uses your default profile and its sign-ins. To give an agent its own store, run `--print-config` with the profile set. It then adds the variable to every snippet:

```sh
UMBRA_PROFILE=agent umbra mcp --print-config
# Claude Code: claude mcp add umbra -e UMBRA_PROFILE=agent -- …/umbra mcp
# JSON clients: "env" : { "UMBRA_PROFILE" : "agent" }
```

Then sign that profile in to the sites the agent should reach: `UMBRA_PROFILE=agent umbra sign-in https://site.example/login`.

## What the agent gets

- **Tools generated from the command registry**, with the same parameters as the CLI for commands marked MCP-supported. `umbra schema` prints them as JSON, and `umbra help <command>` describes each one.
- **Instructions** sent on `initialize`. They teach the loop (`open`, `snapshot`, act on refs, snapshot again), waiting instead of sleeping, `handoff` for human-only steps, `fetch` for signed-in JSON APIs, `learn` and `explore` for turning a site's JSON reads into tools, `tables` and `query` for data `sync` stored, and `act` for a learned form.
- **Text plus structured results.** Successes put result text in `content`, and in `structuredContent` the other fields plus that text (Claude Code shows a model only `structuredContent` when there is one). Codex shows a model both, so for a client named `codex…` the text is left out of `structuredContent` and sent once. A field that only repeats the text (fetch's body, snapshot's outline, eval's value as JSON, record and query rows when the text holds them all) is left out. Errors with details carry the same hint as their text. MCP omits the runtime `request` field and binary data; screenshot data arrives as image content.
- **Learned routes as tools.** Each route `learn` saved is a read-only tool `SITE_ROUTE`, listed when a session starts; `call` reaches a route learned mid-session. See [routes.md](routes.md).
- **Images.** `screenshot` without a path returns the image itself as MCP image content, alongside a text line such as `88×48 PNG (base64 in data)`.
- **Tool hints.** Tools that only look (`snapshot`, `text`, `markdown`, `links`, `info`, `console`, `network`…) are marked read-only. `query`, `tables` and `changes` read only Umbra's local database and are read-only too. `screenshot`, `pdf` and `download` are marked destructive because they can replace a file at the path given, and `act` because it can submit a form as you. Every tool is marked open-world.
- **A smaller tool list (opt-in).** `UMBRA_MCP_TOOLS=core` in the server's environment lists 16 tools (`open`, `snapshot`, `click`, `fill`, `type`, `press`, `select`, `wait`, `text`, `screenshot`, `tabs`, `tab`, `fetch`, `sign-in`, `handoff`, `eval`) plus the learned routes. The other tools are only hidden from `tools/list`: calling one by name (`markdown`, `back`, `cookies`, `call`…) still works. The default, `all`, lists everything. Claude Code: `claude mcp add umbra -e UMBRA_MCP_TOOLS=core -- …/umbra mcp`; Codex: `codex mcp add umbra --env UMBRA_MCP_TOOLS=core -- …/umbra mcp`.
- **Smaller snapshots (opt-in).** `snapshot` takes `goal` (rank elements by how well their own text, their row or section text and the text beside them match, and return the best 20 at most, each under up to three ancestor lines and keeping its ref) and `main` (only the `main` region, or without one, everything but banner, navigation, footer and sidebar; the reply counts what it left out). Both work with `max`, `interactive` and `scope`; without them the output is unchanged.
- **Errors the model can act on.** A failure comes back as a tool error with Umbra's message. Codes 1 to 4 also get a hint: a signed-out site, for example, says to call `sign-in` with the site's name, which shows the person Umbra's window and returns once they've signed in.
<!-- umbra-figure: docs-mcp-facts-9ae9e01a90 -->
<picture>
  <source media="(max-width: 600px)" srcset="../assets/docs/docs-mcp-facts-9ae9e01a90-1-mobile-7ecbb5964b.svg">
  <img src="../assets/docs/docs-mcp-facts-9ae9e01a90-1-0638459d3e.svg" width="100%" alt="What the agent gets. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

- **Progress for long calls.** If the client sends a progress token, `open`, `wait`, `handoff` and other long calls report progress every 5 seconds, so the client's request timeout doesn't give up on them.

</details>
<!-- /umbra-figure -->

Relative paths in arguments (`screenshot shot.png`, `upload … invoice.pdf`) are resolved against the directory the server was started in, unless the call passes `cwd`.

## Ownership, observations and cancellation

The same runtime controls are available as MCP tools. A minimal owned task uses separate `tools/call` requests with these argument objects:

```json
{"name":"open","arguments":{"url":"http://127.0.0.1:8765/","tab":"research","agent":"researcher","task":"lookup"}}
{"name":"lease","arguments":{"tab":"research","agent":"researcher","task":"lookup","seconds":300}}
{"name":"observe","arguments":{"tab":"research","agent":"researcher","task":"lookup","interactive":true,"max":4000}}
```

Use a returned `baseline` as `since` with identical scope/budgets for incremental observations. Retain its reconstructed text and metadata: absent delta `refs`, `url`, `title`, `truncated`, `depthLimited` and `doc` inherit from that requested token. Full/reset results replace the state. `max` limits outline characters, not model tokens. JSON-valued command parameters such as `batch.steps`, `workflow.vars`, `frame.args` and `extract.schema` are **JSON strings** in the MCP arguments, matching their generated schema; they are not nested objects at that parameter boundary.

Assign a runtime `request` when you need explicit cancellation, then use `cancel` from another call with the same owner:

```json
{"name":"wait","arguments":{"selector":"#ready","tab":"research","agent":"researcher","task":"lookup","request":"wait-ready","timeout":30}}
{"name":"cancel","arguments":{"id":"wait-ready","agent":"researcher","task":"lookup"}}
```

The JSON-RPC request ID and the runtime cancellation identifier are different protocol fields. `tasks` shows actual pending runtime IDs. `deadline` is an absolute Unix timestamp in seconds, and timeout includes runtime queueing. Already-dispatched JavaScript can continue after cancellation, including later side effects; cancellation does not undo earlier actions. Verify actual state before repeating a submission. [Full runtime guide](runtime/README.md).

## Handoff over MCP

<!-- umbra-figure: docs-mcp-facts-c8e9f42456 -->
<picture>
  <source media="(max-width: 600px)" srcset="../assets/docs/docs-mcp-facts-c8e9f42456-1-mobile-9b9110ce48.svg">
  <img src="../assets/docs/docs-mcp-facts-c8e9f42456-1-229c39584b.svg" width="100%" alt="Handoff over MCP. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

When a page needs a person (a two-factor prompt, a CAPTCHA, a consent screen), the agent calls `handoff` with a short message and, ideally, an `until` condition. The tab appears in a window on your screen with the message. The tool call returns when you close the window or the condition holds, and the tab hides again. The default timeout is 15 minutes, and progress notifications keep the call alive meanwhile.

</details>
<!-- /umbra-figure -->

## Troubleshooting

<!-- umbra-figure: docs-mcp-table-bcaa4479ad -->
<picture>
  <source media="(max-width: 600px)" srcset="../assets/docs/docs-mcp-table-bcaa4479ad-1-mobile-964018d92d.svg">
  <img src="../assets/docs/docs-mcp-table-bcaa4479ad-1-bfba71f0a2.svg" width="100%" alt="Troubleshooting. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

- **Symptom:** The client lists no tools
- **Check:** Run the command from the config by hand: `…/umbra mcp` should wait silently on stdin. Check the path is absolute.

- **Symptom:** Every page shows a sign-in screen
- **Check:** The server is on another profile than the one you signed in. Compare `UMBRA_PROFILE` in the config with your `umbra sign-in` run.

- **Symptom:** Calls hang or fail after a crash
- **Check:** `umbra status` shows the daemon. `umbra stop` (with the same profile) resets it; the next call starts a new one. Its log is `~/Library/Application Support/Umbra/daemon.log` (`daemon-<profile>.log` for a profile).

- **Symptom:** A call times out
- **Check:** Inspect actual state before repeating an action. Use `tasks`/`cancel` with its request and owner, or wait for a specific condition.

</details>
<!-- /umbra-figure -->
