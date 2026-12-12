# Sign-in and handoff

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="../assets/penumbra-sign-in-mobile.svg">
    <img src="../assets/penumbra-sign-in.svg" width="100%" alt="Accounts uses filled moons for signed in and open moons for signed out. Signed-out rows show Sign In. Add Account is above the list and Sign Out is in the More menu.">
  </picture>
</p>

Umbra never types your passwords. You sign in once, in a window:

```sh
umbra sign-in                                    # every site in sites.json (or open Umbra.app)
umbra sign-in Canvas                             # one site; returns once you're signed in
umbra sign-in https://canvas.example.edu/login   # any site, as a one-off page
umbra sign-in https://github.com/login --save GitHub   # add it to your sites
```

Use the key button (**Passwords & Passkeys**) in a sign-in or handoff window to open Apple's Passwords app. Unlock Passwords, copy your username or password, return to Umbra, select the matching field, and press Command-V. On macOS 14, find saved passwords in System Settings instead; the helper's settings button opens AutoFill provider preferences. This is a manual handoff; Umbra does not read the Passwords database or automatically fill credentials.

Local passkeys require Umbra to be signed with Apple's approved browser entitlement. The usual local build does not have it. A build with the entitlement offers **Allow Passkeys** through Apple's permission API; after granting access, use the website's own passkey button. **AutoFill Settings** opens macOS's credential settings. Safari sessions remain separate. See [the integration limits and verification](evaluation/credentials/README.md).

The window lists your sites and whether each is signed in, without loading any of them. For a site Umbra can check (a cookie or probe in `sites.json`), it shows only the login page: a site you're signed in to is never loaded, and the page closes the moment the sign-in lands. A site with neither is asked by its login page, loaded where you don't see it: if the site moves it on into itself, you're signed in and nothing opens; if not, the page opens and closes once the site lets you in (or click Done). An added account's first sign-in ends with Done, which is when Umbra learns its cookie. Umbra is a way to sign in, not a browser for you: a site you're signed in to can't become another place to scroll Instagram. While the window is open, Umbra has a Dock icon; Quit closes the window, and agents keep working throughout. Each row shows the site's own logo, and its status is checked again every time the window is shown. A row's **…** menu has **Keep Signed In**, **Check Again** and **Sign Out…**; the command line has `umbra sign-out Canvas` too, for a sign-in the site has dropped. **Add Account** accepts a site's address, a login link, or a bare name (a site your agents use by that name, else name.com), and suggests sites your agents use that aren't accounts yet, those whose sign-in stopped an agent first. For an address, Umbra loads the home page where you don't see it, keeping none of its cookies, and opens the sign-in page it links to if that page loads, or else the home page. When an agent is stopped at an unlisted site's sign-in, Home offers **Sign In** for it. Sign in and click **Done** so Umbra can learn the sign-in cookie. The account then appears with the others.

Choose **Remove Account…** in a saved account’s **…** menu and confirm to remove its entry from the sites file and stop its scheduled visits. Your current sign-in and website data stay in Umbra.

<!-- umbra-figure: docs-sessions-facts-db61963c60 -->
<picture>
  <source media="(max-width: 600px)" srcset="../assets/docs/docs-sessions-facts-db61963c60-1-mobile-c652abe6f1.svg">
  <img src="../assets/docs/docs-sessions-facts-db61963c60-1-7b5f118721.svg" width="100%" alt="Sign-in and handoff. Exact values and source links in the expandable text below.">
</picture>

<details>
<summary>Read the text, values and source links</summary>

When a page you open lands on the sign-in wall of a site listed in [`sites.json`](sites.md), `open`, `reload`, `back` and `forward` exit 3 (`signed out of Canvas: run umbra sign-in Canvas`), with `site` and `loginURL` in the JSON error and the MCP structured content, instead of reporting a normal page. A wall is a visible password field, or a redirect to the site's login page, where the site's cookie or probe says you're signed out (opening the site's own login page, or staying on it, is never a failure: the result carries `signInWall: true`, `site` and `loginURL` so you can sign in there with credentials you were given); the cookie or probe has the last word, so a signed-in site's settings page with a password field is fine. A site with neither is failed only on a page that is a sign-in step (its login page, or an address like `/sso` or `/auth`) and shows a password field. Pages of sites that aren't listed are never failed, but a visible password field adds `signInWall: true` to the result. `umbra open URL --sign-in` (MCP: `sign-in: true`) is the way back for agents and scheduled jobs: it shows the site's sign-in window, waits for the person (up to `--timeout`, default 60 seconds, so pass more for a person who isn't watching), then opens the URL again and answers for that.

List your regular sites in [`sites.json`](sites.md) with a cookie or probe that proves you're signed in. Mark `keepSession` on the ones whose sign-in rests on session cookies, such as university single sign-on, so the sign-in survives between runs. A site that still signs you out when you leave it alone for a while, as Canvas does, needs more: choose **Keep Signed In** from its **…** menu in the window, and Umbra visits it every 10 minutes so an idle timeout does not end the session, though a cap the site sets still can (see [keepSignedIn](sites.md#keepsignedin)).

</details>
<!-- /umbra-figure -->

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="../assets/penumbra-human-handoff-mobile.svg">
    <img src="../assets/penumbra-human-handoff.svg" width="100%" alt="You sign in through a visible window, an agent uses that profile off screen, and handoff briefly reveals the agent's tab when a person must complete a step before it hides again.">
  </picture>
</p>

Mid-task, an agent may hit something only you can do: a two-factor prompt, a CAPTCHA or a consent screen. `handoff` shows you that tab in a window with a message, and returns when you close it or when a condition holds:

```sh
umbra handoff "Approve the Duo push" --until "location.pathname.startsWith('/app')"
```

The window hides again afterward, and the tab carries on where you left it. If the condition already holds, no window appears at all.

Visible sign-in and handoff windows have native Back, Forward, Reload/Stop and a current-site label. Command-R reloads, Command-[ and Command-] navigate history, Command-+ and Command-minus zoom, and Command-0 restores actual size. Trackpad history gestures and pinch zoom are enabled while the window is visible. A loading bar shows progress; failed navigations offer a reload message. A blank login challenge can be reloaded, or restarted from the account list with Sites → Sign In.

JavaScript alerts, confirmations and prompts appear as native sheets while you control the page; file inputs open the macOS file chooser. Closing or timing out the handoff cancels an open sheet.

On high-refresh displays, visible windows request the display's rendering cadence when the system WebKit exposes that capability. This uses a guarded private WebKit feature and falls back to the system default when unavailable. Handoff restores the tab's previous rendering preference, zoom and viewport when it ends. The same web view and form state survive. Authentication popups keep their opener and can send their result back to the login page. Popups opened during a handoff are visible too, and hide when the parent handoff ends.


## Profiles

A profile is a separate browser identity: its own cookie store, daemon, socket and download folder. The default profile is your main one. Choose another with `--profile NAME` or `UMBRA_PROFILE=NAME`:

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="../assets/penumbra-profile-lanes-mobile.svg">
    <img src="../assets/penumbra-profile-lanes.svg" width="100%" alt="Example research and work profiles form separate lanes: each agent has its own daemon and tabs, cookie store, and downloads, so parallel work does not disturb the other profile.">
  </picture>
</p>

```sh
umbra --profile research open https://news.example.com/
UMBRA_PROFILE=research umbra snapshot --interactive
```

Give agents and experiments their own profiles, signed in only to the sites they need, so they can't disturb the store your scheduled jobs use. The same goes for agents working in parallel. The current tab and the cookies belong to the profile, so two agents on one profile change things under each other. Give each its own profile, or at least its own `--tab`. Cookies on `127.0.0.1` are shared across ports, so local test servers don't keep agents apart either. Each profile's files live in `~/Library/WebKit/com.randyren.umbra/WebsiteDataStore/`, `~/Library/Application Support/Umbra/` and `~/Downloads/Umbra/<profile>/`; [docs/how-it-works.md](how-it-works.md#profiles) shows how to find and delete one.

## Keeping sessions alive

Sites end sessions for different reasons, so `keepSignedIn` does not do one thing for every site. Each run of `umbra keep-signed-in` (the launch agent's every 10 minutes, or you) picks an action per site. Umbra chooses it from what it has seen of that site, or you set `keepAlive` in the [sites file](sites.md).

| Strategy | What a run does | Chosen for |
|---|---|---|
| `ping` | A request to the site, as before. The first choice for every site. While signed in, a scheduled run skips a site visited within a third of its learned idle limit (between 10 and 60 minutes). | Sites that end idle sessions |
| `render` | Loads the site's own page in a view that is never shown, so its JavaScript refreshes the session. It waits until the page's requests are done and never ends the page mid-refresh, writes the cookies to disk at once, and holds a per-site lock so a check, a refresh and the window's re-check never run at the same time. | A site that signed out despite pings, and refreshes through its page (a rotating refresh token) |
| `sso` | When a session has just ended, loads the login URL with no credentials and follows its redirects. If it lands signed in (the identity provider's session is alive), the lapse is over and nothing is reported. | Sites behind single sign-on |
| `remind` | When two sessions ended at the same age and `render` never moved a cookie's expiry, Umbra can't extend it. It notifies you a quarter of that age (at most a day) before the next one ends. | Fixed-lifetime sessions |

When a session ends, a run first tries to get it back (the page, then the login URL). If that works, the strategy that worked is used from then on. If not, the site is signed out: a `ping` site moves to `render`, and a `render` site whose sessions end at a fixed age moves to `remind`.

**What it remembers.** Per site, in `sessions-<profile>.json` (owner-only, in `~/Library/Application Support/Umbra/`): when the session was first seen signed in, the last confirmed time, the last request the site answered (a run with no network, or no answer, is not contact), each sign-out with the gap since the last contact and the age of the session, and the chosen strategy. From that:

- The **idle limit** is above the longest gap a session survived and at most the shortest gap that ended one (`idleLimit: {over, upTo}` in `--json`). Contradicting gaps mean something else ended those sessions, and no limit is shown.
- The **lifetime** is the age at which two sessions in a row ended, within 35% of each other.

No cookie value is ever stored. `umbra keep-signed-in --json` returns, per site, `strategy`, `state`, `signedInAt`, `lastContact`, `lastSignedIn`, `signedOutAt`, `lapses`, `notified`, `interval` and the learned `idleLimit` and `lifetime` when there are any. A run that finds a site signed out exits 3, and still prints the same rows under `error.sites`.

**Notices.** When a site goes from signed in to signed out, Umbra posts one macOS notification from Umbra.app (it asks for permission the first time) naming the site and `umbra sign-in <Site>`. It posts once per lapse; signing in again clears it. A `remind` site also gets one notice before a session ends. Each notice is also a line in `notifications-<profile>.log` (owner-only; tab separated: time, kind, site, text). Setting `UMBRA_NOTIFY=log` writes the line and posts nothing, which is what the tests do. The Accounts window shows when a site signed out in the tooltip of its status. A scheduled run checks a signed-out site once an hour, not every 10 minutes; running the command yourself always checks.
