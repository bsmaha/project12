# Alcohol journal: screens (#78)

Design by Claudia D for the optional alcohol journal. The data and rules are in `alcohol/` (PR #80, docs/ALCOHOL.md); these are the
pages it waits for. Templates in `templates/project12/app/alcohol/`, styles in `static/project12/css/alcohol.css` (on top of
`tokens.css`, `app.css` and `coach.css`). Pictures in `design/pictures/alcohol/`, rendered from the templates with the synthetic data
in `design/alcohol_samples.py` (member "Sam", April 2027). The totals on the pictures come from `alcohol.estimates`.

The same screens serve the free app and members who have a coach. What a coach may see is designed separately, in the private repository.

## Principles
- **Neutral.** The words are "drink", "no alcohol" and "not recorded". No limits, targets, scores, streaks, badges, praise or warnings.
  No colour means good or bad: the three day states differ by word and shape (filled, grey with outline, dashed). No red or green.
- **Three day states, never mixed up.** Not recorded (nothing stored), No alcohol (the member said so; today it reads "so far"),
  Drinks recorded (one or more). An empty day is never shown or counted as no alcohol, and deleting the last drink makes it not recorded.
- **Unknown stays unknown.** Only type, day and start are needed. A missing amount or strength shows as "not known" and every total
  says how many drinks it leaves out. A total of which nothing is known is "Not known", not 0.
- **Estimates are named.** "about", "US standard drink (14 g)", "Not medical advice". Energy from alcohol alone is labelled as without
  sugar or mixers.
- **Nothing is replaced without a yes.** Two confirmations: adding a drink to a day marked no alcohol, and marking a day with drinks as no alcohol.

## Screens and states

| Screen | Template | States |
|---|---|---|
| Day (the feature's home; Today's "Alcohol" tile opens today) | `day.html` | not recorded, no alcohol, drinks recorded, with nutrition on, past day, 24-drink limit (`full`) |
| Add or change a drink | `episode.html` | empty, filled from a favorite, change, nutrition on, field errors, day marked no alcohol (confirm), changed elsewhere (stale), already saved |
| Mark a day with drinks as no alcohol | `confirm_free.html` | list of exactly the drinks that go; shown again with `changed` if the day moved on |
| Look back | `history.html` | month calendar, current month, week list, type filter, totals, 12-week chart with a table |
| Settings | `settings.html` | reminder (off by default), ml or US fl oz, favorites, links to Your data, turning off, What AI can see |
| Favorite | `favorite.html` | add, change, delete. A favorite never records anything |
| Optional features | existing `settings/features.html` | "Alcohol tracking" is already in `wellness.modules`, off by default |
| What AI can see | existing `settings/ai/consent.html` | a feature group with two switches, both off by default |
| Today | existing `_tiles.html` | tile "Alcohol" with the new `glass` icon in `_icon.html` |

Each template's comment lists its context and forms.

## For engineering
- **URLs (namespace `alcohol`):** `day_today`, `day` (date), `day_pick` (GET ?date), `add` (GET ?date, ?fav), `edit` pk, `delete` pk, `free`
  (POST date, seen, confirm), `undo_free`, `history` (GET by, kind and the period), `settings`, `favorite_add`, `favorite_edit` pk, `favorite_delete` pk.
- **Module:** set `home="alcohol:day_today"`, `tile="Alcohol"`, `icon="glass"` on the `alcohol` module.
- **`free`:** with no episodes it saves straight away. With episodes the view renders `confirm_free.html` until `confirm=1` comes with the
  same `seen`. A Stale `seen` re-renders it with `changed`.
- **`add` / `edit`:** `NeedsConfirmation` re-renders the form with `problem="replace_free"` and everything typed; the bar then posts
  `replace_free=1`. `Stale` on edit re-renders with the latest values and `mine` (label/value of what this page tried to save) so nothing
  typed is lost. A repeated `form_key` renders `problem="saved"`.
- **Episode rows:** `time` "17:40–19:00", or the start alone when the finish isn't known; `next_day` when it ended after midnight;
  `drinks` from `estimates` rounded to tenths, None when not known.
- **History:** `counts` count days up to today; today with nothing recorded is in neither count, as in `summary`. The chart is US
  standard drinks per week for the last 12 weeks, single blue, with the same numbers in the table. A week that has drinks without
  amount or strength gets a `*`.
- **AI scopes:** "Alcohol summary" (days and drinks: type, time, amount, strength, estimates; no names, notes or context) and "Alcohol notes
  and context" (names, notes and tags too), the second only usable with the first. Wording is in `design/alcohol_samples.py`. While the second
  is off, "Never sent" should also name drink notes.
- **Later:** the comparison with sleep and recovery is a placeholder sentence on Look back until there are enough days on both sides.

## Corrections from MA's review (29 Dec 2026)

- **Who sees this.** No blanket "only you see this". The day page has a "Who sees this" box (`_privacy.html`), built from
  the current permissions on every load. It reads "Private. You haven't shared this journal with anyone or any AI…" when
  nothing is shared, and otherwise lists exactly who sees what now: AI (summary, or summary with notes and context) and, in
  the coach version, the coach by name. Each entry links to where it's switched off. The notes field says "Private…" or
  "Shared now with Dana Reyes…" the same way.
- **Recorded drinks vs standard drinks.** The count is always "recorded drinks": the day chip ("3 recorded drinks"), the
  totals, the calendar key ("Number of recorded drinks"), Look back ("days with recorded drinks"), the confirmation and
  settings. "US standard drinks" is only ever the estimate.
- **Incomplete totals.** When some recorded drinks have no amount, Volume reads "at least 300 ml" with an "Incomplete: 1
  without an amount" tag. When some have no amount or strength, the standard drinks, pure alcohol and energy estimates carry
  "Incomplete: N not counted", and the note under them says they're lower than the real total. In the 12-week chart a
  week marked * is incomplete.
- **Replacing drinks with a no-alcohol mark.** The confirmation names exactly the recorded drinks that go, and the button
  says what it does: "Delete 2 recorded drinks". The page posts the `seen` mark, so a stale page deletes nothing and shows
  "Nothing was deleted: the recorded drinks for this day changed since you looked."

New context key for the views (engineering):
- `privacy` on `day` and on the add and change form: `{ai: None | "summary" | "summary_notes", ai_url,
  people: [{name, what: "summary" | "summary_notes", url}], notes_with: [names, plus "AI" when notes are shared]}`.
  Read the current permissions on each request (`hooks.feature_scopes`) and leave it uncached. In the free app `people`
  is empty; the coach overlay fills it from current coach sharing. Nothing else in the templates' contract changes.
