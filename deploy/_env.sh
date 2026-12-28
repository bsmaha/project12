# Shared by the deploy scripts (sourced, not run). Loads P12_* lines from the env file as data, never as shell code.
#
# Default layout: everything sits beside the checkout, in its parent directory P12_HOME:
#   $P12_HOME/project12-app/   this checkout          $P12_HOME/project12.env         the env file (mode 600)
#   $P12_HOME/project12-venv/  virtualenv             $P12_HOME/project12-backups/    dumps and releases.log
#   $P12_HOME/project12-photos/  members' private photo files (created on first use)
#   $P12_HOME/.project12-release.lock                 $P12_HOME/project12-downloads/  companion APKs
# Set P12_HOME, or any single path below, in the environment (the env file can set all but P12_HOME and P12_ENV_FILE).
P12_HOME="${P12_HOME:-$(dirname "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)")}"
P12_ENV_FILE="${P12_ENV_FILE:-$P12_HOME/project12.env}"
[[ -r "$P12_ENV_FILE" ]] || { echo "cannot read $P12_ENV_FILE" >&2; exit 1; }
while IFS= read -r line; do
  k="${line%%=*}"; v="${line#*=}"
  [[ "$k" =~ ^P12_[A-Z0-9_]+$ ]] && [[ -z "${!k+x}" ]] && export "$k=$v"  # an already-set variable wins
done < <(grep -E '^P12_[A-Z0-9_]+=' "$P12_ENV_FILE")
P12_APP="${P12_APP:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
P12_VENV="${P12_VENV:-$P12_HOME/project12-venv}"
P12_BACKUP_DIR="${P12_BACKUP_DIR:-$P12_HOME/project12-backups}"
P12_RELEASES="${P12_RELEASES:-$P12_BACKUP_DIR/releases.log}"
# Only Project12's own unit is ever stopped or started; nothing else on the server is touched.
P12_STOP_CMD="${P12_STOP_CMD:-sudo systemctl stop project12}"
P12_START_CMD="${P12_START_CMD:-sudo systemctl start project12}"
# One lock for Project12 releases. update/rollback hold it exclusively; scheduled jobs (deploy/cron_run.sh) hold it
# shared, so a release waits for running jobs to finish and no job starts while a release is under way.
P12_LOCK_FILE="${P12_LOCK_FILE:-$P12_HOME/.project12-release.lock}"
P12_HEALTH_URL="${P12_HEALTH_URL:-http://127.0.0.1:${P12_PORT:-8412}/health}"
export PGPASSWORD="${P12_DB_PASSWORD:-}"
PG_ARGS=(--host="${P12_DB_HOST:-127.0.0.1}" --port="${P12_DB_PORT:-5432}" --username="${P12_DB_USER:-project12}")
manage() { (cd "$P12_APP" && "$P12_VENV/bin/python" manage.py "$@"); }
healthy() {
  local host; host="$(cut -d, -f1 <<<"${P12_ALLOWED_HOSTS:-localhost}")"
  for _ in $(seq 1 20); do
    curl -fsS -H "Host: $host" -H "X-Forwarded-Proto: https" "$P12_HEALTH_URL" 2>/dev/null | grep -q '"ok": true' && return 0
    sleep 1
  done
  return 1
}

# Start/stop never pass the lock descriptors on: a server started here must not keep holding the release lock.
svc_stop() { $P12_STOP_CMD 7>&- 8>&- 9>&-; }
svc_start() { $P12_START_CMD 7>&- 8>&- 9>&-; }

die() { echo "$*" >&2; exit 1; }

release_lock() {  # release_lock NAME: take the release lock or refuse (waits up to P12_LOCK_WAIT seconds for jobs)
  exec 9>>"$P12_LOCK_FILE"
  flock -w "${P12_LOCK_WAIT:-900}" 9 || die "$1: another release, or a scheduled job, still holds $P12_LOCK_FILE; refusing"
}

verify_db() {  # verify_db NAME: before stopping anything, prove this is Project12's own database and role
  [[ -n "${P12_DB_NAME:-}" && -n "${P12_DB_USER:-}" ]] || die "$1: P12_DB_NAME and P12_DB_USER must be set in $P12_ENV_FILE"
  local row
  row="$(psql -qtAX -F ' ' --set ON_ERROR_STOP=1 "${PG_ARGS[@]}" --dbname="$P12_DB_NAME" -c "
    SELECT current_database(), current_user, r.rolsuper,
           EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = 'public' AND tablename = 'training_scheduledsession'),
           EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = 'public' AND tablename = 'django_migrations'
                     AND tableowner = current_user)
    FROM pg_roles r WHERE r.rolname = current_user")" || die "$1: cannot connect to $P12_DB_NAME as $P12_DB_USER; nothing changed"
  read -r db role super has_app owns <<<"$row"
  [[ "$db" == "$P12_DB_NAME" && "$role" == "$P12_DB_USER" ]] || die "$1: connected to $db as $role, expected $P12_DB_NAME as $P12_DB_USER"
  [[ "$super" == "f" ]] || die "$1: $role is a superuser; Project12 must use its own unprivileged role"
  [[ "$has_app" == "t" && "$owns" == "t" ]] || die "$1: $db does not look like Project12's database owned by $role; refusing"
}
