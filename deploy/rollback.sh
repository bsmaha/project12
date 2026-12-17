#!/usr/bin/env bash
# Return to the release before the last update (from releases.log).
#   deploy/rollback.sh             code only; refused if the update changed migrations
#   deploy/rollback.sh --with-db   also restore the pre-deploy dump: anything written since the update is LOST
set -euo pipefail
umask 077
source "$(dirname "${BASH_SOURCE[0]}")/_env.sh"
WITH_DB=0; [[ "${1:-}" == "--with-db" ]] && WITH_DB=1
[[ -s "$P12_RELEASES" ]] || { echo "rollback: no releases.log; nothing to roll back to" >&2; exit 1; }
read -r _when PREV NEW DUMP < <(tail -n 1 "$P12_RELEASES")
[[ "$DUMP" != "rollback" ]] || { echo "rollback: the last entry is already a rollback; deploy forward with update.sh" >&2; exit 1; }
cd "$P12_APP"
[[ "$(git rev-parse HEAD)" == "$NEW" ]] || { echo "rollback: running $(git rev-parse --short HEAD), last update was to ${NEW:0:12}; refusing" >&2; exit 1; }
CHANGED="$(git diff --name-only "$PREV" "$NEW" -- '*/migrations/*.py')"
if [[ -n "$CHANGED" && $WITH_DB -eq 0 ]]; then
  echo "rollback: the update changed migrations:" >&2; echo "$CHANGED" >&2
  echo "rollback: old code may not run on the new schema. Re-run with --with-db to restore $DUMP" >&2
  echo "          (sessions logged since the update are lost; take a fresh backup first if they matter)." >&2
  exit 2
fi
if [[ $WITH_DB -eq 1 ]]; then
  [[ -s "$DUMP" ]] || { echo "rollback: dump $DUMP missing" >&2; exit 1; }
  "$(dirname "$0")/backup.sh" "$P12_ENV_FILE" >/dev/null && echo "rollback: took a backup of the current state first"
  # pg_restore --clean cannot drop tables the dump does not know about (ones the
  # update added), so empty the app role's objects and load the dump in ONE
  # transaction: any error leaves the database exactly as it was.
  { echo "DROP OWNED BY CURRENT_USER;"
    pg_restore --no-owner --no-privileges --file=- "$DUMP"
  } | psql --quiet --set ON_ERROR_STOP=1 --single-transaction "${PG_ARGS[@]}" \
      --dbname="${P12_DB_NAME:-project12}" >/dev/null
  echo "rollback: database restored from $DUMP"
fi
git checkout --quiet --detach "$PREV"
"$P12_VENV/bin/pip" install --quiet -r requirements.txt
manage collectstatic --noinput --verbosity 0
$P12_RESTART_CMD
printf '%s %s %s %s\n' "$(date -u +%FT%TZ)" "$NEW" "$PREV" "rollback" >> "$P12_RELEASES"
healthy && echo "rollback: healthy at $PREV" || { echo "rollback: /health did not answer ok" >&2; exit 1; }
