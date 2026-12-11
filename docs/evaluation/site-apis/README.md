# Site APIs: does a learned, synced site save an agent work?

Run 2026-12-10 on a MacBook Pro (M1 Pro), from the working tree after `e5e8831` with `explore`, records, learned forms, `sync`/`query` and row triggers. Harness: `bench/site_apis/harness.py`; fixture: `bench/site_apis/campus.py`. Per-run numbers: [summary.json](summary.json), made by `harness.py summary` from each run's result file.

## Question

Can a fresh agent answer a question whose data spans several pages without loading those pages again, when Umbra has already explored and synced the site?

## Setup

- **Site:** Campus, a local fixture on 127.0.0.1. A dashboard lists four courses from `/api/v1/courses`. Each course page lists its assignments from `/api/v1/courses/{id}/assignments`. The pages also link to grades and log-out.
- **Request:** "Which assignments on my Campus course site are due within the next 7 days, counting today? List course name, assignment and due date for each." Four of the seven assignments qualify.
- **Conditions:**
  - **browse:** a throwaway profile that has only signed in.
  - **synced:** the same, then `explore campus` from the dashboard, `sync campus`, and `sync campus courses_assignments --each "select id as course_id from campus_courses"`. This took about 3.6 s.
- **Clients:** a fresh `claude -p` (Claude Code) with only the Umbra MCP server and no built-in tools, so it could not load a skill, and a fresh `codex exec --ephemeral` with the Umbra MCP server, run the way `bench/eval/eval.py` runs Codex. Codex read its installed Umbra skill, an older copy without this change's commands. So what either client knew of `explore`, `tables` and `query` came from the build's MCP instructions and tool descriptions; this branch's skill text was not tested. Each client's environment pinned the throwaway profile.
- **Grading:** every qualifying assignment named in the answer. It does not check that the others are left out; by hand, Codex's answers left them out and Claude Code's named them only as outside the window. Calls are Umbra tool calls; Codex's own shell commands and Claude Code's tool search are left out.

## Results

| Client | Condition | Umbra calls | Page loads | Seconds | Correct |
|---|---|---|---|---|---|
| Claude Code | browse | 12, 11 | 5, 5 | 19.7, 19.7 | 2 of 2 |
| Claude Code | synced | 5, 5 | 0, 0 | 12.8, 12.4 | 2 of 2 |
| Codex | browse | 12, 12 | 5, 5 | 28.3, 29.5 | 2 of 2 |
| Codex | synced | 7, 11 | 1, 5 | 40.5, 25.3 | 2 of 2 |

- **Claude Code** used the learned route tools: `campus_courses` once, then `campus_courses_assignments` once per course. It loaded no pages, made fewer than half the calls and took about two-thirds of the time.
- **Codex** was inconsistent. In one run it read `tables`, synced again, queried and answered in 7 calls, but took 40.5 s, longer than browsing. In the other it never looked at the store and browsed every course page.

## Recheck after review fixes

The synced cells ran again on the build after the independent review's fixes (forms, explore, records and triggers). Claude Code: 5 and 5 Umbra calls, no page loads, 12.5 s and 12.3 s. Codex: one run browsed all five pages (11 calls, 26.6 s); the other read `tables`, synced, queried and still opened two pages (9 calls, 36.2 s). All four answers were correct. The pattern above holds.

## What the runs changed

Earlier runs on the same fixture found two gaps, fixed before the runs above:

- `tables` named each view's site (`campus`) but not its address. An agent asked about `127.0.0.1:63709` could not tell the view was that site, so it browsed. Each table now shows its host and how long ago it synced.
- `query` answers did not say where their rows came from. Codex queried, then opened every page to check. Each answer now ends with the views it read, their host and their sync age.

The first Codex runs also showed that `codex exec` with its default approval policy refuses tools not marked read-only. `query`, `changes` and `tables` are now marked read-only, so they work there; `open` does not.

## Limits

- Two runs per cell on one local fixture. These show the mechanism works for both clients, not how often an agent chooses it.
- The synced condition paid its exploring and syncing up front, as a scheduled sync or trigger would. Neither condition counts that.
- Neither client asked for the database directly. Claude Code preferred the learned route tools, which bet 1 provides, over `query`, which bet 2 provides.
- No real site was used.
