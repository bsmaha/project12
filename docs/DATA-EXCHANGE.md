# AI collaboration and data exchange
No paid AI integration required. User explicitly exports JSON (and CSV workout history) for analysis in external AI; warn that it may contain sensitive information and offer redacted export. No automatic sharing. JSON envelope: schema_version, exported_at, timezone, profile (optional fields), equipment, goals, plan_versions, prescriptions, schedule, sessions, attempts, set_results, notes, optional health summaries with source/units/time range. Stable IDs, ISO dates, distinguish null from zero; exclude credentials/tokens/email by default. CSV includes session/date/exercise/set/target/actual/status/duration/notes.
## Import
Versioned JSON plan revision envelope: schema_version, base_plan_version, effective_date, exercise IDs, ordered days/sets, rest intervals, substitutions, rationale. Validate schema, bounds, ownership, known exercise IDs, recovery spacing and stale base version. Preview diff and warnings; explicit confirmation; atomic application to future unstarted sessions, idempotency, audit and rollback via new version. Reject unknown schema, invalid IDs, oversized payloads and executable content. Never overwrite historical results or import arbitrary HTML. Publish schema/examples with synthetic data and round-trip tests. Future MCP optional, scoped read/write consent.

Imports are checked with the same rules as the training engine (`training/safety.py`, see docs/TRAINING-ENGINE.md → *One rule set for every path*). That covers 2–3 strength days, each exercise's own limits, the member's session length, gentle start and the stage gate. The same check runs again at apply time and on rollback, under the member's settings then.

Full-body training (#29), refused in imports unless the server has it released (`P12_FULL_BODY`), adds an optional `load` to an item, such as `"8 kg dumbbell"`. It must be one of the member's listed weights and no heavier than the current plan's weight for that exercise. Exports show `load` on exercises and sets only where a weight was used, and CSV gains a `load` column only then.

Indoor alternatives (#44): the export adds `indoor_equipment` once the member has set it up. A switched session has `place` (`indoor` or `bodyweight`) and `planned`, its original prescription. CSV gains a `place` column only when such a session was started. A plan revision can't set either; importing one keeps the indoor list and the days already switched.

## Optional features (#27)
Code: `wellness/exchange.py`. Nutrition, supplements, measurements and photo check-ins are four separate parts of `project12.export.v1`, each unticked by default and listed only when the member uses the feature. Photos are never in this file: they are already in the member's own Google Drive. A recorded meal has `eaten` (what was on the plate) and `estimated` (true when its figures are a guess). `include=wellness` still means all four. The [alcohol journal](ALCOHOL.md) is a fifth part, `alcohol`, and only that name includes it.

**Files that can be imported.** An export with these parts in it, or a `project12.wellness.v1` file, up to 2 MB. Your data → Schema and example for optional features (`/app/data/optional/schema/`) has the format, limits and a made-up example. Plan revisions (`project12.plan_revision.v1`) work as before, and are still the only thing the API imports.

**Steps.** The upload is checked and stored, and the preview lists every change and every value it would store, with a tick box per feature. The preview only reads, also for coming days that a repeat hasn't written yet. Import checks the file again. If the rows to write, or the member's own rows they build on, are no longer exactly the same, it writes nothing and says so, even when the preview would look the same. All of it is written or none of it.

**Rules**
- Alcohol records: only what happened, never a plan. A drink that was corrected since the export is recognised by its start and type and stays as it is. A day the member marked alcohol-free, or recorded drinks for, wins over the file. A day that is both in the file is refused. The link to a meal isn't imported.
- An import adds. What is already there is recognised and left alone, so the same file twice changes nothing.
- What the member recorded always wins, and is never changed or removed.
- Two things can change what is planned, both only from a `project12.wellness.v1` file: `replace_planned_meals` takes still-planned meals in a date range off the plan, and a supplement that is already there can get new times, as many a day as before.
- A supplement is matched by name, form and strength. Listed twice in a file, it is refused. If the member tracks it twice, or in another strength, nothing about it is added or changed, and what a file says was taken is kept without a link to a product.
- A planned dose or meal that a schedule already plans is left out, and so is a planned entry listed twice. The limit of 50 counts every supplement.
- A feature that is off is skipped. A file never turns one on.
- Equipment, goals and weights go to the existing settings review, where the member sees what it does to the plan and approves it there. Started and past sessions never change.
- Food preferences are used only when the member has none. The shopping list isn't imported.
- Unknown fields, wrong units, impossible dates, HTML, ids of another member and oversized files are refused, with the place in the file.

**What is kept.** `ImportAudit` keeps the file name, time, status and the number of changes. The uploaded content is health data, so it is deleted on import, when another file is uploaded, when that feature's data is deleted, and otherwise after a day by the `send_reminders` job. Staff can't see it in the admin.

## Own programs (#66)

A program file (`project12.program.v1`) is loaded under Plan, Build your own program, not here: [OWN-PROGRAM.md](OWN-PROGRAM.md). The export
lists the member's programs as `own_programs`. A plan revision can't change an own program.
