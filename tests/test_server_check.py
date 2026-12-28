"""deploy/server_check.sh trial, with a real PostgreSQL, GPG and rclone and a local folder as the remote. A wrapper in
front of rclone makes single commands fail. The backup inside the trial runs with cron's bare PATH and the real rclone."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from django.db import connection

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "server_check.sh"
CRON_RCLONE = next((p for p in ("/usr/bin/rclone", "/usr/local/bin/rclone") if os.access(p, os.X_OK)), None)
pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.skipif(not CRON_RCLONE or not all(map(shutil.which, ("gpg", "pg_dump", "psql"))),
                                 reason="needs gpg, the PostgreSQL client, and rclone where cron finds it")]


@pytest.fixture(scope="module")
def home():
    """The service account's home, with only the public backup key. Short, because of gpg's socket path limit."""
    with tempfile.TemporaryDirectory(prefix="p12h") as root:
        owner, account = Path(root, "o"), Path(root, "h")
        for d in (owner, account / ".gnupg", account / ".config/rclone"):
            d.mkdir(parents=True, mode=0o700)
        (account / ".config/rclone/rclone.conf").touch()

        def gpg(where, *args, **kw):
            return subprocess.run(["gpg", "--homedir", where, "--batch", "--quiet", *args], check=True, capture_output=True, **kw).stdout
        gpg(owner, "--passphrase", "", "--quick-gen-key", "backup@example.test", "default", "default", "never")
        gpg(account / ".gnupg", "--import", input=gpg(owner, "--export"))
        key = gpg(owner, "--list-keys", "--with-colons").decode().split("fpr:::::::::")[1].split(":")[0]
        gpg(account / ".gnupg", "--import-ownertrust", input=f"{key}:6:\n".encode())
        yield account
        for d in (owner, account / ".gnupg"):
            subprocess.run(["gpgconf", "--homedir", d, "--kill", "all"], check=False)


class Trial:
    def __init__(self, root, home):
        self.root, self.home = root, home
        self.remote, self.bin, self.live, app = root / "far", root / "bin", root / "live", root / "side" / "app"
        for d in (self.remote, self.bin, self.live, root / "venv/bin", app.parent):
            d.mkdir(parents=True)
        shutil.copytree(SCRIPT.parents[1], app, ignore=shutil.ignore_patterns(".git", ".venv", "staticfiles", "node_modules", "__pycache__"))
        self.script = app / "deploy" / "server_check.sh"
        self.program(root / "venv/bin/python", f'exec {sys.executable} "$@"')
        db = connection.settings_dict
        self.vars = {"P12_DB_HOST": db["HOST"], "P12_DB_PORT": db["PORT"], "P12_DB_USER": db["USER"], "P12_DB_PASSWORD": db["PASSWORD"],
                     "P12_DB_NAME": db["NAME"], "P12_BACKUP_GPG_RECIPIENT": "backup@example.test", "P12_BACKUP_RCLONE_REMOTE": self.remote,
                     "P12_ADMIN_EMAIL": "owner@example.test", "P12_EMAIL_BACKEND": "django.core.mail.backends.dummy.EmailBackend"}

    @staticmethod
    def program(path, line):
        path.write_text(f"#!/bin/sh\n{line}\n")
        path.chmod(0o700)

    def rclone(self, line):
        self.program(self.bin / "rclone", f'{line}\nexec {CRON_RCLONE} "$@"')

    def run(self, **extra):
        (self.live / "project12.env").write_text("".join(f"{k}={v}\n" for k, v in {**self.vars, **extra}.items()))
        env = {k: v for k, v in os.environ.items() if not k.startswith("P12_") and k != "GNUPGHOME"}
        env |= {"HOME": str(self.home), "PATH": f"{self.bin}:{os.environ['PATH']}", "P12_VENV": str(self.root / "venv")}
        r = subprocess.run(["bash", str(self.script), "trial", str(self.live / "project12.env")], env=env, capture_output=True, text=True,
                           timeout=120, check=False)
        return r.returncode, r.stdout + r.stderr

    def folders(self):
        return [p.name for p in self.remote.iterdir() if p.is_dir()]


@pytest.fixture
def trial(tmp_path, home):
    t = Trial(tmp_path, home)
    name = connection.ops.quote_name(connection.settings_dict["NAME"] + "_trial")
    with connection.cursor() as c:
        c.execute(f"DROP DATABASE IF EXISTS {name}")
        c.execute(f"CREATE DATABASE {name}")
    yield t
    with connection.cursor() as c:
        c.execute(f"DROP DATABASE IF EXISTS {name}")


def fill(trial, mb, short=0):
    with (trial.remote / "project12-20260101T000000Z.dump.gpg").open("wb") as f:
        f.truncate(mb * 1048576 - short)


def test_a_trial_with_just_enough_room_passes_and_leaves_only_what_was_there(trial):
    fill(trial, 9)
    _, text = trial.run(P12_BACKUP_REMOTE_MAX_MB="20")
    assert "trial: passed" in text and "gone from the remote" in text and "FAILED" not in text, text
    assert [p.name for p in trial.remote.iterdir()] == ["project12-20260101T000000Z.dump.gpg"]


@pytest.mark.parametrize("mb,short", [(10, 0), (19, 0), (20, 1), (25, 0)])
def test_the_real_backups_count_toward_the_trials_limit(trial, mb, short):
    fill(trial, mb, short)
    code, text = trial.run(P12_BACKUP_REMOTE_MAX_MB="20")
    assert code == 1 and "the limit is 20 MB" in text and "trial: passed" not in text, text
    assert trial.folders() == []


@pytest.mark.parametrize("line,why", [
    ('[ "$1" != size ] || exit 1', "can't read how much is stored"),
    ('case "$*" in "lsf "*--dirs-only) exit 1;; esac', "can't list the remote"),
])
def test_nothing_is_uploaded_when_the_remote_can_not_be_read(trial, line, why):
    trial.rclone(line)
    code, text = trial.run()
    assert code == 1 and why in text and "trial: passed" not in text, text
    assert trial.folders() == []


def test_a_listing_that_fails_does_not_prove_that_the_old_copy_is_gone(trial):
    # Only the plain listing of the trial's folder fails: the one made after the backup.
    trial.rclone('case "$*" in "lsf "*/p12-trial-*[0-9]) exit 1;; esac')
    code, text = trial.run()
    assert code == 1 and "deleting old copies is not proven" in text, text
    assert "40-day-old copy is gone" not in text and "trial: passed" not in text
    assert trial.folders() == []  # cleaned up all the same


@pytest.mark.parametrize("line", [
    '[ "$1" != purge ] || exit 1',  # refused
    '[ "$1" != purge ] || exit 0',  # says yes and does nothing
    # The purge works, but the listing after it fails.
    '[ "$1" != purge ] || touch "$0.purged"; case "$*" in "lsf "*--dirs-only) [ ! -e "$0.purged" ] || exit 1;; esac',
])
def test_a_cleanup_that_is_not_confirmed_fails_and_names_the_folder(trial, line):
    trial.rclone(line)
    code, text = trial.run()
    assert code == 1 and "trial: passed" not in text, text
    named = text.split("rclone purge '")[1].split("'")[0]
    assert Path(named).parent == trial.remote and Path(named).name.startswith("p12-trial-")
    assert trial.folders() in ([], [Path(named).name])


def test_folders_left_by_an_earlier_trial_are_reported(trial):
    (trial.remote / "p12-trial-20260101T000000Z-1").mkdir()
    (trial.remote / "p12-trial-20260101T000000Z-1" / "x").write_text("x")
    fill(trial, 20)
    _, text = trial.run(P12_BACKUP_REMOTE_MAX_MB="20")  # stops at the limit, after the first part
    assert "earlier trials left p12-trial-20260101T000000Z-1/ there" in text
