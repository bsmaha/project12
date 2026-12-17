"""Test the portable cron installer with an isolated fake crontab."""
import os
import shutil
import subprocess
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
