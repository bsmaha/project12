#!/usr/bin/env bash
# Nightly PostgreSQL backup for Project12. Adapted from Dogear's scripts/backup_database.sh (dogear @258c3c4). Reads the
# env file as data (KEY=VALUE lines), never as shell.
#   deploy/backup.sh [ENV_FILE]   (default $P12_ENV_FILE, else project12.env beside the checkout: deploy/_env.sh)
#
# Writes project12-<time>.dump, or .dump.gpg with P12_BACKUP_GPG_RECIPIENT. Nothing unencrypted is ever copied off the
# machine. Members' progress photos are not here: they are only in their own Google Drive.
# Retention: every copy, here and off-machine, is gone within P12_BACKUP_KEEP_DAYS (at most 30, as the privacy page says).
# That includes the copies update.sh makes before each update (predeploy-*.dump), which go after 28 days.
set -euo pipefail
umask 077
PATH="$PATH:/usr/local/bin"  # where rclone's own installer puts it; cron and sudo leave this folder out
P12_HOME="${P12_HOME:-$(dirname "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)")}"
ENV_FILE="${1:-${P12_ENV_FILE:-$P12_HOME/project12.env}}"
while IFS= read -r line; do
  k="${line%%=*}"; v="${line#*=}"
  [[ "$k" =~ ^P12_[A-Z0-9_]+$ ]] && export "$k=$v"
done < <(grep -E '^P12_[A-Z0-9_]+=' "$ENV_FILE")

OUT="${P12_BACKUP_DIR:-$P12_HOME/project12-backups}"
RECIPIENT="${P12_BACKUP_GPG_RECIPIENT:-}"
REMOTE="${P12_BACKUP_RCLONE_REMOTE:-}"
# Never more than this off-machine, everything in that folder counted, so that a free storage plan stays free.
MAX_REMOTE_MB="${P12_BACKUP_REMOTE_MAX_MB:-5000}"
[[ "$MAX_REMOTE_MB" =~ ^[1-9][0-9]{0,8}$ ]] || { echo "backup: P12_BACKUP_REMOTE_MAX_MB=$MAX_REMOTE_MB is not a number; using 5000" >&2; MAX_REMOTE_MB=5000; }
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
WORK="$OUT/.backup-work"            # unfinished files; fixed names, so a run that was killed is cleaned up by the next
export PGPASSWORD="${P12_DB_PASSWORD:-}"
PG_ARGS=(--host="${P12_DB_HOST:-127.0.0.1}" --port="${P12_DB_PORT:-5432}" --username="${P12_DB_USER:-project12}"
         --dbname="${P12_DB_NAME:-project12}")
FAILED=0
problem() { echo "backup: FAILED: $*" >&2; FAILED=1; }

mkdir -p "$OUT"
exec 6>>"$OUT/.backup.lock"
flock -n 6 || { echo "backup: another backup is running" >&2; exit 1; }
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT
cleanup
mkdir "$WORK"

# ---- retention: first, so a failing backup never keeps old copies alive -------------------------------------------
KEEP="${P12_BACKUP_KEEP_DAYS:-30}"
if ! [[ "$KEEP" =~ ^[0-9]{1,4}$ ]] || (( 10#$KEEP > 30 )); then
  echo "backup: P12_BACKUP_KEEP_DAYS=$KEEP is not a number up to 30; using 30" >&2; KEEP=30
fi
# Two days early, in minutes (find -mtime rounds to whole days): one for the wait until the next run, one for a missed run.
MAX_MIN=$(( (10#$KEEP - 2) * 1440 - 60 )); (( MAX_MIN >= 720 )) || MAX_MIN=720
find "$OUT" -maxdepth 1 -name 'project12-*.dump*' -type f -mmin +"$MAX_MIN" -print -delete
# update.sh's unencrypted copies: the same promise, but always 28 days, however few nightly copies are kept. Not when
# rollback.sh runs this script: it is about to restore one of them.
if [[ -z "${P12_BACKUP_BEFORE_ROLLBACK:-}" ]]; then
  find "$OUT" -maxdepth 1 -name 'predeploy-*.dump' -type f -mmin +"$(( 28 * 1440 - 60 ))" -print -delete
fi
if [[ -n "$REMOTE" ]]; then
  # Really delete where the provider would otherwise keep a trash or hidden version (Google Drive, Backblaze B2).
  export RCLONE_DRIVE_USE_TRASH=false RCLONE_B2_HARD_DELETE=true
  OLD=(--max-depth 1 --min-age "${MAX_MIN}m" --include 'project12-*.dump*')
  rclone delete "$REMOTE" "${OLD[@]}" || problem "could not delete expired off-machine copies"
  LEFT="$(rclone lsf "$REMOTE" --files-only "${OLD[@]}")" || problem "could not list the off-machine copies"
  [[ -z "$LEFT" ]] || problem "expired off-machine copies are still there: $LEFT"
fi

# ---- the dump: into the work folder first, so an unfinished one is never taken for a backup ----------------------
# No lock descriptor for gpg: a helper process it leaves running must not keep it.
seal() { if [[ -n "$RECIPIENT" ]]; then gpg --batch --yes --encrypt --recipient "$RECIPIENT" --output "$1" 6>&-; else cat > "$1"; fi; }
DUMP="project12-$STAMP.dump${RECIPIENT:+.gpg}"
pg_dump --format=custom --no-owner --no-privileges --lock-wait-timeout=60s "${PG_ARGS[@]}" | seal "$WORK/$DUMP" \
  || { echo "backup: FAILED: the database could not be dumped or encrypted" >&2; exit 1; }
mv "$WORK/$DUMP" "$OUT/$DUMP"
echo "backup: wrote $OUT/$DUMP ($(du -h "$OUT/$DUMP" | cut -f1))"
[[ -n "$RECIPIENT" ]] || echo "backup: NOT encrypted (P12_BACKUP_GPG_RECIPIENT unset)"
if [[ -z "$REMOTE" ]]; then
  echo "backup: WARNING no off-machine copy (P12_BACKUP_RCLONE_REMOTE unset)"
elif [[ -z "$RECIPIENT" ]]; then
  problem "no off-machine copy: it has to be encrypted; set P12_BACKUP_GPG_RECIPIENT"
elif ! USED="$(rclone size --json "$REMOTE" | grep -oE '"bytes": ?[0-9]+' | grep -oE '[0-9]+')"; then
  problem "no off-machine copy: could not read how much is stored there"
elif (( (USED + $(wc -c < "$OUT/$DUMP")) / 1048576 >= MAX_REMOTE_MB )); then
  problem "no off-machine copy: $(( USED / 1048576 )) MB are stored there, and this backup would pass P12_BACKUP_REMOTE_MAX_MB ($MAX_REMOTE_MB)"
else
  rclone copy "$OUT/$DUMP" "$REMOTE" --no-traverse || problem "off-machine copy of $DUMP"
fi
(( ! FAILED )) || { echo "backup: finished WITH FAILURES, see above" >&2; exit 1; }
echo "backup: done"
