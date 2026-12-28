"""Test the portable cron installer with an isolated fake crontab, and the alert for a failed backup."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


DEPLOY = Path(__file__).resolve().parents[1] / "deploy"


class TestCronInstaller(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="p12-cron-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        deploy = root / "project12-app" / "deploy"
        deploy.mkdir(parents=True)
        for filename in ("install_cron.sh", "crontab.txt"):
            shutil.copyfile(DEPLOY / filename, deploy / filename)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "crontab"
        fake.write_text(
            '#!/bin/sh\n'
            'if [ "$1" = "-l" ]; then cat "$P12_TEST_CRONTAB"; '
            'elif [ "$1" = "-" ]; then cat > "$P12_TEST_CRONTAB"; '
            'else exit 2; fi\n'
        )
        fake.chmod(0o700)
        self.state = root / "crontab"
        self.initial = "0 12 * * * /bin/true\n"
        self.state.write_text(self.initial)
        self.script = deploy / "install_cron.sh"
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "P12_TEST_CRONTAB": str(self.state),
            "P12_LOG_DIR": str(root / "logs"),
        }

    def run_install(self, *args, env=None):
        return subprocess.run(
            ["bash", str(self.script), *args],
            env=self.env if env is None else env,
            capture_output=True, text=True, check=False,
        )

    def test_dry_run_and_idempotence(self):
        dry = self.run_install("--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertEqual(self.state.read_text(), self.initial)
        applied = self.run_install()
        self.assertEqual(applied.returncode, 0, applied.stderr)
        installed = self.state.read_text()
        self.assertTrue(installed.startswith(self.initial))
        self.assertEqual(len(installed.splitlines()), 4)
        self.assertNotIn("@APP@", installed)
        self.assertNotIn("@LOGS@", installed)
        self.assertIn(str(self.script.parent.parent), installed)
        self.assertIn(self.env["P12_LOG_DIR"], installed)
        repeat = self.run_install()
        self.assertEqual(repeat.returncode, 0, repeat.stderr)
        self.assertIn("nothing to add", repeat.stdout)
        self.assertEqual(self.state.read_text(), installed)

    def test_refuses_unsafe_log_paths(self):
        for suffix in ("space here", "semi;colon", "dollar$HOME", "percent%", "quote'", "amp&", "backtick`"):
            with self.subTest(suffix=suffix):
                env = {**self.env, "P12_LOG_DIR": self.env["P12_LOG_DIR"] + "/" + suffix}
                result = self.run_install(env=env)
                self.assertEqual(result.returncode, 2)
                self.assertIn("refused", result.stderr)
                self.assertEqual(self.state.read_text(), self.initial)

    def test_refuses_unsafe_checkout(self):
        moved = self.script.parent.parent.with_name("checkout%path")
        self.script.parent.parent.rename(moved)
        self.script = moved / "deploy" / self.script.name
        result = self.run_install()
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.state.read_text(), self.initial)


class TestFailedBackupAlert(unittest.TestCase):
    """cron_run.sh with the real job_failed command. A small backend that writes to a file stands in for the mail service."""
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="p12-alert-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "venv" / "bin").mkdir(parents=True)
        python = self.root / "venv" / "bin" / "python"
        python.write_text(f'#!/bin/sh\nexec {sys.executable} "$@"\n')  # a symlink would lose the packages of a virtualenv
        python.chmod(0o700)

    def run_job(self, name, *command, **settings):
        # The database can't be reached: the alert has to work when that is why the backup failed.
        values = {"P12_SECRET_KEY": "x" * 60, "P12_DB_PORT": "1", "P12_ADMIN_EMAIL": "owner@example.test",
                  "P12_EMAIL_BACKEND": "filemail.EmailBackend", **settings}
        (self.root / "env").write_text("".join(f"{k}={v}\n" for k, v in values.items()))
        env = {k: v for k, v in os.environ.items() if not k.startswith("P12_")}
        env |= {"P12_ENV_FILE": str(self.root / "env"), "P12_VENV": str(self.root / "venv"),
                "P12_LOCK_FILE": str(self.root / "release.lock"), "PYTHONPATH": str(self.root)}
        # Django has no setting for this in the env file, so the mail goes to a module that writes it down.
        (self.root / "filemail.py").write_text(
            "from django.core.mail.backends.base import BaseEmailBackend\n"
            "class EmailBackend(BaseEmailBackend):\n"
            "    def send_messages(self, messages):\n"
            f"        open({str(self.root / 'sent')!r}, 'a').write(''.join(f'{{m.to}} {{m.subject}}\\n{{m.body}}' for m in messages))\n"
            "        return len(messages)\n")
        return subprocess.run(["bash", str(DEPLOY / "cron_run.sh"), name, *command], env=env, capture_output=True, text=True, check=False)

    def sent(self):
        path = self.root / "sent"
        return path.read_text() if path.exists() else ""

    def test_a_failed_backup_is_emailed_and_still_fails(self):
        result = self.run_job("backup", "sh", "-c", "echo a private detail; exit 3")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("['owner@example.test'] [Project12] The backup job failed", self.sent())
        self.assertIn("exit code 3", self.sent())
        self.assertNotIn("private detail", self.sent())

    def test_no_email_for_a_good_backup_or_another_job(self):
        self.assertEqual(self.run_job("backup", "true").returncode, 0)
        self.assertEqual(self.run_job("reminders", "false").returncode, 1)
        self.assertEqual(self.sent(), "")

    def test_an_alert_that_reaches_nobody_is_not_called_sent(self):
        console = "django.core.mail.backends.console.EmailBackend"
        for settings in ({"P12_ADMIN_EMAIL": ""}, {"P12_EMAIL_BACKEND": console}):
            with self.subTest(**settings):
                result = self.run_job("backup", "false", **settings)
                self.assertEqual(result.returncode, 1)
                self.assertIn("the alert email could not be sent", result.stderr)
                self.assertNotIn("told", result.stdout)
