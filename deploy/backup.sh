#!/usr/bin/env bash
# Nightly PostgreSQL backup for Project12. Adapted from Dogear's scripts/backup_database.sh
# (dogear @258c3c4): custom-format dump, optional GPG encryption, optional rclone off-site copy,
# local retention. Reads the env file as data (KEY=VALUE lines), never sources it as shell.
#   deploy/backup.sh [ENV_FILE]   (default $P12_ENV_FILE, else project12.env beside the checkout: deploy/_env.sh)
set -euo pipefail
umask 077
P12_HOME="${P12_HOME:-$(dirname "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)")}"
ENV_FILE="${1:-${P12_ENV_FILE:-$P12_HOME/project12.env}}"
while IFS= read -r line; do
  k="${line%%=*}"; v="${line#*=}"
  [[ "$k" =~ ^P12_[A-Z0-9_]+$ ]] && export "$k=$v"
done < <(grep -E '^P12_[A-Z0-9_]+=' "$ENV_FILE")

OUT="${P12_BACKUP_DIR:-$P12_HOME/project12-backups}"
KEEP="${P12_BACKUP_KEEP_DAYS:-30}"
mkdir -p "$OUT"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DUMP="$OUT/project12-$STAMP.dump"
export PGPASSWORD="${P12_DB_PASSWORD:-}"
pg_dump --format=custom --no-owner --no-privileges \
  --host="${P12_DB_HOST:-127.0.0.1}" --port="${P12_DB_PORT:-5432}" \
  --username="${P12_DB_USER:-project12}" --dbname="${P12_DB_NAME:-project12}" --file="$DUMP"
ART="$DUMP"
if [[ -n "${P12_BACKUP_GPG_RECIPIENT:-}" ]]; then
  gpg --batch --yes --encrypt --recipient "$P12_BACKUP_GPG_RECIPIENT" --output "$DUMP.gpg" "$DUMP"
  rm -f "$DUMP"; ART="$DUMP.gpg"
else
  echo "backup: NOT encrypted (P12_BACKUP_GPG_RECIPIENT unset)"
fi
echo "backup: wrote $ART ($(du -h "$ART" | cut -f1))"
if [[ -n "${P12_BACKUP_RCLONE_REMOTE:-}" ]]; then
  rclone copy "$ART" "$P12_BACKUP_RCLONE_REMOTE" --no-traverse
else
  echo "backup: WARNING no off-machine copy (P12_BACKUP_RCLONE_REMOTE unset)"
fi
find "$OUT" -maxdepth 1 -name 'project12-*.dump*' -type f -mtime +"$KEEP" -print -delete
echo "backup: done"
