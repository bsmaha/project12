#!/usr/bin/env bash
# Local rehearsal of the whole deploy cycle, nothing on a server: fresh checkout of BASE, install, migrate, serve with
# gunicorn, seed data, backup + restore drill, update.sh to TARGET, refused code-only rollback across migrations,
# rollback.sh --with-db, and health at every step. Needs a local PostgreSQL where the current OS user can run
# `sudo -u postgres psql` (as in CI and the dev container).
#   deploy/rehearse.sh BASE [TARGET]      e.g. deploy/rehearse.sh cd18b02 HEAD
set -euo pipefail
BASE="$1"; TARGET="${2:-HEAD}"
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/p12-rehearse.XXXXXX")"
PORT="${REHEARSE_PORT:-8499}"; DB="p12_rehearse"; ROLE="p12_rehearse"; PW="rehearse-$RANDOM$RANDOM"
VENV="${P12_VENV:-$SRC/.venv}"
pg() { sudo -u postgres psql -qtAX -p "${PGPORT:-5432}" "$@"; }
cleanup() { kill $(jobs -p) 2>/dev/null || true; [[ -f "$WORK/gunicorn.pid" ]] && kill "$(cat "$WORK/gunicorn.pid")" 2>/dev/null || true
            pg -c "DROP DATABASE IF EXISTS $DB" -c "DROP ROLE IF EXISTS $ROLE" >/dev/null 2>&1 || true; rm -rf "$WORK"; }
trap cleanup EXIT
step() { printf '\n== %s\n' "$*"; }

step "database and role (CREATEDB, for the restore drill)"
pg -c "DROP DATABASE IF EXISTS $DB" -c "DROP ROLE IF EXISTS $ROLE"
pg -c "CREATE ROLE $ROLE LOGIN CREATEDB PASSWORD '$PW'" -c "CREATE DATABASE $DB OWNER $ROLE"

step "checkout $BASE"
git clone --quiet "$SRC" "$WORK/app"
git -C "$WORK/app" checkout --quiet --detach "$(git -C "$SRC" rev-parse "$BASE")"
git -C "$WORK/app" remote set-url origin "$SRC"
cat > "$WORK/project12.env" <<ENV
P12_SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')
P12_ALLOWED_HOSTS=project12.example
P12_CSRF_TRUSTED_ORIGINS=https://project12.example
P12_PUBLIC_BASE_URL=https://project12.example
P12_BEHIND_TLS_PROXY=1
P12_DB_NAME=$DB
P12_DB_USER=$ROLE
P12_DB_PASSWORD=$PW
P12_DB_HOST=127.0.0.1
P12_DB_PORT=${PGPORT:-5432}
P12_PORT=$PORT
P12_FROM_EMAIL=Project12 <noreply@project12.example>
ENV
chmod 600 "$WORK/project12.env"
cat > "$WORK/stop.sh" <<SH
#!/usr/bin/env bash
echo "\$(date +%s.%N) stopped" >> "$WORK/events.log"
pid="\$(cat "$WORK/gunicorn.pid" 2>/dev/null)" || exit 0
kill "\$pid" 2>/dev/null || exit 0
for _ in \$(seq 1 50); do kill -0 "\$pid" 2>/dev/null || exit 0; sleep 0.2; done
echo "gunicorn did not stop" >&2; exit 1
SH
cat > "$WORK/start.sh" <<SH
#!/usr/bin/env bash
cd "$WORK/app"
set -a; while IFS= read -r l; do k="\${l%%=*}"; [[ "\$k" =~ ^P12_ ]] && export "\$k=\${l#*=}"; done < "$WORK/project12.env"; set +a
"$VENV/bin/gunicorn" config.wsgi:application --bind 127.0.0.1:$PORT --workers 1 --daemon --pid "$WORK/gunicorn.pid" --forwarded-allow-ips 127.0.0.1
SH
chmod +x "$WORK/stop.sh" "$WORK/start.sh"
export P12_ENV_FILE="$WORK/project12.env" P12_APP="$WORK/app" P12_VENV="$VENV" P12_BACKUP_DIR="$WORK/backups" \
       P12_STOP_CMD="$WORK/stop.sh" P12_START_CMD="$WORK/start.sh" P12_LOCK_FILE="$WORK/release.lock"
D="$WORK/app/deploy"
S="$SRC/deploy"
fail() { echo "REHEARSAL FAILED: $*" >&2; exit 1; }
head_is() { [[ "$(git -C "$WORK/app" rev-parse HEAD)" == "$1" ]] || fail "checkout moved to $(git -C "$WORK/app" rev-parse HEAD)"; }
serving() { healthy || fail "not serving"; }
expect_refused() { local what="$1"; shift; if "$@" >"$WORK/out" 2>&1; then cat "$WORK/out"; fail "$what was not refused"; fi
                   sed 's/^/    /' "$WORK/out"; echo "refused: $what"; }
stops() { grep -c stopped "$WORK/events.log" 2>/dev/null || true; }
BASE_SHA="$(git -C "$SRC" rev-parse "$BASE")"; TARGET_SHA="$(git -C "$SRC" rev-parse "$TARGET")"

step "first install (runbook step 4) and start"
(cd "$WORK/app" && "$D/manage.sh" migrate --noinput -v0 && "$D/manage.sh" createcachetable && "$D/manage.sh" load_catalog >/dev/null \
  && "$D/manage.sh" collectstatic --noinput -v0)
"$WORK/start.sh"
source "$SRC/deploy/_env.sh"; healthy && echo "health ok at base"

step "seed a trainee"
"$D/manage.sh" shell -c "
from accounts.models import User, Profile
from training import planner
u = User.objects.create_user('rehearse@example.com', 'a-long-test-password'); Profile.objects.create(user=u, equipment=['low_bar', 'band'])
planner.start_plan(u, u.profile.today()); print('seeded user', u.pk)"

applied() { "$D/manage.sh" shell -c "
from django.db import connection
with connection.cursor() as c:
    c.execute('select app, name from django_migrations order by app, name'); print(';'.join(f'{a}.{n}' for a, n in c.fetchall()))
print('|' + ','.join(sorted(connection.introspection.table_names())))" | tail -2 | tr -d '\n'; }
BASE_SCHEMA="$(applied)"

step "backup and restore drill"
mkdir -p "$WORK/backups"
P12_BACKUP_DIR="$WORK/backups" "$SRC/deploy/backup.sh" "$WORK/project12.env"
PGHOST=127.0.0.1 PGUSER=$ROLE PGPASSWORD=$PW PGDATABASE=$DB "$SRC/deploy/restore_drill.sh" "$WORK/backups" "${PGPORT:-5432}"

step "scheduled jobs: run when no release is under way, skip while one is"
"$S/cron_run.sh" probe touch "$WORK/probe-ran"; [[ -f "$WORK/probe-ran" ]] || fail "job did not run"
flock -x "$WORK/release.lock" sleep 15 & HOLDER=$!; sleep 0.5
"$S/cron_run.sh" probe touch "$WORK/probe-skipped"; [[ ! -f "$WORK/probe-skipped" ]] || fail "job ran during a release"
echo "job skipped while the release lock was held"

step "a second release is refused while one holds the lock"
n="$(stops)"
expect_refused "concurrent update" env P12_LOCK_WAIT=1 "$S/update.sh" "$TARGET_SHA"
kill "$HOLDER"; wait "$HOLDER" 2>/dev/null || true
head_is "$BASE_SHA"; [[ "$(stops)" == "$n" ]] || fail "service was stopped"; serving

step "a moving ref that can't be fetched is refused"
git -C "$WORK/app" remote set-url origin "$WORK/no-such-remote"
expect_refused "unfetchable origin/HEAD" "$S/update.sh" origin/HEAD
head_is "$BASE_SHA"; serving

step "a database that isn't Project12's is refused before anything stops"
n="$(stops)"
expect_refused "update against the postgres database" env P12_DB_NAME=postgres "$S/update.sh" "$TARGET_SHA"
[[ "$(stops)" == "$n" ]] || fail "service was stopped"; head_is "$BASE_SHA"; serving

step "a failure after stopping but before any change starts the old release again"
touch "$WORK/not-a-dir"
expect_refused "update with an unusable backup directory" env P12_BACKUP_DIR="$WORK/not-a-dir/x" "$S/update.sh" "$TARGET_SHA"
head_is "$BASE_SHA"; [[ ! -s "$WORK/backups/releases.log" ]] || fail "a release was recorded"; serving

step "update to $TARGET (pinned SHA with fetch failing; waits for a running job first)"
"$S/cron_run.sh" slowjob bash -c "sleep 4; echo \"\$(date +%s.%N) job-finished\" >> '$WORK/events.log'" & JOB=$!; sleep 0.5
"$S/update.sh" "$TARGET_SHA"
wait "$JOB"
[[ "$(grep -E 'job-finished|stopped' "$WORK/events.log" | tail -n 2 | head -n 1)" == *job-finished ]] \
  || fail "the service stopped before the running job finished"
echo "the update waited for the running job before stopping the service"
head_is "$TARGET_SHA"; serving
"$D/manage.sh" shell -c "from accounts.models import User; assert User.objects.filter(email='rehearse@example.com').exists(); print('data kept')"
"$D/manage.sh" shell -c "
from accounts.models import User
from training import adjust, planner
u = User.objects.get(email='rehearse@example.com')
adjust.suggestions(u); planner.ensure_horizon(u)
try:
    from training import engine
except ImportError:
    engine = None
if engine:
    assert engine.stage_status(u)['decision'], 'no decision for an account made on the base release'
print('an account made on the base release still plans and suggests')"
"$D/manage.sh" shell -c "
from training import catalog
from training.models import Exercise, ExerciseAlternative
missing = {e['slug'] for e in catalog.EXERCISES} - set(Exercise.objects.values_list('slug', flat=True))
assert not missing, f'the update did not load {missing}'
assert ExerciseAlternative.objects.count() == len(catalog.ALTERNATIVES), 'the update did not load the alternatives'
print('the update loaded the exercises of this release')"
"$D/manage.sh" shell -c "
try:
    from wellness.models import ModuleSetting
except ImportError:
    print('no optional features in this release')
else:
    assert not ModuleSetting.objects.exists(), 'the update turned an optional feature on'
    print('the update turned no optional feature on')"
git -C "$WORK/app" remote set-url origin "$SRC"

if [[ -n "$(git -C "$SRC" diff --name-only "$BASE_SHA" "$TARGET_SHA" -- '*/migrations/*.py')" ]]; then
  step "code-only rollback across migrations is refused"
  set +e; "$S/rollback.sh"; rc=$?; set -e
  [[ $rc -eq 2 ]] || fail "expected exit 2 from a code-only rollback across migrations, got $rc"
else
  step "code-only rollback (no migrations in this update), then update again"
  "$S/rollback.sh"; head_is "$BASE_SHA"; serving
  "$S/update.sh" "$TARGET_SHA"
fi
head_is "$TARGET_SHA"; serving

step "restore into a database that isn't Project12's is refused"
expect_refused "rollback --with-db against the postgres database" env P12_DB_NAME=postgres "$S/rollback.sh" --with-db
head_is "$TARGET_SHA"; serving

step "after 28 days the pre-update dump is gone and a rollback with it is refused, with nothing stopped"
DUMP="$(tail -n 1 "$WORK/backups/releases.log" | cut -d' ' -f4)"; cp -p "$DUMP" "$WORK/kept.dump"
touch -d '28 days ago' "$DUMP"; "$S/backup.sh" "$WORK/project12.env" >/dev/null
[[ ! -e "$DUMP" ]] || fail "the nightly backup kept an expired pre-update dump"
n="$(stops)"
expect_refused "rollback --with-db without its dump" "$S/rollback.sh" --with-db
[[ "$(stops)" == "$n" ]] || fail "service was stopped"; head_is "$TARGET_SHA"; serving
mv "$WORK/kept.dump" "$DUMP"; touch -d '28 days ago' "$DUMP"  # due, but tonight's job hasn't run: still restorable

step "rollback with database restore"
"$S/rollback.sh" --with-db
check_base() {
  "$D/manage.sh" shell -c "
from django.db import connection
from accounts.models import User
assert User.objects.filter(email='rehearse@example.com').exists(), 'user lost'
print('data back at base')"
  [[ "$(applied)" == "$BASE_SCHEMA" ]] || fail "migrations or tables differ from base after rollback"
  echo "schema back at base (same applied migrations and tables)"
  "$D/manage.sh" migrate --check >/dev/null && echo "migrations match the rolled-back code"
}
head_is "$BASE_SHA"; serving; check_base

step "a failure part-way through an update leaves the service stopped; rollback recovers"
expect_refused "update with a broken virtualenv" env P12_VENV="$WORK/no-venv" "$S/update.sh" "$TARGET_SHA"
! healthy || fail "service should be left stopped"
echo "service left stopped"
"$S/rollback.sh" --with-db
head_is "$BASE_SHA"; serving; check_base

step "an update that starts but fails its health check can be rolled back"
expect_refused "update with a failing health check" env P12_HEALTH_URL="http://127.0.0.1:1/health" "$S/update.sh" "$TARGET_SHA"
head_is "$TARGET_SHA"
"$S/rollback.sh" --with-db
head_is "$BASE_SHA"; serving; check_base

echo; echo "REHEARSAL PASSED"
