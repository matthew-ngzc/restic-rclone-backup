import unittest
from unittest.mock import MagicMock, call, patch

from healthchecks import monitor


class HealthchecksTests(unittest.TestCase):
    def test_monitor_sends_start_and_success_signals(self):
        with patch("healthchecks.urlopen") as urlopen:
            response = MagicMock()
            response.read.return_value = b"OK"
            urlopen.return_value.__enter__.return_value = response
            with monitor("nightly", "https://hc.example/ping/secret/\n"):
                pass

        self.assertEqual(urlopen.call_args_list, [
            call("https://hc.example/ping/secret/start", timeout=5),
            call("https://hc.example/ping/secret", timeout=5),
        ])
        self.assertEqual(response.read.call_args_list, [call(128)] * 2)

    def test_monitor_sends_fail_signal_and_reraises_backup_error(self):
        with patch("healthchecks.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = b"OK"
            with self.assertRaisesRegex(RuntimeError, "backup failed"):
                with monitor("nightly", "https://hc.example/ping/secret"):
                    raise RuntimeError("backup failed")

        self.assertEqual([request.args[0] for request in urlopen.call_args_list], [
            "https://hc.example/ping/secret/start",
            "https://hc.example/ping/secret/fail",
        ])

    def test_unset_or_blank_url_does_not_contact_healthchecks(self):
        with patch("healthchecks.urlopen") as urlopen:
            for url in (None, "", "  "):
                with self.subTest(url=url):
                    with monitor("nightly", url):
                        pass
            urlopen.assert_not_called()

    def test_invalid_url_is_logged_without_url_contents(self):
        invalid_url = "not-a-url-with-secret-token"
        with self.assertLogs("healthchecks") as logs:
            with patch("healthchecks.urlopen") as urlopen:
                with monitor("nightly", invalid_url):
                    pass

        urlopen.assert_not_called()
        self.assertNotIn(invalid_url, "\n".join(logs.output))

    def test_failed_ping_is_logged_without_blocking_backup_or_leaking_url(self):
        ping_url = "https://hc.example/ping/secret-token"
        with self.assertLogs("healthchecks") as logs:
            with patch("healthchecks.urlopen", side_effect=OSError("connection refused")) as urlopen:
                with monitor("nightly", ping_url):
                    pass

        self.assertEqual(urlopen.call_count, 2)
        self.assertNotIn(ping_url, "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
