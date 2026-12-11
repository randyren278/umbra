# Exploring a site

`learn` saves the JSON reads of the one page a tab is on. `explore` does it for the whole site: from that page it loads the site's own links one at a time and learns each one, so a single visit gives the routes behind every page it can reach.

```sh
umbra open canvas.ubc.ca --tab canvas       # signed in
umbra explore canvas --tab canvas           # explored 12 pages of canvas: 31 routes (9 new)
umbra explore canvas --tab canvas --filter /courses/ --pages 40
umbra routes canvas
umbra call canvas courses_assignments --params '{"course_id": 456}'
```

- It runs `learn SITE` on the tab's page, then visits the links it finds breadth first in a scratch tab of its own, which it closes at the end. The tab you are on is never navigated. On each page it waits for the network to go quiet (at most 5 seconds), then learns. A page with no JSON reads is fine. It also learns each page's forms (`learn-forms`), and each new route is read once to learn its records' shape, as `learn` does.
- Pages that share a URL pattern are visited once: `/courses/1` and `/courses/2` are both `/courses/{course_id}`, by the same rule `learn` uses for route parameters. The query is not part of the pattern, so `/search?q=a` and `/search?page=2` count once as well.
- `--pages` caps the pages visited, counting the first (default 20, at most 100). `--filter` follows only links whose URL contains it. The request has 600 seconds by default (`--timeout`); with 60 seconds left it starts no new page, and a page still being learned at the deadline is left so the request answers with what it learned. A page that takes over 30 seconds to load gets an `error` and the walk moves on. `cancel` stops it between pages. Routes are saved page by page, so nothing learned is lost when it stops early.
- It goes at a person's pace: at least half a second between page loads.

## Safe on a signed-in session

`explore` uses your real sessions, and a plain link can act: log out, delete, pay, vote. So it only loads link addresses (GET, never a click, never a form), and it skips:

| reason | links |
| --- | --- |
| `action` | a path or query word starting with logout, signout, delete, remove, destroy, unsubscribe, cancel, revoke, deactivate, disable, disconnect, approve, reject, decline, accept, pay, checkout, purchase, buy, confirm, archive, leave, reset, transfer, send, submit, publish, vote, flag, withdraw, dismiss, restore, uninstall, trash, spam, activate, upgrade, duplicate, endsession and the like (also when split, as `log-out`), or the word close, drop, join, hide, block, mute, follow, like, star, pin, watch, subscribe, enroll, install, undo, ban, mark, toggle, favorite or report; also any link whose query carries an anti-forgery token (a name containing token, nonce, csrf, xsrf, sesskey and the like, as WordPress's `_wpnonce` and Moodle's `sesskey`), since a GET that needs one changes state |
| `sign-in` | login, signin, signup, register, oauth, saml, sso and authorize pages |
| `file` | `.pdf`, `.zip`, `.docx`, `.xlsx`, `.csv`, `.ics`, `.dmg`, `.mp4`, images and other files, and links with a `download` attribute |
| `off-site` | another host (or port) |
| `not-http` | `mailto:`, `javascript:`, `tel:` and the like |
| `same-page` | the page itself, or an anchor in it (`#top`) |
| `duplicate` | a URL whose pattern was already visited or queued |
| `filter` | outside `--filter` |
| `redirect-…` | a navigation the server or page started on its own (a redirect, a meta refresh, a script) to an address skipped for that reason, such as `redirect-action` or `redirect-off-site`; it is refused before it is requested, and the page that asked for it is not counted as visited |

Redirects and refreshes to a sign-in page, on the site or on another host, are let through: that is how a sign-in wall is seen.

A link that looks like a page but answers with a file (`Content-Disposition: attachment`) still downloads to `~/Downloads/Umbra`, as it would in `open`; its entry in `pages` has `download: true`.

If a page lands on a sign-in wall (a redirect to a page with a password field or to a shared sign-in host such as accounts.google.com, or a site in `sites.json` whose check says you are signed out), it stops and exits 3, with what it learned so far in the JSON error. Sign in again (`umbra sign-in SITE`), then explore again: routes already learned stay, and only new ones count as new.

## Result

```json
{"site": "canvas", "routes": 31, "new": 9, "stopped": "pages", "unvisited": 14,
 "pages": [{"url": "https://canvas.ubc.ca/courses/123", "pattern": "https://canvas.ubc.ca/courses/{course_id}",
            "status": 200, "routes": ["courses_assignments", "courses_modules"]}],
 "skipped": {"action": 3, "duplicate": 27, "file": 5, "off-site": 12}}
```

`stopped` is `done` (no links left), `pages` (the cap), `time` (the deadline was near) or `signed out` (in the exit-3 error). `unvisited` counts queued pages left. A page that failed to load, or whose links could not be read, has `error`; one that redirected to a sign-in page on another host that is not a wall has `offSite` and is not learned.
