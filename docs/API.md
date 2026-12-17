# JSON API v1

Base path: `/api/v1/`. It uses session authentication: the same sign-in as the web app, and writes send the CSRF token. Token authentication for a native companion is not built yet.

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

There is no `v2` yet. Breaking changes will get a new prefix, and `v1` keeps working until clients have moved.
