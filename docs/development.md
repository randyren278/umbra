# Testing

```sh
make test       # builds if needed, then runs every suite against the build, never the installed app
```

`tests/run.sh` runs smoke checks and the full regression suite against local servers on `127.0.0.1` with throwaway profiles. Core suites include:

<!-- umbra-figure: docs-development-facts-d51d21b83f -->
<picture>
  <source media="(max-width: 600px)" srcset="../assets/docs/docs-development-facts-d51d21b83f-1-mobile-34dbe6f0fc.svg">
  <img src="../assets/docs/docs-development-facts-d51d21b83f-1-d1181cb583.svg" width="100%" alt="Testing. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

- `test_umbra.py`: 99 tests of the one-shot commands and every exit code.

</details>
<!-- /umbra-figure -->
<!-- umbra-figure: docs-development-facts-6c1bb41886 -->
<picture>
  <source media="(max-width: 600px)" srcset="../assets/docs/docs-development-facts-6c1bb41886-1-mobile-f94c32c40a.svg">
  <img src="../assets/docs/docs-development-facts-6c1bb41886-1-46b6345802.svg" width="100%" alt="Testing. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

- `test_daemon.py`: 135 tests of the daemon's lifecycle, the session commands, and one-shots served through a daemon.

</details>
<!-- /umbra-figure -->
<!-- umbra-figure: docs-development-facts-4875a04c38 -->
<picture>
  <source media="(max-width: 600px)" srcset="../assets/docs/docs-development-facts-4875a04c38-1-mobile-94f092dfeb.svg">
  <img src="../assets/docs/docs-development-facts-4875a04c38-1-1df5a8e03d.svg" width="100%" alt="Testing. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

- `mcp_conformance.py`: 32 tests of the MCP server's protocol, tools and errors.

</details>
<!-- /umbra-figure -->

An invisibility guard runs after every daemon command in the suite. It fails the test if any Umbra window is visible on screen or the daemon has become the frontmost app.

The suite never takes your focus, so you can keep working while it runs. It sets `UMBRA_UNSEEN=1` for every Umbra it starts. The sign-in and handoff windows then open transparent and click-through, Umbra never comes forward or shows a Dock icon, and the tests still read and press those windows. `UMBRA_TEST_GUI=1 make test` shows them for real instead, as CI does. In that mode the windows take focus, and the tests also check the Dock icon and that each window is opaque on screen.

`UMBRA_SHARD=i/N tests/run.sh` runs share `i` (from 0) of `N`: every Nth test of `test_umbra` and `test_daemon`, and whole smaller suites dealt out by their time on a CI runner. CI runs four shares on four runners at once. `python3 tests/test_daemon.py --durations 20` lists a suite's slowest tests.

[`bench/`](../bench/README.md) adds the proving-ground app behind the [agent eval](evaluation/README.md) and the [benchmarks](evaluation/latency/README.md).


## Development

```sh
make build     # build/Umbra.app (BUILD=dir builds elsewhere), signed as com.randyren.umbra (see below)
make dev       # the same unoptimized in build-dev/, in seconds: UMBRA=build-dev/Umbra.app/Contents/MacOS/umbra python3 tests/test_x.py
scripts/lane.sh NAME [COMMIT]   # a worktree for parallel work, checked to be at COMMIT, on branch lane/NAME
make icon      # rebuild the app icon and brand assets (assets/build.py)
make release   # universal build-release/Umbra.app, zipped as dist/Umbra-<version>.zip with its .sha256
make help      # list targets and overrides
python3 assets/charts.py   # redraw the eval, speed, memory and sign-in pictures from docs/evaluation data
python3 assets/doc_figures.py   # redraw Penumbra diagrams, charts and benchmark panels
python3 assets/validate.py      # verify artwork, source data and text equivalents
python3 assets/verify_doc_figures.py  # check text bounds in real WebKit, using a disposable profile
```

The loop, WebKit, handoff and profile diagrams are hand-drawn SVGs in the same style; edit them directly.

[AGENTS.md](../AGENTS.md) explains the architecture and the safety rules for working on Umbra, including never touching the default profile. [CHANGELOG.md](../CHANGELOG.md) has release notes, and [releasing.md](releasing.md) how to publish one.

## Checks

`make check` is the static gate. Run it before the tests; CI runs it before the test shards. It takes about 10 s here and prints each step's time:

1. One `swiftc -dump-ast -warnings-as-errors` pass over `Sources/`. A warning fails it, and the AST it writes to `build/check/ast.txt` feeds the next two steps. `make build` uses `-warnings-as-errors` too.
2. `scripts/lint.py` runs Umbra's own rules: `unguarded-remove`, `cold-cookie-read`, `swallowed-result`, `runtime-bypass`, `bare-return-in-run`, `page-world`, `cookie-value`, `lookup-literal` and `background-hop`. Each rule comes from a real bug or an AGENTS.md rule. `scripts/lint.py` gives the reason for each one.
3. `scripts/deps.py` lets each file use only the files `scripts/deps.txt` allows. The back-edges at its end are allowed for now.
4. A swift-format ratchet on force unwraps, `try!` and `T!` (`.swift-format`, `scripts/format-baseline.txt`). It counts these per file and never reformats anything.
5. A typecheck of `sdk/swift/Umbra.swift` and a parse of `sdk/typescript/umbra.ts`. `node --check` passes any ES module `.ts`, so the check strips the types instead.
6. `scripts/pycheck.py`: every Python file in `tests/`, `sdk/python`, `bench/` and `scripts/` compiles, no import goes unused and no test method shadows another.
7. `zsh -n` on the zsh scripts and `sh -n install.sh`.

A finding prints as `file:line: rule: why`. If a line must keep it, end the line with `// lint:allow RULE WHY`; a site kept for good goes in `ALLOW` in `scripts/lint.py`. Findings that predate a rule live in `scripts/lint-baseline.txt`, keyed by file, rule and the line's text, so moving a line doesn't break it. A new finding fails, and so does an entry that no longer occurs, so the baseline and the dependency map only shrink. After fixing one, run `make check` and then:

```sh
python3 scripts/lint.py --ast build/check/ast.txt --update-baseline
python3 scripts/lint.py --format --update-baseline           # a swift-format count fell
python3 scripts/deps.py build/check/ast.txt scripts/deps.txt --update   # an edge went away
python3 tests/test_lint.py                                   # the rules' own tests
```

## Editing documentation figures

Presentation tables and quantitative callouts are generated from `assets/doc_figures.json`. Edit their text/data there, then run `python3 assets/doc_figures.py`. The README benchmark panels read the retained measurement JSON directly. Generated diagrams and charts use the shared Penumbra palette in `assets/doc_style.py` and adapt to light and dark mode. Regenerating docs artwork leaves the compiled app icon alone. Each figure has a narrow-screen layout, SVG accessibility labels, and an expandable Markdown equivalent with copyable values and clickable source links. Commands and configuration blocks remain ordinary code.

Use `python3 assets/doc_figures.py --import` when introducing new Markdown tables or quantitative callouts. Content-hashed SVG names refresh image caches; regeneration removes only stale files from the generator-owned `assets/docs/` directory. The validator rejects stale artwork, missing text equivalents, and unconverted presentation tables.

<!-- umbra-figure: docs-development-facts-c51de2a654 -->
<picture>
  <source media="(max-width: 600px)" srcset="../assets/docs/docs-development-facts-c51de2a654-1-mobile-5335e4af0d.svg">
  <img src="../assets/docs/docs-development-facts-c51de2a654-1-5dfa13cda4.svg" width="100%" alt="Editing documentation figures. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

The latest recorded final-build run covered **418 tests across 22 suites**, with **one expected skip and 17 smoke checks**. See the [complete release receipt](evaluation/runtime/verification/full-v7/README.md).

</details>
<!-- /umbra-figure -->
