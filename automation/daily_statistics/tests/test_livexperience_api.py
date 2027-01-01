import unittest
from datetime import date
from unittest.mock import Mock, patch

from automation import livexperience_api


class LiveExperienceApiTests(unittest.TestCase):
    @patch.object(livexperience_api.requests, "Session")
    def test_enriches_calendar_reservations_with_access_codes(
        self,
        session_factory: Mock,
    ) -> None:
        session = session_factory.return_value
        root_response = Mock()
        login_response = Mock()
        login_response.url = f"{livexperience_api.BASE_URL}/dashboard.asp"
        calendar_response = Mock()
        event_with_client = {"id": "event-1", "id_client": "client-1"}
        event_without_client = {"id": "event-2"}
        event_with_empty_client = {"id": "event-3", "id_client": ""}
        calendar_response.json.return_value = [
            {
                **event_with_client,
                "resourceId": "court-1",
                "date_reservation": "31/12/2026_10:30:00",
                "prix": "36",
            },
            event_without_client,
            {
                **event_with_empty_client,
                "resourceId": "court-2",
                "date_reservation": "31/12/2026_11:00:00",
                "prix": "20",
            },
        ]
        dashboard_response = Mock(text="<h1>Banana Padel (CODE CLIENT 378)</h1>")
        first_detail_response = Mock(
            text='<input name="code_acces" value="111111">'
        )
        second_detail_response = Mock(
            text='<input name="code_acces" value="222222">'
        )
        session.get.side_effect = [
            root_response,
            calendar_response,
            dashboard_response,
            first_detail_response,
            second_detail_response,
        ]
        session.post.return_value = login_response

        events = livexperience_api.fetch_reservations_with_access_codes(
            "test-login",
            "test-password",
            date(2026, 12, 31),
        )

        self.assertEqual(
            [event["code_acces"] for event in events],
            ["111111", "222222"],
        )
        self.assertEqual(len(events), 2)
        session.get.assert_any_call(livexperience_api.BASE_URL, timeout=15)
        session.post.assert_called_once_with(
            livexperience_api.LOGIN_URL,
            data={"login": "test-login", "mot_de_passe": "test-password"},
            headers={"Referer": livexperience_api.BASE_URL},
            timeout=15,
        )
        calendar_call = session.get.call_args_list[1]
        self.assertEqual(calendar_call.args, (livexperience_api.CALENDAR_URL,))
        self.assertEqual(
            calendar_call.kwargs["params"]["start"],
            "2026-12-31T00:00:00",
        )
        self.assertEqual(
            calendar_call.kwargs["params"]["end"],
            "2027-01-01T00:00:00",
        )
        self.assertEqual(
            session.get.call_args_list[2].args,
            (f"{livexperience_api.BASE_URL}/dashboard.asp",),
        )
        detail_call = session.get.call_args_list[3]
        self.assertEqual(detail_call.args, (livexperience_api.RESERVATION_URL,))
        self.assertEqual(
            detail_call.kwargs["params"],
            {
                "terrain": "court-1",
                "date_reservation": "31/12/2026_10:30:00",
                "id_reservation": "event-1",
                "prix": "36",
                "id_client": "client-1",
                "idc": "378",
                "token": "",
            },
        )

    @patch.object(livexperience_api.requests, "Session")
    def test_rejects_login_without_authenticated_redirect(
        self,
        session_factory: Mock,
    ) -> None:
        session = session_factory.return_value
        session.get.return_value = Mock()
        session.post.return_value = Mock(
            url=f"{livexperience_api.BASE_URL}/script_login.asp"
        )

        with self.assertRaisesRegex(RuntimeError, "connexion LiveExperience"):
            livexperience_api.fetch_reservations_with_access_codes(
                "test-login",
                "test-password",
                date(2026, 12, 31),
            )

    @patch.object(livexperience_api.requests, "Session")
    def test_rejects_non_json_calendar_response(
        self,
        session_factory: Mock,
    ) -> None:
        session = session_factory.return_value
        calendar_response = Mock()
        calendar_response.json.side_effect = ValueError("invalid JSON")
        session.get.side_effect = [Mock(), calendar_response]
        session.post.return_value = Mock(
            url=f"{livexperience_api.BASE_URL}/dashboard.asp"
        )

        with self.assertRaisesRegex(RuntimeError, "non JSON"):
            livexperience_api.fetch_reservations_with_access_codes(
                "test-login",
                "test-password",
                date(2026, 12, 31),
            )


if __name__ == "__main__":
    unittest.main()
