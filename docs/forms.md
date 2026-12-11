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
- The page URL is kept as a template, as `learn` does for routes: path segments that look like IDs become `{param}`s (`/orders/{order_id}/refund`). Its query is dropped (an `?email=` or `?q=` there is page data), so `act` loads the path; `--params` can still add query values.
- Each field keeps its name (or id), label, type, whether it is required, its options (select, radio, and checkboxes sharing a name), and `maxlength` and `pattern` when set. A label is the `<label>`'s own words, without the text of a control inside it. Hidden inputs are not fields: the page keeps its own CSRF tokens and they are sent as it sent them.
- Options are part of a form's shape and are stored: every option's value and label of a select, radio or checkbox group, whatever the page put there (a saved card's "Visa ending 4242", a list of your courses).
- What a field holds is never saved, nor a form that asks for a password, a one-time code (`autocomplete=one-time-code`, or names such as otp, 2fa or verification code) or a file, nor a log-out form.
- A form is its page template, the path it submits to (IDs as `{param}`s), its method, its submit button's label and its field names. Two forms that differ in any of these are two actions, even when their fields share names (a Rename form and a type-the-name-to-delete form). Forms on one page that match in all of them, such as one per row of a cart, are one action.
- An action also keeps the form's id and name, to find it again. Learning again updates the action with the same id or the same shape; a form seen for the first time gets a new name.
- Actions live in `~/Library/Application Support/Umbra/forms[-PROFILE].json` (mode 0600); `forms SITE --forget` deletes a site's.

## Acting

- `act SITE ACTION` loads the action's page in a tab (`act-SITE` unless `--tab` names another; created if new) with the browser's session. `--params` fills the page's `{param}`s, all required; a signed-out wall exits 3 as `open` does.
- It finds the form by id, then by name, then by shape (the result's `found` says which), and in every case only a form with the same method, the same action path and all of the learned fields. Found by shape, a form that is another learned action's is never taken. A page that renamed the form still works; a form that is gone exits 4 (open the page and `learn-forms` again), and so do two or more forms that match (per-row forms): which one is ambiguous, and act won't guess. A form that now asks for a password, a code or a file is refused (exit 4).
- It finds the form again right before each field and before pressing, and addresses the control inside that form by name (and value, for a radio or checkbox), so a page that adds or removes elements while it types can't move a command onto another control.
- `--values` is a JSON object of field name → value: text for a text field or textarea; an option's value or label for a select (a list for a multi-select) or a radio; `true` or `false` for a checkbox; a list of values for checkboxes sharing a name. Each goes in with the same native, trusted input as `fill`, `select`, `check` and `uncheck`, so framework-controlled fields (React and others) see it.
- A name the form doesn't have exits 64 and lists its fields. A credential-like name exits 64 too, and you type that value yourself with `fill`: a name whose letters contain token, secret, passw, csrf, xsrf, sessid, sessionid, apikey, credential, signature, nonce, jwt or verifier (`password_hint`, `api_key`), or that has the word pass, passcode, otp, pin, session, sid, auth, ticket, sig, mfa or totp (words split at punctuation, digits and camelCase: `user_pin`, `userPin`). `code`, `state` and `key` alone fill, since in a form they are a postal code, a province or a coupon.
- Without `--submit` act never presses anything, and while it fills, the tab refuses every navigation: a page that sends the form itself when a field changes (`onchange="this.form.submit()"`, a redirect included) is stopped, and the reply lists it under `blocked` and says so. A page that changes its address without loading (`history.pushState`) is reported as `moved`. Two things can't be stopped, so a preview of such a form may change something: a page's own script that saves through `fetch` or XHR when a field changes (autosave), and a form that submits into an iframe (`target` naming a frame).
- The preview reply has each field's value read back, validation messages (`invalid`: a required field left empty), messages the page shows, and the label of the button `--submit` would press.
- With `--submit` it fills the same way (a page's own submit while filling is still stopped), then presses only the learned button: the submit control in that form whose label equals the learned one, ignoring case. If none has it, it exits 4 saying the button changed. A form learned without a button is submitted with Enter in a text field, and only if it still has no submit button. It waits for the page that follows or for the page to settle. The reply has the resulting `url` and `title`, `navigated`, what `changed` on a page that stayed, and visible `messages` (alerts, status regions, `.error`, `.flash` and the like). A form the browser refused to send for its own validation exits 4 with the messages.

## MCP

`learn-forms`, `forms` and `act` are tools like any other command. `act` carries `destructiveHint: true`, so a client that confirms destructive tools asks before it runs.
