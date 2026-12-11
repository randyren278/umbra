# Learned site APIs and triggers

## Learned routes

A signed-in page gets its data from its own JSON endpoints. `learn` saves the ones a tab's page called, so the next read is one request with the browser's session instead of a page load, a snapshot and clicks.

```sh
umbra open canvas.ubc.ca/courses/123/assignments --tab canvas
umbra learn canvas --tab canvas            # prints each route: SITE ROUTE  GET URL with {params}
umbra routes canvas
umbra call canvas courses_assignments --params '{"course_id": 456}'
```

- Only `fetch` and `XMLHttpRequest` GETs that answered 2xx with a JSON type, on the page's own site (the same host, or the same last two labels), are learned. Nothing that writes is learned or replayed.
- Only the tab's current page counts: the network log starts again at each page load, so `learn` on each page whose data you want, before moving on. Paths containing log-out or sign-out are never learned.
- Path segments that look like IDs (numbers, long hex or long mixed tokens) become `{param}`s named after the segment before them; the rest of the path names the route. A long ID is never kept, since it may be a token: `call` then needs it but can't show an example. Query values are kept as the page sent them (repeats such as Canvas's `include[]=a&include[]=b` included), except names containing a credential stem (token, secret, passw, csrf, xsrf, sessid, sessionid, apikey, credential, signature, nonce, jwt, verifier, passcode), with the word sig, sid, auth, ticket or session, or that are just code, state, key, pass, otp or `_`.
- `call` needs every `{param}` (`.` and `..` are refused); other `--params` keys replace the learned query values of that name (`include` also stands for `include[]`), an array giving one value each, and new keys are added. JSON guards (`while(1);`, `for(;;);`, `)]}'`) are stripped. Exit 3 for 401/403 (sign in again), 5 for another HTTP error, 4 when the answer is not JSON (signed out, or the site changed: use it in a tab and `learn` again).
- Routes live in `~/Library/Application Support/Umbra/routes[-PROFILE].json` (mode 0600); `routes SITE --forget` deletes a site's.

### Records

Most routes answer a list of rows, bare or under a wrapper such as `data.items`. A route keeps the shape of its rows: where the list is, the field that tells rows apart (`id`, `uuid`, `guid`, `_id` or `key`, else a unique field ending in `_id` or `Id` that names the route's own rows, as `course_id` does in a route `courses`; a `user_id` in `scores` is unique only by chance) and each field's JSON type. `learn` reads each new route once with the values the page just sent, so `learn` and `routes` show it at once (`records keyed by id: id number, name string`); a route whose `{param}` was a long token gets its shape on its first `call`.

```sh
umbra call canvas courses --records                        # one compact JSON row per line, each with _key
umbra call canvas courses --fields name --fields term_id   # only these fields (implies --records)
```

- `--records` answers `{site, route, key, fields, count, rows}` instead of the raw JSON. Each row gets `_key`: its key field's value, or `sha256:` and a digest of its content when no field keys it; rows that share a key value are each keyed `VALUE#` and a digest of their content, so none is lost. The text shows at most 200 rows, then how many more, and the reply says `partial: true`; `--json` and an MCP result's structured content have them all. A `--fields` name no row has is refused (exit 64) with the fields there are.
- One object that carries an id is one record. An answer with no rows (an empty list, or nothing that looks like one) still succeeds, with `count` 0.
- A route learned as a list never takes one object for its rows, and rows found somewhere else count only when they share a field with the learned ones, so an error answer such as `{"errors": [{"message": …}]}` is no rows: `call --records` answers none, `sync` skips it and a trigger fires nothing.
- When a site moves its rows (wraps the list in an object, or unwraps it), the next `call` finds them again and saves the new shape. A shape that found rows is kept while the list is empty.

### MCP: Claude Code and Codex

`umbra mcp` lists every learned route as a read-only tool named `SITE_ROUTE` (letters, digits, `_` and `-`, at most 64 characters), whose parameters are the route's `{param}`s (required) and learned query values (optional; an array for a repeated one). Parameter names keep to letters, digits, `_`, `.` and `-`, as the Anthropic API requires (Claude Code drops a tool with any other): `include[]` is offered as `include`, and a query name that can't be one is still sent but not offered. Each also takes `records` (boolean) and `fields` (array), as `call --records` and `--fields` do, unless the route has a query value of that name, which keeps it; the tool's description names the record key and up to 20 fields with their types, so a model knows what it will get before calling. Clients read the tool list when a session starts, and Umbra doesn't announce changes, so a route learned mid-session becomes a tool in the next session; the `call` tool reaches it at once.

Learned routes are not [declared API sessions](api.md): those use a contract you write and a private cookie jar, never the profile's sign-ins. Learned routes are only GETs the site's own page already made, replayed with that page's session as [`fetch`](commands.md) does.

## Triggers

A trigger watches a page (its text, or one element's with `--select`) or a learned route's JSON, and when it changes (or, with `--contains`, when that text appears) runs a command or starts Claude Code or Codex.

```sh
umbra trigger add grades --route canvas/courses_assignments --params '{"course_id": 123}' \
    --wake claude --prompt "A grade or assignment changed. Summarize what is new."
umbra trigger add answers --url https://piazza.com/class/abc?cid=42 --select .instructor-answer \
    --wake codex --prompt "Summarize the instructor's answer."
umbra trigger add lab --url https://example.com/notices --contains "lab moved" --run 'say "lab moved"'
umbra trigger list
umbra trigger check            # what the launch agent runs every five minutes
umbra trigger remove grades
```

- A `--route` whose answer has rows (see [Records](#records)) fires on rows added, changed or removed, not on the JSON's text: a reordered list or a timestamp beside the rows never fires it. Its rows go into the same store as [`sync`](database.md), and the fired command's file holds one JSON line per changed row (`kind`, `key`, `row`; a removed row carries its last known value). A `sync` between checks never hides a change from a trigger. An answer without the rows (an error object) is reported as `the answer has no rows; skipped` and fires nothing. A trigger without its own place in the change log (added before row changes, or after `records.sqlite` was deleted) fires on its next check only if the answer differs from the last one it saw. `--contains` keeps the text behaviour: it fires when the text appears in the route's JSON, with no row mode.
- Adding reads it once: what is there now never fires. A failed first read refuses the trigger. A `--url` on a site in the sites file with a `cookie` is read with `read --cookie`, so a signed-out page is reported (exit 3) instead of counted as a change; on other sites a login or error page in place of the content counts as a change.
- Commands that change triggers take turns (a lock), so two checks at once fire a change once, and a removed trigger never fires.
- The first trigger installs a per-profile launch agent, `com.randyren.umbra.triggers[.PROFILE]`, that runs `umbra trigger check` every five minutes by the clock; removing the last one removes it. Each check reads through `umbra read` or `umbra fetch`, so it uses the daemon when one runs and never starts one.
- A fired command runs with `/bin/sh -c` in the folder the trigger was added from, with the PATH it was added with (launchd's has no `claude`, `codex` or `node`), and these variables: `UMBRA_TRIGGER`, `UMBRA_TRIGGER_SOURCE`, `UMBRA_TRIGGER_FILE` (the new content, or for a route of rows the rows added, changed or removed as JSON lines; mode 0600) and `UMBRA_TRIGGER_PROMPT` (the prompt, why it fired and the first 16,000 characters of the content). It isn't waited for and outlives the check. Output goes to `triggers[-PROFILE].log`.
- `--wake claude` runs `claude -p --restricted --strict-mcp-config --tools Read,Grep,Glob -- "$UMBRA_TRIGGER_PROMPT"`. `--wake codex` runs `codex exec --ignore-user-config --sandbox read-only --skip-git-repo-check`, with Codex's `apps` (account connectors such as Gmail and Slack), `plugins`, `remote_plugin`, `browser_use`, `browser_use_external`, `computer_use`, `multi_agent` and `image_generation` features disabled and web search off. Each uses the CLI's absolute path, found on PATH when the trigger is added. The prompt holds page text, which whoever can write on the page controls, so the agent runs locked down whatever your own settings allow: no user settings, no MCP servers (Umbra's included), Claude with only Read, Grep and Glob (not even messages to your other sessions), and Codex's shell in a read-only sandbox without network. It can read and answer; the answer goes to the triggers log. For an agent that should act (post, edit, use Umbra), give its exact command with `--run`, knowing a page can try to steer it.
- `trigger` is a CLI command, not an MCP tool: it installs a background job that runs commands, so an agent adds one through its shell when the user asks. Its `--wake` is not the global `--agent` owner label.
