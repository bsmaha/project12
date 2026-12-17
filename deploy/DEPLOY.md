# Deploying Project12 to project12.hashcp.com (Deddi) — personal testing

Nothing here has been run on Deddi yet. Commands are for the owner, run over SSH.
Secrets go into `/home/hashcp/project12.env` on the server and nowhere else.
**Every install step below refuses to overwrite an existing file**; if one says "exists", compare it by hand
(`diff`) and decide. Public signup stays closed throughout; donations stay off.

## Layout (nothing private inside the docroot)

| Path | What |
|---|---|
| `/home/hashcp/project12/` | cPanel docroot. Holds **only** `.htaccess` (Option A) or nothing (Option B). |
| `/home/hashcp/project12-app/` | git checkout (source) |
| `/home/hashcp/project12-venv/` | virtualenv (Python 3.12) |
| `/home/hashcp/project12.env` | secrets, mode 600 |
| `/home/hashcp/project12-backups/` | nightly dumps, mode 700 |
| `/home/hashcp/project12-downloads/` | Android companion APKs plus `companion.json` (the current release); served only by the signed-in download route |

Static files are served by gunicorn through WhiteNoise, so nothing is copied into the docroot.

## 0. Read-only discovery (change nothing)

```bash
systemctl cat hashcp-sync.service | head -40
```

```bash
ls -la /etc/apache2/conf.d/userdata/ssl/2_4/hashcp/ 2>/dev/null; cat /home/hashcp/account*/.htaccess 2>/dev/null
```

```bash
ss -ltnp | grep -E '127.0.0.1:(84|80)[0-9]{2}'
```

```bash
sudo -u postgres psql -p 5432 -c 'select version()'; sudo -u postgres psql -p 5433 -c 'select version()'
```

```bash
ls -la /home/hashcp/project12
```

```bash
apachectl -M 2>/dev/null | grep -E 'proxy_module|proxy_http|headers_module|rewrite_module'
```

Record before changing anything:

| Question | Decides |
|---|---|
| How account.hashcp.com reaches its app (userdata include or `.htaccess` `[P]`) | Option A or B in step 6 |
| Is 127.0.0.1:8412 free? | else pick another port and use it in the env file, `.htaccess`/userdata and `curl` checks |
| Which PostgreSQL instance and port | `P12_DB_PORT` |
| Is `/home/hashcp/project12` empty apart from cPanel's defaults? | nothing private ever goes in it |
| Does the proxy **set** (not append) `X-Forwarded-Proto`? | `P12_BEHIND_TLS_PROXY=1` is safe only then; both options below use `RequestHeader set` |

Host spoofing: Django trusts `X-Forwarded-Host` only because gunicorn listens on loopback, and
`P12_ALLOWED_HOSTS` rejects every other host (a spoofed value answers 400; tested).

## 1. Database (as root)

```bash
sudo -u postgres createuser -p 5432 --pwprompt project12
```

```bash
sudo -u postgres createdb -p 5432 -O project12 project12
```

## 2. Code and virtualenv (as hashcp)

```bash
git clone https://github.com/bsmaha/project12.git /home/hashcp/project12-app
```

(Until the PR merges: `git -C /home/hashcp/project12-app checkout claude/ecstatic-keller-r3rb3t`.)

```bash
/usr/bin/python3.12 -m venv /home/hashcp/project12-venv && /home/hashcp/project12-venv/bin/pip install -r /home/hashcp/project12-app/requirements.txt
```

## 3. Secrets (as hashcp)

```bash
[ -e /home/hashcp/project12.env ] && echo "exists: not touched" || install -m 600 /home/hashcp/project12-app/deploy/project12.env.example /home/hashcp/project12.env
```

Edit it. Generate the secret key with:

```bash
/home/hashcp/project12-venv/bin/python -c "import secrets; print(secrets.token_urlsafe(50))"
```

Resend: reuse the existing account only after confirming the sender domain in `P12_FROM_EMAIL`
is verified there; create a separate API key for Project12.

## 4. Initialise (as hashcp)

```bash
cd /home/hashcp/project12-app && deploy/manage.sh check --deploy && deploy/manage.sh migrate && deploy/manage.sh createcachetable && deploy/manage.sh load_catalog && deploy/manage.sh collectstatic --noinput
```

Create your own account (confirmed, staff so you can review videos in /admin/). Signup stays closed:

```bash
/home/hashcp/project12-app/deploy/manage.sh create_owner --email you@example.com --name "Your name" --staff
```

## 5. Service (as root)

```bash
[ -e /etc/systemd/system/project12.service ] && echo "exists: not touched" || { install -m 644 /home/hashcp/project12-app/deploy/project12.service /etc/systemd/system/project12.service && systemctl daemon-reload && systemctl enable --now project12; }
```

```bash
curl -s -H 'Host: project12.hashcp.com' -H 'X-Forwarded-Proto: https' http://127.0.0.1:8412/health
```

Expect `{"ok": true}`.

## 6. Apache proxy — pick the one account.hashcp.com uses

- **Option A** (.htaccess, as hashcp):

```bash
[ -e /home/hashcp/project12/.htaccess ] && echo "exists: not touched" || install -m 644 /home/hashcp/project12-app/deploy/htaccess-proxy /home/hashcp/project12/.htaccess
```

- **Option B** (userdata include, as root): see the header of `deploy/apache-userdata-proxy.conf`; same rule, never overwrite an existing include.

Then confirm the certificate and redirect:

```bash
curl -sI http://project12.hashcp.com/ | head -3; curl -s https://project12.hashcp.com/health
```

Check the sibling sites still answer (account.hashcp.com, hashcp.com).

## 7. Scheduled work (as hashcp)

```bash
install -d -m 700 /home/hashcp/project12-backups && /home/hashcp/project12-app/deploy/install_cron.sh --dry-run
```

```bash
/home/hashcp/project12-app/deploy/install_cron.sh
```

It only adds lines that are missing and leaves the rest of the crontab as it is; running it twice changes nothing.

Run a backup and a restore drill once by hand (`deploy/backup.sh`, then `deploy/restore_drill.sh`
as a role that can create databases).

## 8. First use

1. Sign in at https://project12.hashcp.com/account/login/ with the account from step 4 and finish setup.
2. In /admin/, review the video candidates and approve the ones you want. Nothing is shown until approved.
3. Donations stay **off** for personal testing (both Stripe keys empty). When you decide to enable them later:
   webhook to `https://project12.hashcp.com/stripe/webhook/` for `checkout.session.completed`,
   `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed` and `checkout.session.expired`.
   A donation is marked paid only when Stripe reports `payment_status=paid` and the amount, currency and mode match.
4. After a week of clean HTTPS, raise `P12_HSTS_SECONDS`.

## Updating (as hashcp)

```bash
cd /home/hashcp/project12-app && deploy/update.sh <full-release-sha>
```

`update.sh REF` holds the Project12 release lock (`/home/hashcp/.project12-release.lock`) for the whole run. It waits
up to 15 minutes for running Project12 cron jobs to finish, and new ones skip until it is done. It never touches
another site, service or database. In order:

1. Refuses, before anything stops:
   - a checkout with local changes;
   - a ref that could have moved (a branch or tag) when `git fetch` fails. A full commit SHA that is already
     present is allowed;
   - a database that is not Project12's. The DB and role must match the env file, the role must not be a
     superuser, and the role must own the app's tables.
2. Stops `project12` only, so no worker writes during the snapshot or the migrations. Then takes a `pg_dump` and
   records `time PREV NEW DUMP` in `releases.log` (next to the backups).
3. Checks out REF, installs requirements, migrates, collects static files and runs `check --deploy`.
4. Starts `project12` and waits for `/health`.

If it fails:

- **Before anything changed** (for example, the dump failed): the old release is started again.
- **Part-way through:** the service is left **stopped** and the rollback command is printed. It fails closed and
  never rolls back on its own.
- **Health check fails after the start:** it exits non-zero with the rollback command.

hashcp needs sudo for exactly these two commands, and nothing else:

```
hashcp ALL=(root) NOPASSWD: /usr/bin/systemctl stop project12, /usr/bin/systemctl start project12
```

(`P12_STOP_CMD` and `P12_START_CMD` override them.)

## Rolling back (as hashcp)

```bash
cd /home/hashcp/project12-app && deploy/rollback.sh
```

Rolls back the last update recorded in `releases.log`, under the same lock. It acts only on that update, and only if
the checkout is still at the version that update installed. If that update added migrations, a code-only rollback
is refused (exit 2), because old code may not run on the new schema. In that case run:

```bash
cd /home/hashcp/project12-app && deploy/rollback.sh --with-db
```

This first checks two things:

- the dump really is a Project12 dump;
- the database and role are Project12's own (the same checks as `update.sh`).

Then it stops `project12` and takes a fresh backup of the current state. It replaces this database's Project12
objects (`DROP OWNED BY` the app role, then load the dump) in a single transaction, so any error leaves the database
untouched and the old release is started again. Anything logged after the update is lost from the live database,
but it is kept in that fresh backup.

## Android companion download (as hashcp)

The Health Connect page offers the APK that `companion.json` names. Without it, the page says the download isn't
available. To publish or update: copy the APK to the server, then run the following (the version and version code
must match the build):

```bash
cd /home/hashcp/project12-app && deploy/publish_companion.sh ~/project12-companion-0.2.2.apk 0.2.2 4
```

It stores `project12-companion-<version>.apk`. It refuses to overwrite a different file under the same version,
points `companion.json` at it, and ends with `offered: project12-companion-<version>.apk` once Project12 offers it.
No restart is needed. Smoke check: sign in on the phone, open *Your data → Health Connect*, tap **Download Android
companion** and check that the file name and size match. Publish only APKs signed with the release key
(`android/release/README.md`), never a debug build. A newer APK installs over the old one only if it is signed
with the same key and has a higher version code.

## Scheduled jobs and the release lock

Every cron line runs through `deploy/cron_run.sh NAME COMMAND`. That script holds the release lock shared for the
job's whole run, skips quietly while a release holds it, and allows one run per job name at a time.

## Rehearsal (local, before any release)

```bash
deploy/rehearse.sh <base-ref> [target-ref]
```

Runs the whole cycle against a throwaway database (`p12_rehearse`) and a
gunicorn on port 8499 on a development machine: first install at the base,
seed a user, then a backup and restore drill. After that it checks each of these:

- a job skips while a release holds the lock;
- a concurrent release is refused;
- an unfetchable moving ref is refused;
- a foreign database is refused before anything stops;
- a failure before any change brings the old release back;
- the update waits for a running job and uses a pinned SHA while the fetch fails;
- a code-only rollback across migrations is refused;
- a restore into a foreign database is refused;
- a rollback with database restore brings the data and schema back to the base;
- a part-way failure leaves the service stopped, and rollback recovers it;
- a failed health check can be rolled back.

It needs local PostgreSQL with `sudo -u postgres` and
cleans up after itself. Never run it on the server.
