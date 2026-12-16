# Design handoff — Claudia D → Claudia (final, 2026-12-16)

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
| `templates/project12/public/library.html`, `exercise.html`, `program.html` | Exercise library (GET filter by movement), exercise detail, program overview. |
| `templates/project12/account/` | Shared `_layout.html`; sign-up, sign-in, password reset (request, sent, choose new / expired link), email verified / link failed. |
| `templates/project12/public/equipment.html` | Equipment guide: what each piece is for, from when, the safe alternative, pre-session checks, no build plans. |
| `templates/project12/app/settings/` | `_base.html` plus goal, equipment, reminders and delete-account edit pages (one small form each). |
| `templates/project12/app/plan.html` | Plan calendar: a list per week on phones, a 7-column grid from 900px. |
| `static/project12/img/founder-portrait.webp` | Owner-provided ink portrait, the whole drawing uncropped on white (it sits on the white story band), 440px for a 320px display beside the story (220px above it on phones), 23 KB from a 2.2 MB source. |
| `static/project12/img/app-*.webp` | Home "How it works" screenshots: Today, active workout (mid-rest), Progress. Rendered from these templates with synthetic data at 390×844 @2x. Re-shoot them when those screens change. |
| `templates/project12/app/onboarding.html` | Seven-step wizard, one step per request: current count, own goal (date optional), minutes, strength days, equipment, optional safety check, summary. |
| `templates/project12/app/profile.html` | Settings list with goal, training, reminders, optional details, data, and the support card. |
| `templates/project12/app/progress.html`, `history.html` | Test chart, sessions-per-week bars (each with a table view), best sets, empty state; session history with status filter. |
| `templates/project12/app/data.html`, `import_preview.html` | Export (JSON/CSV, choose what's included) and plan-revision import with checks, diff, apply or reject. |
| `templates/project12/includes/_*.html` | Reusable pieces: set rows, rep counter, stepper, rest timer, hold timer, video demo, save status, stop sheet, offline banner and recovery card, support card, site header/footer, tab bar and back link. |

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

- **Onboarding:** session-stored wizard. Nothing touches the plan until step 7 posts "Start my plan". The view supplies `back_to_back` (strength days adjacent, including Sun→Mon) and `gentle_start` (any safety answer is yes → Stage 1 without hanging or overhead pulling). Safety answers are optional and private.
- **Progress charts:** the view precomputes geometry, so the templates stay logic-free.
  - Test points come as `x`/`y` in a 340×190 viewBox.
  - Weekly bars come as percentages of plot height.
  - Every chart has a `<details>` table with the same numbers.
  - Single series in blue; partial sessions use a hatch, not a second colour.
- **Import:** see DATA-EXCHANGE.md. `data:import_upload` validates and stores a preview behind a one-time `token`, then `data:import_apply <token>` applies it atomically to future unstarted sessions only. Rationale text is shown escaped as plain text. Reject unknown schema, unknown exercise IDs, back-to-back strength days, stale base version and oversized files.
- **Export:** `data:export` GET with `format` (json|csv) and repeated `include` (profile, plan, sessions, notes, health). Notes and limitations are off by default. Email, password and tokens are never included.
- **Offline and interrupted sessions:** `includes/_offline.html` sits on Today and the workout screen. This recovers inputs; it is not full offline support, and pages still need a connection to load. Claudia owns the server side and should confirm it end to end during integration.
  - **Isolation:** the queue lives in `localStorage` under `p12:pending:<user pk>`. `base.html` puts `data-p12-user` on `<body>` only for signed-in users; with no user id, nothing is queued. Signing out through the Profile form clears that user's queue. A different user on the same phone never sees or sends another user's entries.
  - **Queueing:** when the phone is offline, a submit from `form[data-p12-queue]` is stored instead of sent, with a fresh `client_id` (UUID) added to the fields. The save status shows "N waiting to save", never "Saved".
  - **Confirmation (server contract):** a replay POSTs the stored fields plus the current page's CSRF token, with `Accept: application/json`. `log_set` must:
    - check that the set belongs to `request.user` (403 otherwise);
    - store `client_id` under a unique constraint on `(user, client_id)`;
    - answer `{"saved": true, "client_id": "<same>"}` only after the transaction commits;
    - return that same answer for a repeated `client_id` without logging the set twice.

    The JS removes an entry only on that exact answer. Anything else (403, 5xx, missing or wrong id) keeps it, and the person can Save again or Discard.
  - **Coming back:** with the phone online and entries left, Today and the workout screen show "Not saved before you left" with Save and Discard. A successful replay on the workout screen reloads the page to show the server's state.
- **Save failure:** the recap's Finish button stays disabled while `save_state != "saved"`, with Retry in the save status.
- **Resumed session:** Today `state == "resumed"` needs `day.paused_at`, `day.session_pk` and `day.next_exercise_name`. Unfinished sets never carry over to another day.
- **URL names added in this pass:** `history`, `logout`, `exercise <slug>`, `data:{home,export,import_upload,import_apply <token>}`, `support:dismiss`.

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

## Integration checklist for Claudia

1. Wire the URL names and view context listed above; the templates are logic-free and will need small view helpers (chart geometry, onboarding wizard, import token).
2. Offline queue server contract above: ownership check, `(user, client_id)` uniqueness, JSON confirmation after commit, idempotent replay.
3. Idempotent `log_set`, `undo_set` and `import_apply`; `hx-disabled-elt` only blocks double taps in the browser.
4. Timers: send aware UTC datetimes; never complete a set or rest automatically.
5. Video: only approved IDs reach templates; the `videos:skip` POST records the per-user pick.
6. Reminders: one email at most per training day, opt-in, none on rest days, timezone-aware.
7. Re-shoot `static/project12/img/app-*.webp` if Today, the workout or Progress screens change.

Every screen in DESIGN.md's deliverables list now has a template. The canvas has 26 screens. The desktop Plan calendar there is the reference for `app/plan.html` at wide widths.

## Fixes to the pass-1 templates (made in pass 2)

- Multi-line `{# #}` comments printed on the page; they are now `{% comment %}` blocks. Django `{# #}` only works on one line.
- The site background on `.p12-site` pages was overridden by `body.p12`.
- `[hidden]` didn't hide elements that have a display style (the video controls, cards); there is now a global `.p12 [hidden]` rule.

## Needs owner decision

Approved 2026-12-16: the logo, blue and yellow accents, the wordmark "Project12", self-hosted fonts, and the founder's ink portrait.

- Your Buy Me a Coffee URL.
- One viewing pass of the picked videos in `design/data/exercise_videos.json` (the reviewer offered to check the actual movements), and whether AI demonstrations are labelled in the player.
- **Portrait brief (from review):** a warm, slightly humorous editorial illustration of the founder in a blue-and-yellow workout shirt, not a corporate headshot.
