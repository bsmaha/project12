#!/usr/bin/env bash
# Run manage.py with the production env file loaded as data (never sourced as shell code,
# so values with spaces or <> are safe).   deploy/manage.sh migrate
set -euo pipefail
ENV_FILE="${P12_ENV_FILE:-/home/hashcp/project12.env}"
APP="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
while IFS= read -r line; do
  k="${line%%=*}"; v="${line#*=}"
  [[ "$k" =~ ^P12_[A-Z0-9_]+$ ]] && export "$k=$v"
done < <(grep -E '^P12_[A-Z0-9_]+=' "$ENV_FILE")
cd "$APP"
exec "${P12_VENV:-/home/hashcp/project12-venv}/bin/python" manage.py "$@"
