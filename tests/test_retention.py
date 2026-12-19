import unittest
from types import SimpleNamespace
from zoneinfo import ZoneInfo
from unittest.mock import patch

from runner import Retention, expire, retention_ids, retention_policy


def snapshot(identifier, timestamp):
    return {"id": identifier, "time": timestamp}


class RetentionTests(unittest.TestCase):
    def test_omitted_retention_defaults_to_all_zero_and_keeps_every_snapshot(self):
        complete = [
            snapshot("latest", "2025-03-20T18:00:00+00:00"),
            snapshot("same-day-older", "2025-03-20T10:00:00+00:00"),
            snapshot("older", "2025-02-20T18:00:00+00:00"),
        ]

        self.assertEqual(Retention(), Retention(0, 0, 0, 0, 0))
        self.assertEqual(retention_policy({}), Retention())
        self.assertEqual(
            retention_ids(complete, ZoneInfo("UTC"), Retention()),
            {item["id"] for item in complete},
        )

    def test_partial_retention_settings_default_other_tiers_to_zero(self):
        self.assertEqual(
            retention_policy({"weekly": 2}),
            Retention(daily=0, weekly=2),
        )
        self.assertEqual(
            retention_policy({"daily": 0, "monthly": 3}),
            Retention(daily=0, monthly=3),
        )

    def test_explicit_zero_daily_retention_is_allowed(self):
        self.assertEqual(retention_policy({"daily": 0}), Retention())

    def test_all_zero_retention_skips_forget_and_prune(self):
        job = SimpleNamespace(retention=Retention())

        with patch("runner.restic") as restic, patch("runner.list_snapshots") as snapshots:
            expire(job, ZoneInfo("UTC"), [])

        restic.assert_not_called()
        snapshots.assert_not_called()

    def test_explicit_daily_and_weekly_policy_keeps_legacy_windows(self):
        complete = [
            snapshot("latest", "2025-03-20T18:00:00+00:00"),
            snapshot("same-day-older", "2025-03-20T10:00:00+00:00"),
            snapshot("daily-19", "2025-03-19T18:00:00+00:00"),
            snapshot("daily-17", "2025-03-17T18:00:00+00:00"),
            snapshot("weekly-mar12", "2025-03-12T18:00:00+00:00"),
            snapshot("weekly-mar03", "2025-03-03T18:00:00+00:00"),
            snapshot("weekly-feb20", "2025-02-20T18:00:00+00:00"),
            snapshot("weekly-feb10", "2025-02-10T18:00:00+00:00"),
            snapshot("weekly-jan30", "2025-01-30T18:00:00+00:00"),
            snapshot("weekly-jan15", "2025-01-15T18:00:00+00:00"),
        ]

        self.assertEqual(
            retention_ids(complete, ZoneInfo("UTC"), Retention(daily=7, weekly=4)),
            {
                "latest",
                "daily-19",
                "daily-17",
                "weekly-mar12",
                "weekly-mar03",
                "weekly-feb20",
                "weekly-feb10",
            },
        )

    def test_monthly_only_keeps_latest_snapshot_from_newest_available_months(self):
        complete = [
            snapshot("march-latest", "2025-03-20T18:00:00+00:00"),
            snapshot("march-same-day-older", "2025-03-20T10:00:00+00:00"),
            snapshot("february-latest", "2025-02-10T18:00:00+00:00"),
            snapshot("february-earlier", "2025-02-02T18:00:00+00:00"),
            snapshot("january-latest", "2025-01-31T18:00:00+00:00"),
            snapshot("december", "2024-12-31T18:00:00+00:00"),
        ]

        self.assertEqual(
            retention_ids(
                complete,
                ZoneInfo("UTC"),
                Retention(monthly=3),
            ),
            {"march-latest", "february-latest", "january-latest"},
        )

    def test_daily_selection_uses_local_date_at_timezone_boundary(self):
        complete = [
            snapshot("mar20-late", "2025-03-20T15:00:00+00:00"),
            snapshot("mar20-midnight", "2025-03-19T16:00:00+00:00"),
            snapshot("mar19-late", "2025-03-19T15:59:59+00:00"),
            snapshot("mar18", "2025-03-18T15:59:59+00:00"),
        ]

        self.assertEqual(
            retention_ids(
                complete,
                ZoneInfo("Asia/Singapore"),
                Retention(daily=2, weekly=0),
            ),
            {"mar20-late", "mar19-late"},
        )

    def test_tiers_use_the_previous_tiers_covered_window(self):
        complete = [
            snapshot("daily-newest", "2025-03-16T20:00:00+00:00"),
            snapshot("daily-previous", "2025-03-15T20:00:00+00:00"),
            snapshot("weekly-mar14", "2025-03-14T20:00:00+00:00"),
            snapshot("weekly-mar09", "2025-03-09T20:00:00+00:00"),
            snapshot("fortnight-feb23", "2025-02-23T20:00:00+00:00"),
            snapshot("monthly-jan31", "2025-01-31T20:00:00+00:00"),
            snapshot("yearly-dec31", "2024-12-31T20:00:00+00:00"),
            snapshot("outside-year", "2023-12-31T20:00:00+00:00"),
        ]

        self.assertEqual(
            retention_ids(
                complete,
                ZoneInfo("UTC"),
                Retention(daily=2, weekly=2, fortnightly=1, monthly=1, yearly=1),
            ),
            {
                "daily-newest",
                "daily-previous",
                "weekly-mar14",
                "weekly-mar09",
                "fortnight-feb23",
                "monthly-jan31",
                "yearly-dec31",
            },
        )

    def test_empty_history_has_no_retention_ids(self):
        self.assertEqual(
            retention_ids([], ZoneInfo("UTC"), Retention()),
            set(),
        )


if __name__ == "__main__":
    unittest.main()
