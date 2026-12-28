#!/usr/bin/env bash
# Deploy REF with a way back. Under the Project12 release lock (scheduled jobs finish first and don't start):
#   1. refuse a dirty checkout, a moving ref that could not be fetched, or a database that isn't Project12's,
#   2. stop the Project12 service, dump the database, record "time previous new dump" in releases.log,
#   3. check out REF, install, migrate, collectstatic, check --deploy, 4. start and wait for /health.
# A failure before anything changed starts the old release again. A failure after leaves the service stopped and
# prints the rollback command: nothing is undone automatically.
#   deploy/update.sh REF        REF: full commit SHA (preferred), tag or origin/<branch>
set -euo pipefail
umask 077
source "$(dirname "${BASH_SOURCE[0]}")/_env.sh"
REF="${1:?usage: deploy/update.sh REF}"
release_lock update
cd "$P12_APP"
[[ -z "$(git status --porcelain --untracked-files=no)" ]] || die "update: the checkout has local changes; refusing"
if ! git fetch --quiet origin; then
  [[ "$REF" =~ ^[0-9a-f]{40}$ ]] && git cat-file -e "$REF^{commit}" 2>/dev/null \
    || die "update: fetch failed and '$REF' could have moved; refusing (a full commit SHA already here is allowed)"
  echo "update: fetch failed; $REF is a pinned commit already here"
fi
NEW="$(git rev-parse --verify --quiet "$REF^{commit}")" || die "update: unknown ref $REF"
PREV="$(git rev-parse HEAD)"
[[ "$NEW" != "$PREV" ]] || { echo "update: already at $NEW"; exit 0; }
verify_db update

PHASE=unchanged
on_exit() {
  local rc=$?
  [[ $rc -eq 0 || "$PHASE" == done ]] && return
  if [[ "$PHASE" == unchanged ]]; then
    echo "update: failed before anything changed; starting $PREV again" >&2
    svc_start && healthy && echo "update: $PREV is serving again" >&2
  else
    echo "update: failed part-way; the service is left STOPPED. Inspect, then: $P12_APP/deploy/rollback.sh [--with-db]" >&2
  fi
}
trap on_exit EXIT

svc_stop
mkdir -p "$P12_BACKUP_DIR"
DUMP="$P12_BACKUP_DIR/predeploy-$(date -u +%Y%m%dT%H%M%SZ)-${PREV:0:12}.dump"
pg_dump --format=custom --no-owner --no-privileges "${PG_ARGS[@]}" --dbname="$P12_DB_NAME" --file="$DUMP"
printf '%s %s %s %s\n' "$(date -u +%FT%TZ)" "$PREV" "$NEW" "$DUMP" >> "$P12_RELEASES"
echo "update: $PREV -> $NEW (pre-deploy dump $DUMP)"
PHASE=changed
git checkout --quiet --detach "$NEW"
"$P12_VENV/bin/pip" install --quiet -r requirements.txt
manage migrate --noinput
manage load_catalog  # the exercises, swaps and video candidates of this release
manage createcachetable
manage collectstatic --noinput --verbosity 0
manage check --deploy --fail-level ERROR
svc_start
PHASE=done
healthy || die "update: started, but /health did not answer ok. To go back: $P12_APP/deploy/rollback.sh [--with-db]"
echo "update: healthy at $NEW"
