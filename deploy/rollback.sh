#!/usr/bin/env bash
# Return to the release before the last update (from releases.log), under the Project12 release lock.
#   deploy/rollback.sh             code only; refused if the update changed migrations
#   deploy/rollback.sh --with-db   also restore the pre-deploy dump: anything written since the update is LOST from the
#                                  live database (a fresh backup of it is taken first). Possible for 28 days after the
#                                  update; then the nightly backup deletes the dump
set -euo pipefail
umask 077
source "$(dirname "${BASH_SOURCE[0]}")/_env.sh"
WITH_DB=0; [[ "${1:-}" == "--with-db" ]] && WITH_DB=1
release_lock rollback
[[ -s "$P12_RELEASES" ]] || die "rollback: no releases.log; nothing to roll back to"
read -r _when PREV NEW DUMP < <(tail -n 1 "$P12_RELEASES")
[[ "$DUMP" != "rollback" ]] || die "rollback: the last entry is already a rollback; deploy forward with update.sh"
cd "$P12_APP"
[[ "$(git rev-parse HEAD)" == "$NEW" ]] || die "rollback: running $(git rev-parse --short HEAD), last update was to ${NEW:0:12}; refusing"
CHANGED="$(git diff --name-only "$PREV" "$NEW" -- '*/migrations/*.py')"
if [[ -n "$CHANGED" && $WITH_DB -eq 0 ]]; then
  echo "rollback: the update changed migrations:" >&2; echo "$CHANGED" >&2
  echo "rollback: old code may not run on the new schema. Re-run with --with-db to restore $DUMP" >&2
  echo "          (sessions logged since the update are lost; take a fresh backup first if they matter)." >&2
  exit 2
fi
if [[ $WITH_DB -eq 1 ]]; then
  [[ -s "$DUMP" ]] || die "rollback: dump $DUMP is missing; the nightly backup deletes it 28 days after the update. Nothing changed"
  # read the whole listing first: `pg_restore | grep -q` under pipefail fails at random (SIGPIPE) once the list is long
  LISTING="$(pg_restore --list "$DUMP")" || die "rollback: $DUMP can't be read"
  grep -q ' TABLE public training_scheduledsession ' <<<"$LISTING" || die "rollback: $DUMP is not a Project12 dump"
  FORGET="$(cat "$(dirname "$0")/forget_drive_access.sql")" || die "rollback: forget_drive_access.sql is missing. Nothing changed"
  verify_db rollback
fi

PHASE=unchanged
on_exit() {
  local rc=$?
  [[ $rc -eq 0 || "$PHASE" == done ]] && return
  if [[ "$PHASE" == unchanged ]]; then
    echo "rollback: failed before anything changed; starting $NEW again" >&2
    svc_start && healthy && echo "rollback: $NEW is serving again" >&2
  else
    echo "rollback: failed part-way; the service is left STOPPED. See the messages above." >&2
  fi
}
trap on_exit EXIT

svc_stop  # no web worker writes while the snapshot is taken and the database is replaced
if [[ $WITH_DB -eq 1 ]]; then
  # Told what it is for, so that it doesn't delete the pre-update copy this rollback is about to restore.
  if P12_BACKUP_BEFORE_ROLLBACK=1 "$(dirname "$0")/backup.sh" "$P12_ENV_FILE" >/dev/null; then
    echo "rollback: took a backup of the current state first"
  else
    echo "rollback: WARNING the backup of the current state reported a failure (see above); continuing" >&2
  fi
  # pg_restore --clean cannot drop tables the dump does not know about (ones the update added), so drop the app
  # role's objects in THIS database and load the dump in ONE transaction: any error leaves it exactly as it was.
  { echo "DROP OWNED BY CURRENT_USER;"
    pg_restore --no-owner --no-privileges --file=- "$DUMP"
    echo "RESET search_path;"  # the dump empties it
    echo "$FORGET"
  } | psql --quiet --set ON_ERROR_STOP=1 --single-transaction "${PG_ARGS[@]}" --dbname="$P12_DB_NAME" >/dev/null
  echo "rollback: database restored from $DUMP"
fi
PHASE=changed
git checkout --quiet --detach "$PREV"
"$P12_VENV/bin/pip" install --quiet -r requirements.txt
[[ $WITH_DB -eq 1 ]] || manage load_catalog  # the restored database already has the older exercises
manage collectstatic --noinput --verbosity 0
svc_start
printf '%s %s %s %s\n' "$(date -u +%FT%TZ)" "$NEW" "$PREV" "rollback" >> "$P12_RELEASES"
PHASE=done
healthy || die "rollback: started, but /health did not answer ok"
echo "rollback: healthy at $PREV"
