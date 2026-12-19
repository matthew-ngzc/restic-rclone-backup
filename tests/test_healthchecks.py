import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from healthchecks import monitor
from runner import load_config


class HealthchecksTests(unittest.TestCase):
    def response(self, body=b"OK"):
        response = MagicMock()
        response.read.return_value = body
        return response

    def test_monitor_sends_start_and_success_signals(self):
        response = self.response()
        with tempfile.TemporaryDirectory() as directory:
            url_file = Path(directory) / "healthchecks-url"
            url_file.write_text("https://hc.example/ping/secret/\n")

            with patch("healthchecks.urlopen") as urlopen:
                urlopen.return_value.__enter__.return_value = response
                with monitor("nightly", str(url_file)):
                    pass

        self.assertEqual(
            urlopen.call_args_list,
            [
                call("https://hc.example/ping/secret/start", timeout=5),
                call("https://hc.example/ping/secret", timeout=5),
            ],
        )
        self.assertEqual(response.read.call_args_list, [call(128)] * 2)

    def test_monitor_sends_fail_signal_and_reraises_backup_error(self):
        response = self.response()
        with tempfile.TemporaryDirectory() as directory:
            url_file = Path(directory) / "healthchecks-url"
            url_file.write_text("https://hc.example/ping/secret")

            with patch("healthchecks.urlopen") as urlopen:
                urlopen.return_value.__enter__.return_value = response
                with self.assertRaisesRegex(RuntimeError, "backup failed"):
                    with monitor("nightly", str(url_file)):
                        raise RuntimeError("backup failed")

        self.assertEqual(
            [call.args[0] for call in urlopen.call_args_list],
            [
                "https://hc.example/ping/secret/start",
                "https://hc.example/ping/secret/fail",
            ],
        )

    def test_monitor_without_url_file_does_not_contact_healthchecks(self):
        with patch("healthchecks.urlopen") as urlopen:
            with monitor("nightly", None):
                pass

        urlopen.assert_not_called()

    def test_invalid_url_is_logged_without_url_contents(self):
        invalid_url = "not-a-url-with-secret-token"
        with tempfile.TemporaryDirectory() as directory:
            url_file = Path(directory) / "healthchecks-url"
            url_file.write_text(invalid_url)

            with self.assertLogs("healthchecks", logging.WARNING) as logs:
                with patch("healthchecks.urlopen") as urlopen:
                    with monitor("nightly", str(url_file)):
                        pass

        urlopen.assert_not_called()
        self.assertTrue(logs.output)
        self.assertNotIn(invalid_url, "\n".join(logs.output))

    def test_missing_url_file_is_logged_without_blocking_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            url_file = Path(directory) / "does-not-exist"

            with self.assertLogs("healthchecks", logging.WARNING) as logs:
                with patch("healthchecks.urlopen") as urlopen:
                    with monitor("nightly", str(url_file)):
                        pass

        urlopen.assert_not_called()
        self.assertTrue(logs.output)

    def test_failed_ping_is_logged_without_blocking_backup_or_leaking_url(self):
        ping_url = "https://hc.example/ping/secret-token"
        with tempfile.TemporaryDirectory() as directory:
            url_file = Path(directory) / "healthchecks-url"
            url_file.write_text(ping_url)

            with self.assertLogs("healthchecks", logging.WARNING) as logs:
                with patch("healthchecks.urlopen", side_effect=OSError("connection refused")) as urlopen:
                    with monitor("nightly", str(url_file)):
                        self.assertTrue(True)

        self.assertEqual(urlopen.call_count, 2)
        self.assertTrue(logs.output)
        self.assertNotIn(ping_url, "\n".join(logs.output))


class HealthchecksConfigTests(unittest.TestCase):
    def config(self, job):
        return {
            "hostname": "backup-host",
            "timezone": "UTC",
            "jobs": {"nightly": {
                "schedule": "03:00",
                "repository": "/backups/nightly",
                "password_file": "/credentials/password",
                "paths": ["/sources/data"],
                **job,
            }},
        }

    def load(self, job):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.json"
            path.write_text(json.dumps(self.config(job)))
            jobs, _zone = load_config(path)
            return jobs["nightly"]

    def test_healthchecks_url_file_is_optional(self):
        self.assertIsNone(self.load({}).healthchecks_url_file)

    def test_healthchecks_url_file_is_preserved_when_configured(self):
        self.assertEqual(
            self.load({"healthchecks_url_file": "/credentials/healthchecks-url"}).healthchecks_url_file,
            "/credentials/healthchecks-url",
        )


if __name__ == "__main__":
    unittest.main()
