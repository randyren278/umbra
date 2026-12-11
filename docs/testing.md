# Test tiers

Every tier uses throwaway profiles and `127.0.0.1` servers; none touches the installed app or the
default cookie store.

| Command | What runs | Time |
| --- | --- | --- |
| `python3 tests/test_units.py` | the Swift property tier, no app build | about 12 s |
| `python3 tests/test_golden.py` | `umbra schema`, every help page and MCP `tools/list` against `tests/golden/` | 2 s |
| `tests/run.sh --fast` | the two above, test_gate, test_models, test_lint, smoke.sh, mcp_conformance, test_surface, test_routes, test_records, test_database, test_forms and test_sdk against `make dev`, in three parallel lanes | about 60 s |
| `tests/run.sh --only test_routes smoke` | just the named suites (smoke for smoke.sh) against `make build` | |
| `tests/run.sh` (`make test`) | everything against `make build` | about 25 min |

`--fast` leaves out the suites that measure speed (condition_wait, transport_pressure, speed, the
benchmarks), because an unoptimized build would skew them. Run the full tier before a change lands.

## The unit tier

`tests/unit/main.swift` is compiled with `Sources/*.swift` except `main.swift`, unoptimized, by
`tests/test_units.py`. `main.swift`'s `registry = …` lines are copied into a generated
`loadRegistry()`, so the tier always parses the commands the app has. Each property is one
function over inputs from a seeded SplitMix generator; a failure prints the property and its first
counterexample. `SEED=n` picks other inputs; `python3 tests/test_units.py --print [PROPERTY ...]`
compiles, runs once and prints the report.

test_units.py runs the binary twice: seed 1, then seed 2 with `SWIFT_DETERMINISTIC_HASHING=1`. Both
print a digest of outputs that must not depend on dictionary order, and the two must match. The
inferShape property also rebuilds its rows in shuffled key order within one process, which is what
caught the 64-field cap keeping a different set per daemon.

To test a private function, make it internal (no other change). The SQL property opens the
`records-unit-<random>.sqlite` database of its own profile and refuses to run under any other.

The credential property compares act's `credential()`, learn's `secret()` and learn-forms' OTP
pattern on a shared list of names. Where they differ, the difference is listed with its reason; a
new difference fails until it is listed or fixed. Two listed ones are gaps, not intent: the OTP
pattern's `[^a-z]` is case-blind, so a camelCase `otpCode` field doesn't stop learn-forms (act still
refuses to fill it), and `secret()` knows `pass` only as a whole word, so a `?passcode=` value is learned.

## Golden files

`tests/golden/` holds what agents see: `schema.json`, `help.txt` (`umbra help` and every command's
help) and `mcp-tools.json`, for a fresh profile with no sites, routes or experiments. A change to
any of them fails test_golden.py with a unified diff. When the change is intended:

```sh
UMBRA_UPDATE_GOLDEN=1 python3 tests/test_golden.py
git diff tests/golden      # review it like code: Claude and Codex read exactly this
```

## Command coverage

test_surface.py's `CoverageTests` fails when a command in `umbra schema` is named by no test (as
a quoted string in a suite, or `$umbra NAME` in smoke.sh). Test a new command, or add it to
`UNTESTED` with the reason.

## Shard weights

Every run writes each whole suite's seconds to `tests/.times` (not committed; a share or a `-k`
run is not recorded). The `weights` in `tests/run.sh` are those seconds from a full local run:
refresh them from `.times` after a full run when a suite's time moves a lot. A `--fast` run
records its own, slower times, so take weights from a full run.

## Mutation testing

`tests/mutate.py` checks whether a file's tests notice a change to it: one textual mutant at a time
(`==`/`!=`, `<`/`<=`, `>`/`>=`, `&&`/`||`, `true`/`false`, a dropped prefix `!`, a deleted
one-line guard), `make dev`, the test command, then the file is restored. It takes a build and a
test run per mutant, so run it by hand, not in CI, and on a copy of the repo if you want to keep
working meanwhile:

```sh
python3 tests/mutate.py Sources/Records.swift --list
python3 tests/mutate.py Sources/Records.swift --test 'python3 tests/test_units.py && python3 tests/test_records.py'
```

It prints each survivor as `file:line: mutation`. A survivor is a behavior no test pins: add a
property or a case for it, or accept it as equivalent.

First run, Records.swift against the unit tier and test_records (22 min): 46 mutants, 6 did not
compile, 32 of 40 killed (80%). The unit tier then gained properties for five of the eight
survivors (the 64-field cap, untyped nulls, when a learned shape still fits); `--lines` confirmed
them killed. The other three are equivalent: a `<=` in a comparator over unique keys (lines 63 and
71) and `fits()` answering true when there are no rows, which `answerRows` then checks again.
