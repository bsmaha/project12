# Deploying Project12 to project12.hashcp.com (Deddi) — personal testing

Nothing here has been run on Deddi yet. Commands are for the owner, run over SSH.
Secrets go into `/home/hashcp/project12.env` on the server and nowhere else.

## Layout (nothing private inside the docroot)

| Path | What |
|---|---|
| `/home/hashcp/project12/` | cPanel docroot. Holds **only** `.htaccess` (Option A) or nothing (Option B). |
| `/home/hashcp/project12-app/` | git checkout (source) |
| `/home/hashcp/project12-venv/` | virtualenv (Python 3.12) |
| `/home/hashcp/project12.env` | secrets, mode 600 |
| `/home/hashcp/project12-backups/` | nightly dumps, mode 700 |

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

From that: how account.hashcp.com reaches its app (userdata include or .htaccess [P]) decides
Option A or B below; confirm port 8412 is free (else choose another and use it everywhere);
pick the PostgreSQL instance (5432 unless only 5433 is meant for apps).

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
install -m 600 /home/hashcp/project12-app/deploy/project12.env.example /home/hashcp/project12.env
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

```bash
/home/hashcp/project12-app/deploy/manage.sh createsuperuser
```

## 5. Service (as root)

```bash
cp /home/hashcp/project12-app/deploy/project12.service /etc/systemd/system/ && systemctl daemon-reload && systemctl enable --now project12
```

```bash
curl -s -H 'Host: project12.hashcp.com' -H 'X-Forwarded-Proto: https' http://127.0.0.1:8412/health
```

Expect `{"ok": true}`.

## 6. Apache proxy — pick the one account.hashcp.com uses

- **Option A** (.htaccess, as hashcp): `install -m 644 /home/hashcp/project12-app/deploy/htaccess-proxy /home/hashcp/project12/.htaccess`
- **Option B** (userdata include, as root): see the header of `deploy/apache-userdata-proxy.conf`.

Then confirm the certificate and redirect:

```bash
curl -sI http://project12.hashcp.com/ | head -3; curl -s https://project12.hashcp.com/health
```

Check the sibling sites still answer (account.hashcp.com, hashcp.com).

## 7. Scheduled work (as hashcp)

```bash
mkdir -p /home/hashcp/logs && install -d -m 700 /home/hashcp/project12-backups && crontab -l > /tmp/ct; cat /home/hashcp/project12-app/deploy/crontab.txt >> /tmp/ct; crontab /tmp/ct; rm /tmp/ct
```

Run a backup and a restore drill once by hand (`deploy/backup.sh`, then `deploy/restore_drill.sh`
as a role that can create databases).

## 8. First use

1. Sign up at https://project12.hashcp.com/account/signup/ with your own address, click the email link.
2. Set `P12_SIGNUP_OPEN=0` in the env file and `systemctl restart project12`.
3. In /admin/, review the video candidates and approve the ones you want. Nothing is shown until approved.
4. Optional donations: create a Stripe webhook to `https://project12.hashcp.com/stripe/webhook/`
   for `checkout.session.completed` and `checkout.session.expired`, put both keys in the env file, restart.
5. After a week of clean HTTPS, raise `P12_HSTS_SECONDS`.

## Updating

```bash
cd /home/hashcp/project12-app && git pull && /home/hashcp/project12-venv/bin/pip install -r requirements.txt && deploy/manage.sh migrate && deploy/manage.sh collectstatic --noinput && sudo systemctl restart project12
```
