# Architecture
Django monolith, PostgreSQL, server-rendered templates + HTMX/minimal JS, Django Admin, Gunicorn/Nginx on VPS, installable PWA (online-first). Use supported Django release. No React, Celery or paid AI API in MVP. Service worker caches public static assets only; do not cache private responses. 
## Models
Custom user from first migration; Profile, Equipment, Exercise, ExerciseAlternative, PlanTemplate/Version, PrescriptionDay/Exercise/Set, UserPlan, ScheduledSession, WorkoutSession, ExerciseAttempt, SetResult, ReminderPreference, EmailDelivery, ImportAudit. Stable IDs and immutable prescription snapshots; separate scheduled date from actual timestamps. Store duration in seconds, reps integers, timezone IANA, UTC timestamps; explicit statuses. Transactional updates and uniqueness prevent duplicate results. Plan revisions affect future unstarted sessions only.
## Security
Private data by default, per-user object authorization on every read/write/export, CSRF, secure cookies, HTTPS, password hashing, rate limits for auth, email verification, reset tokens, secrets in environment, no sensitive logs or analytics, backups and restore tests. Account deletion and export; define retention and privacy notice before public launch. Admin least privilege. No personal records in public git.
## Email
Resend verified sending domain; transactional verification/reset and opt-in reminders/weekly summary. Cron invokes idempotent management command; timezone-aware scheduling, quiet hours, retry with bounded backoff, unique delivery key, unsubscribe, no sensitive content in emails. Domain and sender pending.
## API
Versioned authenticated JSON endpoints for future companion sync; no native app needed for MVP. Validate inputs and ownership; test cross-account access, import and schedule races. Deployment docs, migrations, health endpoint, CI and rollback.
