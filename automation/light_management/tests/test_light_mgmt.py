import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock, call, patch
from zoneinfo import ZoneInfo

from automation.light_management.LightMgmt import (
    Booking,
    LightDecision,
    _build_driver,
    _load_environment,
    _apply_light_decision,
    _wait_for_stable_calendar,
    bookings_from_calendar_layout,
    decide_light_action,
    send_light_transition_email,
    SmartPlugController,
)

TIMEZONE = ZoneInfo("Europe/Paris")


def at(hour: int, minute: int) -> datetime:
    return datetime(2026, 12, 30, hour, minute, tzinfo=TIMEZONE)


def booking(start: tuple[int, int], end: tuple[int, int]) -> Booking:
    return Booking(at(*start), at(*end))


class EnvironmentTests(unittest.TestCase):
    @patch("automation.light_management.LightMgmt.load_dotenv")
    def test_loads_project_and_repository_environment_files(
        self,
        load_dotenv: Mock,
    ) -> None:
        _load_environment()

        project_directory = Path(__file__).resolve().parents[1]
        repository_root = project_directory.parents[1]
        self.assertEqual(
            load_dotenv.call_args_list,
            [
                call(project_directory / ".env"),
                call(repository_root / ".env"),
            ],
        )


class LightDecisionTests(unittest.TestCase):
    def test_active_booking_requests_light_on(self) -> None:
        decision = decide_light_action([booking((10, 0), (11, 30))], at(10, 15))

        self.assertIs(decision.desired_on, True)
        self.assertIn("10:00-11:30", decision.reason)

    def test_booking_starting_in_exactly_15_minutes_requests_light_on(self) -> None:
        decision = decide_light_action([booking((10, 30), (12, 0))], at(10, 15))

        self.assertIs(decision.desired_on, True)
        self.assertIn("10:30", decision.reason)
        self.assertIn("15 min", decision.reason)

    def test_booking_starting_in_16_minutes_does_not_turn_light_on_yet(self) -> None:
        decision = decide_light_action([booking((10, 31), (12, 0))], at(10, 15))

        self.assertIsNone(decision.desired_on)

    def test_keeps_current_state_when_booking_is_within_next_hour(self) -> None:
        bookings = [
            booking((10, 0), (11, 0)),
            booking((12, 0), (13, 30)),
        ]

        decision = decide_light_action(bookings, at(11, 30))

        self.assertIsNone(decision.desired_on)

    def test_turns_off_30_minutes_after_last_booking_if_no_booking_in_next_hour(
        self,
    ) -> None:
        decision = decide_light_action([booking((10, 0), (11, 30))], at(12, 0))

        self.assertIs(decision.desired_on, False)
        self.assertIn("11:30", decision.reason)
        self.assertIn("30 min", decision.reason)

    def test_does_not_turn_off_before_30_minutes_after_booking(self) -> None:
        decision = decide_light_action([booking((10, 0), (11, 30))], at(11, 45))

        self.assertIsNone(decision.desired_on)

    def test_booking_exactly_one_hour_away_does_not_block_turn_off(self) -> None:
        bookings = [
            booking((10, 0), (11, 30)),
            booking((13, 0), (14, 30)),
        ]

        decision = decide_light_action(bookings, at(12, 0))

        self.assertIs(decision.desired_on, False)

    def test_no_past_booking_means_no_delayed_shutdown(self) -> None:
        decision = decide_light_action([], at(12, 0))

        self.assertIsNone(decision.desired_on)


class CalendarLayoutTests(unittest.TestCase):
    def test_waits_until_calendar_heading_matches_requested_date(self) -> None:
        labels = [
            {"time": "06:00", "y": 10},
            {"time": "07:00", "y": 20},
        ]
        stale_layout = {
            "heading": "mercredi 30 décembre 2026",
            "labels": labels,
            "events": [],
        }
        requested_layout = {
            "heading": "jeudi 31 décembre 2026",
            "labels": labels,
            "events": [],
        }
        driver = Mock()

        with (
            patch(
                "automation.light_management.LightMgmt._read_calendar_layout",
                side_effect=[
                    stale_layout,
                    requested_layout,
                    requested_layout,
                    requested_layout,
                ],
            ),
            patch(
                "automation.light_management.LightMgmt.time.monotonic",
                side_effect=iter(range(100)),
            ),
            patch("automation.light_management.LightMgmt.time.sleep"),
        ):
            layout = _wait_for_stable_calendar(driver, date(2026, 12, 31))

        self.assertEqual(layout["heading"], requested_layout["heading"])

    def test_converts_event_geometry_to_booking_times(self) -> None:
        bookings = bookings_from_calendar_layout(
            date(2026, 12, 30),
            [
                {"time": "06:00", "y": -171},
                {"time": "07:00", "y": -130},
                {"time": "08:00", "y": -89},
            ],
            [
                {"top": 136, "height": 62},
                {"top": 34, "height": 41},
            ],
        )

        self.assertEqual(
            [(item.start.hour, item.start.minute, item.end.hour, item.end.minute) for item in bookings],
            [(13, 30, 15, 0), (11, 0, 12, 0)],
        )


class BrowserSetupTests(unittest.TestCase):
    @patch("automation.light_management.LightMgmt.webdriver.Chrome")
    def test_sets_browser_timezone_to_paris(self, chrome: Mock) -> None:
        driver = _build_driver()

        self.assertIs(driver, chrome.return_value)
        driver.execute_cdp_cmd.assert_called_once_with(
            "Emulation.setTimezoneOverride",
            {"timezoneId": "Europe/Paris"},
        )


class TuyaControllerTests(unittest.TestCase):
    @patch("automation.light_management.LightMgmt.TuyaOpenAPI")
    def test_does_not_send_redundant_command(self, api_class: Mock) -> None:
        api = api_class.return_value
        api.get.return_value = {
            "success": True,
            "result": [{"code": "switch_1", "value": True}],
        }
        controller = SmartPlugController("endpoint", "access-id", "secret", "device")

        state_changed = controller.ensure_power_state(True)

        self.assertFalse(state_changed)
        api.post.assert_not_called()

    @patch("automation.light_management.LightMgmt.TuyaOpenAPI")
    def test_dry_run_keeps_planned_transition_without_sending_command(
        self,
        api_class: Mock,
    ) -> None:
        api = api_class.return_value
        api.get.return_value = {
            "success": True,
            "result": [{"code": "switch_1", "value": False}],
        }
        controller = SmartPlugController("endpoint", "access-id", "secret", "device")

        state_changed = controller.ensure_power_state(True)

        self.assertTrue(state_changed)
        api.post.assert_not_called()

    @patch("automation.light_management.LightMgmt.TuyaOpenAPI")
    def test_retained_power_command_sends_requested_state_when_called(
        self,
        api_class: Mock,
    ) -> None:
        api = api_class.return_value
        api.post.return_value = {"success": True}
        controller = SmartPlugController("endpoint", "access-id", "secret", "device")

        controller._set_power_state(False)

        api.post.assert_called_once_with(
            "/v1.0/devices/device/commands",
            {"commands": [{"code": "switch_1", "value": False}]},
        )


class LightTransitionEmailTests(unittest.TestCase):
    @patch("automation.light_management.LightMgmt.send_light_transition_email")
    def test_does_not_email_when_light_is_already_in_requested_state(
        self,
        send_email: Mock,
    ) -> None:
        controller = Mock()
        controller.ensure_power_state.return_value = False

        changed = _apply_light_decision(
            controller,
            LightDecision(True, "Un créneau commence à 10:30."),
            at(10, 15),
            "test-api-key",
        )

        self.assertFalse(changed)
        send_email.assert_not_called()

    @patch("automation.light_management.LightMgmt.send_light_transition_email")
    def test_emails_after_a_real_state_change(
        self,
        send_email: Mock,
    ) -> None:
        controller = Mock()
        controller.ensure_power_state.return_value = True
        decision = LightDecision(False, "Fin du dernier créneau.")
        changed_at = at(12, 0)

        changed = _apply_light_decision(
            controller,
            decision,
            changed_at,
            "test-api-key",
        )

        self.assertTrue(changed)
        send_email.assert_called_once_with(
            False,
            decision.reason,
            changed_at,
            "test-api-key",
        )

    @patch("automation.light_management.LightMgmt.send_light_transition_email")
    def test_does_not_email_when_decision_requires_no_change(
        self,
        send_email: Mock,
    ) -> None:
        controller = Mock()

        changed = _apply_light_decision(
            controller,
            LightDecision(None, "Aucune action."),
            at(12, 0),
            "test-api-key",
        )

        self.assertFalse(changed)
        controller.ensure_power_state.assert_not_called()
        send_email.assert_not_called()

    @patch("automation.light_management.LightMgmt.resend.Emails.send")
    def test_sends_transition_email_with_action_and_reason(
        self,
        send_email: Mock,
    ) -> None:
        send_light_transition_email(
            True,
            "Prochain créneau à 10:30, dans 15 min.",
            at(10, 15),
            "test-api-key",
        )

        self.assertEqual(
            send_email.call_args.args[0],
            {
                "from": "Banana_Stats@resend.dev",
                "to": ["roc4invest@gmail.com"],
                "subject": "Banana Padel - Allumage de la lumière",
                "html": (
                    "<p>Il faut <strong>allumer</strong> la lumière.</p>"
                    "<p><strong>Heure :</strong> 30/12/2026 à 10:15</p>"
                    "<p><strong>État demandé :</strong> allumée</p>"
                    "<p><strong>Raison :</strong> "
                    "Prochain créneau à 10:30, dans 15 min.</p>"
                ),
            },
        )


if __name__ == "__main__":
    unittest.main()
