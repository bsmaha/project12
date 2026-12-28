#!/usr/bin/env bash
# See the "Before the first release with encrypted backups" checks (deploy/DEPLOY.md) work on the real server BEFORE the release.
# Run as the service account, from a separate checkout of the new release, never from the live one:
#   deploy/server_check.sh look  LIVE_ENV_FILE    read-only: what the live installation has and what is missing
#   deploy/server_check.sh trial LIVE_ENV_FILE    everything look does, then a trial with a made-up member
# The trial never opens the live database or backups. It uses an empty database that an administrator makes
# first (sudo -u postgres createdb -O <P12_DB_USER> <P12_DB_NAME>_trial), a new folder beside this checkout, and a new
# p12-trial-<time>-<number> folder on the off-machine remote, which it removes again, or says so and fails. It sends one real "backup failed" email.
# Needs P12_VENV: a virtualenv with this checkout's requirements.txt. Prints no secrets.
set -euo pipefail
umask 077
PATH="$PATH:/usr/local/bin"  # where rclone's own installer puts it; cron and sudo leave this folder out
MODE="${1:-}"; LIVE_ENV="${2:-}"
[[ "$MODE" =~ ^(look|trial)$ && -r "$LIVE_ENV" ]] || { sed -n '2,10p' "$0" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"
LIVE_HOME="$(cd "$(dirname "$LIVE_ENV")" && pwd)"
live() { local v; v="$(grep -E "^$1=" "$LIVE_ENV" | tail -n 1 || true)"; v="${v#*=}"; echo "${v:-${2:-}}"; }
BAD=0
ok() { echo "ok       $*"; }
bad() { echo "MISSING  $*"; BAD=1; }
you() { echo "YOU      $*"; }

RECIPIENT="$(live P12_BACKUP_GPG_RECIPIENT)"; REMOTE="$(live P12_BACKUP_RCLONE_REMOTE)"
MAX_MB="$(live P12_BACKUP_REMOTE_MAX_MB 5000)"; [[ "$MAX_MB" =~ ^[1-9][0-9]{0,8}$ ]] || MAX_MB=5000  # as in backup.sh
BACKUPS="$(live P12_BACKUP_DIR "$LIVE_HOME/project12-backups")"

echo "== 1. room for 29 nightly copies"
if [[ -d "$BACKUPS" ]]; then ok "on the server: $(df -h --output=avail "$BACKUPS" | tail -n 1 | tr -d ' ') free, $(du -sh "$BACKUPS" | cut -f1) of backups now"
else bad "backup folder $BACKUPS"; fi

echo "== 2. encryption"
if [[ -z "$RECIPIENT" ]]; then bad "P12_BACKUP_GPG_RECIPIENT"
elif ! echo test | gpg --batch --encrypt --recipient "$RECIPIENT" >/dev/null 2>&1; then
  bad "gpg can't encrypt to the key in P12_BACKUP_GPG_RECIPIENT: import the public key and mark it as trusted (gpg --edit-key, trust)"
else
  ok "gpg encrypts to the backup key"
  if gpg --batch --list-secret-keys "$RECIPIENT" >/dev/null 2>&1; then bad "the PRIVATE backup key is on this server; keep it elsewhere only"
  else ok "the private key is not in this account"; fi
fi

echo "== 3. off-machine copy"
if [[ -z "$REMOTE" ]]; then bad "P12_BACKUP_RCLONE_REMOTE"
elif ! rclone lsf "$REMOTE" --max-depth 1 >/dev/null 2>&1; then bad "rclone can't list P12_BACKUP_RCLONE_REMOTE"
else ok "rclone reaches the remote"; rclone about "$REMOTE" 2>/dev/null | sed 's/^/         /' || true
  echo "         $(rclone size "$REMOTE" 2>/dev/null | tail -n 1 || true); uploads stop at $MAX_MB MB"
  if ! OLD="$(rclone lsf "$REMOTE" --dirs-only --include 'p12-trial-*/**')"; then bad "a list of the folders on the remote"
  elif [[ -n "$OLD" ]]; then bad "a clean remote: earlier trials left $(echo $OLD) there; the nightly job doesn't delete those. rclone purge each one"; fi
fi
KEEP="$(live P12_BACKUP_KEEP_DAYS 30)"
if [[ "$KEEP" =~ ^[0-9]+$ ]] && (( 10#$KEEP <= 30 )); then ok "copies are kept $KEEP days"; else bad "P12_BACKUP_KEEP_DAYS is $KEEP; at most 30"; fi
you "check at the storage provider that versions, locks and trash are off or shorter than 30 days"

echo "== 5. nightly job and alert"
if crontab -l 2>/dev/null | grep -v '^#' | grep -q 'cron_run.sh backup .*backup.sh'; then ok "the nightly backup is in the crontab"; else bad "the backup line in the crontab (deploy/install_cron.sh)"; fi
if [[ -n "$(live P12_ADMIN_EMAIL)" && -n "$(live P12_RESEND_API_KEY)" ]]; then ok "an address and a mail key are set for alerts"; else bad "P12_ADMIN_EMAIL and P12_RESEND_API_KEY"; fi

echo "== unencrypted copies made before updates (the first nightly backup of this release deletes those older than 28 days)"
find "$BACKUPS" -maxdepth 1 -name 'predeploy-*.dump' -printf '         %TY-%Tm-%Td %s bytes %f\n' 2>/dev/null | sort || true

if [[ "$MODE" == look ]]; then (( ! BAD )) && echo "look: nothing missing" || echo "look: see MISSING above"; exit "$BAD"; fi

# ---- trial --------------------------------------------------------------------------------------------------------
stop() { echo "trial: FAILED: $*" >&2; exit 1; }
[[ -n "$RECIPIENT" && -n "$REMOTE" ]] || stop "set the backup key and the remote first"
[[ "$(cd "$HERE/.." && pwd)" != "$(cd "$(live P12_APP "$LIVE_HOME/project12-app")" 2>/dev/null && pwd)" ]] || stop "run this from a separate checkout, not the live one"
[[ -x "${P12_VENV:-}/bin/python" ]] || stop "set P12_VENV to a virtualenv for this checkout"
DB="$(live P12_DB_NAME)_trial"; ID="p12-trial-$(date -u +%Y%m%dT%H%M%SZ)-$RANDOM$RANDOM"
HOME_T="$(dirname "$(cd "$HERE/.." && pwd)")/$ID"
FAR="$REMOTE"; [[ "$FAR" == *: || "$FAR" == */ ]] || FAR+="/"; FAR+="$ID"
# The trial's files count toward the same storage plan as the real backups, so the limit is for both together.
USED="$(rclone size --json "$REMOTE" | grep -oE '"bytes": ?[0-9]+' | grep -oE '[0-9]+')" || stop "can't read how much is stored on the remote; nothing was put there"
ROOM_MB=$(( MAX_MB - USED / 1048576 ))
(( ROOM_MB > 10 )) || stop "$(( USED / 1048576 )) MB are stored on the remote and the limit is $MAX_MB MB; the trial needs 10 MB below it. Nothing was put there"
FOLDERS="$(rclone lsf "$REMOTE" --dirs-only)" || stop "can't list the remote; nothing was put there"
! grep -qxF "$ID/" <<<"$FOLDERS" || stop "$FAR already exists; run the trial again"
mkdir "$HOME_T"
cat > "$HOME_T/env" <<ENV
P12_SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')
P12_ALLOWED_HOSTS=localhost
P12_PUBLIC_BASE_URL=https://localhost
P12_BEHIND_TLS_PROXY=1
P12_DB_NAME=$DB
P12_DB_USER=$(live P12_DB_USER)
P12_DB_PASSWORD=$(live P12_DB_PASSWORD)
P12_DB_HOST=$(live P12_DB_HOST 127.0.0.1)
P12_DB_PORT=$(live P12_DB_PORT 5432)
P12_BACKUP_DIR=$HOME_T/backups
P12_LOCK_FILE=$HOME_T/release.lock
P12_BACKUP_GPG_RECIPIENT=$RECIPIENT
P12_BACKUP_RCLONE_REMOTE=$FAR
P12_BACKUP_KEEP_DAYS=30
P12_BACKUP_REMOTE_MAX_MB=$ROOM_MB
P12_PHOTOS_DIR=$HOME_T/no-photos
P12_ADMIN_EMAIL=$(live P12_ADMIN_EMAIL)
P12_FROM_EMAIL=$(live P12_FROM_EMAIL)
P12_RESEND_API_KEY=$(live P12_RESEND_API_KEY)
P12_EMAIL_BACKEND=$(live P12_EMAIL_BACKEND django.core.mail.backends.console.EmailBackend)
ENV
# The same bare environment as cron, so that a missing PATH entry or key folder shows up here.
as_cron() { env -i HOME="$HOME" LOGNAME="$(id -un)" PATH=/usr/bin:/bin SHELL=/bin/sh \
              P12_ENV_FILE="$HOME_T/env" P12_VENV="$P12_VENV" "$HERE/cron_run.sh" backup "$@"; }
UPLOADED=0
clean_remote() {  # believes only a listing that worked and no longer shows the trial's folder
  (( UPLOADED )) || return 0
  local left
  rclone purge "$FAR" || true
  if left="$(rclone lsf "$REMOTE" --dirs-only)" && ! grep -qxF "$ID/" <<<"$left"; then UPLOADED=0; return 0; fi
  echo "trial: FAILED: could not confirm that the trial's files are gone from the remote, and the nightly job doesn't delete them." >&2
  echo "       Run this until it works, then check with rclone lsf:  rclone purge '$FAR'" >&2
  UPLOADED=0; return 1
}
finish() { local rc=$?; rm -rf "$HOME_T/env" "$HOME_T"/release*.lock; clean_remote || rc=1; exit "$rc"; }
trap finish EXIT
export P12_ENV_FILE="$HOME_T/env"

echo "== trial: a made-up member in $DB"
TABLES="$(PGPASSWORD="$(live P12_DB_PASSWORD)" psql -XqtA -h "$(live P12_DB_HOST 127.0.0.1)" -p "$(live P12_DB_PORT 5432)" -U "$(live P12_DB_USER)" -d "$DB" \
  -c "select count(*) from pg_tables where schemaname = 'public'")" || stop "can't open $DB; have it created first"
[[ "$TABLES" == 0 ]] || stop "$DB is not empty; drop and create it again"
"$HERE/manage.sh" migrate --noinput -v0
"$HERE/manage.sh" shell -v0 -c "
from accounts.models import Profile, User
from training import planner
u = User.objects.create_user('trial@example.com', None); Profile.objects.create(user=u, equipment=['low_bar', 'band'])
planner.start_plan(u, u.profile.today())"
ok "a made-up member is in $DB"

echo "== trial 2 and 3. backup as cron runs it, encryption and retention"
echo old > "$HOME_T/project12-test.dump"
touch -d '40 days ago' "$HOME_T/project12-test.dump"  # dated before the copy: re-dating it there can leave a second version
UPLOADED=1
rclone copy "$HOME_T/project12-test.dump" "$FAR"
SEEN="$(rclone lsf "$FAR" --min-age 39d)" || stop "can't list the trial's folder on the remote"
[[ "$SEEN" == project12-test.dump ]] || stop "the remote does not keep file dates, so retention can't work there"
as_cron "$HERE/backup.sh" "$HOME_T/env" > "$HOME_T/backup.log" 2>&1 || { cat "$HOME_T/backup.log"; stop "the backup"; }
grep -qx 'backup: done' "$HOME_T/backup.log" || stop "no 'backup: done'"
SEEN="$(rclone lsf "$FAR")" || stop "can't list the trial's folder on the remote, so deleting old copies is not proven"
[[ "$SEEN" == *.dump.gpg* ]] || stop "the new backup is not in the listing of the remote"
! grep -qxF project12-test.dump <<<"$SEEN" || stop "the 40-day-old file is still on the remote"
ok "the 40-day-old copy is gone from the remote"
rclone copy "$FAR" "$HOME_T/from-remote"
[[ "$(find "$HOME_T/from-remote" -name '*.dump.gpg' | wc -l)" == 1 && "$(find "$HOME_T/from-remote" -type f | wc -l)" == 1 ]] || stop "expected one encrypted backup on the remote"
# Only the public key is here, so gpg lists the outer packets and then can't go on; that is the point.
WANT="$(gpg --batch --with-colons --list-keys "$RECIPIENT" | awk -F: '$1 == "pub" || $1 == "sub" {print $5}')"
for f in "$HOME_T"/from-remote/*.gpg; do
  IDS="$(gpg --batch --list-packets "$f" 2>/dev/null | sed -n 's/^:pubkey enc packet:.* keyid \([0-9A-F]*\).*/\1/p' || true)"
  [[ -n "$IDS" ]] && ! grep -vqxFf <(echo "$WANT") <<<"$IDS" || stop "$(basename "$f") is not encrypted to only your key"
done
ok "the backup came back from the remote, encrypted to your key only"

echo "== trial 5. the alert"
if as_cron false > "$HOME_T/alert.log" 2>&1; then stop "a failing job has to end with an error"; fi
grep -q '^told ' "$HOME_T/alert.log" || { cat "$HOME_T/alert.log"; stop "the alert email was not sent"; }
ok "the mail service accepted the alert"
you "check that the email 'The backup job failed' arrived at P12_ADMIN_EMAIL"

echo "== trial 4. restore, where the private key is"
you "copy $HOME_T/from-remote to that machine and run: deploy/restore_drill.sh <the copy>"
you "afterwards: rm -r $HOME_T, and sudo -u postgres dropdb $DB"
clean_remote || exit 1
ok "the trial's files are gone from the remote"
(( ! BAD )) && echo "trial: passed" || echo "trial: passed, but see MISSING above for the live installation"
exit "$BAD"
