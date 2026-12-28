#!/usr/bin/env bash
# Restore the newest backup into a throwaway database, count rows, drop it. Same idea as Dogear's
# scripts/restore_drill.sh: a backup never restored is a guess. Never touches the live database.
# Needs a role allowed to CREATE DATABASE (run as postgres, or grant CREATEDB to the role), and for encrypted backups
# the private key. Keep that key off the server and run the drill where the key is, on a copy of the backups.
#   deploy/restore_drill.sh [BACKUP_DIR] [PGPORT]
set -euo pipefail
umask 077
P12_HOME="${P12_HOME:-$(dirname "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)")}"
DIR="${1:-${P12_BACKUP_DIR:-$P12_HOME/project12-backups}}"
PORT="${2:-5432}"
LATEST="$(find "$DIR" -maxdepth 1 -type f \( -name 'project12-*Z.dump' -o -name 'project12-*Z.dump.gpg' \) | sort | tail -n 1)"
[[ -n "$LATEST" ]] || { echo "drill: no dump in $DIR"; exit 1; }
DB="p12_drill_$(date +%s)_$$"
trap 'dropdb --if-exists -p "$PORT" "$DB"' EXIT
plain() { if [[ "$1" == *.gpg ]]; then gpg --batch --quiet --decrypt "$1"; else cat "$1"; fi; }
sql() { psql -X -p "$PORT" -d "$DB" -v ON_ERROR_STOP=1 -tAc "$1"; }
createdb -p "$PORT" "$DB"
plain "$LATEST" | pg_restore --no-owner --no-privileges -p "$PORT" -d "$DB"
for t in accounts_user training_scheduledsession training_setresult; do
  echo "drill: $t $(sql "select count(*) from $t")"
done
echo "drill: restored $LATEST OK"
