# Measurements and screening results
Issue [#28](https://github.com/bsmaha/project12/issues/28). Code: `measurements/`. The `measurements` module of [optional features](WELLNESS.md): off by default, under Progress when on, 403 everywhere when off.

It records, converts for display and subtracts. It has no targets, scores, normal ranges, diagnosis or advice, and nothing here reaches the training engine or Health Connect. The AI coach and connected apps can read recorded values only with the member's own switches, separate for body measurements and screening results, and can never write them ([AI-COACH.md](AI-COACH.md#optional-features-27)).

## Data
| Model | What it is |
|---|---|
| `Reading` | One value as entered: number, unit, local date, optional time, source, note. Screening results also have the range printed on the report, kept as written, and fasting status for cholesterol and glucose |
| `CustomMeasure` | Something the member named, with the one unit they gave it. Never converted |
| `Cadence` | How often to be reminded |
| `DisplayUnits` | The units the member chose to see |

- What can be recorded is in `catalog.py`: weight, waist, chest, hips, upper arm and thigh by side, blood pressure, total/LDL/HDL cholesterol, triglycerides, glucose, HbA1c. Its limits only catch typing mistakes.
- **Units:** the entered value and unit are never rewritten. Without a choice, a value shows in the unit last entered. A converted value is rounded and the page shows the original beside it.
- **Missing:** an empty field stores nothing. A missing diastolic shows as "–", never 0.
- **Identical values:** two readings that agree in everything entered (value, unit, day, time, source, note, fasting, range) count as one, so sending a form twice stores it once. Correcting a reading into an exact copy of another is refused and changes nothing; the member deletes one or tells them apart with a time or note. Nothing is merged silently.
- **Reminders:** a reading answers one reminder at most. An identical reading that answers none yet is linked to the reminder as it is; one that already answers another reminder is refused with an explanation.

## Weight from Health Connect
Synced weight stays in `HealthSample` and is read, never copied. It is listed beside manual values with its source and can't be edited here. Record ids already stop one record arriving twice. When several apps reported the same day, only the app with the most records overall is shown and the page says how many copies were left out. (Recovery picks one app per 14 days, so the two pages can differ on a day only the other app reported.) Manual values are never merged, averaged or replaced.

## Reminders
A `Cadence` writes planned `DayEntry` rows 120 days ahead, with origin `cadence:<id>:<date>`. `send_reminders`, which cron already runs, tops them up; there is no new cron job. Months count from the start date, so the 31st becomes the last day of a shorter month.
- Changing or stopping one replaces only what is still planned from today on. Recorded and missed days stay.
- "Add values" on Today opens the right form, and saving it marks that reminder done. "Done" and "Skip" still work without values.
- Undoing a reminder keeps its values. Opening "Add values" again lists them with a Correct link and only offers what is still missing, so nothing is lost or stored twice.
- A reminder deleted by the member doesn't come back when the repeat is changed. One moved to another day does go back to the schedule then.
- Emails need the separate opt-in in Profile → Reminders and only count entries.

## The member's own data
Included in the "Optional features" export, and deleted under Your data → Optional features, also while the module is off. Synced weight is exported and deleted under Health Connect.
