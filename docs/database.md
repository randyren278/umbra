# The web as a local database

Once a site's routes are learned (see [routes](routes.md)), `sync` stores their rows in a local SQLite database with the browser's signed-in session, and `query` answers from it with SQL: no tab, no page load, one call for a question that spans many pages.

```sh
umbra sync canvas                                      # every route that needs no params
umbra sync canvas courses_assignments --each "select id as course_id from canvas_courses"
umbra tables                                           # the views, their columns, row counts, last sync
umbra query "select c.name, a.name, a.due_at from canvas_courses_assignments a
             join canvas_courses c on c.id = a.course_id
             where a.due_at between date('now') and date('now', '+7 days') order by a.due_at"
umbra changes canvas --since 2d                        # what was added, changed or removed
```

## sync

- `sync SITE` calls every route of the site that needs no params and lists the others as skipped with the params they need. `sync SITE ROUTE` calls one route; `--params` gives path params and query values as for `call`. With `sync SITE`, each route gets only the `--params` keys it takes (its `{param}`s and learned query names), so a route that needs none is never stored again under another route's params.
- `--each SQL` runs a read-only query (as `query` does) and calls ROUTE once per result row, with that row's columns as params (merged over `--params`). At most 200 calls; there are at least 0.2 s between calls.
- The rows of an answer are found with the route's record shape (where its list is and which field is its key), read again for each call. A route without one gets a shape inferred from its first answer, saved in the routes file; a site that moved its rows (a list now wrapped in `{"data": […]}`) gets a new one, but only if it shares a field with the old. An answer without the rows (an error object, or one object where a list was learned) is never stored, so no row is marked removed: the call is listed under errors as `the answer has no rows; skipped`.
- Rows are kept per (site, route, params, key). params is the canonical JSON of the params of that call, so the answer for course 456 never removes course 123's rows. An integer given as `"123"` and `123` is the same. Rows of one answer that share a key value are each keyed `VALUE#` and a digest of their content, so none is lost.
- Each call compares its answer with what is stored for the same params: new keys are added, keys whose content differs are changed, stored keys the answer no longer has are removed (kept with a removed time, not deleted). The reply counts added, changed, removed and unchanged per route.
- Signed out (exit 3) stops the sync and reports what was synced before it; stored rows are kept. Another failure on one call (HTTP error, not JSON, no rows where the shape says) is listed under errors and the rest go on; if every call failed, the sync exits with the first failure's code.
- `sync` runs in the daemon (so MCP has it too), within its request timeout (300 s by default, `--timeout`), and stops between calls when cancelled.

## query, tables and changes

- Each synced route is a view named `SITE_ROUTE` (`-` in a site becomes `_`; a name starting with `sqlite_`, which SQLite keeps for itself, gets a leading `_`; a sync whose view another site and route already hold, as site `a-b` route `c` and site `a` route `b_c` would, is refused with exit 64) with `_key`, `_updated` (when the row last changed), one column per param and one column per JSON field (`json_extract`, so an object or array field is JSON text that `json_extract` reads further). Only present rows are in a view. The raw tables are `records` (site, route, params, key, row, hash, first_seen, updated, removed), `changes` (time, site, route, params, key, kind, row) `synced` (view, site, route, time) and `meta` (the database's random `id`).
- `query SQL` runs one statement on a separate read-only connection with an authorizer that allows only reading: writes (including inside a `WITH`), `ATTACH`, `DETACH`, transactions and pragmas other than schema reads (`table_info`, `table_xinfo`, `table_list`, `index_list`, `index_info`) are refused, as is more than one statement. SQL errors exit 64 with SQLite's message; a query running past its timeout exits 2. It replies `columns`, `rows` (objects), `count` and `truncated` (more than `--limit`, 200 by default); its text is tab-separated with a header line, where NULL is `\N` and a backslash, tab, newline or carriage return in a value is `\\`, `\t`, `\n` or `\r`. An answer over 16 MB (one value, or all cells together) is refused (exit 64).
- `tables` lists each view with its columns, row count and last sync time.
- `changes [SITE[/ROUTE]]` lists changes newest first, each with its row (for removed, the row it had). `--since` takes an ISO time or date, or a duration back from now (`90s`, `30m`, `1h`, `2d`, `1w`; default `1d`); `--limit` defaults to 200. Times are UTC ISO 8601.

## Storage

The database is `~/Library/Application Support/Umbra/records[-PROFILE].sqlite` (mode 0600, as are its `-wal` and `-shm` files). It holds the JSON the site answered, never cookies. It uses WAL and a busy timeout, so a process without the daemon (the triggers launch agent) can store rows while the daemon reads and writes. Deleting the file forgets every synced row; the next `sync` starts over, and a trigger sees the new database's id and doesn't fire rows it had already seen.
