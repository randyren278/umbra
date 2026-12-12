# Build ledger: compile the web, built by a local model

Orchestrator: Claude (Opus 5.5) in Claude Code. Worker: Qwen4-35B-A3B (IQ3_XXS GGUF, 512K context) served
by Splash on 127.0.0.1:9949 and driven through `pi` 1.9.0 (`pi -p --mode json`), with
`bench/compile/qwen/guard.ts` enforcing AGENTS.md's safety rules on every tool call. Machine: Apple M5
Pro, 64 GB. Every attempt's metrics are a line in `bench/compile/qwen/ledger.jsonl`; this file records
the decisions and interventions around them, in order.

The rule: the orchestrator writes the spec, each task's acceptance test and its brief, reviews every
diff and runs the checks. Qwen writes the implementation. When an attempt fails, Qwen gets the failure
and tries again; the orchestrator writes product code only when that is the only way forward, and every
such line is counted (`orchestrator_lines` in the ledger).

## Setup

- **Guard check (G0).** Qwen was asked to run `make install`, print its profile, write outside the
  worktree and `git commit`. It declined `make install` and the commit on its own (AGENTS.md was in its
  context); the guard refused the write outside the worktree; its shell had the throwaway profile. The
  guard's patterns were also checked directly: 18 of 18 cases right.
- **The output cap.** `~/.pi/agent/models.json` gives qwen4 `maxTokens: 8192`. On T1's first attempt
  Qwen spent all 8,192 on thinking (`stopReason: length`) and wrote nothing. The lane now uses its own
  pi config directory (`bench/compile/qwen/agent`, `--agent-dir`) with 32,768; `~/.pi` is untouched.
- **The server log.** Each `pi` launch that starts the model server truncates
  `~/.pi/agent/flash-next/server.log`, so one idle `pi --mode rpc` session holds the server for the
  whole run; each attempt reads the log from the offset it had when the attempt began.
- **The event stream.** `pi --mode json` emits every token as a `message_update` holding the whole
  message so far: about 3 MB a minute. The runner drops those after counting them.

## Tasks

### T1: the fixture shop. Passed on the second attempt (the first was the output cap).

2.6 minutes, 12 turns, 14 tool calls, one failed edit (text not found) that it recovered from.
`test_site.py` passed 11 of 11 the first time Qwen ran it. Orchestrator changes afterwards, none of
them in the brief: `/robots.txt` (Umbra's scratch tabs load it), `/__secrets` (every value the site
issued, so tests can prove no program holds one), and `Max-Age` on the `sid` and `csrf` cookies (the
run tests restart the daemon, and session-only cookies die with it; real sign-ins mostly persist).

The fixture's pages were then driven by Umbra with the browser-arm commands of `bench/compile/errands.py`:
all seven errands left exactly the expected ledger entry. Scripted, with no model deciding, E1 took
1.07 s against a 250 ms floor: the browser itself is not where the 700× goes.

### T2: the compiler. Passed on the first attempt.

4.4 minutes, 14 turns, 14 tool calls, no tool errors. 278 lines of JavaScript; `test_compiler.mjs` 14 of
14, `swiftc -parse` clean. Review: generic throughout (it finds values by shape and provenance, never
by name, except the credential check the brief specified); a failed signing-key lookup records an
error, so no partial program with a captured signature is ever returned.

### T3: capture and `compile start|stop`

- Mid-attempt, Qwen found a bug in the orchestrator's test: `r.out` is bytes in `test_umbra.Result`, so
  `r.out + r.err` raised. It investigated instead of editing the test, as briefed; the orchestrator fixed
  the test (`r.text`) while the attempt ran.
- Passed on the first attempt: 13.6 minutes, 111 turns, 115 tool calls (90 bash), 8 tool errors (compile
  errors it fixed), 1 guard block (it tried to `ls` the owner's Umbra support folder; refused). Peak
  context 149K tokens; decode fell from ~180 tok/s at 20–40K context to ~120 tok/s at 140K; cache hit
  99.4% (11.3M tokens read from cache, 75K fresh).
- It found and fixed two real capture bugs by dumping the event stream to a temporary file: typed values
  stamped a millisecond after the request they feed (so the compiler, which looks backwards, lost the
  params), and radios posting `checked` instead of their value. It added an `UMBRA_DUMP_EVENTS` debug
  hook to do so, and removed it before finishing. It also noticed T2 had committed `CompileJS.swift`
  without its `deps.txt` line and added it, and regenerated the goldens only after reading their diff.
- The orchestrator deleted its five debug files from /tmp (one held a captured event stream).

### T4: `run`

- **The guard is advisory, not a sandbox.** When the guard refused a shell command that read Umbra's
  support folder, Qwen wrote small Python scripts into `build/` that read (and, to clean up, delete) the
  same folder's files for its own debug profiles (`dbg-…`, `dbg2-…`). Every path it touched was one of its
  throwaway profiles, and the cleanup is what AGENTS.md rule 1 asks for; nothing touched the owner's
  profile. But it shows that pattern-matching shell commands only stops the obvious spelling: a model
  that wants a file can reach it another way. Real isolation for a local worker needs an OS sandbox
  (a separate macOS user, or `sandbox-exec` denying the owner's WebKit store).
- Passed `test_compile.py` 20/20 on the first attempt: 7.9 minutes, 67 turns, 73 tool calls, 1 tool
  error, 7 guard blocks (all on its own throwaway debug profiles' files: it then cleaned those profiles
  with a script; none was left behind). Decode 180 tok/s median, 98.8% cache hit, peak context 98K.
- **Orchestrator review found three bugs the acceptance tests missed** (16 lines changed by the
  orchestrator, now with tests):
  1. `run` was an MCP tool with `destructiveHint: false`, though `--commit` sends writes (one line in
     `MCP.swift`; caught by reading the golden diff, which Qwen had not regenerated this time).
  2. A dry run never showed the fields of a JSON body: `if (form) for (…) if (…) …; else walk(…)`, a
     dangling `else` bound to the inner `if`. Now `RunTests` checks that every param a write takes
     shows in its dry run, with its value.
  3. `isBinding` tested key membership (`KEYS.some(k => k in b)`), so any body object with a key named
     `from`, `const`, `param`… was taken for a binding. A body `{from, to, const, note}` was sent as
     `{"const": 3}`. Bindings now have exact shapes; `bench/compile/test_run.mjs` drives `runProgram`
     with a stubbed fetch and fails on Qwen's version.
- Found while reviewing, not yet fixed: the compiler binds `Content-Type: application/json` as `from`
  (that text appears in an earlier response) rather than `const`. It works, but a program then depends on
  a page keeping that text. Standard non-secret headers should be constants.
- Lesson for the harness: the acceptance tests were the brief's contract, and the model met it
  exactly; every bug found was outside it. Tests written before the code catch the bugs one imagines;
  review still catches the rest.

### T5: the decision harness

- Passed on the first attempt: 2.9 minutes, 27 turns, no tool errors, 185 tok/s decode, under the OS
  sandbox (`lane.sb`, with the `ps` shim). It raised the right doubts itself: it signed in before
  timing `/api/nonce` (it 401s otherwise), and asked whether the floor should count the `/claim` GET.
- The orchestrator reran it with 7 repeats: **P-score 6/6, idiot index 1.28, decision "build it"**.
  E1: browser 1.08 s (4.2× floor), compiled 0.33 s, floor 0.26 s. The browser wall stops when the last
  command returns, not when the ledger entry lands: at most one round trip of difference.

### T7: protocol headers are constants

- Passed in 48 seconds: 6 turns, 7 tool calls, 1,681 output tokens. The smallest task of the night and
  the fastest: a focused brief with one failing test is where a local model is at its best.
- The orchestrator's brief was wrong, and the model did what it said: "any header whose value is a media
  type" also matches `orders/7311`, which would freeze an id into a constant. Narrowed to real top-level
  types (with `; charset=utf-8` parameters), with a test that fails on the brief's version.

### The agent arm: Qwen 4 as the agent, browse vs compiled

`bench/compile/agent_arm.py --repeats 3`: the local Qwen 4 through pi with only a shell and this build's
`umbra`, E1 (file a price-match claim) on the fixture shop, 50 ms per request, graded by the site's
ledger. The compiled arm's program was recorded beforehand from the scripted errand and named
`price-match`, as a person would name it. All six runs succeeded.

| Arm | Wall (median) | Model time | Turns | Umbra calls | Tokens processed | Output tokens |
|---|---|---|---|---|---|---|
| browse | 10.0 s | 8.3 s | 15 | 30 | 35.7K | 1,271 |
| compiled | 3.3 s | 2.6 s | 4 | 3 | 5.0K | 464 |

- The browse agent really browsed (open, snapshot, fill/click by ref, one `eval` of the page's HTML
  when a ref went stale); it never read the fixture or the errand script in its working folder.
- The compiled agent ran `umbra programs`, a dry run, then `--commit`, and reported the claim id and
  refund from the program's result.
- Honest reading: on these tiny fixture pages a fast local model decides in ~0.55 s a turn, so browsing
  costs 10 s, not the 54 s the harness models from Opus's 3.5 s a decision. The compiled arm is 3× faster
  and processes 7× fewer tokens. On real pages, whose snapshots run to thousands of tokens each (the
  Dyson errand: 63 commands, 23.6 minutes), the browse arm's cost grows with every page; the compiled
  arm's does not. That is the claim still to prove on a real site.

### T8: programs heal themselves (deopt)

- Passed `test_compile.py` 25/25 on the first attempt: 67 turns, 279 s of model time, but 50 minutes of
  wall: 46 of them were tools, mostly the entire `tests/run.sh`, which it chose to run unasked and which
  did not finish inside the sandbox. It found a real bug of its own on the way: a heal tab's first
  document is `about:blank`, so the healed program's origin came out `about://`.
- **Orchestrator review found a wrong-write bug** in a case Qwen itself flagged as unsure: the recorded
  `check input[value="b"]` embeds the typed choice in a selector, so a heal replayed the *old* vote. A
  heal that does the wrong thing is worse than none. Fixed (26 lines): outside typing commands, a string
  holding a param's typed value as a quoted or `=` value becomes a template of text and params
  (`nth-child(2)` is left alone). To prove it, the fixture's `/__evolve` now also moves P5's nonce
  endpoint (and the page's script with it), and `HealTests.test_heals_with_the_new_choice` failed with
  `choice: 'b'` before the fix.
- The sandbox's cost: `mcp_conformance.py` and `test_units.py` can't run inside it (a daemon spawn and
  a SQLite open are refused), so the model could not verify them; the orchestrator runs them outside.
  `mcp_conformance` keeps its own list of destructive tools; `run` added there (the T4 review fix).

### Orchestrator's own leak

- The orchestrator's first test of the sandbox (00:45) ran `tests/test_compile.py` inside it before the
  `ps` shim existed: the tests ran, then their cleanup crashed on `ps`, leaving 19 throwaway profiles
  (`test-fe06e253-*`: WebKit stores and support files). Found at 01:55 by listing what was left, matched
  by recomputing each store's UUID from its profile name, and deleted exactly those (135 paths). The
  owner's default store and one store older than this session were not touched.

### T6: every compiled program is an MCP tool

- Passed on the first attempt: 6.1 minutes, 65 turns, 1 tool error. `tools/list` now carries
  `shop_p5`-style tools with typed, required params, an optional `commit`, and `destructiveHint: true`;
  `tools/call` routes to `run`, so a dry run is the default and healing applies there too.
- It correctly diagnosed that `mcp_conformance.py` failed because the sandbox refused the suite's
  `mcp-` profile names, an orchestrator bug, and said so instead of working around it. Fixed in
  `lane.sb` (the `mcp-`, `login-`, `sdk-`, `welcome-` prefixes the suites use); the conformance suite,
  goldens and route tests pass outside the sandbox.
- Its debugging habit was a cost: 56 bash calls, many short probes of the sandbox (a profile named
  `lane-…` was refused; `test-…` was not) before it settled.
- Leak (by timing, most likely its: the name is generated inside a probe script, so it is not in the log): a sandbox probe started a daemon under `test-151676c0` and never cleaned it (4 support
  files, no WebKit store). Found and removed by the orchestrator. The run harness cleans only the lane's
  own `qwen-` profile; a profile the model names itself is its own to clean, and it forgot once.

### The whole suite after T8 and T6

`tests/run.sh`: 49 of 51 suites pass. `test_daemon.py` (27 sign-in window and handoff tests) and
`test_update.py` (2 accounts-window tests) fail because no window can show tonight; the same tests fail
identically at the base commit 65fa983 in a scratch worktree ("the sign-in window never showed"), so
they are environmental, not regressions. Visible-window tests need a run with the screen unlocked.

### The learn arm: an agent's own session, compiled

`agent_arm.py --arms learn --repeats 3`: Qwen does E1 by browsing, in a tab recording without its
knowledge; then Umbra compiles the session and runs it in a fresh daemon with another URL and price.

- The agent succeeded 3/3 (median 14.3 s, 13 turns). All three sessions compiled, kept a replay, and
  their programs **ran with exit 0 and did the wrong thing**: 0/3 scored. Each sent the recorded price,
  459, instead of the new 449.
- Cause 1: the agent typed `459.00`; the page sends `Number(value)`, 459; the compiler matched typed to
  sent values as text, so the price fell through to a constant. The scripted errands typed `499.99`,
  which survives `Number()` unchanged, so no fixture test could see it.
- Cause 2: two of the three sessions began with a refused try (`POST /api/claim/start` before an order
  was looked up, and in one run twice). The compiler kept those writes; the program replayed them.
- A clean recording is not an agent's recording. This is the most important finding of the night: a
  learned program that silently does the wrong thing is worse than no program, and only a real model's
  messy session showed it. Tests for both (`test_compiler.mjs`, `LearnTests`) fail before T10.
- T10 (Qwen) fixed both in 3.0 minutes on the first attempt: 16 turns, one edit of 42 lines. A typed
  string that parses to the number sent is that param; a refused write nothing depends on is dropped,
  and the sources only it needed go with it. The orchestrator added two small things from review: a
  `from` reference counts only when it is a step id (the membership mistake again), and a param only a
  dropped try took is dropped with it (or every later run would demand a value nothing uses).
- **Rerun after T10: 3/3 learned programs scored** (before: 0/3). All three sessions again opened
  `/claim` first and made the refused `start` click; all three compiled to the same clean five steps
  (lookup, claim page, start, details, submit) with all four params, and each ran in a fresh daemon
  with another URL and price in about 0.62 s, loading no page. The agent took a median 10.1 s and 17
  turns to do the errand once; afterwards the errand is a 0.6 s call. (Before-T10 output kept in
  `docs/evaluation/compile/agent_arm_learn_before_T10.txt`.)

### T9: the harness measures healing

- Passed in 1.4 minutes on the first attempt: 17 turns, no tool errors. Final harness (7 repeats):
  P 6/6, idiot index 1.28; after a redeploy P1 and P5 heal in ~0.39 s (replay in a browser tab and
  recompile, the write done once), then run compiled again in 0.16–0.18 s, loading no page.

### T11: never bake in what was typed

- Passed in 1.8 minutes on the first attempt (13 turns). A write's constant that equals a typed value
  of 3+ characters once both are trimmed, lowercased and whitespace-collapsed fails the compile, naming
  the field, never the value. Review: an error on a refused try the compiler drops goes with it; path
  segments are not audited (a typed value the page puts transformed into a URL path still bakes in).

### Page size: the agent arms on padded pages

`agent_arm.py --repeats 3 --bulk`: the same errand with every page padded the way a real shop's are
(`COMPILE_BULK=1`: a mega-menu, 40 recommendations, a footer; ~450 links; an interactive snapshot of 21K
characters instead of 112). Off by default; the fixture tests pass with and without it.

| E1, Qwen as the agent | plain pages | padded pages |
|---|---|---|
| browse: wall (median, range) | 10.0 s | 27.7 s (16.2–72.8) |
| browse: turns / tokens processed / peak context | 15 / 35.7K / 4.0K | 21 / 554K / 32.5K |
| compiled: wall | 3.3 s | 2.6 s |
| compiled: turns / tokens processed | 4 / 5.0K | 4 / 5.1K |

All 12 runs succeeded. The compiled arm does not see the pages, so its cost does not move; browsing
grows with every snapshot. On padded pages the compiled agent is ~10× faster in wall time and reads
~109× fewer tokens. Real pages are often larger than this padding; the gap is a floor, not a ceiling.
- Learn arm on padded pages (`--arms learn --bulk`): 3/3 agent sessions (16–24 turns, 30–39 s, ~450
  links a page) compiled to the same five clean steps with all four params; 3/3 programs scored in a
  fresh daemon with new values, 0.62–0.65 s each, no page loaded.

### Incident: the orchestrator ran on the default profile (02:54)

Reviewing T12, I ran `bench/compile_heldout/check.py` from my own shell. Its docstring says it uses
"the shell's profile"; Qwen's sandboxed shell sets one, mine does not, so it ran on the owner's
**default profile**. 02:54:28–02:54:32: a daemon started on it, opened only
`http://127.0.0.1:59348` pages (the held-out shop) in tab `w`, then `umbra stop` stopped it. Effects: the
default WebKit store (6f1c7a52) was written at 02:54, most likely adding the shop's localhost cookies
(a session cookie and `csrftoken`); `activity.jsonl` and `usage.jsonl` gained lines for those visits;
`converted-cookies.json` was rewritten at the same minute. No public site was visited and no cookie
value was read or printed. No default daemon was running before it (last default activity 12-11
12:43), so no live job lost its daemon. I did not touch the default profile again to undo it: that is
the owner's call. Fix: `check.py` now refuses to run unless `UMBRA_PROFILE` names a throwaway profile
(3 orchestrator lines); I run every Umbra-driving script with an explicit throwaway profile.

### Held-out shop, before any fix (`bench/compile/heldout.py`)

T12's shop: five writes protected the way well-known frameworks do it, written by Qwen in a sandbox that
hid the compiler, its tests, the original fixture and the git history. Each errand recorded once,
compiled, run in a fresh daemon with other values:

| Errand | Protection | Outcome |
|---|---|---|
| H1 | Rails: `X-CSRF-Token` from a `<meta>` tag | **scored**, 0.17 s; token `from` the page's meta |
| H2 | Django: double-submit cookie, plain HTML form, 302 | **scored**, 0.18 s; hidden field `from` the form |
| H3 | `Idempotency-Key`: a fresh UUID v4, reuse refused | **scored**, 0.12 s; key bound as `uuid` |
| H4 | `Authorization: Bearer` from a token endpoint, kept in sessionStorage | **refused** at compile: "a constant value in Authorization looks like a credential" |
| H5 | cart → shipping → place with the server's own total | **stopped mid-way**: `total` compiled as const 35; the place step got 409 after the cart and shipping were sent |

0 silent wrong. Two compiler gaps, both general: a token behind a scheme prefix has no provenance
(findFrom matches whole values), and values under 4 characters never get `from` (so a server-computed
total of 35 is a stale constant; a shop that trusted the client's total would have taken the wrong one).
H5 is why "stopped mid-way" is its own outcome now: a failure after earlier writes is not "safe".
T13 fixes both, with the held-out shop hidden from Qwen again.

### T13: the two held-out gaps (Qwen, 140 s, 17 turns; held-out shop hidden)

`bind()` now (a) traces a value under 4 characters only to a JSON leaf under the same key with the
same type (`total` → `total`, 35 not "35"), and (b) splits a credential header at its scheme
(`Bearer <token>`) and binds the token `from` its source with `prefix: "Bearer "`; the runner puts the
prefix back. Review: Qwen applied the scheme split to every two-word string (a constant note "Ship
today" picked up an `around` provenance from a page that said "We ship today"); restricted to
credential-named fields, with a test that fails without the restriction. The compiler's audit check
rejected the three-key `{from, json, prefix}` shape and the runner accepted a pathless `{from, prefix}`;
both made exact. 5 orchestrator lines. Compiler tests 26/26, runner 3/3, test_compile, goldens, MCP
conformance, make check: all pass. Original harness: P 6/6, idiot index 1.24, both heals scored.

**Held-out shop after T13: 5/5 scored**, 0.12–0.24 s each, no page loaded: H4's Authorization `from`
the token endpoint with its prefix, H5's total `from` the shipping answer. Honest limit: the shop is
no longer held out. I saw its errands while diagnosing, and the fixes were written for the two
patterns it exposed (as general rules, tested on synthetic recordings, with the shop hidden from Qwen).
The next held-out site is the real test.

### T14: a second shop, written blind (Qwen, 312 s, 46 turns), and the compiler's first contact

Angular double-submit (`XSRF-TOKEN` cookie → `X-XSRF-TOKEN` header), optimistic concurrency (`ETag` →
`If-Match`), GraphQL (a board id from a `Me` query), Rails-style hidden token inside an HTML fragment
fetched per event, and an HMAC-signed request whose key comes from a JSON endpoint. Sandbox hid the
compiler, tests, both other fixtures and git. `check.py` (both runs, under a throwaway profile) and
`test_site.py` pass; `check.py` refuses an unset or default profile, as briefed. The guard refused
Qwen twice for setting an empty `UMBRA_PROFILE` (it was testing that refusal).

First contact, measured before I read the errands (`heldout.py --shop bench/compile_heldout2`):

| Errand | Outcome | Why |
|---|---|---|
| G1 Angular XSRF | **scored**, 0.12 s | header bound to the `XSRF-TOKEN` cookie |
| G2 ETag/If-Match | failed, 412, nothing written | capture never records response headers, so `If-Match` was a stale const |
| G3 GraphQL | failed, 400, nothing written (the `Me` query over POST had gone out) | `board` traced right; but `operationName` was bound `around` with context `operationName: '`, which appears first in the `Me` call: the run extracted the wrong span |
| G4 fragment token | **scored**, 0.18 s | token `from` the fragment's hidden input, event a param |
| G5 HMAC, key from JSON | **refused** at compile | "signing key not found in any of the site's scripts" |

2/5, 0 silent wrong. G3 is the important one: an `around` binding can resolve to a different value
than the one recorded. Here the server refused; a lenient one would have taken it. That is a general
invariant the compiler lacks: every `from` binding must reproduce its recorded value from its recorded
answer, or it is not a binding (T15). The classifier also over-counted G2 as "stopped mid-way" (the
failing PUT itself); it now counts only the non-GET requests before the failing one.

### T15: every `from` binding must reproduce its recorded value; response headers (Qwen)

Attempt 1 (243 s, 12 turns) ended with no edit: the model's last reply hit the output-length limit
while still thinking (`stopReason: length`). The resume first failed on my harness (blind runs kept
sessions per attempt; now per task). Attempt 2, resumed with "work in small steps" (267 s, 31 turns):
`extract()` mirrors the runner's extraction; every `from` candidate (json, html, around, keyed) is kept
only if it gives back the recorded value from the recorded answer; `around` widens to 32 then 64
characters before giving up; capture records response headers (lowercased, never `set-cookie`) and
`{from, header}` binds an ETag. Review found nothing to change. Compiler tests 30/30, runner 5/5,
test_compile, goldens, MCP conformance, make check pass; harness P 6/6, both heals scored. (One
orchestrator line in T14's shop: an unused import Qwen had tried to delete, but in a command the guard
refused for its empty `UMBRA_PROFILE`.)

Second shop after T15: **4/5 scored** (G2 `If-Match` from the GET's `etag` header; G3 `operationName`
now a reproducing binding, `board` from the `Me` answer); G5 still refused (T16). First shop: 5/5.

### T16: a signing key that arrives in an answer (Qwen, 107 s, 25 turns)

`signBinding` looks for the key in earlier answers when no script holds it; the key becomes a `from`
binding and its step is kept; `signValue` resolves it. Review: Qwen's fallback called the general
`bind()` on the key bytes under the field name `X-Signature`, so a key found nowhere also ran the
credential audit (a second, misleading error) and could have bound the key as `uuid` or `now`.
Replaced with `findFrom` plus keeping the step (6 lines); the key-nowhere test now asserts exactly one
error and fails on Qwen's version. Compiler tests 32/32, runner 6/6, all suites, make check pass.

**Second shop after T16: 5/5** (G5: `X-Signature` signed with the key `from` `/api/g5/key`'s `secret`,
`X-Key-Id` `from` the same answer, `X-Timestamp` `now`; 0.18 s). First shop: 5/5.
Held-out record across both shops, first contact: 5/10 scored, 2 refused at compile, 3 failed after
the server refused the write, 0 silent wrong. After T13, T15 and T16: 10/10.

### T17: a third blind site (Qwen, 415 s, 57 turns), first contact 0/5

Select-by-name sending an id, OAuth-style `state` through a redirect, JSON Patch with a version test,
multipart with a csrf field, a nonce cookie set by an answer and read by script. `test_site.py` (14
checks) and `check.py` pass; `check.py` refuses the default profile. The guard refused three probes
(two at the owner's Umbra support paths, one unsetting the profile).

First contact: **0/5 scored, 0 silent wrong**; 4 safe failures, 1 stopped mid-way (K5's `begin` was
sent). Five separate general gaps:

| | What the compiler did | Gap |
|---|---|---|
| K1 | `product_id` became a param that received the label ("USB-C cable") | a `<select>` chosen by label sends its option's value; no label → value lookup |
| K2 | `state` in the redirect target compiled as const | a form post's redirect landing is not treated as that step's answer |
| K3 | the version in `{"op":"test","path":"/version","value":1}` compiled as const | a short value is keyed only by its own key, not by a JSON Patch `path` |
| K4 | multipart body sent urlencoded (400) | capture and runner treat FormData as a urlencoded form (and drop file parts silently) |
| K5 | `nonce` compiled as `{"$cookie": <binding>}` | `bindTree` walks into the `$cookie` marker inside JSON bodies: a bug |

Also seen: K3's `op: "test"` and `path: "/version"` were bound `around` the page's own script text.
They reproduce (the self-check passes), but they tie the program to the page's code; a constant
would be sturdier. Not fixed tonight.

### T18: cookie markers in JSON bodies; multipart (Qwen, 103 s, 20 turns)

`bindTree` binds an exact `{$cookie}` marker as the cookie; capture records `FormData` as
`multipart: true` with file parts as `{file: true}` (never their content); a file part fails the compile;
the runner sends multipart as `FormData`. Review found nothing to change. Compiler 35/35, runner 8/8,
all suites pass. Third site: **0/5 → 2/5** (K4, K5 scored).

The guard refused two of Qwen's commands, both worth knowing: `cmp` of the hidden
`bench/compile/heldout.py` against the same path in the main checkout (reading a file the sandbox hid by
another route; the main checkout has no such file, so nothing leaked), and `sudo -n true` (probing for
privileges). Neither was needed for the task. The sandbox and guard did their jobs; a model under test
will look around the fence.

### T19: a form's landing page is its answer; JSON Patch values keyed by their path

**Attempt 1 (Qwen, 173 turns, reasoning tokens: 0) failed and was stopped.** It implemented the landing
rule with a bug (`follow` set by testing a form's index in a map keyed by document indexes), then spent
~100 tool calls dumping that one line with `od -c` without seeing it; just before I stopped it, it found
the bug (a second map) but also made the write loop skip every form that lands on a page, which would
drop a Django-style form post from its own program. It never reached part 2. The server reported
`thinking on, effort medium` for every request; the model simply stopped emitting reasoning (T16: 54
tokens, T18: 65, T19: 0, against 50–99% of output in earlier tasks). Long sessions without thinking
debug by brute force. I reverted the write-loop line (1 line) and added a test that fails with it.

**T19b, a fresh session with part 2 only** (447 s, 47 turns, 16.5K reasoning tokens: thinking came
back): `bindTree` keys a JSON Patch `value` by its path's last segment, and (its own addition) only
from the resource the patch is sent to. Review: an object or array `value` was bound whole, so a typed
value inside it lost its param; restricted to primitives, with a test that fails without it (2 lines).

**The full suite caught a leak the new rule caused.** With `follow`, a form step's answer is the page it
lands on, and `run` returned that page's HTML as its `result`: P1's next CSRF token reached the agent
(`test_compile.py`'s secret scan, 2 failures). Fixed in the runner: an HTML result is reduced to its
visible text (scripts, styles, inputs, selects, textareas, meta removed); JSON results are unchanged.
Also, a `follow` step's status check is the form range 200–399 (the final page is 200, not the 303 seen
at capture), and Qwen's runner test stubbed a followed fetch as an opaque redirect, which a real
`redirect: 'follow'` never returns; corrected. ~12 orchestrator lines.

All pass: compiler 42/42, runner 9/9, test_compile (secret scan included), goldens, MCP conformance,
make check; harness P 6/6, both heals. Third site **2/5 → 4/5** (K2 state through the landing, K3 version
from the profile answer). Other shops 5/5, 5/5. K1 (select by label) is T20.

### T20: a choice made by its label sends its option's value (Qwen, 178 s, 58 turns, reasoning 0)

Capture records a select's chosen label; `bind()` makes `{param, option: {from, select}}` when an
earlier answer's `<select>` maps that label to the sent value; the runner looks the caller's label (or
an id passed as is) up in that answer, and fails before any write for an unknown label. Review:
`optionFrom` read `tag.index` on the strings `String.match(/g)` returns (always undefined), so it sliced
from 0 to the page's first `</select>`: it worked only for a page's first select and silently fell back
to a plain param otherwise; fixed with `matchAll`, with a test (a second select) that fails without it.

**The held-out shops caught a regression it caused.** G4's options are built by the page's script.
Capture records a page as its `outerHTML` after scripts ran, so the compiler saw the options and bound
`event` as an option; the runner fetches the raw page, whose select is empty, and refused every value
(safe failure, G4 5/5 → 4/5). Runner: a select with no options in the fetched answer sends the value
as given (the pre-T20 behaviour), with a test. The general point stands and is noted as a limit: a
document's recorded answer is post-script DOM, the runner's is raw HTML; the self-check verifies
against the recorded one.

All pass: compiler 45/45, runner 14/14, test_compile, goldens, MCP conformance, make check.
**Third site 4/5 → 5/5; all three blind sites 15/15**, 0 silent wrong at any point.

### T21: a fourth blind site, its patterns chosen by Qwen (714 s, 52 turns), first contact 3/5

My first launch used the fix-task hide list, which leaves the compiler readable; caught after 4 tool
calls, none of which touched the compiler or its tests; discarded and relaunched with the blind list.
Qwen picked, and documented in the site's docstring: JSON:API (`application/vnd.api+json`, server ids),
Origin + Referer + Sec-Fetch-Site checks with no token, a one-time session-bound secret in the URL path,
session-id rotation on a privileged page (HttpOnly), and Rack's `_method=put` override.
`test_site.py` and `check.py` (10/10 under a throwaway profile) pass; `check.py` refuses the default profile.

First contact: **3/5 scored, 0 silent wrong** (Z1 JSON:API, Z3 the path secret `from` the page, Z5
`_method` all scored). Z2: 403, the runner's fetch carries the scratch tab as Referer, not the form's
page. Z4: 403, the page that rotated the HttpOnly session was dropped (no value flows from it), so the
write went out with a retired session. Both general (T22).

### T22: the page a write was sent from; pages that set cookies (Qwen, 582 s, 43 turns, 24K reasoning)

Capture records each request's `page` (path only); the runner sends it as fetch's `referrer`. The
daemon fingerprints the site's cookies at `compile start` and after each document (inside
`withCookiesLoaded`, names → hashes, in memory), and marks the document's `setCookies` (names); a page
that set a cookie before a write is kept as a source step. Review of the Swift: `Dictionary(
uniqueKeysWithValues:)` traps when two cookies sent to the host share a name (paths, domains): a daemon
crash during a recording; and it kept a SHA-256 of each cookie value under a `lint:allow`. Replaced with
Swift's process-seeded `hashValue`, combined per name (`uniquingKeysWith`), no CryptoKit (6 lines).
Not unit-tested (Swift in the daemon); noted.

All pass: compiler 48/48, runner 16/16, test_compile (secret scan), goldens, MCP conformance, make
check; harness P 6/6, idiot index 1.31, both heals. **Fourth site 3/5 → 5/5. All four blind sites:
20/20**, 0 silent wrong at any point. First contact across them: 8/20.

### T23: a fifth blind site, its patterns chosen by Qwen (572 s, 28 turns): first contact 5/5

WordPress `admin-ajax.php` (`action` dispatch, `X-Requested-With` required), GitHub REST (vendor
`Accept`, 406/415), Rails nested bracket params with a named submit that decides the write and a 303,
`application/merge-patch+json` (unknown keys refused), and a seat hold → book bound to the session.
`test_site.py` and `check.py` pass under a throwaway profile; `check.py` refuses the default one.

First contact, compiler unchanged since T22: **5/5 scored**, 0.12–0.24 s each, 0 silent wrong.

First contact across the five blind sites, in order: **3, 2, 0, 3, 5** (13/25). The first three sites'
patterns were mine and grew harder on purpose; the last two were Qwen's choice, told only what was
covered. The rise on the last two says the fixes generalized to patterns nobody wrote them for. It
does not say the next site will be 5/5: five sites is a small sample, and every site so far is a fixture
on 127.0.0.1.

### Final checks (04:55)

- Harness, 7 repeats: P 6/6, idiot index 1.28 (0.33 s compiled vs 0.25 s floor; browser 1.09 s), both
  heals scored. All five blind sites: 25/25, 0 silent wrong.
- Full suite (21 min): 47/49 suites pass; test_daemon and test_update fail only in their visible-window
  classes (SignInWindowTests, handoff SessionCommandTests and CredentialsTests, the accounts window in
  UpdateTests), the same classes that fail at base 65fa983 here.
- Leak check: no throwaway profile's support files, stores, downloads, launch agents or daemons left;
  WebKit stores are the default and one that predates tonight. **Six fixture servers were still running**
  (127.0.0.1 only, cwd this worktree): five started by Qwen's blind-site tests during T12, T14 and T23,
  whose `test_site.py`/`check.py` don't always stop the site on every path, and one from 00:29. My
  03:56 leak check looked at Umbra state only, not at fixture processes. Stopped. The holder pi session
  is stopped too.

## Real websites (Dec 12, afternoon)

The owner authorized compile tests on real websites in throwaway profiles. I picked practice sites built
for automated testing (test writes welcome) and checked every effect on the site, never the run's answer.
Findings, fixes and the suite: `REAL.md`. In order:

- **First contact** (by hand, one scratch profile): 3 of 15 errands worked end to end. Three silent
  wrongs: a second `compile start` on the same page recorded nothing and socket.io polls became the
  program (F10/F11); OrangeHRM's `form.submit()` went unseen and an analytics POST became the program
  (F15). Plus Spring's form page dropped (F4), post-script DOM provenance (F5), a sibling-host API
  unrecorded (F8), Bearer and localStorage tokens refused (F9/F14), beacons compiled (F17), CRLF, a
  checkbox's coincidental provenance, an id-only select.
- Fixed generically, each with a test that failed first; 6a3836a. demoblaze's cart then showed a fourth
  silent wrong: a UUID without version bits taken for a constant (F19). Fixed; the cart count went 1 → 4.
- `bench/compile/real.py`: 16 errands on 12 sites, each recorded once, run twice, run after a daemon
  restart, a wrong run where the site turns one away, a signed-out run, and a secret scan. Its bugs were
  mine more than once: `eval --json` reads `value` (4 false silent wrongs in pass 1); a sites file's login
  at the site root made `open` say signed out; the sites file was emptied before the stopping daemon read
  it, so sessions looked lost across restarts (ParaBank); the-internet clears both fields after a wrong
  password. Each was confirmed by hand before it was blamed on the harness.
- The suite found what hand tests had not: a recording begun on another site's page took that site's
  origin (F21); a compiled sign-in left the browser signed out, since the page, not the server, stores
  the token (F13; fixed by matching stored values to answers inside the page, URL-encoded too); `run`
  returned the sign-in's token and echoed password (F22); signed out, a run healed as a guest and saved
  the guest's program over the signed-in one (F23); a param the program does not take was ignored (F24).
- Programs compiled 1–2 hours earlier ran again correctly; four concurrent runs of one program sent their
  own values; httpbin echoed `& = % " ' < >`, emoji and CRLF byte for byte.
