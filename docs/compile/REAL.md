# Compile on real websites

The night's results (RESULTS.md) were fixtures and blind-written local shops on 127.0.0.1. The owner then
authorized testing on real websites in throwaway profiles. This is what real sites found, what changed,
and how it is tested from now on.

The suite is `python3 bench/compile/real.py` (results in `docs/evaluation/compile/real.json`). It uses
practice sites built for automated testing, where test writes are welcome, in one throwaway profile
that is deleted afterwards. Each errand is recorded once through ordinary Umbra commands, compiled,
dry-run, then committed with new values twice in one daemon and once after a daemon restart. Every
committed run is checked on the site itself (its page or its API), never by trusting the run's answer.
Errands that need a session are also run signed out, and a run the site turns away (a wrong password)
must not exit 0. After each errand every cookie and localStorage value the site holds is compared (in
process, never printed) with the program and everything compile and run printed.

## What real sites found

First contact, before any change: of 15 errands tried on 10 sites, **3 worked end to end** (quotes'
login, httpbin's form, automationintesting's contact form; 2 more compiled but were not run). **Three
were silent wrongs** (exit 0, nothing done or the wrong thing done), the outcome the whole design exists
to prevent; a fourth (demoblaze's cart) appeared as soon as its sibling-host API was recorded. The rest
failed safely or were refused. Every silent wrong came from a site doing something ordinary that no
fixture of ours did: a second recording, `form.submit()`, a page-made UUID, a token kept by the page.

| # | Site | What happened | Kind |
|---|---|---|---|
| F10 | expandtesting notes | A second `compile start` on the same page recorded nothing: the capture script cached the message handler, and its install guard kept it from seeing the new one | silent wrong (with F11) |
| F11 | expandtesting notes | With the note's request lost, socket.io long-poll POSTs became the program: "compiled add-note: 2 writes; params: (none)", exit 0, no note | **silent wrong** |
| F15 | OrangeHRM | The login form is sent with `form.submit()`, which fires no submit event: the program became an analytics POST, exit 0 | **silent wrong** |
| F19 | demoblaze | The cart item id is a UUID the page makes without version bits; only v4 was recognized, so it became a constant and every run re-sent the recorded id: exit 0, nothing added | **silent wrong** |
| F13 | demoqa, notes | A sign-in's token is stored by the page (cookies, one URL-encoded; localStorage): a compiled sign-in sent the right requests and left the browser signed out | **silent wrong** |
| F21 | automationintesting | A recording begun on another site's page took that site as the program's origin: every run failed ("Load failed") | safe failure |
| F4 | ParaBank | Spring's registration form needs its page fetched first (session attributes); the compiler dropped that GET: HTTP 500 | safe failure |
| F5 | ParaBank, OrangeHRM | Provenance was checked against the page after its scripts ran (an input Vue renders, options built from an API), while a run fetches the page as served | safe failure |
| F8 | demoblaze | The API is on a sibling host (api.demoblaze.com): its writes were not recorded at all | refused |
| F9, F14 | notes, contact-list, demoqa | Tokens sent from localStorage, or as `Bearer <cookie>`, were not traced | refused |
| F17 | automationexercise, OrangeHRM | Cloudflare beacons and analytics were compiled as writes, and one broke a good program mid-way | stopped mid-way |
| F7 | demoblaze | A 10 s write still in flight at `compile stop`: "no write was recorded" | refused, misleading |
| F22 | demoqa | `run` printed the sign-in's answer whole: token, echoed password, and values the page keeps as cookies | leak to the caller |
| F23 | demoblaze | Signed out, a run "healed" (exit 0): it replayed the errand as a guest and saved that program over the signed-in one, so every run after signing in again would fill the guest's cart | **silent wrong, delayed** |
| F24 | httpbin | A param the program does not take (`quantity` when the recording held it constant) was ignored, exit 0 | silent wrong waiting to happen |
| F1, F2, F6 | httpbin, ParaBank | `\n` sent where browsers send `\r\n`; a checked box's value taken from the first input of its name; a select with an id but no name sent its label | minor |
| — | the-internet | A wrong password lands back on `/login` with HTTP 200: a run would report success | silent wrong waiting to happen |

## What changed (all general, none names a site)

- Capture: `form.submit()` is recorded; each `compile start` records the page again and posts through
  the current handler; requests to a sibling host of the same registrable domain are recorded with the
  credentials mode the page used; each page is recorded as the server sent it, read from the browser's
  cache (`only-if-cached`, never the network), so provenance is checked against what a run fetches;
  `compile stop` waits up to 15 s for writes in flight.
- New bindings: `storage KEY` (localStorage), and `prefix` on `cookie` and `storage` (`Bearer <token>`).
- Stores: what the page stores from an answer (a cookie, URL-encoded or not, or a localStorage item) is
  matched to the answer's JSON path inside the page (the value never leaves it), and a run stores it
  again after that step. Compiled sign-ins now leave the browser signed in.
- Compiler: a form keeps the page it was posted from; beacons and socket.io polls are left out; typed
  values that no request carries, with writes that take no param, fail the compile ("this would be a
  program of something else"); any UUID shape found in no answer is fresh per run; the program runs
  from the page the first write was sent from; text around a value that contains the value is not
  provenance; a checked box's value is the person's choice; a select is matched by id when it has no
  name; a form turned away (it landed back on its own page) and sent again is a try, not a step.
- Runner: a form that lands elsewhere than recorded fails the run (ids may differ); form line breaks
  are CRLF; per-step origin and credentials; credential-named fields, and any value the program stores as a
  cookie or item, are hidden in what `run` returns; a cookie or stored item the program needs that is
  gone means signed out: exit 3, nothing sent, and no heal; a param the program does not take is a
  usage error (64), not ignored.

Every compiler and runner change has a test in `bench/compile/test_compiler.mjs` or `test_run.mjs`
that fails without it. The five blind shops stay 25/25 and the fixture's P-score 6/6 after every change.

## Running it

```sh
make build
python3 bench/compile/real.py                 # every errand, ~30 min; writes docs/evaluation/compile/real.json
python3 bench/compile/real.py quotes notes    # some errands
```

It needs the network and nothing else: accounts are made fresh where a site allows it, otherwise its
published demo login is used (practice sites only, test names, `@example.com` addresses), and the profile (`real-<random>`), its WebKit store, support files,
downloads and agents folder are deleted at the end, also on failure. It never uses the default profile.
Exit 1 on any silent wrong, leak, or errand that did not end as expected.

Outcomes: **scored** (the effect is on the site), **refused** (compile said why; expected only for
saucedemo, whose writes are client-side), **safe failure** (non-zero exit, nothing sent that should
not have been), **silent wrong** (exit 0 and the site does not show the effect), **check failed** (the
site could not be read to judge), **setup failed** (the site was down or changed), **leak**.

The sites are third-party demo sites and change or go down (automationintesting answers 502 at times;
the harness retries reads). A setup failure is the site's, and is not counted against compile.

## Results

Last full run (`docs/evaluation/compile/real.json`, Dec 12 12:13, build cba2e7e):
**15 of 15 compilable errands scored, 45 of 45 committed runs scored** (two in one daemon, one after a
restart), saucedemo refused as expected, **0 silent wrong, 0 leaks**. Every wrong password exits 4;
every signed-out run exits 3 (a missing session) or 4 (a session the server ended), and none heals.
"Median run" is the committed run, wall clock from the CLI, the site's own requests only.

| Errand | What it proves | Runs scored | Median run | Turned away | Signed out | Secrets checked |
|---|---|---|---|---|---|---|
| quotes | Flask-WTF login: CSRF token in a hidden input, session cookie | 3/3 | 0.43 s | — | — | 0 |
| httpbin | plain form post: unicode, radio, checkbox, time, multi-line text; the echo is checked field by field | 3/3 | 0.30 s | — | — | 0 |
| parabank | Spring MVC registration: the form page must be fetched first (session attributes) | 3/3 | 0.19 s | — | — | 0 |
| parabank-account | a JSON API chain: customer id from the page script, the from-account from the accounts API, a select label for its value | 3/3 | 0.23 s | — | exit 4 | 0 |
| aitest | React SPA posting JSON; checked in the admin inbox | 3/3 | 0.52 s | — | — | 0 |
| orangehrm | Vue login sent with form.submit(); the CSRF token is in a component attribute of the page as served | 3/3 | 1.55 s | — | — | 2 |
| the-internet | login whose failure is a redirect back to the form with HTTP 200 (the landing guard) | 3/3 | 0.31 s | exit 4 | — | 2 |
| the-internet-retry | the same login, recorded with a wrong password first: the turned-away try must not be in the program | 3/3 | 0.33 s | exit 4 | — | 2 |
| demoblaze | API on a sibling host (api.demoblaze.com, CORS), a session token cookie in the JSON body, a page-made UUID | 3/3 | 0.64 s | — | exit 3 | 2 |
| contacts | REST API with Authorization: Bearer <token cookie> | 3/3 | 0.36 s | — | exit 4 | 1 |
| demoqa | bookstore API: Authorization: Bearer <token cookie>, the user id from another cookie | 3/3 | 0.97 s | — | exit 3 | 4 |
| demoqa-login | a sign-in whose page stores the answer's token in cookies (one URL-encoded): the run must leave the browser signed in | 3/3 | 1.75 s | — | — | 3 |
| notes | React app: x-auth-token from localStorage, socket.io traffic alongside | 3/3 | 0.40 s | — | exit 3 | 1 |
| notes-login | a sign-in whose page keeps the answer's token in localStorage: the run must leave the app signed in | 3/3 | 0.46 s | — | — | 1 |
| axshop | Django two-step signup: CSRF per form, selects by label, a checkbox, a radio, Cloudflare beacons alongside | 3/3 | 1.38 s | — | — | 1 |
| saucedemo | a shop that keeps its cart in the browser: nothing is sent, so there is nothing to compile | refused | — | — | — | — |

## Limits

- Practice sites, not the owner's. They are built to be automated, mostly without bot defences, rate
  limits or two-factor; a site that fingerprints, rotates request signatures in custom JavaScript, or
  answers a scripted request differently is untested here.
- Signed out is recognized when a cookie or stored item the program binds is gone (exit 3, no heal).
  When the session cookie is still there but the server has ended it, the run fails on the step's guard
  (exit 4, ParaBank's 500, contact-list's 401) and, if no write was sent, heals: the replay usually
  stops at the sign-in page, but a site that lets a guest do the same errand would be healed as a guest.
- demoblaze sends its password `btoa`-encoded: a transformed value, refused (F18). OrangeHRM's program
  still carries an analytics POST (`/events/push`): harmless, one more request.
- saucedemo keeps its cart in the page (no request is a write): refused, correctly.
- Each errand is one recording. An agent's recording, with its detours, was measured on fixtures
  (RESULTS.md), not here, apart from the wrong-password-first sign-in.
