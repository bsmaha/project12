# Shared by the deploy scripts (sourced, not run). Loads P12_* lines from the env file as data, never as shell code.
P12_ENV_FILE="${P12_ENV_FILE:-/home/hashcp/project12.env}"
[[ -r "$P12_ENV_FILE" ]] || { echo "cannot read $P12_ENV_FILE" >&2; exit 1; }
while IFS= read -r line; do
  k="${line%%=*}"; v="${line#*=}"
  [[ "$k" =~ ^P12_[A-Z0-9_]+$ ]] && [[ -z "${!k+x}" ]] && export "$k=$v"  # an already-set variable wins
done < <(grep -E '^P12_[A-Z0-9_]+=' "$P12_ENV_FILE")
P12_APP="${P12_APP:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
P12_VENV="${P12_VENV:-/home/hashcp/project12-venv}"
P12_BACKUP_DIR="${P12_BACKUP_DIR:-/home/hashcp/project12-backups}"
P12_RELEASES="${P12_RELEASES:-$P12_BACKUP_DIR/releases.log}"
P12_RESTART_CMD="${P12_RESTART_CMD:-sudo systemctl restart project12}"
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
