#!/usr/bin/env bash
# Run manage.py with the production env file loaded as data (never sourced as shell code,
# so values with spaces or <> are safe).   deploy/manage.sh migrate
set -euo pipefail
APP="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
P12_HOME="${P12_HOME:-$(dirname "$APP")}"  # layout: see deploy/_env.sh
ENV_FILE="${P12_ENV_FILE:-$P12_HOME/project12.env}"
while IFS= read -r line; do
  k="${line%%=*}"; v="${line#*=}"
  [[ "$k" =~ ^P12_[A-Z0-9_]+$ ]] && export "$k=$v"
done < <(grep -E '^P12_[A-Z0-9_]+=' "$ENV_FILE")
cd "$APP"
exec "${P12_VENV:-$P12_HOME/project12-venv}/bin/python" manage.py "$@"
