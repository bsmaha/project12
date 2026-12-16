# Design handoff — Claudia D → Claudia (2026-12-16)

First design pass for the Phase 1 vertical slice: the public home page and the active workout flow. The visual source is the "Project12 design" canvas (owner's private Claude artifact; ask Bohdan for access). This folder holds the implementable version: plain CSS, a small vanilla JS file and Django templates. There is no SPA, no build step and no framework dependency. HTMX is optional (see below).

## What's in `design/`

| Path | Purpose |
|---|---|
| `static/project12/css/tokens.css` | Colour, type, touch-size and radius tokens (`--p12-*`). |
| `static/project12/css/app.css` | Components, all classes prefixed `.p12-` so they can sit next to Tailwind or admin CSS. |
| `static/project12/js/workout.js` | Rep counter, timestamp-based timers, tap-to-play video and sheet open/close. Progressive: every form still posts without JS. |
| `templates/project12/base.html` | Document shell. |
| `templates/project12/public/home.html` | Public home. |
| `templates/project12/app/today.html` | Today screen, with states `planned`, `resumed`, `overdue` and `rest`. |
| `templates/project12/app/workout.html` | Active workout, with phases `set`, `rest`, `hold` and `done`. |
| `templates/project12/app/swap.html` | Substitution. |
| `templates/project12/app/cant_train.html` | Reschedule with a date preview, plus the pause flow for pain or illness. |
| `templates/project12/app/recap.html` | Session recap, finishing as partial or full. |
| `templates/project12/includes/_*.html` | Reusable pieces: set rows, rep counter, rest timer, hold timer, video demo, save status, stop sheet, tab bar and back link. |

**Coordination:** nothing here touches shared templates yet, because none exist. Move `design/templates` and `design/static` into the app layout when the scaffold lands, and change paths as you see fit. The templates were render-checked against Django 5.2 using synthetic context and stub URLs only.

## Contract the templates expect

These are suggestions, so rename them freely, but keep the semantics.

- **Support link (Buy Me a Coffee):** this lives in the app only, for people who actually use it. It never appears on public pages or during a workout.
  - Set `settings.PROJECT12_SUPPORT_URL` and expose it as `support_url`. If it's unset, nothing renders.
  - On the recap screen it shows when the view sets `show_support`. That condition is: the session was finished in full, and the user hasn't seen or dismissed the card in the last 30 days. Store one timestamp on Profile.
  - Not now POSTs to `support:dismiss`.
  - The Profile page should carry a permanent plain link.
- **URL names:** `home program exercises equipment login signup privacy safety today plan progress profile`, plus `workouts:{start,attempt,log_set,next_set,start_hold,undo_set,swap,stop,recap,finish,edit_attempt}`, `schedule:cant_train` and `videos:skip`.
- **`log_set` POST:**
  - `actual` is an integer.
  - Optional `status=skipped`.
  - The server derives `completed` or `partial` by comparing `actual` with the target.
  - A zero is stored as zero, never as null.
- **Hold sets:** `start_hold` stores `started_at`. The following `log_set` computes the actual seconds on the server from the elapsed time. Nothing completes automatically.
- **`stop` POST:** `reason` is one of `pain`, `unwell`, `time` or `pause`. `pain` and `unwell` pause progression.
- **`save_state`** is `saved`, `saving` or `error`. Render `saved` only after the transaction commits. The error state shows Retry, which resubmits `#p12-log`.
- **Timers:** pass aware datetimes (`rest.ends_at`, `hold.started_at`, `session.started_at`). The JS counts from these timestamps, so a locked phone or a background tab stays correct after reload. Rest never advances to the next set automatically.
- **Video:** `exercise.videos` is the approved queue, a list of `{provider_id, start_seconds, channel}` starting at the user's current pick. `Different video` steps through the list and POSTs to `videos:skip` (form fields `skipped` and `chosen`) to remember the choice. The picked videos and the search method are in `design/data/exercise_videos.json` and `docs/VIDEO-SEARCH.md`. One tap loads `youtube-nocookie` and plays with captions on. Nothing loads before the tap, so there is no third-party request on page load. When no approved video exists, the template falls back to written instructions.

## HTMX (optional)

`workout.html` puts `hx-boost` plus `hx-select="#p12-workout"` on the log form. Views can return the full page and HTMX swaps the screen without a reload. If HTMX is not loaded, the form does a normal POST and redirect. `hx-disabled-elt` blocks a double tap on the primary button, but the server must still enforce uniqueness.

## Design rules worth keeping

- **Sunlight first:**
  - White ground and near-black ink.
  - Body text contrast is at least 8:1.
  - The yellow `#FFD500` is never used as text on white. It serves only as a fill behind dark text: the current set, progress bars, the call to action on blue.
- **Ukrainian blue `#0057B7`** marks actions and links only. Status colours always come with a word: Done, Partial, Skipped, Postponed, Rest.
- **Stable layout:**
  - The primary action sits in a sticky bottom bar and never moves.
  - Primary buttons are 72px, secondary 56px, and nothing is below 48px.
  - Rep correction uses ±1 buttons of 80px. Typing is never required.
- **Calm by default:**
  - No autoplay, no animation that carries meaning, no shame language.
  - The Stop control is always in the top bar.
  - Pain sits as the first option in the Stop sheet.
- **Typeface:** Atkinson Hyperlegible Next, with Mono for numbers. Both are SIL OFL and self-hosted as variable woff2 files in `static/project12/fonts/`, loaded by `css/fonts.css`. No requests go to Google Fonts.

## Not designed yet

These are still to come from the DESIGN.md deliverables:

- Account and onboarding
- Progress and history
- Profile and settings
- Import preview and export
- The program, exercise library and equipment pages
- Empty, loading and offline states, beyond what the save status covers

The desktop Plan calendar exists on the canvas only, as a static board; there is no template for it yet. The next pass should cover the vertical slice in this order: signup, then onboarding, then history.

## Needs owner decision

Approved 2026-12-16: the logo, blue and yellow accents, the wordmark "Project12", and self-hosted fonts.


- Your Buy Me a Coffee URL.
- The illustrated portrait for the story section. The slot is a 144px circle and needs a square file at least 288px. Pass its static path as `founder_portrait`.
- One viewing pass of the picked videos in `design/data/exercise_videos.json`, and whether AI demonstrations are labelled in the player.
