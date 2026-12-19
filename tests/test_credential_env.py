import json
import os
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import call, patch

from runner import collect, load_config, restic, run_job


class CredentialEnvTests(unittest.TestCase):
    def load_job(self, **credentials):
        config = {
            "hostname": "test-host",
            "timezone": "UTC",
            "jobs": {"test": {
                "schedule": "03:00",
                "repository": "/repositories/test",
                "paths": ["/sources/test"],
                **credentials,
            }},
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.json"
            path.write_text(json.dumps(config))
            jobs, zone = load_config(path)
        return jobs["test"], zone

    def test_env_password_takes_precedence_without_appearing_in_arguments(self):
        job, _ = self.load_job(password_env="BACKUP_PASSWORD", password_file="/password",
                               healthchecks_url_env="BACKUP_PING_URL")
        with patch.dict(os.environ, {"BACKUP_PASSWORD": " example password ",
                                     "RESTIC_PASSWORD": "other password",
                                     "BACKUP_PING_URL": "https://hc.example/example"}, clear=True):
            with patch("runner.subprocess.run") as run:
                run.return_value.returncode = 0
                restic(job, "snapshots")

        args, kwargs = run.call_args
        self.assertEqual(args[0], ["restic", "--repo", job.repository, "snapshots"])
        self.assertEqual(kwargs["env"]["RESTIC_PASSWORD"], " example password ")
        self.assertNotIn("BACKUP_PASSWORD", kwargs["env"])
        self.assertNotIn("BACKUP_PING_URL", kwargs["env"])

    def test_unset_or_blank_password_uses_file(self):
        job, _ = self.load_job(password_env="BACKUP_PASSWORD", password_file="/password")
        for value in (None, "", "  "):
            with self.subTest(value=value):
                env = {"RESTIC_PASSWORD": "unrelated password"}
                if value is not None:
                    env["BACKUP_PASSWORD"] = value
                with patch.dict(os.environ, env, clear=True):
                    with patch("runner.subprocess.run") as run:
                        run.return_value.returncode = 0
                        restic(job, "snapshots")
                self.assertIn("--password-file", run.call_args.args[0])
                self.assertIn("/password", run.call_args.args[0])
                self.assertNotIn("RESTIC_PASSWORD", run.call_args.kwargs["env"])

    def test_missing_password_fails_before_running_restic(self):
        job, _ = self.load_job(password_env="BACKUP_PASSWORD")
        with patch.dict(os.environ, {}, clear=True):
            with patch("runner.subprocess.run") as run:
                with self.assertRaisesRegex(ValueError, "set BACKUP_PASSWORD"):
                    restic(job, "snapshots")
        run.assert_not_called()

    def test_export_command_does_not_inherit_configured_credential_values(self):
        job, _ = self.load_job(
            password_env="BACKUP_PASSWORD", healthchecks_url_env="BACKUP_PING_URL",
            paths=[], export_command=["/collectors/export-app"],
        )

        def export(_command, *, cwd, env, capture_output):
            self.assertNotIn("BACKUP_PASSWORD", env)
            self.assertNotIn("BACKUP_PING_URL", env)
            self.assertEqual(env["KEEP_ME"], "ordinary setting")
            Path(env["BACKUP_EXPORT_DIR"], "backup.txt").write_text("fixture")
            return subprocess.CompletedProcess([], 0)

        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"BACKUP_PASSWORD": "test password",
                                         "BACKUP_PING_URL": "https://hc.example/test",
                                         "KEEP_ME": "ordinary setting"}, clear=True):
                with patch("runner.subprocess.run", side_effect=export):
                    collect(job, Path(directory))

    def test_password_source_is_required_and_names_are_validated(self):
        with self.assertRaisesRegex(ValueError, "provide password_file or password_env"):
            self.load_job()
        with self.assertRaisesRegex(ValueError, "password_env must be an environment variable name"):
            self.load_job(password_env="${INVALID}")
        with self.assertRaisesRegex(ValueError, "healthchecks_url_env must be an environment variable name"):
            self.load_job(password_file="/password", healthchecks_url_env="INVALID URL")

    def test_blank_ping_is_optional_and_configured_value_sends_pings(self):
        job, zone = self.load_job(password_file="/password", healthchecks_url_env="BACKUP_PING_URL")
        with tempfile.TemporaryDirectory() as directory:
            with patch("runner.STATE", Path(directory)), patch("runner.backup") as backup:
                with patch("healthchecks.urlopen") as urlopen:
                    urlopen.return_value.__enter__.return_value.read.return_value = b"OK"
                    for value in (None, "", "  "):
                        with self.subTest(value=value):
                            env = {} if value is None else {"BACKUP_PING_URL": value}
                            with patch.dict(os.environ, env, clear=True):
                                run_job(job, zone)
                            urlopen.assert_not_called()
                    with patch.dict(os.environ, {"BACKUP_PING_URL": "https://hc.example/env"}, clear=True):
                        run_job(job, zone)
                    self.assertEqual(urlopen.call_args_list, [
                        call("https://hc.example/env/start", timeout=5),
                        call("https://hc.example/env", timeout=5),
                    ])
                    urlopen.reset_mock()
                    fallback = Path(directory) / "ping-url"
                    fallback.write_text("https://hc.example/file\n")
                    with patch.dict(os.environ, {"BACKUP_PING_URL": ""}, clear=True):
                        run_job(replace(job, healthchecks_url_file=str(fallback)), zone)
                    self.assertEqual(urlopen.call_args_list, [
                        call("https://hc.example/file/start", timeout=5),
                        call("https://hc.example/file", timeout=5),
                    ])
                self.assertEqual(backup.call_count, 5)


if __name__ == "__main__":
    unittest.main()
