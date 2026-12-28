# JSON API v1

Base path: `/api/v1/`. It uses session authentication: the same sign-in as the web app, and writes send the CSRF token. The Android companion endpoints below are the exception: they use a device token and reach nothing else.

Every response is scoped to the signed-in user and sent with `Cache-Control: no-store`. Errors have the shape `{"error": {"code", "message"}}`.

| Method | Path | Notes |
|---|---|---|
| GET | `me` | Display name, timezone, local today, training days, plan version, pause state. The email address is never included. |
| GET | `today` | Today's session with exercises and sets, or `null`. `place` is `indoor` or `bodyweight` for an indoor alternative, else `null`. |
| GET | `sessions?from=&to=` | At most 92 days per request. |
| GET | `sessions/<id>` | Another user's session answers 404. |
| POST | `sets/<id>/log` | JSON body `{actual}` or `{status: "skipped"}`, plus a required `client_id`. The rules match the app: the result applies only to that exact set, a duplicate is acknowledged without logging twice, a different value for a recorded set answers 409 with what is `recorded`, and logging is refused while the plan is paused. |
| GET | `export` | Same JSON as the in-app export (`project12.export.v1`). Use `include=` to pick parts. |
| POST | `imports` | Body is a `project12.plan_revision.v1` document. Answers 201 with a token, or 422 with errors. |
| GET | `imports/<token>` | Validation result and the changes it would make. |
| POST | `imports/<token>/apply` | Atomic and idempotent. If the plan changed since the preview, it answers 409. |

## Android companion (device token)

A phone gets its token by pairing. On the website, **Your data → Health Connect → Connect a phone** shows a one-time code (8 characters, valid 10 minutes, stored hashed). The phone exchanges the code for a token, shown once and stored on the server only as a hash. The token is sent as `Authorization: Bearer p12d_…`. It is not a sign-in: it opens only these endpoints, and the session API and app pages ignore it. A token stops working when the phone or the website disconnects it, and when the account is deleted. Limits: 10 pairing attempts per IP per 15 minutes, and 120 requests per device per hour.

| Method | Path | Notes |
|---|---|---|
| POST | `devices/pair` | `{code, name}`. Answers 201 `{token, device, account: {id, display_name}, preferences}`, or 400 for a wrong or expired code. `account.id` is opaque and per account, so the phone keeps what it wrote for different accounts apart. No session and no CSRF. |
| GET | `health/preferences` | `{read: [kinds], write_workouts, ai: [kinds]}`: what the member chose. |
| POST | `health/preferences` | `{read?, write_workouts?}` from the phone's own switches. Unknown kinds answer 422. `ai` answers 422 too: AI sharing is changed on the website only. |
| POST | `health/samples` | `{"schema": "project12.health.v1", "samples": [...]}`, at most 500 samples. Answers `{received, created, updated, unchanged, rejected: [{index, reason}]}`. A sample of a kind the member switched off is rejected, not stored. |
| GET | `health/workouts` | `{"schema": "project12.workouts.v1", enabled, workouts: [...], ids: [...]}`: the member's Project12 workouts for the phone to write to Health Connect (below). `enabled` is false, with no workouts, when writing is off. `ids` lists every clientRecordId ever issued to this account, also when writing is off; *Remove Project12 workouts* on the phone deletes exactly these, so it never touches another account's records. |
| GET | `health/status` | Account id, last sync time, preferences and the number of stored records of each kind. |
| POST | `devices/disconnect` | Revokes this device's token. Data already sent stays until the user deletes it. |

Sample types (`kind` in brackets is the category name used in preferences):

- **Sleep** (`sleep`): `{"type": "sleep_session", "id", "source", "start", "end", "last_modified"?}`. Counted on the local date the member woke up.
- **Resting heart rate** (`resting_hr`): `{"type": "resting_heart_rate", "id", "source", "time", "bpm", "last_modified"?}`.
- **Heart rate variability** (`hrv`): `{"type": "hrv_rmssd", "id", "source", "time", "rmssd_ms"}`. RMSSD in milliseconds (1–200), Health Connect's only HRV record. Stored exactly; no other HRV method is mixed in.
- **Body weight** (`weight`): `{"type": "weight", "id", "source", "time", "kg"}` (20–400). Stored in grams.
- **Other workouts** (`exercise`): `{"type": "exercise_session", "id", "source", "start", "end", "exercise_type"}`, where `exercise_type` is Health Connect's `EXERCISE_TYPE_*` number. No title, notes or route. Records written by `com.project12.companion` are refused, so Project12's own workouts never come back in.
- **Daily steps** (`steps`): `{"type": "daily_steps", "date", "count", "origins"}`. Health Connect's own daily total for the phone's local date. Health Connect removes overlaps between apps, so nothing is summed here. `origins` lists the apps it aggregated.
- **Daily heart rate** (`heart_rate`): `{"type": "daily_heart_rate", "date", "avg", "min", "max", "origins"}`, the same kind of daily aggregate. Raw beat-by-beat samples are never sent.

How samples are validated and stored:

- **Fields:** `id` is the Health Connect record id and `source` is the data-origin package. Daily totals have neither: the server keys them by kind and date, with source `health_connect`.
- **Times:** ISO 8601 with a UTC offset, no more than 1 day in the future and no more than 400 days in the past. A session lasts from 1 minute to 24 hours. `bpm` is a whole number from 25 to 250.
- **Rejected samples:** an invalid sample is reported in `rejected` and is not stored. Valid samples in the same batch are stored together, in one transaction.
- **Deduplication:** by (account, kind, record id). Sending the same batch again changes nothing. A revised record updates the stored row, unless its `last_modified` is older than what is stored. A day's total sent again later in the day replaces the earlier total.

Workouts out (`health/workouts`):

- Each item is `{client_record_id, version, deleted, start?, end?, exercise_type?, title?}`.
- `client_record_id` is random, stored, and never reused: stable for the workout and different for every account.
- `version` rises whenever what the phone should write changes, including when the workout stops qualifying (`deleted: true`, no other fields).
- Only completed or partial sessions where at least one set was done qualify. `start` is when the session started and `end` is when the last set was logged, not when the session was closed later. Planned and skipped sessions are never listed.
- `exercise_type` is `calisthenics` (strength days) or `stretching` (mobility days); `title` is "Project12 · <session title>". Notes, sets, difficulty and discomfort are never sent.
- The phone writes with Health Connect's `clientRecordId` and `clientRecordVersion`, and only versions newer than it already wrote for that account.

There is no `v2` yet. Breaking changes will get a new prefix, and `v1` keeps working until clients have moved.
