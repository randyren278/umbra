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
