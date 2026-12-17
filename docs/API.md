# JSON API v1

Base path: `/api/v1/`. It uses session authentication: the same sign-in as the web app, and writes send the CSRF token. The Android companion endpoints below are the exception: they use a device token and reach nothing else.

Every response is scoped to the signed-in user and sent with `Cache-Control: no-store`. Errors have the shape `{"error": {"code", "message"}}`.

| Method | Path | Notes |
|---|---|---|
| GET | `me` | Display name, timezone, local today, training days, plan version, pause state. The email address is never included. |
| GET | `today` | Today's session with exercises and sets, or `null`. |
| GET | `sessions?from=&to=` | At most 92 days per request. |
| GET | `sessions/<id>` | Another user's session answers 404. |
| POST | `sets/<id>/log` | JSON body `{actual}` or `{status: "skipped"}`, plus a required `client_id`. The rules match the app: the result applies only to that exact set, a duplicate is acknowledged without logging twice, a different value for a recorded set answers 409 with what is `recorded`, and logging is refused while the plan is paused. |
| GET | `export` | Same JSON as the in-app export (`project12.export.v1`). Use `include=` to pick parts. |
| POST | `imports` | Body is a `project12.plan_revision.v1` document. Answers 201 with a token, or 422 with errors. |
| GET | `imports/<token>` | Validation result and the changes it would make. |
| POST | `imports/<token>/apply` | Atomic and idempotent. If the plan changed since the preview, it answers 409. |

## Android companion (device token)

A phone gets its token by pairing. On the website, **Your data → Sleep and heart rate → Connect a phone** shows a one-time code (8 characters, valid 10 minutes, stored hashed). The phone exchanges the code for a token, shown once and stored on the server only as a hash. The token is sent as `Authorization: Bearer p12d_…`. It is not a sign-in: it opens only these endpoints, and the session API and app pages ignore it. A token stops working when the phone or the website disconnects it, and when the account is deleted. Limits: 10 pairing attempts per IP per 15 minutes, and 120 requests per device per hour.

| Method | Path | Notes |
|---|---|---|
| POST | `devices/pair` | `{code, name}`. Answers 201 `{token, device, account: {display_name}}`, or 400 for a wrong or expired code. No session and no CSRF. |
| POST | `health/samples` | `{"schema": "project12.health.v1", "samples": [...]}`, at most 500 samples. Answers `{received, created, updated, unchanged, rejected: [{index, reason}]}`. |
| GET | `health/status` | Last sync time and the number of stored records of each kind. |
| POST | `devices/disconnect` | Revokes this device's token. Data already sent stays until the user deletes it. |

The two sample types:

- **Sleep:** `{"type": "sleep_session", "id", "source", "start", "end", "last_modified"?}`.
- **Resting heart rate:** `{"type": "resting_heart_rate", "id", "source", "time", "bpm", "last_modified"?}`.

How samples are validated and stored:

- **Fields:** `id` is the Health Connect record id and `source` is the data-origin package.
- **Times:** ISO 8601 with a UTC offset, no more than 1 day in the future and no more than 400 days in the past. A sleep session lasts from 1 minute to 24 hours. `bpm` is a whole number from 25 to 250.
- **Rejected samples:** an invalid sample is reported in `rejected` and is not stored. Valid samples in the same batch are stored together, in one transaction.
- **Deduplication:** by (account, type, record id). Sending the same batch again changes nothing. A revised record updates the stored row, unless its `last_modified` is older than what is stored.

There is no `v2` yet. Breaking changes will get a new prefix, and `v1` keeps working until clients have moved.
