# Release checklist

For maintainers of any Project12 installation:

- Review the release commit and run the full test suite, lint, Django deployment checks and migration checks.
- Rehearse update and rollback on an isolated copy, including the database-migration path when applicable.
- Verify the training content and its safety guidance, terms acceptance, privacy, account deletion and export.
- Verify mail delivery, signup, recovery, reminders and scheduled jobs with test accounts.
- Set feature settings deliberately for that installation: `P12_ACTIVE_STAGES`, `P12_FULL_BODY` (the owner's decision: no exercise professional has reviewed either set of drafts), `P12_SIGNUP_OPEN`, optional AI/MCP settings, contact delivery, analytics and any voluntary donation features. Follow the corresponding public configuration guides.
- Exercise the app on mobile browsers and, if distributing the Android companion, build/verify a non-debug release with a durable signing key and test on a real phone.
- Confirm that a reviewed revision is deployed, HTTPS and health checks work, and scheduled backups are encrypted, copied off-machine and restorable.
- Required: every step of [Before the first release with encrypted backups](../deploy/DEPLOY.md#before-the-first-release-with-encrypted-backups), including off-machine encryption and retention, an isolated restore and the alert.
- For the first release with the optional features, go through [ACCEPTANCE.md](ACCEPTANCE.md).
- Verify optional integrations using the intended accounts and consent choices; never expose credentials or user data.
- Confirm license provenance and required notices, and preserve the license and notices for redistributed components.

See the [self-hosting guide](../deploy/DEPLOY.md), [launch guide](LAUNCH.md), [Health Connect guide](HEALTH-CONNECT.md), [AI Coach](AI-COACH.md), [MCP](MCP.md), and [reuse audit](REUSE-AUDIT.md).

Instance-specific release records, operational procedures and service configuration are maintained privately by their operators.
