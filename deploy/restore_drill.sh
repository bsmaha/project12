#!/usr/bin/env bash
# Restore the newest unencrypted dump into a throwaway database and count rows, then drop it.
# Same idea as Dogear's scripts/restore_drill.sh: a backup never restored is a guess.
# Needs a role allowed to CREATE DATABASE (run as postgres, or grant CREATEDB to the role).
#   deploy/restore_drill.sh [BACKUP_DIR] [PGPORT]
set -euo pipefail
P12_HOME="${P12_HOME:-$(dirname "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)")}"
DIR="${1:-${P12_BACKUP_DIR:-$P12_HOME/project12-backups}}"
PORT="${2:-5432}"
LATEST="$(ls -1t "$DIR"/project12-*.dump 2>/dev/null | head -1 || true)"
[[ -n "$LATEST" ]] || { echo "drill: no unencrypted dump in $DIR (decrypt one first)"; exit 1; }
DB="p12_drill_$(date +%s)"
trap 'dropdb --if-exists -p "$PORT" "$DB"' EXIT
createdb -p "$PORT" "$DB"
pg_restore --no-owner --no-privileges -p "$PORT" -d "$DB" "$LATEST"
for t in accounts_user training_scheduledsession training_setresult; do
  echo "drill: $t $(psql -p "$PORT" -d "$DB" -tAc "select count(*) from $t")"
done
echo "drill: restored $LATEST OK"
