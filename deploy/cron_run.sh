#!/usr/bin/env bash
# Wrapper for Project12's scheduled jobs. Holds the release lock SHARED for the job's whole run, so update/rollback
# wait for it, and skips quietly while a release holds it. One run per job name at a time.
# When the job named "backup" fails, P12_ADMIN_EMAIL gets an email. To test that: deploy/cron_run.sh backup false
#   deploy/cron_run.sh NAME COMMAND [ARGS...]
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_env.sh"
NAME="$1"; shift
[[ "$NAME" =~ ^[a-z0-9-]+$ ]] || die "cron_run: bad job name"
exec 8>>"$P12_LOCK_FILE"
flock -s -n 8 || { echo "$(date -u +%FT%TZ) $NAME: release in progress, skipped"; exit 0; }
exec 7>>"${P12_LOCK_FILE%.lock}-$NAME.lock"
flock -n 7 || exit 0
rc=0
"$@" || rc=$?  # the command inherits fds 7 and 8, so both locks last as long as it runs, even if this wrapper is killed
# Only the nightly backup: reminders run every 15 minutes and would send an email each time.
if (( rc )) && [[ "$NAME" == backup ]]; then
  "$(dirname "${BASH_SOURCE[0]}")/manage.sh" job_failed "$NAME" "$rc" \
    || echo "$(date -u +%FT%TZ) $NAME: FAILED, and the alert email could not be sent" >&2
fi
exit "$rc"
