import unittest
from datetime import date
from unittest.mock import Mock, patch

from automation.daily_statistics import GetDailyStatistics


class ImmediateWait:
    def __init__(self, driver, timeout: int, poll_frequency: float = 0.5) -> None:
        self.driver = driver

    def until(self, condition):
        for _ in range(4):
            result = condition(self.driver)
            if result:
                return result
        raise TimeoutError("Condition was not met.")


class BookingCalendarTests(unittest.TestCase):
    @patch.object(GetDailyStatistics, "WebDriverWait", ImmediateWait)
    def test_loads_calendar_route_and_waits_for_stable_layout(self) -> None:
        driver = Mock()
        stable_layout = {
            "heading": "jeudi 31 décembre 2026",
            "labels": [
                {"time": "06:00", "y": 10},
                {"time": "07:00", "y": 50},
            ],
            "events": [],
        }
        driver.execute_script.side_effect = [
            True,
            stable_layout,
            stable_layout,
            stable_layout,
        ]

        GetDailyStatistics.wait_for_booking_calendar(
            driver,
            date(2026, 12, 31),
        )

        driver.get.assert_called_once_with(
            "https://gestion-370.livexperience.fr/creneaux.asp?"
            "date_reservation=2026-12-31&token="
        )
        self.assertEqual(driver.execute_script.call_count, 4)


if __name__ == "__main__":
    unittest.main()
