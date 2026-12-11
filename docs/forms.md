# Learned forms

Changing something on a site by hand takes an agent about seven decisions: open, snapshot, a fill for each field, click, check what happened. `learn-forms` saves a page's forms as named actions of a site, and `act` then does all of that in one call.

```sh
umbra open canvas.ubc.ca/profile/settings --tab canvas
umbra learn-forms canvas --tab canvas       # prints each action: SITE ACTION  METHOD page  fields
umbra forms canvas
umbra act canvas update_profile --values '{"name": "Jordan Lee"}'            # fill and preview
umbra act canvas update_profile --values '{"name": "Jordan Lee"}' --submit   # fill and submit
```

## Learning

- Only the visible `<form>`s on the tab's current page are learned, each with at least one field. A page without forms saves nothing and is not an error, so `learn-forms` can run on every page an agent visits.
- An action is named after the form's `aria-label`, else the nearest heading (inside the form, or the last one before it), else its submit button's label, else its action path. The name is snake_case, at most 31 characters, numbers dropped (`Refund order 1017` becomes `refund_order`), and unique per site (`_2`, `_3`).
- The page URL is kept as a template, as `learn` does for routes: path segments that look like IDs become `{param}`s (`/orders/{order_id}/refund`), and query values with credential-like names are dropped.
- Each field keeps its name (or id), label, type, whether it is required, its options (select, radio, and checkboxes sharing a name), and `maxlength` and `pattern` when set. Hidden inputs are not fields: the page keeps its own CSRF tokens and they are sent as it sent them.
- What a field holds is never saved, nor a form that asks for a password, a one-time code (`autocomplete=one-time-code`, or names such as otp, 2fa or verification code) or a file, nor a log-out form.
- How to find the form again: its id, its name, its index among the page's forms, and its field names. Learning again updates the same actions.
- Actions live in `~/Library/Application Support/Umbra/forms[-PROFILE].json` (mode 0600); `forms SITE --forget` deletes a site's.

## Acting

- `act SITE ACTION` loads the action's page in a tab (`act-SITE` unless `--tab` names another; created if new) with the browser's session. `--params` fills the page's `{param}`s, all required; a signed-out wall exits 3 as `open` does.
- It finds the form by id, then by name, then by the form holding most of its learned fields (a page that renamed the form still works; the result's `found` says which). A form that is gone exits 4: open the page and `learn-forms` again. A form that now asks for a password, a code or a file is refused (exit 4).
- `--values` is a JSON object of field name → value: text for a text field or textarea; an option's value or label for a select (a list for a multi-select) or a radio; `true` or `false` for a checkbox; a list of values for checkboxes sharing a name. Each goes in with the same native, trusted input as `fill`, `select`, `check` and `uncheck`, so framework-controlled fields (React and others) see it.
- A name the form doesn't have exits 64 and lists its fields. A name that looks like a credential or a one-time value (password, token, session, otp and the other names `learn` drops) exits 64 too: type those yourself with `fill`.
- Without `--submit` nothing is sent. The reply is a preview: each field's value read back, validation messages (`invalid`: a required field left empty), messages the page shows, and the label of the button `--submit` would press.
- With `--submit` it presses that button natively (or Enter in a text field, for a form without one) and waits for the page that follows or for the page to settle. The reply has the resulting `url` and `title`, `navigated`, what `changed` on a page that stayed, and visible `messages` (alerts, status regions, `.error`, `.flash` and the like). A form the browser refused to send for its own validation exits 4 with the messages.

## MCP

`learn-forms`, `forms` and `act` are tools like any other command. `act` carries `destructiveHint: true`, so a client that confirms destructive tools asks before it runs.
