"""deploy/backup.sh and restore_drill.sh against a real PostgreSQL and real GPG, with drawn pictures (#31).

rclone is the real one with a local folder as the remote when it is installed, otherwise a small stand-in."""
import datetime as dt
import io
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from PIL import Image

from conftest import make_user
from photos import services, storage
from photos.models import ProgressPhoto
from wellness import services as days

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
        self.root, self.out, self.remote, self.photos, self.bin = (root, *(root / n for n in ("out", "remote", "photos", "bin")))
        for d in (self.out, self.remote, self.photos, self.bin):
            d.mkdir()
        if not shutil.which("rclone"):
            self.program("rclone", RCLONE)
        db = connection.settings_dict
        self.pg = {"PGHOST": db["HOST"], "PGPORT": str(db["PORT"]), "PGUSER": db["USER"], "PGPASSWORD": db["PASSWORD"]}
        self.vars = {"P12_DB_HOST": db["HOST"], "P12_DB_PORT": db["PORT"], "P12_DB_USER": db["USER"], "P12_DB_PASSWORD": db["PASSWORD"],
                     "P12_DB_NAME": db["NAME"], "P12_PHOTOS_DIR": self.photos, "P12_BACKUP_DIR": self.out,
                     "P12_BACKUP_GPG_RECIPIENT": "backup@example.test", "P12_BACKUP_RCLONE_REMOTE": self.remote}
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("P12_")}
        self.env |= {"PATH": f"{self.bin}:{os.environ['PATH']}", "GNUPGHOME": keys, "TMPDIR": str(root)}
        self.free_mb(50_000)

    def program(self, name, text):
        """Put a program in front of the real one. {real} is the real one's path."""
        p = self.bin / name
        p.write_text(text.replace("{real}", shutil.which(name) or ""))
        p.chmod(0o700)

    def free_mb(self, mb):
        self.program("df", f"#!/bin/sh\necho Avail\necho {mb * 1048576}\n")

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
        assert not (self.out / ".backup-work").exists() and not (self.photos / ".backup-snapshot").exists()
        for folder in (self.out, self.remote):
            for p in folder.glob("project12-*"):
                assert ".photos." not in p.name or p.name.endswith(".photos.tar.gpg")
                assert b"JFIF" not in p.read_bytes() and p.stat().st_mode & 0o077 == 0 or folder == self.remote

    @staticmethod
    def kinds(folder):
        return sorted(p.name.split(".", 1)[1] for p in folder.glob("project12-*"))


@pytest.fixture
def server(tmp_path, keys, settings):
    s = Server(tmp_path, keys)
    settings.P12_PHOTOS_DIR = str(s.photos)
    return s


@pytest.fixture
def member():
    u = make_user()
    days.set_enabled(u, ["photos"])
    return u


def add(user, view="Front", ago=0):
    out = io.BytesIO()
    Image.new("RGB", (300, 400), "steelblue").save(out, "JPEG")
    entry = services.open_day(user, user.profile.today() - dt.timedelta(days=ago))
    return services.add_photo(user, entry.pk, view, SimpleUploadedFile("x.jpg", out.getvalue()))


PAIR = ["dump.gpg", "photos.tar.gpg"]


def test_a_pair_is_encrypted_copied_and_restorable(server, member):
    add(member)
    add(member, "Side")
    orphan = server.photos / "00000000-0000-0000-0000-000000000000-full.jpg"
    orphan.write_bytes(b"deleted but left behind")
    server.backup()
    assert server.kinds(server.out) == server.kinds(server.remote) == PAIR
    assert "photos 2, each with its files" in server.drill()  # exactly the rows' files, so the orphan is not in there
    assert "photos 2" in server.drill(server.remote)
    next(server.remote.glob("*.photos.tar.gpg")).unlink()
    assert "but no " in server.drill(server.remote, ok=False)


def test_without_photos_only_the_database_is_backed_up(server, member):
    server.backup()
    assert server.kinds(server.out) == ["dump.gpg"] and "photos 0" in server.drill()


def test_without_a_key_photos_are_refused_and_nothing_leaves_the_machine(server, member):
    server.backup(ok=False, P12_BACKUP_GPG_RECIPIENT=None)
    assert server.kinds(server.out) == ["dump"] and not server.kinds(server.remote)
    server.backup(P12_BACKUP_GPG_RECIPIENT=None, P12_BACKUP_RCLONE_REMOTE=None)  # a local, database-only setup still works
    add(member)
    text = server.backup(ok=False, P12_BACKUP_GPG_RECIPIENT=None, P12_BACKUP_RCLONE_REMOTE=None)
    assert "only backed up encrypted" in text and "dbonly.dump" in server.kinds(server.out)
    assert not list(server.out.glob("*.photos.*"))


@pytest.mark.parametrize("name,script", [
    ("gpg", "#!/bin/sh\nhead -c 100\nexit 2\n"),  # fails after writing something
    ("gpg", "#!/bin/sh\ncase \"$*\" in *photos.tar*) exit 2;; esac\nexec {real} \"$@\"\n"),
    ("tar", "#!/bin/sh\n{real} \"$@\"\nexit 1\n"),  # "file changed as we read it"
])
def test_a_failed_encryption_or_archive_leaves_no_photos_behind(server, member, name, script):
    add(member)
    server.program(name, script)
    assert "FAILED" in server.backup(ok=False)
    for folder in (server.out, server.remote):
        assert not list(folder.glob("*.photos.*")) and set(server.kinds(folder)) <= {"dbonly.dump.gpg"}


def test_an_unknown_key_writes_nothing(server, member):
    add(member)
    server.backup(ok=False, P12_BACKUP_GPG_RECIPIENT="nobody@example.test")
    assert not server.kinds(server.out) and not server.kinds(server.remote)


def test_a_failed_copy_is_reported_and_only_encrypted_files_remain(server, member):
    add(member)
    server.program("rclone", '#!/bin/sh\n[ "$1" != size ] || echo \'{"bytes":0}\'\n[ "$1" != copy ]\n')
    assert "off-machine copy of" in server.backup(ok=False)
    assert server.kinds(server.out) == PAIR and "photos 1" in server.drill()


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGKILL])
def test_an_interrupted_backup_leaves_nothing_readable(server, member, sig):
    add(member)
    server.program("gpg", f"#!/bin/sh\ntouch {server.root}/encrypting\nsleep 30\n")
    p = server.start()
    try:
        deadline = time.time() + 20
        while not (server.root / "encrypting").exists() and time.time() < deadline:
            time.sleep(0.05)
        assert (server.photos / ".backup-snapshot").exists()
    finally:
        os.killpg(p.pid, sig)
    p.communicate(timeout=20)
    assert not list(server.out.glob("project12-*")) and not list((server.out / ".backup-work").glob("*.tar"))
    if sig == signal.SIGTERM:
        server.nothing_left_behind()
    (server.bin / "gpg").unlink()
    server.backup()  # clears what a killed run could not
    assert server.kinds(server.out) == PAIR


def test_too_little_disk_keeps_the_database_backup_and_says_so(server, member):
    add(member)
    server.free_mb(1000)
    assert "1000 MB free" in server.backup(ok=False)
    assert server.kinds(server.out) == ["dbonly.dump.gpg"]


# ---- one moment ----------------------------------------------------------------------------------------------------------

def test_a_photo_added_and_deleted_around_the_snapshot_takes_a_new_one(server, member):
    keep, gone = add(member), add(member, "Side")
    remove = f"psql -qX -h {server.pg['PGHOST']} -U {server.pg['PGUSER']} {connection.settings_dict['NAME']} -c"
    hidden = server.root / "hidden"
    hidden.mkdir()
    for f in server.photos.glob(f"{gone.pk}-*"):
        f.rename(hidden / f.name)  # not there yet when all files are linked
    server.program("ln", f"""#!/bin/sh
if [ ! -e {server.root}/once ]; then touch {server.root}/once
  {remove} "delete from photos_progressphoto where id = '{gone.pk}'"; fi
exec {{real}} "$@"
""")
    server.backup()  # the first try finds its row but no file
    assert (server.root / "once").exists() and "photos 1, each" in server.drill()
    assert storage.path(keep.pk).exists()


def test_a_photo_deleted_right_after_the_snapshot_is_still_complete(server, member):
    add(member)
    server.program("cp", f'#!/bin/sh\n{{real}} "$@"\nrm {server.photos}/*.jpg\n')  # its row is still in the snapshot
    server.backup()
    assert "photos 1, each" in server.drill()


def test_a_photo_deleted_while_the_archive_is_written_is_still_complete(server, member):
    add(member)
    server.program("tar", f'#!/bin/sh\nrm {server.photos}/*.jpg\nexec {{real}} "$@"\n')
    server.backup()
    (server.bin / "tar").unlink()
    assert "photos 1, each" in server.drill()


def test_a_lost_file_fails_loudly_but_keeps_the_database_backup(server, member):
    add(member)
    storage.path(add(member, "Side").pk).unlink()
    assert "no photo archive" in server.backup(ok=False)
    assert server.kinds(server.out) == ["dbonly.dump.gpg"]
    assert "no complete dump" in server.drill(ok=False)


def test_backups_taken_while_members_add_and_delete_restore_completely(server, member):
    for i in range(6):
        add(member, f"View {i}")
    stop, changes, errors = threading.Event(), [0], []

    def busy():
        try:
            while not stop.is_set():
                p = add(member, f"Busy {changes[0]}", ago=changes[0] % 5)
                services.delete_photo(member, ProgressPhoto.objects.order_by("created_at").first().pk)
                changes[0] += 1
                assert p.pk
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(e)
        finally:
            connection.close()
    t = threading.Thread(target=busy)
    t.start()
    try:
        for _ in range(3):
            before = changes[0]
            server.backup()
            assert changes[0] > before, "nothing changed during the backup"
            assert "photos " in server.drill()
            time.sleep(1.1)  # the next one gets its own time stamp
    finally:
        stop.set()
        t.join(20)
    assert not errors


# ---- retention ------------------------------------------------------------------------------------------------------------

def aged(folder, days_old, name=""):
    p = folder / (name or f"project12-{days_old}.photos.tar.gpg")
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
    server.backup(P12_BACKUP_DB_ONLY="1", P12_BACKUP_KEEP_DAYS=keep)  # as rollback.sh does, just before it restores one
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
