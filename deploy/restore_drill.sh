#!/usr/bin/env bash
# Restore the newest complete backup into a throwaway database and folder, check that every photo in the database has
# its files, count rows, then remove both. Same idea as Dogear's scripts/restore_drill.sh: a backup never restored is a
# guess. Touches neither the live database nor P12_PHOTOS_DIR.
# Needs a role allowed to CREATE DATABASE (run as postgres, or grant CREATEDB to the role), and for encrypted backups
# the private key. Keep that key off the server and run the drill where the key is, on a copy of the backups.
#   deploy/restore_drill.sh [BACKUP_DIR] [PGPORT]
set -euo pipefail
umask 077
P12_HOME="${P12_HOME:-$(dirname "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)")}"
DIR="${1:-${P12_BACKUP_DIR:-$P12_HOME/project12-backups}}"
PORT="${2:-5432}"
# "dbonly" dumps are left out: they have no photos on purpose (deploy/backup.sh).
LATEST="$(find "$DIR" -maxdepth 1 -type f \( -name 'project12-*Z.dump' -o -name 'project12-*Z.dump.gpg' \) | sort | tail -n 1)"
[[ -n "$LATEST" ]] || { echo "drill: no complete dump in $DIR"; exit 1; }
BASE="${LATEST%.gpg}"; ARCHIVE="${BASE%.dump}.photos.tar.gpg"
DB="p12_drill_$(date +%s)_$$"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/p12-drill.XXXXXX")"
trap 'rm -rf "$WORK"; dropdb --if-exists -p "$PORT" "$DB"' EXIT
plain() { if [[ "$1" == *.gpg ]]; then gpg --batch --quiet --decrypt "$1"; else cat "$1"; fi; }
sql() { psql -X -p "$PORT" -d "$DB" -v ON_ERROR_STOP=1 -tAc "$1"; }
createdb -p "$PORT" "$DB"
plain "$LATEST" | pg_restore --no-owner --no-privileges -p "$PORT" -d "$DB"
for t in accounts_user training_scheduledsession training_setresult; do
  echo "drill: $t $(sql "select count(*) from $t")"
done
PHOTOS=0
[[ "$(sql "select to_regclass('photos_progressphoto') is not null")" != t ]] || PHOTOS="$(sql "select count(*) from photos_progressphoto")"
if (( PHOTOS )); then
  [[ -f "$ARCHIVE" ]] || { echo "drill: FAILED: $PHOTOS photos in the database but no $ARCHIVE" >&2; exit 1; }
  mkdir "$WORK/photos"
  plain "$ARCHIVE" | tar -C "$WORK/photos" -xf -
  sql "select id || k from photos_progressphoto, (values ('-full.jpg'), ('-thumb.jpg')) v(k)" | sort > "$WORK/rows"
  (cd "$WORK/photos" && find . -type f -size +0 -printf '%f\n') | sort > "$WORK/files"
  cmp -s "$WORK/rows" "$WORK/files" || { echo "drill: FAILED: the photo files don't match the database" >&2; exit 1; }
fi
echo "drill: photos $PHOTOS, each with its files"
echo "drill: restored $LATEST OK"
