# Muscle memory: the third run of a task

Task learning and recipe replay were removed from Umbra on 2026-12-11; this page and its data are kept as a historical record.

Task learning and replay are deprecated for the regular release. In the paired Northwind agent evaluation, both builds passed all 14 tasks and used a median of 11 tool calls on the third attempts. The notes below describe the experimental implementation. To reproduce it, set `UMBRA_EXPERIMENTAL_LEARNING=1` before starting a disposable named profile and use the same setting for its commands.

An agent shouldn't decide every step of a task it has already done. Umbra watches agents work, and a
task done successfully twice on the same site becomes a recipe that `do` replays. This measures what
the run after that costs, and whether it stays correct when the site is redesigned. Harness:
`bench/muscle_memory.py`; redesigns: `bench/drift.py`; tests: `tests/test_recipes.py`,
`tests/test_learning.py`, `tests/test_recipe_safety.py`.

## How Umbra learns

- **A run:** one agent's commands (its `--agent` and `--task`) in one tab, from its first command until the tab closes, the agent asks `do` for something new, or it starts another task in that tab. A run with nothing from its agent for 10 minutes is dropped, and so is the rest of it.
- **The same task:** the same `--task`, with numbers and quoted values set aside ("refund order 1017" and "refund order 1018" are one task); else the request of the agent's last `do` that Umbra hadn't learned; else the same steps on the same site.
- **Successful:** none of the run's commands failed, every action's target was captured, it used only commands a replay can repeat (no `upload`, `drag`, `hover`, `scroll`, `eval`, `back`, `reload`, `frame`…), every step that may change something can be checked at replay, and it stayed within 80 steps and 1,000-character values.
- **Learned:** when two successful runs have the same shape, Umbra can build a recipe. Values in the task's wording that changed between runs become variables. Each variable must appear in a step, such as an order number in a URL or a row label. A URL that changes outside those variables prevents learning. Other changing field values can become variables the caller supplies with `--vars`.
- **Trusted:** after its first clean replay; until then `do` also shows where the replay ended.
- **Sign-in and confirmations:** password fields become sign-in points where the replay can hand back. Umbra skips runs that used a recognized verification-code field, a URL that appears to contain credentials, or an action whose target it could not identify. It stores page confirmations as salted hashes.
- **Bounded:** the last three runs of at most 100 tasks, and at most 200 recipes, in owner-only files. `recipe learning off` (or `UMBRA_LEARN=off`) stops it, and `recipe forget` drops a recipe with the runs it came from.

## Method

- **Task:** Northwind Ops (`bench/site/server.py`): rename to Jordan Lee, Teal theme, save, refund order 1017. Signed in beforehand through the fixture's own sign-in route, as keep-signed-in leaves a site; Umbra never keeps passwords, so signing in isn't part of what it learns.
- **Learning:** the agent-shaped script does the task twice, labelled with the task, each run in a tab it closes. Umbra learns it after the second.
- **Redesigns:** a proxy rewrites the pages. L1 renames element ids; L2 also changes button labels (Save changes → Save, Refund order → Issue refund); L3 also renames the Teal swatch to Lagoon.
- **Grading:** from the fixture's own state after every run: the name, the theme and exactly order 1017 refunded. Any other order refunded counts as collateral.
- **Arms:**
  - `teach`: agent-shaped. An interactive snapshot before every decision, then the action. A deterministic script stands in for the model; **no model is called.**
  - `blind`: one `batch` of the CSS and text selectors the agent used, as a recording replays today.
  - `do`: `do "rename to Jordan Lee, teal theme, refund order 1017"`, once learned.
- **Caller decisions:** each command the caller chooses is one. A hand-back (a step the replay couldn't place) is answered by an oracle standing in for the model, and costs one more.
- **Tokens:** what the caller reads back (snapshots and replies), counted as characters / 4 because tiktoken wasn't installed. Use them as relative numbers.
- 10 timed runs per arm and level after 2 warm-ups, arms alternated, one throwaway profile, over the daemon socket. M1 Pro, 16 GB, macOS 27.0.1.

## Results

[`results.json`](results.json) (this build) and [`baseline.json`](baseline.json) (before: commit 5391ef6, when the task also signed in).

- **L0:** All three arms passed 10/10. Median time was 130 ms for `teach`, 48 ms for `blind`, and 82 ms for `do`. They used 7, 1, and 1 caller decisions and read 860, 152, and 33 tokens, respectively. `do` had no hand-backs.
- **L1:** `blind` passed 0/10 at 1,093 ms p50, down from 12,006 ms. `do` passed 10/10 at 78 ms p50.
- **L2:** `blind` passed 0/10 at 1,087 ms p50, down from 12,005 ms. `do` passed 10/10 at 79 ms p50.
- **L3:** `blind` passed 0/10 at 1,089 ms p50, down from 12,006 ms. `do` passed 10/10 at 77 ms p50.

At L1 through L3, `blind` and `do` used one median caller decision each, and `do` read 33 tokens at each level. `do` handed back once in total at L3, then learned the changed target.

No run changed anything it shouldn't have (0 collateral in every arm).

**What learning costs the agent while it works.** Umbra reads each action's target inside the action's own element lookup (no second lookup or snapshot), and notes what a same-page action changed a moment later, off the reply's path. On a 3,000-row page, a click took 46.8 and 45.9 ms with learning off and 50.3 and 47.9 ms with it on (`tests/test_learning_safety.py`, two alternating rounds of 25; before this, 44–46 ms off against 81–130 ms on).

**What checking costs a replay.** A replay now checks every step against the page it reaches, the field's value, the toggle's state, or the confirmation it showed when learned (compared as a salted hash), and marks each side effect on disk before it runs. Replays take 77–82 ms, up from about 50 ms.

**What the third run saves.** Decisions go from 7 to 1, and what the caller reads from 860 tokens to 33.

**End to end, model time included** (3.5 s per decision, the median from [the agent eval](../regression/RESULTS.md); not re-measured):

- A run by hand: 7 × 3.5 s + 0.13 s ≈ 24.6 s.
- `do` called by an agent: 1 × 3.5 s + 0.08 s ≈ 3.6 s, about **7x faster** (the agent's own turn is what's left, so the gain is about the number of decisions saved).
- `do` or `recipe check` started by a script or a schedule (`recipe monitor`), with no model at all: about 0.08 s, about **300x faster**.

**Before and after for a changed site.** A blind replay used to hang for its whole 12 s deadline and fail. Now it fails in about 1.1 s with the page's interactive snapshot, and a learned task repairs the change: by containing words and the only element of its role at L2, and by one hand-back at L3, which it then remembers.

## What learned tasks may do, and the two guards they keep

Learned tasks do whatever the task did. They change things, and can run on a schedule (`recipe monitor`), side effects included, without asking. What `do` will run is exact: the request must be the task's own words (looser wording, such as "undo refund order 1017", is no match), and its values must be the learned ones or set the task's variables; a recorded value is never filled in. Two guards stay, because they are about getting the result right, not about permission:

1. **An uncertain side effect is never repeated automatically.** A step that changes something (a click that saves, refunds, pays or sends; Enter in a form; a toggle or select) may run without its confirmation appearing, or its request may fail, time out or be cut off. Then the replay stops, says the effect is uncertain, and holds the recipe. The step is marked on disk before it runs, so Umbra stopping or being killed mid-step holds the recipe too. No later `do`, `check` or scheduled run repeats it until someone has checked the site and runs `do` with `--resolved done` (it happened: continue after it) or `--resolved again`. `tests/test_recipe_safety.py` checks this with a reworded confirmation and with a refund whose request outlives its deadline: exactly one refund either way.
2. **The check after each step.** Every step waits for the confirmation text and the page the learned runs saw, and checks that fields and toggles hold what was entered. It is what makes the looser ways of finding an element ("the only button on the page") safe, and what tells the first guard that an effect is uncertain.

**Signing in.** Umbra never keeps passwords. A run that typed into a password field is learned without it: that step becomes a sign-in point, and a replay that finds the sign-in form there hands back so the agent signs in as usual (sites stay signed in through cookies and keep-signed-in). `tests/test_recipe_safety.py` checks that neither the recipe file nor the learning file holds the password and that a replay never sends one.

**Scheduled side effects.** `tests/test_habits.py` has an agent refund orders 1010 and 1014, which Umbra learns as `refund-order` with the order as its variable, then schedules it with `recipe monitor refund-order --every 5 --vars '{"order":"1017"}'`. It has launchd start the job at once (`launchctl kickstart`) and checks the fixture refunded exactly order 1017 and nothing else. Each scheduled run is a full replay, so a schedule repeats the task's effect every time it runs.

## Cheaper steps

[`cheaper-steps.json`](cheaper-steps.json) and [`cheaper-steps-before.json`](cheaper-steps-before.json), from `bench/cheaper_steps.py`, 20 runs after 2 warm-ups.

- A windowless new-tab read (`open --nonvisual`, `text`) dropped from 94 ms to 19 ms, above the under-15 ms target.
- A default new-tab read dropped from 105 ms to 25 ms.
- `observe --since last` used 21 tokens at p50, down from 232 for full observations. Total tokens dropped 15× against a 4× target.
- The first CLI `umbra tabs` command with the daemon already running took 14 ms, up from 13 ms and under the 30 ms target.

- The new-tab gain comes from one spare windowless web view whose web process is already running; the next new tab takes it, and a fresh spare is made half a second later. A read in a tab that already exists takes 7.8 ms on the same page, so the spare still pays about 11 ms on its first use. Running Umbra's page library in the spare ahead of time didn't change that, and was taken out.
- The first-command number is what the CLI costs with a daemon running; `at-login on` keeps one running. With no daemon, the first command is a cold start (about 400–470 ms).
- The 19 ms new-tab read is accepted as is. `observe --since last` stays opt-in, so existing `observe` callers are unaffected.
- `batch` and `workflow` steps fail once the page has settled without their target: loaded, no fetch or XHR under way, and no DOM change for 1 s (3 s at most on a page that never settles). A target rendered a moment after a click, as by a 700 ms timer, is still found, as before fail-fast. An audit of the skill, docs, SDK READMEs, bench and tests found no step relying on a late element. The one example that waits (`docs/runtime/README.md`) uses a `before` condition, and that guide now says to use `before` or a step `timeout` for elements that arrive later.

## Habits

- `habits` keeps a local log of which page origins and paths the profile opened and when. Experimental learning profiles can also log which recipes they replayed.
- `habits --warm` opens each site usually used around the coming hour at its most used page, in windowless tabs. `--schedule on` runs that at 55 past every hour.
- `tests/test_habits.py` checks the log keeps `/app/orders/1017` but not its query or fragment, and that warming opens that page.
- Whether warming hits what you actually need next needs two weeks of real use to measure.

## Limits

- One machine, local pages with no network delay, and redesigns that are synthetic and mild.
- The model is simulated by scripts and an oracle; no agent was run. Real agents label tasks less consistently than the script, so how often two of their runs count as the same task is unmeasured.
- Hand-backs at L3 depend on recipe learning persisting between runs, as it does in normal use.
- The fixture's reset ends every session, so each run signs in again through the fixture's own route first, and waits until a new tab sees that sign-in (WebKit shares a fresh cookie across processes a moment later).
