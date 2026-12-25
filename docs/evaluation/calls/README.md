# Model calls per errand, before and after

A real agent (headless Claude Code, `claude-sonnet-5-6`, allowed to run only `umbra`) did 14 one-off
errands on a shop served from 127.0.0.1, five times with each build: 140 runs, shuffled, three at a time.
Before is v0.8.1 plus #213 (237cf80) and the skill it shipped; after adds `script`, `--look`, `act here`,
the saved-for-this-site lines of `open`, and the skill text that teaches them.

| Mean over errands of each errand's median | Before | After | Cut (95% interval) |
|---|---|---|---|
| Model calls | 8.6 | 4.6 | 47% (36–54%) |
| Wall time | 13.9 s | 8.8 s | 37% (25–49%) |
| Input tokens | 72K | 40K | 45% (35–53%) |
| Cost | $0.045 | $0.036 | 19% (13–25%) |
| Right (ledger and answer) | 70/70 | 70/70 | |

On the four errands written after the first scored run had been read (`FRESH`), calls fell 44% (24–56%).

What to know before quoting this:

- The first scored run (10 errands) cut calls 36% and time 30%. Reading it led to two changes, so its errands
  are no longer unseen: `eval` now answers a bare expression, and the skill says targets aren't Playwright
  selectors. It also showed that the shop's settings form never saved, which failed that errand in both arms.
- The `stars` errand is a tie; the grader was changed after the run to require an answer that says so.
- One model, one small fast shop with labelled forms. Real pages are longer and slower.
- The interval resamples errands and runs; the errands were written by the author of the change.

`python3 bench/calls/run.py --before APP SKILL --out docs/evaluation/calls/results.json` runs it again.
