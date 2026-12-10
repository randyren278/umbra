# Observation tasks

Can an agent find and act on the target using only what Umbra returns? Twelve localhost pages, each a UI shape that real agents met: the MiniWoB failure families (email-inbox delete and star, click-menu, daily-calendar, text-editor, drag) and common app shapes (icon-only toolbar, listener-only button, virtualized list, shadow-DOM widget, same-origin iframe form, cookie-consent overlay). The page, not the solver, reports success to the fixture server. A task also fails if a wrong control is activated first.

The solver is a script, not a model. It may read `snapshot` text and the printed reply of each action, and may run any umbra command, but it never uses `eval` or a CSS selector. When the reply to an action does not show the page, it takes one `snapshot`, as an agent would. It gives up after 40 calls. The `oracle` run drives the same pages with CSS selectors and proves each page can be solved at all.

Run it on any build:

```sh
make build
UMBRA=build/Umbra.app/Contents/MacOS/umbra python3 bench/observe_tasks.py --label base
UMBRA=build/Umbra.app/Contents/MacOS/umbra python3 bench/observe_tasks.py --label base --text-fallback
UMBRA=build/Umbra.app/Contents/MacOS/umbra python3 bench/observe_tasks.py --label base --oracle
```

Each run writes `results-LABEL.json` here and rebuilds the table below from every `results-*.json` in the folder, so a second label sits beside the first for before and after. Runs use a throwaway profile and 127.0.0.1 only. `--text-fallback` lets the solver target visible text (`text=...`) when a control has no ref. Calls, KB and ms are the whole task: every umbra process the solver started, with its spawn and daemon round trip. Latency is one run on a shared machine, so read it as a rough size. [`latency.md`](latency.md) measures the CLI against the socket.

<!-- results -->
| Task | Shape | base-textfallback result | calls | KB | ms | base result | calls | KB | ms | integrated result | calls | KB | ms | base-oracle result | calls | KB | ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| email-inbox-delete | icon controls in a row | FAIL | 2 | 0.3 | 82 | FAIL | 2 | 0.3 | 63 | PASS | 3 | 0.5 | 121 | PASS | 2 | 0.1 | 214 |
| email-inbox-star | icon controls in a row | FAIL | 2 | 0.3 | 41 | FAIL | 2 | 0.3 | 46 | PASS | 3 | 0.5 | 110 | PASS | 2 | 0.1 | 150 |
| click-menu | hover menu | FAIL | 4 | 0.3 | 111 | FAIL | 4 | 0.3 | 79 | PASS | 4 | 0.3 | 538 | PASS | 4 | 0.1 | 722 |
| daily-calendar | listener-only cells | FAIL | 2 | 0.3 | 64 | FAIL | 2 | 0.3 | 45 | PASS | 3 | 1.3 | 109 | PASS | 2 | 0.1 | 77 |
| text-editor | icon toolbar + selection | FAIL | 4 | 0.3 | 100 | FAIL | 4 | 0.3 | 101 | PASS | 5 | 0.5 | 236 | PASS | 4 | 0.2 | 190 |
| drag | mouse drag between plain elements | PASS | 3 | 0.2 | 65 | FAIL | 2 | 0.1 | 44 | PASS | 3 | 0.2 | 108 | PASS | 2 | 0.1 | 100 |
| icon-toolbar | icon-only buttons | FAIL | 2 | 0.2 | 43 | FAIL | 2 | 0.2 | 43 | PASS | 3 | 0.3 | 112 | PASS | 2 | 0.1 | 86 |
| listener-only | clickable without pointer cursor | FAIL | 3 | 0.2 | 10129 | FAIL | 2 | 0.2 | 57 | PASS | 3 | 0.3 | 100 | PASS | 2 | 0.1 | 62 |
| virtual-list | virtualized list | PASS | 35 | 12.3 | 2054 | PASS | 35 | 12.3 | 2001 | PASS | 35 | 21.3 | 1662 | PASS | 3 | 0.1 | 413 |
| shadow-dom | open shadow root | PASS | 3 | 0.2 | 153 | PASS | 3 | 0.2 | 116 | PASS | 3 | 0.2 | 110 | PASS | 2 | 0.1 | 54 |
| iframe-form | same-origin iframe | PASS | 4 | 0.3 | 150 | PASS | 4 | 0.3 | 162 | PASS | 4 | 0.3 | 186 | PASS | 2 | 0.1 | 65 |
| cookie-consent | overlay over the page | PASS | 5 | 0.4 | 207 | PASS | 5 | 0.4 | 128 | PASS | 5 | 0.5 | 177 | PASS | 3 | 0.1 | 65 |

**base-textfallback**: 5/12 passed; build `umbra 0.5.2`, 2026-12-10, macOS-27.0.1-arm64-arm-64bit-Mach-O.
- email-inbox-delete: no control matching /trash|delete|remove|bin/ in row 'Mady': 2 controls, 2 without a name
- email-inbox-star: no control matching /star|important|favou?rite/ in row 'Alex': 2 controls, 2 without a name
- click-menu: nothing matching /Phones/ with a ref in the observation
- daily-calendar: nothing matching /"?17"?\s*(\[|$)/ with a ref in the observation
- text-editor: nothing matching /bold/ with a ref in the observation
- icon-toolbar: nothing matching /download/ with a ref in the observation
- listener-only: the page never reported success

**base**: 4/12 passed; build `umbra 0.5.2`, 2026-12-10, macOS-27.0.1-arm64-arm-64bit-Mach-O.
- email-inbox-delete: no control matching /trash|delete|remove|bin/ in row 'Mady': 2 controls, 2 without a name
- email-inbox-star: no control matching /star|important|favou?rite/ in row 'Alex': 2 controls, 2 without a name
- click-menu: nothing matching /Phones/ with a ref in the observation
- daily-calendar: nothing matching /"?17"?\s*(\[|$)/ with a ref in the observation
- text-editor: nothing matching /bold/ with a ref in the observation
- drag: nothing matching /Red cube/ with a ref in the observation
- icon-toolbar: nothing matching /download/ with a ref in the observation
- listener-only: nothing matching /Save draft/ with a ref in the observation

**integrated**: 12/12 passed; build `umbra 0.5.2`, 2026-12-10, macOS-27.0.1-arm64-arm-64bit-Mach-O.


**base-oracle**: 12/12 passed; build `umbra 0.5.2`, 2026-12-10, macOS-27.0.1-arm64-arm-64bit-Mach-O.

