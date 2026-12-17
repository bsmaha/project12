#!/usr/bin/env bash
# Add Project12's cron lines to the current user's crontab. Idempotent: a line already present is left alone,
# nothing else in the crontab is changed or removed. Run as hashcp.   deploy/install_cron.sh [--dry-run]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
current="$(crontab -l 2>/dev/null || true)"
add=""
while IFS= read -r line; do
  [[ -z "$line" || "$line" == \#* ]] && continue
  if grep -qxF -- "$line" <<<"$current"; then echo "present: $line"; else echo "adding:  $line"; add+="$line"$'\n'; fi
done < "$HERE/crontab.txt"
[[ -z "$add" ]] && { echo "nothing to add"; exit 0; }
[[ "${1:-}" == "--dry-run" ]] && { echo "(dry run: crontab not changed)"; exit 0; }
mkdir -p "$HOME/logs"
{ [[ -n "$current" ]] && printf '%s\n' "$current"; printf '%s' "$add"; } | crontab -
echo "crontab updated"
