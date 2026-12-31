# Optional features
Parent issue [#25](https://github.com/bsmaha/project12/issues/25); this foundation is [#30](https://github.com/bsmaha/project12/issues/30). Code: `wellness/`.

Seven modules, each off until the member turns it on in Profile → Optional features: `nutrition`, `supplements`, `measurements`, `photos`, `meal_photos`, `strength`, `alcohol`. With all of them off, every page and email is the same as without them.

## Settings
`ModuleSetting` holds one member's choice for one module. **No row means off**, so no migration touches existing accounts and new accounts need no setup. `services.enabled(user)` lists what is on; `services.day_modules(user)` lists the ones that add entries to a day (all but `alcohol`, which has [its own journal](ALCOHOL.md), and `strength`, which changes the workouts themselves: [TRAINING-ENGINE.md](TRAINING-ENGINE.md#12-optional-full-body-training-29)).

Turning a module off hides it everywhere, refuses its writes (403), stops its reminders and clears its reminder choice. Its entries stay stored. Turning it back on shows them again, without restarting emails. Turning `strength` off also puts future sessions back on the pull-up plan (`planner.stop_full_body`); turning it on opens the Full-body training page, and changes no plan until the member applies the preview there. The module can be turned on anywhere, but its exercises also need the server switch `P12_FULL_BODY`, off by default.

`meal_photos` adds to `nutrition` (`Module.needs`): it can't be on without it, and turning nutrition off turns it off. Its photos belong to meals, so it has no entries of its own.

`photos` and `meal_photos` need the server switch `P12_PHOTOS`, and `alcohol` needs `P12_ALCOHOL`; both are off by default. `services.available()` lists what the server offers: a module that isn't there can't be turned on, and is off for everyone who had it on. Their choice and entries stay stored, and export and deletion under Your data still work. The photo modules also need the Google setup in [GOOGLE-DRIVE.md](GOOGLE-DRIVE.md).

## Entries
`DayEntry` is one planned thing on one local day, for every module. Workouts are not entries: `ScheduledSession` stays their only record, and neither moves the other.

| Field | Meaning |
|---|---|
| `module` | Which module owns it |
| `date`, `time` | Planned wall clock in the member's timezone; no time means any time that day. A clock change never moves it |
| `status` | `planned`, `done` or `skipped`. "Missed" is shown for a past planned entry and never stored |
| `done_at` | The actual moment (UTC). Set only when the member records it, never by a reminder |
| `origin` | Empty when added by hand. A schedule writes a stable key, such as `schedule:12:2027-01-04`; the database refuses a second entry with the same key |

`services.record` is the one write for done, skipped and undo. Repeating it changes nothing. After an entry is recorded, only its note and actual time can be corrected; undo it first to change the plan.

## Where it shows
- **Today**: "Also today" under the workout card, ordered by time, with any-time entries last. It also shows on rest days and while the plan is paused. Below it, one button per optional page that is on (`tile` and `icon` in `modules.py`), two to a row.
- **Other days**: under the heading of Today, arrows to the day before and after and a calendar for any other day, once a module is on. They open the day page, where entries can be recorded late, corrected, added and deleted, with the ways to that day's meals and alcohol journal and the measurements dated that day. Saving goes back to the same day. Workouts are only shown there: nothing about training can be done or changed for a day that has passed.
- **An entry added to a day that has passed** is marked as done, at its own time if it has one, unless the member unticks "This happened".
- **Plan**: the same calendar, with an entry count per day. When a module is on, a day opens `/app/day/<date>/`: that day's workout or rest, then its entries. The same buttons are at the bottom, after **Your whole year** and the member's own program.

## Reminders
`send_reminders` still sends one reminder email a day at most, at the time chosen in Profile → Reminders. Each module needs its own opt-in there. The email names the workout as before and only counts entries: no titles, notes or module names. Unsubscribing turns all of it off. Entries added after that day's email went out are not emailed, and there are no per-entry reminder times yet.

## Data
Each feature is its own part of the export, unticked by default, and can be imported again: [DATA-EXCHANGE.md](DATA-EXCHANGE.md#optional-features-27). Your data → Optional features deletes what a module stored, also while it is off. Deleting the account deletes everything.

Nothing here goes to the AI coach or a connected app unless the member turns on that feature's own switch: [AI-COACH.md](AI-COACH.md#optional-features-27). Nothing is written to Health Connect.

What was tested for the modules together, and what the owner checks before a release: [ACCEPTANCE.md](ACCEPTANCE.md).

## Supplements ([#32](https://github.com/bsmaha/project12/issues/32))
Code: `supplements/`. A tracking tool only: it has no suggested amounts, interaction checks or advice on a missed entry, and the pages say so.

- `Supplement` is the product and its schedule. A slot is a clock time or a label such as "With breakfast"; labels have no clock time, so none is shown. Units are shown as entered and never converted.
- `Dose` belongs to one `DayEntry` and copies the amount, strength and instructions it was planned with. Later edits, or deleting the supplement, never change it. `taken` is the recorded amount; empty on a taken entry means not known.
- Entries are planned 35 days ahead and extended when a page or the reminder run needs them. `planned_through` only moves forward, so a deleted entry stays deleted. Deleting one of today's entries also makes a later schedule change start tomorrow (`deleted_on`).
- A schedule change replaces unrecorded entries from today, or from tomorrow when something is already recorded today, so a started day is never planned twice.
- Turning the module off removes every unrecorded entry from today on, also on a day with something recorded. Turning it on plans again from that day, so days off don't show as not logged.
- Deleting a supplement removes all its unrecorded entries, past ones included. What was recorded stays.
- Stock is an estimate: the member's own count, less amounts recorded since. The pace needs a week of records.
- `services.refills(user)` lists what the member marked for refill. The shopping list offers those to add, while both features are on.
- Reminders are the shared daily email. There are no per-dose reminders.

## Progress photos
[#31](https://github.com/bsmaha/project12/issues/31). Code: `photos/`. A check-in is a `DayEntry` (module `photos`); `ProgressPhoto` adds at most one photo per view to it: Front, Side, Back or the member's own name. Any set of views is fine, including none. Adding the first photo marks the check-in done. Its date is the day the photos were taken, so unlike other entries it can be corrected after it is done.

- **Comparing** puts two dates side by side in the same view, as they are. There is no alignment, overlay, score or estimate.
- **Repeating:** `PhotoSchedule` plans ordinary entries about half a year ahead (`services.top_up`, when the member opens their photos). Changing it replaces only planned days from today on. Emails use the shared opt-in.
- **The photos** are only in the member's own Google Drive, never kept on our server: [GOOGLE-DRIVE.md](GOOGLE-DRIVE.md) has the connection, what is stored here, deletion and setup. At most 10 photos a check-in.
- **Access:** the pages are for the signed-in owner while the feature is on. Someone else gets a 404, and never a token for another member's Drive.
- **Export:** the photos are already the member's own files. The normal export can have the check-ins (dates, names and notes), never the photos or their file ids.
- **Writes** all go through `photos/services.py`. Each takes `wellness.services.require_on` first, so turning the feature off waits for a write in progress and refuses the next one.
- **AI:** an AI app connected over MCP can look at photos, only with the member's `photos:read` permission and switch ([MCP.md](MCP.md#progress-photos)). They are never in the coach's context, whatever a member agreed to share.

## Building a module on this
1. Keep the module's own data (recipes, products, measurements) in its own models. Guard every page with `services.day_modules` or `services.enabled`, and start every write, inside its transaction, with `services.require_on(user, code)`. It locks the setting, so a simultaneous turn-off can't slip past it. For an entry, `services.lock_entry` does that and checks the owner.
2. Generate `DayEntry` rows with an `origin` key. Change only future `planned` rows when a schedule changes; recorded rows are history. Edit, undo and deletion of a generated entry go through the module that owns it, so a logged amount is never lost or counted twice.
3. Today, Plan, reminders, export and deletion of the entries then work without more code. Add the module's own models to `stored`, `delete_entries` and `export_rows` in `wellness/services.py`. Import (`wellness/exchange.py`) and AI (`wellness/ai.py`) know only what they list, so a new module is in neither until someone adds it on purpose.
4. In `wellness/modules.py`, `done` and `missed` set the module's words, and `home` and `home_label` link its own page from Today and Profile.

`services.edit_url` and `services.delete` are where a module takes over its own entries.

Built so far: [measurements](MEASUREMENTS.md), the [alcohol journal](ALCOHOL.md) and [nutrition](NUTRITION.md) with its [meal photos](NUTRITION.md#meal-photos-59). Supplements and [progress photos](#progress-photos) are described above.
