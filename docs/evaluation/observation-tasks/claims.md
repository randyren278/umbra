# Claims corrected, with their evidence

| Was | Now | Evidence |
|---|---|---|
| Keep Signed In makes the session "never idle out" (`security.md`, `sessions.md`, `sites.md`) | It keeps an idle timeout from ending the session; it can't renew a session the site caps, and `umbra keep-signed-in` and the Accounts window show each site's state | The audit of 2026-12-10 found four of seven marked sites signed out for 3 to 6 weeks (Aeroplan since 10-28, WRDS 11-04, Wealthsimple 11-11, Strava 11-17) in the 43,637-line `keep-signed-in.log`, with 3,260 to 5,433 "signed out" lines per site. The mechanism is being rebuilt in another lane, so the text says only what the visits do. |
| "Prebuilt zips are Apple Silicon" (`security.md`) | Universal, arm64 and x86_64 | `Makefile` `release` target builds `ARCHS='arm64 x86_64'`; `docs/releasing.md`, `docs/install.md` and the README already said universal or Intel supported. |
| "Agent eval 14/14" (`ROADMAP.md` item 5) | Names the fixture, date and builds | `docs/evaluation/regression/RESULTS.md`: run 2026-10-13, Claude arms on 0eecdd3, Codex arms on 30c0835; the fixture is the project's own Northwind Ops site. The external MiniWoB++ score (83.8%, paired interval -0.3 to 9.9 points against Playwright) includes zero. |
| Speed figures read as end to end (`ROADMAP.md` item 3, README) | Stated as local pages over the daemon socket; CLI figures linked | [`latency.md`](latency.md): on 2026-12-10 a warm `snapshot` took 41 ms through the CLI against 2.7 ms over the socket. |

The speed and token charts and the generated figure text in `assets/` were not redrawn. `assets/doc_figures.json` carries the new wording, but its figure sources have drifted from the docs (regenerating now would drop the `docs/security.md` trigger and learned-route bullets), so the lead should sync the manifest before running `assets/doc_figures.py`.
