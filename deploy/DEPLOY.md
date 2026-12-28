# Self-hosting Project12

Project12 is a Django/Gunicorn application using PostgreSQL and an HTTPS reverse proxy. The tools in this directory support deployment, update, backup, restore, scheduled work and companion APK publication. Instance-specific operational runbooks are maintained separately by the hosted service's owner.

## Prepare your own host

- Use Python 3.12, PostgreSQL and a dedicated unprivileged system account. Create a database and a non-superuser role solely for this instance.
- Choose a hostname, unused loopback application port, and dedicated paths for the checkout, virtual environment, environment file, backups, APKs, release lock and logs. Keep these outside the web document root. Do not reuse a database or role from another app.
- Clone the repository at a reviewed revision and create a virtual environment. Install `requirements.txt`.
- Copy `deploy/project12.env.example` to a private, owner-readable file (mode 600). **Edit all example hostnames, sender addresses, paths, database settings and ports to fit your instance. Do not use the hosted service's example values as-is.** Generate a unique Django secret and DB password. Keep provider credentials out of Git and logs. Configure a verified Resend account/sender for real email.
- Choose the optional features in the env file; see [launch configuration](../docs/LAUNCH.md), [AI Coach](../docs/AI-COACH.md), [MCP](../docs/MCP.md) and [release checks](../docs/RELEASE-CHECKLIST.md). Review the training content before making it available publicly.

## Install and initialize

By default the shell helpers use one directory, the **parent of your checkout**, for everything (`deploy/_env.sh`
shows the layout): `project12-app/` (the checkout), `project12.env`, `project12-venv/`, `project12-backups/`,
`project12-downloads/` and `.project12-release.lock`. The application reads the APKs from the same
`project12-downloads/` by default. If you lay things out that way, you need no overrides. Otherwise set
`P12_HOME`, or individual paths, in the environment of every helper and scheduled job, for example:

```bash
export P12_ENV_FILE=/srv/project12/private/project12.env
export P12_VENV=/srv/project12/venv
export P12_BACKUP_DIR=/srv/project12/backups
export P12_LOCK_FILE=/srv/project12/private/release.lock
export P12_DOWNLOADS_DIR=/srv/project12/downloads
# From your application checkout:
deploy/manage.sh check --deploy
deploy/manage.sh migrate
deploy/manage.sh createcachetable
deploy/manage.sh load_catalog
deploy/manage.sh collectstatic --noinput
deploy/manage.sh create_owner --email owner@example.com --name "Site owner" --staff
```

Create the directories with appropriate permissions first. Ensure the download directory setting matches the application setting, and set the health-check URL and service commands to your own instance if the defaults do not match. Review `deploy/_env.sh` and the individual helpers for their available overrides. Environment files are read as data, not executed as shell scripts.

Adapt `deploy/project12.service` to your chosen service account and filesystem locations, then install it with systemd. Bind Gunicorn to loopback. Configure your HTTPS reverse proxy to preserve the intended Host header, **set** (not append) X-Forwarded-Proto, and block unintended hosts. The app's trusted-proxy setting is safe only when the backend cannot be reached directly. The included Apache examples are starting points; customize them locally and validate the configuration before enabling it. Confirm the HTTP-to-HTTPS redirect and the public and local `/health` responses.

`deploy/crontab.txt` is a template: `deploy/install_cron.sh` fills in your checkout and log directory
(`P12_LOG_DIR`, default `~/logs`) and adds only missing lines. Use absolute checkout and log paths containing
only letters, numbers, `/`, `.`, `_` or `-`; other characters are rejected to avoid cron/shell interpretation. Run it with `--dry-run` first, as the service
account. If you override paths, add the same variables to the cron lines. Reminder, backup and video jobs go through `deploy/cron_run.sh` to coordinate with updates. Configure encrypted backups and off-machine copies, then test restores into an isolated database. Do not place real backups under the web root.

## Progress photo files

Photos members add (an optional feature, see [docs/WELLNESS.md](../docs/WELLNESS.md#progress-photos)) are files in `P12_PHOTOS_DIR`, by default `project12-photos/` beside the checkout. Create it before the first release that has the feature, owned by the service account with mode 700, and never inside a web root. The systemd unit makes the home directory read-only, so add the `ReadWritePaths` line from `deploy/project12.service` with your path, then run `systemctl daemon-reload`. Until both are done, adding a photo fails with a message and changes nothing.

### Backup and restore

`deploy/backup.sh` writes two files that belong together: `project12-<time>.dump.gpg` and `project12-<time>.photos.tar.gpg`.

- **Encryption is required for photos.** Set `P12_BACKUP_GPG_RECIPIENT` to a public key in the service account's keyring, and keep the private key off the server. The archive is encrypted as it is written, so an unencrypted one never exists on disk. Without a key, or if encryption fails, there is no photo archive and the job fails. Nothing unencrypted, database dumps included, is copied off the machine.
- **One moment.** The database dump and the list of photos come from the same database snapshot, and the files are hard-linked around it. Members can keep adding and deleting. If a photo is both added and deleted in that instant, the script starts over with a new snapshot, up to three times. A file that is really missing, or any `tar` warning, means no archive.
- **When the photo part fails,** the database is still saved, as `project12-<time>.dbonly.dump.gpg`, and the job exits with an error. A dump without `dbonly` in its name always has its photos. Read the backup log, or have your monitoring do it: a job that fails is a job that needs you.
- **Retention.** Members are told that what they delete leaves the backups within 30 days. Every run first deletes its own `project12-*` files that are two days short of `P12_BACKUP_KEEP_DAYS`, here and on `P12_BACKUP_RCLONE_REMOTE`. That leaves room for one missed night. More than 30 days is not accepted. It then lists the remote and fails if an expired copy is still there. It cannot see versions, locks or a trash that the storage provider keeps, so turn those off or give them a limit that fits inside the 30 days. The dumps from before each update go after 28 days, whatever this setting is. A server that is switched off deletes nothing.
- **Off-machine limit.** Nothing is uploaded when the off-machine folder would grow past `P12_BACKUP_REMOTE_MAX_MB` (5000), so that a free 10 GB plan stays free. The backup is still saved on the server, and the job fails, which sends the alert. Only this folder is counted, not other things in the same storage account.
- **Disk budget.** A member can have at most 300 photos, about 120 MB. With the default retention there are up to 29 nightly copies, so allow 29 times the size of `P12_PHOTOS_DIR`, both on the server and off-machine: 3.5 GB for one member at the limit. The script refuses to add an archive that would leave less than `P12_BACKUP_MIN_FREE_MB` (1024) free. Lower `P12_BACKUP_KEEP_DAYS` to use less.

To check that a backup can be restored, run `deploy/restore_drill.sh` where the private key is, on a copy of the off-machine files. It restores the newest pair into a throwaway database and folder and compares every photo row with its files.

To restore for real:

1. Stop the app, so nothing is added or deleted meanwhile. Keep the current database and photo folder until you are done.
2. Restore the dump into an empty database: `gpg --decrypt project12-<time>.dump.gpg | pg_restore --no-owner --no-privileges -d <database>`.
3. Extract the archive **with the same time** into a new, empty folder with mode 700, owned by the service account: `gpg --decrypt project12-<time>.photos.tar.gpg | tar -C <folder> -xf -`. Point `P12_PHOTOS_DIR` at it, or swap it in.
4. Run `deploy/manage.sh sweep_photos`. Both numbers must be 0. Then start the app.

A restore also brings back what members deleted after that backup was taken. `update.sh` and `rollback.sh --with-db` only replace the database and leave the photo files alone. After such a rollback, `sweep_photos` shows files added since (its `--delete` removes them, once you are sure you keep that database) and counts photos deleted since, which show as missing until the member deletes them.

### Before the first release with encrypted backups

All of these are required. See each one work on the real server:

1. `df -h` shows room for 29 nightly copies on the server.
2. A backup run by cron ends with `backup: done`. `gpg --list-packets` on the off-machine copy shows it is encrypted to your key, and the private key is not on the server.
3. Off-machine retention: date a dummy file named `project12-test.dump` 40 days back (`touch -d '40 days ago'`), copy it to the remote with `rclone copy`, run the backup, and see that it is gone, including from any versions or trash.
4. `deploy/restore_drill.sh` passes on a copy downloaded from the remote, on another machine or in isolation.
5. Someone gets told when the backup job fails. `cron_run.sh` emails `P12_ADMIN_EMAIL` when the job named `backup` ends with an error; `deploy/cron_run.sh backup false` sends a test. No email comes when the job never starts (server or cron down) or the mail service is down too, so look at the age of the newest off-machine copy now and then.

This is for an installation where photos are off. One that stores photos also needs the folder and the `ReadWritePaths` line above, the disk budget on the server and off-machine, a test photo added and deleted, and a backup that wrote both files.

**Seeing them before the release.** `deploy/server_check.sh` does this without touching the live app, database or backups:

1. As the service account, clone the reviewed revision into a new folder that is not the live one (nor in `/tmp`, where many servers refuse to start programs), make a virtualenv there and install `requirements.txt`. Set `P12_VENV` to it.
2. `deploy/server_check.sh look <live env file>` only reads, and lists what is missing. Fix that on the live installation: env values, keys, crontab. The backup key's public half must be imported **and marked as trusted** (`gpg --edit-key <key>`, then `trust`), otherwise encryption fails.
3. Have an administrator create an empty database: `sudo -u postgres createdb -O <P12_DB_USER> <P12_DB_NAME>_trial`. Then `deploy/server_check.sh trial <live env file>` puts a made-up member there, runs the backup with cron's bare environment, checks encryption and retention in a new folder on the remote, and sends the alert. It does not start when the real backups leave less than 10 MB below `P12_BACKUP_REMOTE_MAX_MB`. It removes its folder from the remote and fails if it can't confirm that; then run the `rclone purge` command it prints, because the nightly job does not delete trial folders.
4. Copy the trial's `from-remote` folder to the machine with the private key and run `deploy/restore_drill.sh` on it (check 4).

After the release, read the first nightly backup's log.

## Update and rollback

Use a reviewed full release SHA, not a moving branch. Make sure your actual paths and service commands are configured, the checkout is clean, and the account has permission to stop/start only its own Project12 unit.

```bash
deploy/update.sh <full-release-sha>
```

The update locks scheduled work, validates database ownership, stops the app, takes a pre-update dump, installs requirements, migrates, collects static files and checks health. Read the failure report before running a rollback. A code-only rollback uses `deploy/rollback.sh`; if migrations changed, the command refuses code-only rollback. `deploy/rollback.sh --with-db` restores the recorded backup after validating the database and taking another backup. Database rollback can lose post-release changes from the live database. Decide deliberately before restoring.

The pre-update dump is not encrypted, stays on the server and has no photos. The nightly backup job deletes it 28 days after the update, because deleted accounts have to leave every copy within 30 days. After that, `--with-db` is refused, and going back that far means restoring a nightly backup.

## Android companion download

Build and sign a non-debug release for your installation, using its own protected key (see [Android signing](../android/release/README.md)). Set the server's download directory consistently with the publisher. To publish a signed APK with its real version and versionCode:

```bash
deploy/publish_companion.sh /path/to/signed-companion.apk <version> <versionCode>
```

Each version is immutable; the helper writes the current release manifest atomically. Check that the signed-in download page offers the correct filename, size and checksum. Only publish a signed release that you have verified. Do not store keystores on the server.

## Local release rehearsal

Run `deploy/rehearse.sh <base-ref> [target-ref]` on a development machine with local PostgreSQL, never against production. It uses a throwaway database and tests installation, update, lock behavior, backup/restore and rollback (including migration changes). Run the full project tests and checks as described in the README.
