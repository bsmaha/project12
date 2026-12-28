"""deploy/backup.sh and restore_drill.sh against a real PostgreSQL and real GPG.

rclone is the real one with a local folder as the remote when it is installed, otherwise a small stand-in."""
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from django.db import connection

from conftest import make_user

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.skipif(not all(map(shutil.which, ("gpg", "pg_dump", "psql"))), reason="needs gpg and the PostgreSQL client")]
RCLONE = f"""#!{sys.executable}
import pathlib, shutil, sys, time
cmd, args = sys.argv[1], sys.argv[2:]
if cmd == "copy":
    shutil.copy2(args[0], args[1])
elif cmd == "size":
    print('{{"count":0,"bytes":%d}}' % sum(p.stat().st_size for p in pathlib.Path(args[-1]).iterdir()))
else:
    age = float(args[args.index("--min-age") + 1].rstrip("m")) * 60
    keep = [args[i + 1] for i, a in enumerate(args) if a == "--include"]
    for p in pathlib.Path(args[0]).iterdir():
        if any(p.match(k) for k in keep) and p.stat().st_mtime < time.time() - age:
            p.unlink() if cmd == "delete" else print(p.name)
"""


@pytest.fixture(scope="module")
def keys():
    """A throwaway key. The folder is short because gpg's agent socket path has a length limit."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="p12g") as home:
        env = {**os.environ, "GNUPGHOME": home}
        subprocess.run(["gpg", "--batch", "--quiet", "--passphrase", "", "--quick-gen-key", "backup@example.test", "default", "default", "never"],
                       env=env, check=True, capture_output=True)
        yield home
        subprocess.run(["gpgconf", "--kill", "all"], env=env, check=False)


class Server:
    def __init__(self, root, keys):
        self.root, self.out, self.remote, self.bin = (root, *(root / n for n in ("out", "remote", "bin")))
        for d in (self.out, self.remote, self.bin):
            d.mkdir()
        if not shutil.which("rclone"):
            self.program("rclone", RCLONE)
        db = connection.settings_dict
        self.pg = {"PGHOST": db["HOST"], "PGPORT": str(db["PORT"]), "PGUSER": db["USER"], "PGPASSWORD": db["PASSWORD"]}
        self.vars = {"P12_DB_HOST": db["HOST"], "P12_DB_PORT": db["PORT"], "P12_DB_USER": db["USER"], "P12_DB_PASSWORD": db["PASSWORD"],
                     "P12_DB_NAME": db["NAME"], "P12_BACKUP_DIR": self.out,
                     "P12_BACKUP_GPG_RECIPIENT": "backup@example.test", "P12_BACKUP_RCLONE_REMOTE": self.remote}
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("P12_")}
        self.env |= {"PATH": f"{self.bin}:{os.environ['PATH']}", "GNUPGHOME": keys, "TMPDIR": str(root)}

    def program(self, name, text):
        """Put a program in front of the real one. {real} is the real one's path."""
        p = self.bin / name
        p.write_text(text.replace("{real}", shutil.which(name) or ""))
        p.chmod(0o700)

    def start(self, **extra):
        f = self.root / "env"
        f.write_text("".join(f"{k}={v}\n" for k, v in {**self.vars, **extra}.items() if v is not None))
        return subprocess.Popen(["bash", str(DEPLOY / "backup.sh"), str(f)], env=self.env, text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, start_new_session=True)

    def backup(self, ok=True, **extra):
        p = self.start(**extra)
        text, _ = p.communicate(timeout=60)
        assert (p.returncode == 0) == ok, text
        self.nothing_left_behind()
        return text

    def drill(self, folder=None, ok=True):
        r = subprocess.run(["bash", str(DEPLOY / "restore_drill.sh"), str(folder or self.out), self.pg["PGPORT"]], env={**self.env, **self.pg},
                           capture_output=True, text=True, timeout=60)
        assert (r.returncode == 0) == ok, r.stdout + r.stderr
        return r.stdout + r.stderr

    def nothing_left_behind(self):
        assert not (self.out / ".backup-work").exists()
        for folder in (self.out, self.remote):
            for p in folder.glob("project12-*"):
                assert not p.name.endswith(".gpg") or b"member@example.test" not in p.read_bytes()
                assert p.stat().st_mode & 0o077 == 0 or folder == self.remote

    @staticmethod
    def kinds(folder):
        return sorted(p.name.split(".", 1)[1] for p in folder.glob("project12-*"))


@pytest.fixture
def server(tmp_path, keys):
    return Server(tmp_path, keys)


@pytest.fixture
def member():
    return make_user("member@example.test")


def test_a_backup_is_encrypted_copied_and_restorable(server, member):
    server.backup()
    assert server.kinds(server.out) == server.kinds(server.remote) == ["dump.gpg"]
    assert "accounts_user 1" in server.drill() and "accounts_user 1" in server.drill(server.remote)
    [f] = server.remote.glob("*")
    f.write_bytes(f.read_bytes()[:2000])
    server.drill(server.remote, ok=False)


def test_without_a_key_nothing_leaves_the_machine(server, member):
    server.backup(ok=False, P12_BACKUP_GPG_RECIPIENT=None)
    assert server.kinds(server.out) == ["dump"] and not server.kinds(server.remote)
    time.sleep(1.1)  # its own time stamp
    server.backup(P12_BACKUP_GPG_RECIPIENT=None, P12_BACKUP_RCLONE_REMOTE=None)  # a local setup without encryption still works
    assert "accounts_user 1" in server.drill()


def test_a_failed_encryption_or_unknown_key_writes_nothing(server, member):
    server.backup(ok=False, P12_BACKUP_GPG_RECIPIENT="nobody@example.test")
    server.program("gpg", "#!/bin/sh\nhead -c 100\nexit 2\n")  # fails after reading something
    assert "FAILED" in server.backup(ok=False)
    server.program("pg_dump", "#!/bin/sh\necho half\nexit 1\n")
    (server.bin / "gpg").unlink()
    server.backup(ok=False)
    assert not server.kinds(server.out) and not server.kinds(server.remote)


def test_a_failed_copy_is_reported_and_the_encrypted_file_stays(server, member):
    server.program("rclone", '#!/bin/sh\n[ "$1" != size ] || echo \'{"bytes":0}\'\n[ "$1" != copy ]\n')
    assert "off-machine copy of" in server.backup(ok=False)
    assert server.kinds(server.out) == ["dump.gpg"] and "accounts_user 1" in server.drill()


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGKILL])
def test_an_interrupted_backup_leaves_nothing_readable(server, member, sig):
    server.program("gpg", f"#!/bin/sh\ntouch {server.root}/encrypting\nsleep 30\n")
    p = server.start()
    try:
        deadline = time.time() + 20
        while not (server.root / "encrypting").exists() and time.time() < deadline:
            time.sleep(0.05)
        assert (server.root / "encrypting").exists()
    finally:
        os.killpg(p.pid, sig)
    p.communicate(timeout=20)
    assert not list(server.out.glob("project12-*")) and not list((server.out / ".backup-work").glob("*.dump"))
    if sig == signal.SIGTERM:
        server.nothing_left_behind()
    (server.bin / "gpg").unlink()
    server.backup()  # clears what a killed run could not
    assert server.kinds(server.out) == ["dump.gpg"]


# ---- retention ------------------------------------------------------------------------------------------------------------

def aged(folder, days_old, name=""):
    p = folder / (name or f"project12-{days_old}.dump.gpg")
    p.write_bytes(b"x")
    p.chmod(0o600)
    os.utime(p, (time.time() - days_old * 86400,) * 2)
    return p


@pytest.mark.parametrize("keep,limit", [(None, 30), ("30", 30), ("365", 30), ("forever", 30), ("10", 10), ("0", 1)])
def test_no_copy_outlives_the_promise_even_if_one_night_is_missed(server, member, keep, limit):
    files = {(f, d): aged(f, d) for f in (server.out, server.remote) for d in (0.2, limit - 2.5, limit - 1.999, limit - 1, limit + 0.5, 400) if d > 0}
    other = [aged(f, 400, "keep.txt") for f in (server.out, server.remote)]
    server.backup(P12_BACKUP_KEEP_DAYS=keep)
    for (_, d), p in files.items():
        # A copy that stays now is gone by the run after next, so it must be more than two nights from the limit.
        assert p.exists() == (d < limit - 2 or d == 0.2), (d, limit)
    assert all(p.exists() for p in other)


def test_old_copies_go_even_when_the_backup_fails(server, member):
    old = [aged(f, 31) for f in (server.out, server.remote)]
    server.backup(ok=False, P12_BACKUP_GPG_RECIPIENT="nobody@example.test")
    assert not any(p.exists() for p in old)


@pytest.mark.parametrize("keep", [None, "5"])
def test_copies_made_before_updates_go_after_28_days_but_not_during_a_rollback(server, member, keep):
    old, recent = (aged(server.out, d, f"predeploy-{d}-abc.dump") for d in (28, 27))
    server.backup(P12_BACKUP_BEFORE_ROLLBACK="1", P12_BACKUP_KEEP_DAYS=keep)  # as rollback.sh does, just before it restores one
    assert old.exists() and recent.exists()
    server.backup(P12_BACKUP_KEEP_DAYS=keep)
    assert not old.exists() and recent.exists()


def test_the_off_machine_folder_never_grows_past_its_limit(server, member):
    big = server.remote / "something-else.bin"
    with big.open("wb") as f:
        f.truncate(3 * 1048576 - 1000)  # the backup itself is larger than the rest of the 3 MB
    text = server.backup(ok=False, P12_BACKUP_REMOTE_MAX_MB="3")
    assert "would pass P12_BACKUP_REMOTE_MAX_MB (3)" in text and "backup: done" not in text
    assert server.kinds(server.remote) == [] and server.kinds(server.out) == ["dump.gpg"]  # still saved on the server
    server.backup(P12_BACKUP_REMOTE_MAX_MB="4")
    assert server.kinds(server.remote) == ["dump.gpg"]


def test_no_upload_when_the_stored_size_is_unknown(server, member):
    real = shutil.which("rclone", path=server.env["PATH"])
    if real == str(server.bin / "rclone"):
        real = shutil.copy(real, server.bin / "rclone-real")
    server.program("rclone", f'#!/bin/sh\n[ "$1" = size ] && exit 1\nexec {real} "$@"\n')
    assert "could not read how much is stored" in server.backup(ok=False)
    assert server.kinds(server.remote) == []


def test_programs_in_usr_local_bin_are_found_with_the_path_cron_gives():
    for script in ("backup.sh", "server_check.sh"):
        line = next(x for x in (DEPLOY / script).read_text().splitlines() if x.startswith("PATH="))
        out = subprocess.run(["bash", "-c", f"{line}\necho $PATH"], env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, check=True)
        assert out.stdout.strip() == "/usr/bin:/bin:/usr/local/bin"


def test_an_off_machine_copy_that_can_not_be_deleted_is_a_failure(server, member):
    aged(server.remote, 31)
    real = shutil.which("rclone", path=server.env["PATH"])
    if real == str(server.bin / "rclone"):
        real = shutil.copy(real, server.bin / "rclone-real")
    server.program("rclone", f'#!/bin/sh\n[ "$1" = delete ] && exit 0\nexec {real} "$@"\n')  # as a locked bucket may answer
    assert "expired off-machine copies are still there" in server.backup(ok=False)
