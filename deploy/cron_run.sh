#!/usr/bin/env bash
# Wrapper for Project12's scheduled jobs. Holds the release lock SHARED for the job's whole run, so update/rollback
# wait for it, and skips quietly while a release holds it. One run per job name at a time.
#   deploy/cron_run.sh NAME COMMAND [ARGS...]
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_env.sh"
NAME="$1"; shift
[[ "$NAME" =~ ^[a-z0-9-]+$ ]] || die "cron_run: bad job name"
exec 8>>"$P12_LOCK_FILE"
flock -s -n 8 || { echo "$(date -u +%FT%TZ) $NAME: release in progress, skipped"; exit 0; }
exec 7>>"${P12_LOCK_FILE%.lock}-$NAME.lock"
flock -n 7 || exit 0
exec "$@"  # the command inherits fds 7 and 8, so both locks last as long as it runs
