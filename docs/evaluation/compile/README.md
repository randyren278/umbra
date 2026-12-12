# Compile the web: decision run

2026-12-12T00:50:04, 27.2.1 on Mac17,13, Umbra 95f28c9, 7 timing repeats.

## Method

One throwaway profile (Lane), the fixture shop answering every request 50 ms late.
- Each errand P1-P6 and E1 recorded once (`compile start`, its scripted browser commands
  in tab w, `compile stop`), then `umbra stop`: a fresh daemon keeps only the programs.
- P-score: after a key rotation, each program replayed with `run --commit` and the RERUN
  values; it scores when the ledger is exactly the RERUN entry and the site log shows no
  navigation (except /robots.txt) to any page.
- Timing (E1 only): browser = the scripted commands, compiled = one `run --commit`,
  alternating, after one warm-up each. Floor = the compiled program's critical path
  (5 requests) x 50 ms plus one measured loopback GET minus its delay;
  not timed as a whole. Idiot index = compiled median / floor.
- agent_model_s is a model, not a measurement: browser command count x 3.5 s, the
  opus-skill arm of docs/evaluation/regression/RESULTS.md (28 s median wall, 8 median calls).

## Compiles and P-score

| Errand | compiled | scored | exit | wall (s) | error |
|---|---|---|---|---|---|
| p1 | True | True | 0 | 0.42 |  |
| p2 | True | True | 0 | 0.183 |  |
| p3 | True | True | 0 | 0.131 |  |
| p4 | True | True | 0 | 0.182 |  |
| p5 | True | True | 0 | 0.224 |  |
| p6 | True | True | 0 | 0.265 |  |
| e1 | True | True | 0 | 0.32 |  |

## Timing (E1)

| Arm | median wall (s) | / floor |
|---|---|---|
| browser | 1.08 | 4.18 |
| compiled | 0.33 | 1.28 |
| floor | 0.26 | 1 |
| agent_model_s (modeled) | 53.58 | 207.49 |

Browser arm issued 15 Umbra commands; 52 s of them are modeled model time.

## Decision

P-score 6/6, idiot index 1.28 (limit 10).

**Decision: Build it for real: deopt, auto-recompile, MCP tools per program.**

## Honest limits (from SPEC.md)

- I write both the locks (fixtures) and the key (compiler). To keep that from turning into a rigged
  game, the fixtures are frozen before the compiler is written, and the compiler may not mention a
  fixture path, field name or header name.
- Real sites sign with custom JavaScript, not WebCrypto (X's transaction ID is one). That is outside
  this week; P4 is the WebCrypto case only.
- The fixture's sign-in and CSRF cookies persist (`Max-Age`). A site whose CSRF cookie is session-only
  needs its page loaded again to set a new one; the compiler does not yet know which response set a
  cookie (page scripts can't see `Set-Cookie`), so such a program fails its run and says which cookie
  is missing.
- Adoption is separate: this measures whether compiled writes work, not whether agents choose them.
  Task replay (`do`) was deleted because they didn't.
