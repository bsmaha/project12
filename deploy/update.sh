#!/usr/bin/env bash
# Deploy REF (branch, tag or commit; default origin/main) with a way back:
#   1. dump the database (pre-deploy backup), 2. record "time previous new dump" in releases.log,
#   3. check out REF, install, migrate, collectstatic, check --deploy, 4. restart and wait for /health.
# If health fails, nothing is undone automatically: run deploy/rollback.sh (it prints the exact command).
#   deploy/update.sh [REF]
set -euo pipefail
umask 077
source "$(dirname "${BASH_SOURCE[0]}")/_env.sh"
REF="${1:-origin/main}"
cd "$P12_APP"
[[ -z "$(git status --porcelain --untracked-files=no)" ]] || { echo "update: the checkout has local changes; refusing" >&2; exit 1; }
git fetch --quiet origin || echo "update: fetch failed; using refs already here"
NEW="$(git rev-parse --verify "$REF^{commit}")"
PREV="$(git rev-parse HEAD)"
[[ "$NEW" != "$PREV" ]] || { echo "update: already at $NEW"; exit 0; }
mkdir -p "$P12_BACKUP_DIR"
DUMP="$P12_BACKUP_DIR/predeploy-$(date -u +%Y%m%dT%H%M%SZ)-${PREV:0:12}.dump"
pg_dump --format=custom --no-owner --no-privileges "${PG_ARGS[@]}" --dbname="${P12_DB_NAME:-project12}" --file="$DUMP"
printf '%s %s %s %s\n' "$(date -u +%FT%TZ)" "$PREV" "$NEW" "$DUMP" >> "$P12_RELEASES"
echo "update: $PREV -> $NEW (pre-deploy dump $DUMP)"
git checkout --quiet --detach "$NEW"
"$P12_VENV/bin/pip" install --quiet -r requirements.txt
manage migrate --noinput
manage createcachetable
manage collectstatic --noinput --verbosity 0
manage check --deploy --fail-level ERROR
$P12_RESTART_CMD
if healthy; then
  echo "update: healthy at $NEW"
else
  echo "update: /health did not answer ok. To go back: $(dirname "$0")/rollback.sh" >&2
  exit 1
fi
