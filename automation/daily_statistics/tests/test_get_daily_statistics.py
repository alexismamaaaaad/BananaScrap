import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from automation.daily_statistics import GetDailyStatistics


class CalendarStatisticsTests(unittest.TestCase):
    def test_counts_only_client_bookings_by_court(self) -> None:
        events = [
            {"id_client": "client-1", "resourceId": "2769"},
            {"id_client": "", "resourceId": 2770},
            {"resourceId": "2768"},
        ]

        self.assertEqual(
            GetDailyStatistics.count_slots_by_resource_id(events),
            {"DOUBLE 1": 1, "DOUBLE 2": 1, "Simple": 0},
        )

    def test_rejects_unknown_court_id(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "inconnu"):
            GetDailyStatistics.count_slots_by_resource_id(
                [{"id_client": "client-1", "resourceId": "unknown"}]
            )


class CancellationRequestTests(unittest.TestCase):
    def test_requests_cancellations_for_the_current_date(self) -> None:
        session = Mock()
        today = datetime(2027, 1, 1)

        with (
            patch.object(GetDailyStatistics, "LOGIN", "test-login"),
            patch.object(GetDailyStatistics, "PASSWORD", "test-password"),
            patch.object(GetDailyStatistics, "local_now", return_value=today),
            patch.object(
                GetDailyStatistics,
                "create_authenticated_session",
                return_value=session,
            ),
            patch.object(
                GetDailyStatistics,
                "fetch_calendar_events_for_session",
                return_value=[],
            ),
            patch.object(GetDailyStatistics, "fetch_page", return_value="") as fetch_page,
            patch.object(
                GetDailyStatistics,
                "parse_payment_totals",
                side_effect=[["100", "10", "90"], ["200", "20", "180"]],
            ),
            patch.object(
                GetDailyStatistics,
                "parse_dashboard_badges",
                return_value=("1", "2"),
            ),
            patch.object(
                GetDailyStatistics,
                "parse_cancellation_rows",
                return_value=[],
            ),
            patch.object(GetDailyStatistics, "save_to_excel"),
            patch.object(GetDailyStatistics, "save_to_google_sheet"),
            patch.object(GetDailyStatistics, "save_daily_stats_html"),
            patch.object(GetDailyStatistics, "log_step"),
        ):
            GetDailyStatistics.main()

        fetch_page.assert_any_call(
            session,
            "/annulations.asp",
            params={"date_annulation": "2027-01-01"},
        )


if __name__ == "__main__":
    unittest.main()
