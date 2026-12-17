#!/usr/bin/env bash
# Local rehearsal of the whole deploy cycle, nothing on Deddi: fresh checkout of BASE, install, migrate, serve with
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
cleanup() { [[ -f "$WORK/gunicorn.pid" ]] && kill "$(cat "$WORK/gunicorn.pid")" 2>/dev/null || true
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
cat > "$WORK/restart.sh" <<SH
#!/usr/bin/env bash
[[ -f "$WORK/gunicorn.pid" ]] && kill "\$(cat "$WORK/gunicorn.pid")" 2>/dev/null && sleep 1
cd "$WORK/app"
set -a; while IFS= read -r l; do k="\${l%%=*}"; [[ "\$k" =~ ^P12_ ]] && export "\$k=\${l#*=}"; done < "$WORK/project12.env"; set +a
"$VENV/bin/gunicorn" config.wsgi:application --bind 127.0.0.1:$PORT --workers 1 --daemon --pid "$WORK/gunicorn.pid" --forwarded-allow-ips 127.0.0.1
SH
chmod +x "$WORK/restart.sh"
export P12_ENV_FILE="$WORK/project12.env" P12_APP="$WORK/app" P12_VENV="$VENV" P12_BACKUP_DIR="$WORK/backups" \
       P12_RESTART_CMD="$WORK/restart.sh"
D="$WORK/app/deploy"

step "first install (runbook step 4) and start"
(cd "$WORK/app" && "$D/manage.sh" migrate --noinput -v0 && "$D/manage.sh" createcachetable && "$D/manage.sh" load_catalog >/dev/null \
  && "$D/manage.sh" collectstatic --noinput -v0)
"$WORK/restart.sh"
source "$SRC/deploy/_env.sh"; healthy && echo "health ok at base"

step "seed a trainee"
"$D/manage.sh" shell -c "
from accounts.models import User, Profile
from training import planner
u = User.objects.create_user('rehearse@example.com', 'a-long-test-password'); Profile.objects.create(user=u, equipment=['low_bar', 'band'])
planner.start_plan(u, u.profile.today()); print('seeded user', u.pk)"

step "backup and restore drill"
mkdir -p "$WORK/backups"
P12_BACKUP_DIR="$WORK/backups" "$SRC/deploy/backup.sh" "$WORK/project12.env"
PGHOST=127.0.0.1 PGUSER=$ROLE PGPASSWORD=$PW PGDATABASE=$DB "$SRC/deploy/restore_drill.sh" "$WORK/backups" "${PGPORT:-5432}"

step "update to $TARGET"
"$SRC/deploy/update.sh" "$(git -C "$SRC" rev-parse "$TARGET")"
"$D/manage.sh" shell -c "from accounts.models import User; assert User.objects.filter(email='rehearse@example.com').exists(); print('data kept')"

step "code-only rollback across migrations must be refused"
set +e; "$SRC/deploy/rollback.sh"; rc=$?; set -e
[[ $rc -eq 2 ]] && echo "refused as expected" || { [[ $rc -eq 0 ]] && echo "(no migration changes between releases: code rollback ran)"; }
if [[ $rc -eq 2 ]]; then
  step "rollback with database restore"
  "$SRC/deploy/rollback.sh" --with-db
  "$D/manage.sh" shell -c "
from django.db import connection
from accounts.models import User
assert User.objects.filter(email='rehearse@example.com').exists(), 'user lost'
assert 'training_videoreport' not in connection.introspection.table_names(), 'new table survived'
print('schema and data back at base')"
  "$D/manage.sh" migrate --check >/dev/null && echo "migrations match the rolled-back code"
fi
echo; echo "REHEARSAL PASSED"
