#!/usr/bin/env bash
# Add Project12's cron lines to the current user's crontab. Idempotent: a line already present is left alone,
# nothing else in the crontab is changed or removed. Run as the service account.   deploy/install_cron.sh [--dry-run]
# Fills crontab.txt's @APP@ with this checkout and @LOGS@ with P12_LOG_DIR (default ~/logs).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP="$(dirname "$HERE")"
LOGS="${P12_LOG_DIR:-$HOME/logs}"
[[ "$APP$LOGS" != *[[:space:]@\|]* ]] || { echo "refused: checkout or log path contains a space, @, \\ or |" >&2; exit 2; }
current="$(crontab -l 2>/dev/null || true)"
add=""
while IFS= read -r line; do
  [[ -z "$line" || "$line" == \#* ]] && continue
  line="${line//@APP@/$APP}"; line="${line//@LOGS@/$LOGS}"
  if grep -qxF -- "$line" <<<"$current"; then echo "present: $line"; else echo "adding:  $line"; add+="$line"$'\n'; fi
done < "$HERE/crontab.txt"
[[ -z "$add" ]] && { echo "nothing to add"; exit 0; }
[[ "${1:-}" == "--dry-run" ]] && { echo "(dry run: crontab not changed)"; exit 0; }
mkdir -p "$LOGS"
{ [[ -n "$current" ]] && printf '%s\n' "$current"; printf '%s' "$add"; } | crontab -
echo "crontab updated"
