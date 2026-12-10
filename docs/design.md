# Design: Penumbra

Umbra is a browser nobody sees. Its look is the shadow it casts: a dark disc, the web's flow lines bending around it in braille dots, and one amber line for the agent at work. This page is the reference for the app, the icon, the docs and anything new.

## Principles

- **Color is state.** Everything is graphite, ink or bone. Color appears only to say something: green signed in, amber working, orange needs you.
- **Amber is rare.** It marks live agent motion and the refs an agent acts on. If amber is everywhere, it means nothing.
- **Dense, quiet rows.** 13 pt text, hairline separators, no cards inside cards. Data in monospace.
- **One loud thing per screen.** The braille field is the only decoration. Everything around it stays still.
- **Light and dark are equals.** Every color is a pair. The disc stays near-black in both, so the shadow is always a shadow.
- **Glass for controls only.** No Liquid Glass or blur behind content.

## Color

Pairs are light / dark. In code they are `tone(light, dark)` (`Sources/SignIn.swift`).

- **Ground:** `#f4f4f7` light, `#0d0d10` dark. Web pages and docs; the app uses the system window background.
- **Surface:** `#ffffff` light, white at 4% dark. Cards and lists.
- **Ink / Bone:** `#141318` light, `#ebe9f3` dark. Primary text, the disc's lit rim in dark.
- **Mute:** `#686677` light, `#8e8b9e` dark. Secondary text.
- **Well:** `#f0eff5` light, `#2c2c31` dark. Code and recipe step boxes.
- **Disc:** `#121116` light, `#050507` dark. The eclipse.
- **Flow:** `#6258b8` light, `#9a92d6` dark. Braille field, bars.
- **Path (amber):** `#d9700f` light, `#ff9f43` dark. Live agent motion, refs, the icon's bead.
- **Ref text:** `#b0560a` light, `#ff9f43` dark. Amber used as text on light backgrounds.
- **Signed in:** `#1f9d5c` light, `#57d18a` dark. Status only.

## Type

- **App:** SF Pro (system) for text, SF Mono for data: domains, refs, paths, timings, steps. No bundled fonts.
- **Web and docs:** Geist and Geist Mono, the closest open match.
- **Scale in the app:** 30 pt semibold for a page headline, 24 for section titles, 13 for rows and body, 11–12 for labels and status. Uppercase labels get letter-spacing.

## Status

Moon phases, everywhere a sign-in or run has a state:

- ● Signed in, trusted, done
- ◐ Checking, learning, running
- ○ Signed out, idle
- ! Couldn't check, failed: needs the person

## The braille field

The Accounts hero, the welcome window and the README header use the same braille field. The app draws it in `Sources/Home.swift`, and `assets/build.py` exports a still frame for GitHub.

- 7 × 13 pt cells, each a 2 × 4 braille grid of 1.5 pt dots.
- Streamlines of potential flow past a disc (ψ = v(1 − R²/r²)), tilted about −0.5 rad, 11 pt apart.
- Four brightness levels, Bayer 4 × 4 dithered, with a travelling pulse along the lines.
- A lit rim that shimmers slowly, and one amber bead on it.
- An amber trail along one streamline, only while agents work.
- A calm zone (dots dimmed) under any text placed over the field.
- 24–30 fps, paused when hidden and under Reduce Motion. About 3% of one core.

## The icon: Diamond ring

A moon almost covering the sun, a thin crescent of light, an amber bead at the last bright point (`assets/build.py`).

- Graphite plate, pale crescent, near-black moon, amber bead. Three shapes, amber used once.
- A halftone glow spills off the crescent at 48 px and up only, so 16 and 32 px stay clean.
- Shipped as an Icon Composer catalog for macOS 26+ (default, dark, system tint) plus `AppIcon.icns` for older macOS.
- No braille in the icon. The field belongs to the hero.

## Motion

- One orchestrated moment per screen. The field moves; nothing else animates except status (◐ pulses).
- Reveals are dithered: dots appear when a fade passes their Bayer threshold, so motion stays in the dot language.
- Honor Reduce Motion everywhere: draw one still frame instead.

## The welcome moment

Shown once when a person opens Umbra for the first time after installing or updating. Never when an agent starts Umbra in the background.

- A black window. The field fades in from the rim outward, the amber trail starts once it settles.
- The icon and "Umbra" in the lower-left corner, one line under it: what Umbra is on first launch, what changed after an update.
- Any key or click fades it out to Home.
- Built in `Sources/Welcome.swift` on the same `Flow` as the hero. It appears only when the person opens the window on the default profile, never for a command, a sign-in request or a throwaway profile. The last version welcomed is kept in `~/Library/Application Support/Umbra/welcomed` (owner-only); `UMBRA_WELCOME=0` turns it off.

## Documentation figures

Charts and diagrams use flat surfaces and hairline separators. Violet marks flow, amber identifies an action or handoff, and a green filled moon indicates a signed-in account. Bar labels and status text carry the meaning independently of color. Desktop and narrow SVG layouts follow the reader’s light or dark preference. Installation commands, workflows, and the recorded evidence remain available as Markdown.

## Writing

- Say what the person sees, not how it works: "Signed in", not "cookie present".
- Short, plain sentences. Numbers with units: `0.94 ms`, `3 invisible tabs`.
- Never shout. No exclamation marks, no emoji.

## Don't

- Gradients, glows or glass behind content.
- More than one accent on a screen.
- Braille texture in small marks (icons, favicons, status).
- A visible window when an agent is working; Umbra stays invisible unless a person opened it.
