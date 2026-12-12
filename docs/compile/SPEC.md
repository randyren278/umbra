# Compile the web

Status: experiment, branch `lane/compile-web`. Nothing here ships until the decision numbers below say so.

## The claim

A web errand needs only one thing: the site's own requests. Everything else (rendering pages, a model
reading them, a model deciding which control to press) is overhead. On the 2026-12-10 Dyson errand an
agent spent 23.6 minutes and 63 Umbra commands; Umbra itself was busy 83 s. A price-match claim is a
handful of HTTP requests, about 1–2 s on a real site. That is roughly 700× the floor.

Umbra already compiles a site's **reads**: `learn` turns the JSON GETs a page made into routes that `call`
replays without the page. The bet is that **writes** compile too, including the ones sites defend with
tokens, nonces, query hashes and signatures, so a whole errand becomes a short program that runs at the
network floor, with the browser only as the fallback runtime.

The end state:

- Every site you use is a typed program: reads, writes, and where each dynamic value of each request
  comes from. An agent calls `claim_price_match(order, competitor_url)`, not 63 browser commands.
- A program is learned from one run of the errand, by an agent or by you, and is kept current: a call
  whose guard fails drops to the browser (a deopt), the browser run is captured, and the program is
  recompiled. A redesign that keeps the site's API changes nothing.
- Values a site derives in JavaScript, request signatures included, are lifted out of the page: Umbra
  watches the page's own crypto calls and locates the key in the site's own scripts, so the signature
  is computed without the page.
- Writes go through Umbra's compiled calls, so Umbra sees and gates every one of them: the basis for
  holds, undo and mandates later.

## How it works

Like a JIT: the browser is the interpreter, capture is profiling, the compiler emits a program, guards
protect it, and a failed guard deoptimizes back to the browser.

### 1. Capture

`umbra compile start SITE [--tab T]` starts recording a tab; the agent or person then does the errand with
ordinary commands; `umbra compile stop` ends it. While recording, the page-world instrumentation
(`observeJS`) also keeps, in daemon memory only, never on disk:

- every same-site request (the page's origin, or a sibling host of the same registrable domain such as
  `api.example.com`, with the credentials mode the page used): method, URL, request headers set by the
  page (not `Cookie`), request body (fetch, XHR, and form submissions through the `submit` event with
  `FormData(form, submitter)` or through `form.submit()`), status, and response body text up to 256 KB;
- each page as the server sent it, read from the browser's cache (`only-if-cached`, never the network),
  so provenance is checked against what a run will fetch; the live DOM stands in when the cache has no
  copy or a form post landed on the page;
- every `crypto.subtle.importKey` and `crypto.subtle.sign` call: algorithm, the key bytes, the data signed
  and the signature produced, linked by key object;
- the text of the tab's same-site scripts (fetched once, by URL);
- each value an Umbra command typed or selected in the tab (`fill`, `type`, `select`, `check`), with the
  field it went into.

Capture never reads cookie values in Swift. Comparing request values against cookies and localStorage
happens inside the page, and only the cookie's **name** (or the item's key) comes back, with the scheme
when a header sent the value after one (`Bearer <token>`).

What the page stores from an answer (a sign-in's token written to a cookie, URL-encoded or not, or to
localStorage) is matched to that answer's JSON path inside the page, and only the path comes back: a
run stores it again after that step, so a compiled sign-in leaves the browser signed in.

`compile stop` waits up to 15 s for writes still waiting for an answer. Beacons and transports the page
sends by itself (`/cdn-cgi/`, a socket.io long poll) are left out. Typed values that no recorded request
carries, with writes that take no param, fail the compile: the errand's own request was not seen.

### 2. Compile: value provenance

`compile stop` turns the capture into a program: the write requests in order, each with a request
template whose every leaf value (URL segment, query value, header, JSON leaf, form field) is bound to
its source. The compiler is a pure function from capture to program (`compileProgram(capture)`), tried
in this order for each leaf. It lives in `Sources/CompileJS.swift` as a JavaScript raw string, so the daemon runs it in the page's isolated world and node tests run the same text.


| Binding | Found when the value… | At run time |
|---|---|---|
| `param NAME` | was typed or selected by an Umbra command | the caller's `--params` value |
| `cookie NAME` | equals a cookie the page can read (after a scheme: `prefix`) | read from `document.cookie` in the run page |
| `storage KEY` | equals a localStorage item the page keeps (after a scheme: `prefix`) | read from `localStorage` in the run page |
| `from SOURCE EXTRACT` | appears in an earlier response (JSON path, HTML `input[name]`/`meta[name]`, or a regex around it), or in the capture page's DOM | GET SOURCE again (as text, parsed with `DOMParser` or `JSON.parse`, never rendered), extract |
| `step N EXTRACT` | appears in the response of earlier write N | taken from that response in the same run |
| `sign RECIPE` | is the output of a captured `crypto.subtle.sign` (hex or base64) | the data recipe (which request parts, in what order, with what separators) is inferred by matching the signed data against the request's own parts; the key is located by searching its bytes in the site's scripts and stored as `script URL + locator`; recomputed with `crypto.subtle` |
| `now UNIT` | is a timestamp within 5 minutes of capture (s or ms) | the current time |
| `uuid` | is a UUID (any version: pages make their own) found nowhere else | a new one |
| `const` | none of the above | sent as captured |

A `const` whose name looks like a credential (the existing `secretStems`) fails the compile for that
request, saying which field: a constant secret means the provenance was missed, and replaying it would
be wrong or unsafe.

### 3. Run

`umbra run SITE PROGRAM --params JSON [--commit]` executes the program in a scratch tab on the site's
origin (as `fetch` does: a same-origin text page, never the app's page). Without `--commit` it resolves
every binding, fetching fresh sources, and answers the requests it would send, with every `cookie`,
`from`, `step` and `sign` value shown only as its binding, and sends no write. With `--commit` it sends
them in order, and returns the last answer with credential-named fields (token, password, …) and any
value the program stores as a cookie or item hidden. A param the program does not take is refused
(exit 64): it was a constant when recorded, and ignoring it would do something other than asked. A
cookie or stored item the program needs that is gone means the site signed the person out: exit 3,
nothing sent, and no heal.

**Guards.** Each write keeps the status class and the top-level JSON keys (or the page title) its
response had at capture, and a form post the page it landed on (ids may differ: a sign-in sent back to
`/login` is turned away, though every answer was a 200). A run whose response breaks a guard stops there, exit 4, saying which step,
and the program is marked stale. A write is never retried automatically.

### 4. Heal (deopt)

A compiled program is a guess about a site's internals, and sites redeploy. When that guess breaks,
Umbra falls back to what still works, the browser, and learns the site again, like a JIT that
deoptimizes and recompiles.

- While a tab records, the daemon also keeps the Umbra commands the tab ran (open, snapshot, fill,
  click, wait…). `compile stop` saves them with the program as its `replay`, each typed value that
  became a param stored as that param. A typed value that is not a param (a password, say) means no
  replay is kept: the store never holds a typed value.
- A `--commit` run that fails **before any write was sent** (a token no longer on the page, a key no
  longer in its script, a source that 404s) replays those commands with the new params in a tab of its
  own, recording, and compiles the replay into the program again. The reply says `healed: true` and
  why. The next run is compiled again.
- A signed-out run never replays: the replay would do the errand as a guest and save that program over
  the signed-in one, and every run after the next sign-in would act as the guest.
- A run that sent a write and then failed never replays: replaying could submit twice. A dry run never
  replays; it rehearses (every binding that does not need an unsent write's answer is resolved) and says
  a `--commit` run would replay. When the replay fails too, the run reports both failures.

### 5. Store

`programs[-PROFILE].json`, mode 0600. It holds templates and bindings only: never a cookie value, a
token, a nonce, a signature, key bytes, or a value a caller passed. `umbra programs [SITE]` lists them;
`--forget` deletes them.

## Safety invariants

1. No cookie value ever leaves the page into Swift, the store, a reply, or a log (AGENTS.md rule 6).
2. Without `--commit`, a run sends no request other than GETs of binding sources.
3. The program file holds no secret values (checked by a test that greps it for every value the fixture
   issued).
4. A run never sends a write whose guard failed in an earlier step.
5. Capture data lives in daemon memory and dies with the tab or `compile stop`.
6. A run replays its recording only under `--commit` and only when it sent no write.

## This week's experiment

### Fixtures (`bench/compile/site.py`, 127.0.0.1 only)

A fixture shop whose server keeps a ledger of accepted writes and rejects (403) every write whose
protection is not satisfied. Every response is delayed 50 ms, as a real site would be, so the network
floor is meaningful. Each protection is one form on one page, done by its page's own JavaScript or HTML:

| # | Protection | The write is accepted only when |
|---|---|---|
| P1 | Per-form CSRF token in a hidden input | the token matches the one issued with that page load |
| P2 | Double-submit cookie | header `X-CSRF` equals the `csrf` cookie |
| P3 | GraphQL persisted query | `extensions.persistedQuery.sha256Hash` is the hash of a query the bundle knows; no query text sent |
| P4 | Request signature | `X-Sig` is HMAC-SHA256 (WebCrypto) of `ts\nMETHOD\npath\nbody` under a key embedded in `/static/app.js`, and `X-Ts` is within 60 s |
| P5 | Single-use nonce | `nonce` came from `GET /api/nonce` and was never used before |
| P6 | Multi-step wizard | step 2 carries the `wizard` token from step 1's response, step 3 the one from step 2's |

E1, the errand: a price-match claim, Dyson-shaped. Read the policy page, look up an order by number and
email (JSON), then a three-step claim wizard (P6) whose first step also needs a CSRF token (P1). The
ledger records the claim.

### Arms

- **browser**: the errand driven by Umbra commands as an agent does (open, snapshot, fill, click), from
  a script, no model.
- **compiled**: one `umbra run` of the program compiled from one browser run.
- **floor**: the errand's critical path of requests × 50 ms, plus measured loopback time.

### Decision

- **P-score**: protections whose write is accepted by the server when replayed by `run --commit` from a
  program compiled in a different browser session, with **zero** app pages loaded in the run (the
  fixture logs which paths are pages).
- **Idiot index**: E1 compiled wall time ÷ floor.

| Result | Decision |
|---|---|
| P-score ≥ 5/6 and idiot index ≤ 10 | Build it for real: deopt, auto-recompile, MCP tools per program |
| P-score 4/6 | Ship reads-plus-simple-writes only; report which protection blocks the rest |
| P-score ≤ 3/6 | The web can be driven, not compiled. Kill writes; keep routes |

Also reported: E1 browser arm wall time, and a modeled agent time (decisions × 3.5 s, the median from
`docs/evaluation/regression/RESULTS.md`).

### Honest limits, known before starting

- I write both the locks (fixtures) and the key (compiler). To keep that from turning into a rigged
  game, the fixtures are frozen before the compiler is written, and the compiler may not mention a
  fixture path, field name or header name. One exception, stated: `/__evolve` (a redeploy: P1's token
  renamed, P5's nonce endpoint moved) was added after the compiler, for healing, and before the heal
  code was written; it changes nothing until called.
- Real sites sign with custom JavaScript, not WebCrypto (X's transaction ID is one). That is outside
  this week; P4 is the WebCrypto case only.
- The fixture's sign-in and CSRF cookies persist (`Max-Age`). A site whose CSRF cookie is session-only
  needs its page loaded again to set a new one; the compiler does not yet know which response set a
  cookie (page scripts can't see `Set-Cookie`), so such a program fails its run and says which cookie
  is missing.
- Adoption is separate: this measures whether compiled writes work, not whether agents choose them.
  Task replay (`do`) was deleted because they didn't.

## Build plan

Implementation is done by a local model (Qwen 4 35B-A3B through pi) from briefs written by the
orchestrator, who writes each task's acceptance test first, reviews every diff, and runs the checks.
See `bench/compile/qwen/` for the harness and `docs/compile/LEDGER.md` for every attempt.

| Task | Deliverable | Acceptance check |
|---|---|---|
| T1 | `bench/compile/site.py`: P1–P6, E1, ledger, 50 ms delay, page-load log | `bench/compile/test_site.py`: each protection accepts the honest request and rejects a missing, stale or reused one |
| T2 | `compileProgram(capture)`: pure JS (no DOM) in a raw string `compileJS` in `Sources/CompileJS.swift` | `bench/compile/test_compiler.mjs` (node): golden captures → expected bindings, and no secret value in any program |
| T3 | Capture in `observeJS` + `compile start/stop` | `tests/test_compile.py`: capture of each fixture page has the write, its body and the crypto calls; no cookie value in any reply |
| T4 | Runtime `runProgram` + `run`, `programs` commands, store | `tests/test_compile.py`: P1–P6 dry-run sends no write; `--commit` lands in the ledger with zero page loads |
| T5 | `bench/compile/harness.py`: arms, floor, decision table | the decision table, from a clean profile |
