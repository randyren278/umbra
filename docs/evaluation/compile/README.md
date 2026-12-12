# Compile the web: decision run

2026-12-12T04:29:51, 27.2.1 on Mac17,13, Umbra 7a73c85, 1 timing repeats.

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
| p1 | True | True | 0 | 0.491 |  |
| p2 | True | True | 0 | 0.177 |  |
| p3 | True | True | 0 | 0.143 |  |
| p4 | True | True | 0 | 0.143 |  |
| p5 | True | True | 0 | 0.175 |  |
| p6 | True | True | 0 | 0.212 |  |
| e1 | True | True | 0 | 0.323 |  |

## Timing (E1)

| Arm | median wall (s) | / floor |
|---|---|---|
| browser | 1.08 | 4.20 |
| compiled | 0.34 | 1.31 |
| floor | 0.26 | 1 |
| agent_model_s (modeled) | 53.58 | 208.05 |

Browser arm issued 15 Umbra commands; 52 s of them are modeled model time.

## Healing

Same profile and programs, after the runs above: the site redeploys in place (`/__evolve?to=1`, renaming P1's hidden token and moving P5's nonce endpoint), and each program is run once with its RERUN values (it must heal: replay, recompile, `healed: true`), then run again compiled; the site is reverted with `/__evolve?to=0` either way.

| Errand | healed | heal wall (s) | heal scored | second wall (s) | second scored | second pages | error |
|---|---|---|---|---|---|---|---|
| p1 | True | 0.379 | True | 0.251 | True | 0 |  |
| p5 | True | 0.421 | True | 0.215 | True | 0 |  |

## A real model as the agent

Not run here: a summary of `agent_arm.json` and `agent_arm_learn.json`, written by `bench/compile/agent_arm.py`, in which a real model session drives the fixture shop through Umbra (browse = commands, compiled = one program call, learn = browse and a program compiled from it). Medians per run.

| Arm | runs | ok | median wall (s) | model (s) | turns | Umbra calls | tokens in+cache | tokens out | learned → scored | compiled steps |
|---|---|---|---|---|---|---|---|---|---|---|
| browse | 3 | 3/3 | 10.0 | 8.3 | 15.0 | 30.0 | 35709.0 | 1271.0 | - → - | - |
| compiled | 3 | 3/3 | 3.3 | 2.6 | 4.0 | 3.0 | 5012.0 | 464.0 | - → - | - |
| learn | 3 | 3/3 | 10.1 | 8.3 | 17.0 | 32.0 | 42653.0 | 1374.0 | 3 → 3 | GET /api/orders → GET /claim → POST /api/claim/start → POST /api/claim/details → POST /api/claim/submit |

## Decision

P-score 6/6, idiot index 1.31 (limit 10).

**Decision: Build it for real: deopt, auto-recompile, MCP tools per program.**

## Honest limits (from SPEC.md)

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
