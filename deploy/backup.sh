#!/usr/bin/env bash
# Nightly backup for Project12: the PostgreSQL database and the members' photo files that belong to it. Adapted from
# Dogear's scripts/backup_database.sh (dogear @258c3c4). Reads the env file as data (KEY=VALUE lines), never as shell.
#   deploy/backup.sh [ENV_FILE]   (default $P12_ENV_FILE, else project12.env beside the checkout: deploy/_env.sh)
#
#   project12-<time>.dump[.gpg]        a database dump that is complete: its photos, if any, are in the file below
#   project12-<time>.photos.tar.gpg    exactly the photo files that dump refers to; never written unencrypted
#   project12-<time>.dbonly.dump[.gpg] a database dump without its photos, because that part failed or was not asked for
#
# Photos: both files describe one moment (see take_snapshot). Without P12_BACKUP_GPG_RECIPIENT, or when a photo is
# missing, there is no archive and the script fails. Nothing unencrypted is ever copied off the machine.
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
PHOTOS="${P12_PHOTOS_DIR:-$P12_HOME/project12-photos}"
RECIPIENT="${P12_BACKUP_GPG_RECIPIENT:-}"
REMOTE="${P12_BACKUP_RCLONE_REMOTE:-}"
# Never more than this off-machine, everything in that folder counted, so that a free storage plan stays free.
MAX_REMOTE_MB="${P12_BACKUP_REMOTE_MAX_MB:-5000}"
[[ "$MAX_REMOTE_MB" =~ ^[1-9][0-9]{0,8}$ ]] || { echo "backup: P12_BACKUP_REMOTE_MAX_MB=$MAX_REMOTE_MB is not a number; using 5000" >&2; MAX_REMOTE_MB=5000; }
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
WORK="$OUT/.backup-work"            # unfinished files; fixed names, so a run that was killed is cleaned up by the next
SNAP="$PHOTOS/.backup-snapshot"     # hard links to the photos of this backup
export PGPASSWORD="${P12_DB_PASSWORD:-}"
PG_ARGS=(--host="${P12_DB_HOST:-127.0.0.1}" --port="${P12_DB_PORT:-5432}" --username="${P12_DB_USER:-project12}"
         --dbname="${P12_DB_NAME:-project12}")
FAILED=0
problem() { echo "backup: FAILED: $*" >&2; FAILED=1; }

mkdir -p "$OUT"
exec 6>>"$OUT/.backup.lock"
flock -n 6 || { echo "backup: another backup is running" >&2; exit 1; }
cleanup() { rm -rf "$WORK" "$SNAP"; }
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
find "$OUT" -maxdepth 1 \( -name 'project12-*.dump*' -o -name 'project12-*.photos.tar*' \) -type f -mmin +"$MAX_MIN" -print -delete
# update.sh's unencrypted copies: the same promise, but always 28 days, however few nightly copies are kept. Not when
# rollback.sh runs this script: it is about to restore one of them.
if [[ -z "${P12_BACKUP_DB_ONLY:-}" ]]; then
  find "$OUT" -maxdepth 1 -name 'predeploy-*.dump' -type f -mmin +"$(( 28 * 1440 - 60 ))" -print -delete
fi
if [[ -n "$REMOTE" ]]; then
  # Really delete where the provider would otherwise keep a trash or hidden version (Google Drive, Backblaze B2).
  export RCLONE_DRIVE_USE_TRASH=false RCLONE_B2_HARD_DELETE=true
  OLD=(--max-depth 1 --min-age "${MAX_MIN}m" --include 'project12-*.dump*' --include 'project12-*.photos.tar*')
  rclone delete "$REMOTE" "${OLD[@]}" || problem "could not delete expired off-machine copies"
  LEFT="$(rclone lsf "$REMOTE" --files-only "${OLD[@]}")" || problem "could not list the off-machine copies"
  [[ -z "$LEFT" ]] || problem "expired off-machine copies are still there: $LEFT"
fi

# ---- one moment for the database and the files --------------------------------------------------------------------
# A photo's files are written before its row commits, never change, and are removed after its row is gone. So the files
# of all rows in a database snapshot are complete when every file is linked just before it, and whatever was added in
# between just after it. Only a photo both added and deleted in that moment can be missing; that is noticed, and a new
# snapshot is taken. A link keeps a file readable here after the app deletes it, until this script removes the link.
ask() { echo "$1" >&"${DB[1]}"; }
close_db() { [[ -z "${DB_PID:-}" ]] || { local pid=$DB_PID; ask '\q' 2>/dev/null || true; wait "$pid" 2>/dev/null || true; }; }
open_db() {
  coproc DB { exec psql -qAtX --set ON_ERROR_STOP=1 "${PG_ARGS[@]}" 6>&-; }
  ask "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; SELECT pg_export_snapshot();"
  read -r -t 60 SNAPSHOT <&"${DB[0]}" || { echo "backup: FAILED: can't read the database" >&2; exit 1; }
}
link_all() {
  rm -rf "$SNAP"
  [[ ! -d "$PHOTOS" ]] || { mkdir "$SNAP"; find "$PHOTOS" -maxdepth 1 -type f -name '*.jpg' -exec cp -l -t "$SNAP" -- {} + 2>/dev/null || true; }
}
link_photos() {  # make sure the files of every photo in this snapshot are linked, or 1
  local has name
  MISSING=0; : > "$WORK/names"
  ask "SELECT to_regclass('photos_progressphoto') IS NOT NULL;"; read -r -t 60 has <&"${DB[0]}" || return 1
  [[ "$has" == t ]] || return 0
  ask "\\o $WORK/names"
  ask "SELECT id || kind FROM photos_progressphoto, (VALUES ('-full.jpg'), ('-thumb.jpg')) k(kind) ORDER BY 1;"
  ask '\o'; ask '\echo listed'; read -r -t 60 has <&"${DB[0]}" && [[ "$has" == listed ]] || return 1
  while IFS= read -r name; do
    [[ -e "$SNAP/$name" ]] || ln -- "$PHOTOS/$name" "$SNAP/$name" 2>/dev/null || true
    [[ -s "$SNAP/$name" ]] || MISSING=$((MISSING + 1))
  done < "$WORK/names"
  (( ! MISSING ))
}
take_snapshot() {
  local try
  if [[ -n "${P12_BACKUP_DB_ONLY:-}" ]]; then open_db; PAIR=0; return; fi
  for try in 1 2 3; do
    link_all
    open_db
    if link_photos; then PAIR=1; return; fi
    (( try == 3 )) || { close_db; sleep 1; }
  done
  PAIR=0; problem "$MISSING photo files are missing or can't be read in $PHOTOS; no photo archive"
}
# Reads stdin. No lock descriptors for gpg: a helper process it leaves running must not keep them.
seal() { if [[ -n "$RECIPIENT" ]]; then gpg --batch --yes --encrypt --recipient "$RECIPIENT" --output "$1.gpg" 6>&- 7>&- 8>&-; else cat > "$1"; fi; }

take_snapshot
NAME="project12-$STAMP"
ARCHIVE=""
if (( PAIR )) && [[ -s "$WORK/names" ]]; then
  need=$(( $(du -sb "$SNAP" | cut -f1) / 1048576 + ${P12_BACKUP_MIN_FREE_MB:-1024} ))
  free=$(( $(df --output=avail -B1 "$OUT" | tail -n 1) / 1048576 ))
  if [[ -z "$RECIPIENT" ]]; then
    PAIR=0; problem "photos are only backed up encrypted; set P12_BACKUP_GPG_RECIPIENT"
  elif (( free < need )); then
    PAIR=0; problem "$free MB free in $OUT, $need MB needed to add the photos; no photo archive"
  elif tar -C "$SNAP" --verbatim-files-from -T "$WORK/names" -cf - | seal "$WORK/$NAME.photos.tar"; then  # any tar warning fails
    ARCHIVE="$NAME.photos.tar.gpg"
  else
    PAIR=0; problem "the photo archive could not be written or encrypted"
  fi
fi
rm -rf "$SNAP"
(( PAIR )) || NAME="$NAME.dbonly"
pg_dump --format=custom --no-owner --no-privileges --lock-wait-timeout=60s --snapshot="$SNAPSHOT" "${PG_ARGS[@]}" | seal "$WORK/$NAME.dump" \
  || { echo "backup: FAILED: the database could not be dumped or encrypted" >&2; exit 1; }
close_db

# ---- publish: the archive first, so a dump without "dbonly" always has its photos ---------------------------------
DUMP="$NAME.dump${RECIPIENT:+.gpg}"
for f in $ARCHIVE "$DUMP"; do
  mv "$WORK/$f" "$OUT/$f"
  echo "backup: wrote $OUT/$f ($(du -h "$OUT/$f" | cut -f1))"
done
[[ -n "$RECIPIENT" ]] || echo "backup: NOT encrypted (P12_BACKUP_GPG_RECIPIENT unset)"
if [[ -z "$REMOTE" ]]; then
  echo "backup: WARNING no off-machine copy (P12_BACKUP_RCLONE_REMOTE unset)"
elif [[ -z "$RECIPIENT" ]]; then
  problem "no off-machine copy: it has to be encrypted; set P12_BACKUP_GPG_RECIPIENT"
elif ! USED="$(rclone size --json "$REMOTE" | grep -oE '"bytes": ?[0-9]+' | grep -oE '[0-9]+')"; then
  problem "no off-machine copy: could not read how much is stored there"
elif (( (USED + $(cd "$OUT" && cat -- $ARCHIVE "$DUMP" | wc -c)) / 1048576 >= MAX_REMOTE_MB )); then
  problem "no off-machine copy: $(( USED / 1048576 )) MB are stored there, and this backup would pass P12_BACKUP_REMOTE_MAX_MB ($MAX_REMOTE_MB)"
else
  for f in $ARCHIVE "$DUMP"; do
    rclone copy "$OUT/$f" "$REMOTE" --no-traverse || { problem "off-machine copy of $f"; break; }
  done
fi
(( ! FAILED )) || { echo "backup: finished WITH FAILURES, see above" >&2; exit 1; }
echo "backup: done"
