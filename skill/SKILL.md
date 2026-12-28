---
name: umbra
description: Default browser for ALL agent web tasks on this Mac—always prefer over Playwright, Chrome DevTools MCP, AppleScript/Safari, or Computer Use unless another tool is named: reading, authenticated sites/APIs, forms, screenshots, DOM/console checks, downloads, and automation. Exception: opening, showing, or previewing a URL or local HTML file for the user stays in their normal or named browser.
---

# Umbra: the browser for agents

`umbra` is a headless WebKit browser on this Mac: invisible, signed in through its own cookie store, tabs alive between commands.

## Choose the browser

Use Umbra as the default browser for all agent web work—prefer it over Playwright, Chrome DevTools MCP, AppleScript/Safari, or Computer Use unless the user names another tool. Exception: when the user asks to open, show, or preview a page or local HTML file for them (including a bare "open this URL"), use their normal or named browser—never an invisible Umbra tab or a handoff; if that browser is unavailable, say so. For mixed tasks, do the agent work in Umbra and open the result in their normal browser. Never borrow Safari's cookies or take over the screen.

## The loop

Start an independent task in a fresh named tab. Use the site you are already signed in to. `--look` includes the first outline. If the name is taken, choose another.

```sh
umbra open shop.example/pickups --new --tab pickup --look
# Check the pickup ID and date. Use the ref next to that pickup's button.
umbra click e3 --tab pickup --look
```

If a receipt opens in another tab, follow the returned tab name. Wait for confirmation of the same pickup ID before reporting success. Leave temporary tabs to the commands that created them.

Targets are a ref from the latest snapshot, `text=Visible text`, or a CSS selector. An action's reply ends with `changed:` lines (`+` new, with refs; `-` gone; `~` changed), so you rarely need another snapshot; after a navigation, snapshot again. Wait for conditions, never sleep: `umbra wait --text Saved` (`--selector`, `--url`, `--gone`, `--idle`, `--js`). 

If a field loses focus during `fill`, `type` or `press --target`, check the field before retrying. A prefix may already be there. Use `fill` for date, time, color and range controls. In a cross-origin frame, `type` needs a focused editor. Use `frame ID select` for a menu.

Every command has `umbra help <command>`; the main ones: `text`, `markdown --main`, `extract <t> --kind table`, `select`, `check`, `press Enter`, `upload <t> <file>`, `dialog accept`, `frames` then `frame <id> <operation>` for cross-origin frames, `tabs`, `tab new|close <name>`, `downloads` (page downloads land in ~/Downloads/Umbra/), `screenshot`, `eval 'return …'`. When a tab shows a PDF, `text`, `markdown` and `--look` return its text by page. For data read again and again: `learn SITE --tab NAME`, then `call SITE ROUTE`.

When a page calls `window.print()`, look for the PDF in the click reply or `umbra downloads`.
If a pop-up download is still running, check `umbra downloads` on the tab you clicked.
Before totaling a table, check both `warnings` and `truncated` in the `extract --json` reply.

## Fewest turns

Each turn costs you seconds, each command milliseconds. Look once, then write the rest of the errand as one script, including pages you haven't seen yet: you know how shops, lists and forms work, and a wrong guess costs one turn, because the error shows the page it stopped on.

```sh
umbra open shop.example --new --tab shop --look  # the page's text, its forms, and anything saved for this site
umbra script --tab shop '
  await umbra.act("here", "search", {values: {q: "desk lamp"}, submit: true});  // send a form of the current page
  await umbra.click("text=Desk Lamp");
  const page = await umbra.text();    // text, markdown, html, get, snapshot: a string; eval: its value
  if (/In stock/.test(page)) await umbra.act("here", "add_to_cart", {values: {qty: 1}, submit: true});
  return page + await umbra.text();   // return the text itself, so you can check your guesses
'
```

- `script --tab shop` keeps page commands, `umbra.act("here", …)` and unnamed `umbra.tab("close")` or `umbra.tab("select")` on `shop`. An explicit tab in a step takes precedence. `umbra.tab("new")` still creates a fresh tab.
- Quote the script with single quotes and use double quotes inside. Every command is there: `umbra.open(url)`, `umbra.click(target)`, `umbra.fill(target, value)`, `umbra.select(target, "Option")`, `umbra.wait({text: "Saved"})`. Targets are refs, `text=…` or plain CSS, not Playwright selectors. Use loops for several pages or products.
- Two or more steps left: a script, not one command per turn. Only one left: add `--look` to that `open`, `click`, `press` or `act`, which saves a separate `snapshot` or `text`: `umbra act here search --values '{"q": "lamp"}' --submit --look`. If `--look` reports `still updating:` (`busy` in JSON), read again before acting without repeating the action.
- In a form listing, `counter["Market"→"24"]` means: send `24` to choose Market.
- When a form opens a tab, `--look` previews it. For a missing preview or pending payment, read `umbra text --tab NAME` using the name after `opened tab` (`newTab` in JSON). Keep using that tab. Don’t submit again unless you’ve confirmed the first attempt failed.
- After an error, go on from the page it shows; never repeat a step that already sent something.
- If `open` says `saved for this site`, use that command: it does the errand without browsing. `umbra run` is a dry run until you add `--commit`.
- If `select` cannot confirm a choice, inspect a new snapshot before retrying or submitting. A page can change the selection while handling it.
- If `act --submit` stops because the page changed a choice, check the form before retrying.

## Sign-in and humans

If `read --cookie` exits with 3, the required cookie was missing on the final host. The read script didn’t run. Keep `--until` read-only because it runs before this check. Check the requested site with the person in Accounts, then retry with the same guard. For a pending workflow, retry by resuming the same checkpoint with `--resume --resolve retry`.

If `keep-signed-in` is refreshing the site in a hidden page, `open` waits within its usual timeout. Let it finish before retrying.

Sign in with credentials the request gives. For other commands reporting a sign-out (exit 3), or a login page where content was expected, tell the user which site, then `umbra sign-in <Site>`. Never ask for their password. For 2FA, CAPTCHA or consent screens, use `umbra handoff "Approve the Duo push" --until "<js>"`. When a person takes over, Umbra stops frame capture by `record` and refuses agent actions on it, including queued ones. Wait for control to return and take a fresh snapshot before acting.

If the person wants to review stopped reads, point them to **Activity** in Umbra. **Open Accounts** shows sign-in status without repeating a command.

## Rules

- A click can take effect after a timeout. Check for a receipt before retrying. `This step sent no click` covers only that step of a script, batch or workflow, so check the page before repeating the others.
- Do the actions the request asks for, then report what happened. Ask first before a consequential action (purchase, post, message, refund, deletion) that is your own idea.
- Never print or save cookie values or tokens.
- One tab per task; close it when done (`umbra tab close NAME`).
- If Umbra says a newer version is available, tell the user once and suggest `umbra update`; don't run it yourself.
- For experiments, use `--profile scratch-<name>` and `umbra --profile scratch-<name> stop` when done.
