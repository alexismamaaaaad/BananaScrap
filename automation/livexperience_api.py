import re
from datetime import date, datetime, time as datetime_time, timedelta
from html.parser import HTMLParser
from typing import Any

import requests

BASE_URL = "https://gestion-370.livexperience.fr"
LOGIN_URL = f"{BASE_URL}/script_login.asp"
CALENDAR_URL = f"{BASE_URL}/loadCalendrier.asp"
DASHBOARD_URL = f"{BASE_URL}/dashboard.asp"
RESERVATION_URL = f"{BASE_URL}/reservation.asp"


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


class _AccessCodeParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.values: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "input":
            return
        attributes = dict(attrs)
        if attributes.get("name") == "code_acces":
            self.values.append(attributes.get("value") or "")


def create_authenticated_session(login: str, password: str) -> requests.Session:
    session = requests.Session()
    session.get(BASE_URL, timeout=15).raise_for_status()

    response = session.post(
        LOGIN_URL,
        data={"login": login, "mot_de_passe": password},
        headers={"Referer": BASE_URL},
        timeout=15,
    )
    response.raise_for_status()
    if not any(
        page in response.url.lower()
        for page in ("/dashboard.asp", "/creneaux.asp")
    ):
        raise RuntimeError("La connexion LiveExperience a échoué.")
    return session


def fetch_calendar_events_for_session(
    session: requests.Session,
    calendar_date: date,
) -> list[dict[str, Any]]:
    start = datetime.combine(calendar_date, datetime_time.min)
    end = start + timedelta(days=1)
    response = session.get(
        CALENDAR_URL,
        params={
            "token": "",
            "start": start.isoformat(timespec="seconds"),
            "end": end.isoformat(timespec="seconds"),
            "_": int(datetime.now().timestamp() * 1000),
        },
        timeout=15,
    )
    response.raise_for_status()

    try:
        events = response.json()
    except ValueError as error:
        raise RuntimeError(
            "Réponse calendrier non JSON ; l'authentification a peut-être échoué."
        ) from error

    if not isinstance(events, list) or any(
        not isinstance(event, dict) for event in events
    ):
        raise RuntimeError("Format de réponse inattendu pour le calendrier.")

    return [event for event in events if "id_client" in event]


def fetch_page(
    session: requests.Session,
    path: str,
    params: dict[str, str] | None = None,
) -> str:
    if not path.startswith("/") or path.startswith("//"):
        raise ValueError("Le chemin LiveExperience doit être relatif au domaine.")
    response = session.get(
        f"{BASE_URL}{path}",
        params=params,
        timeout=15,
    )
    response.raise_for_status()
    return response.text


def get_center_id(session: requests.Session) -> str:
    parser = _TextParser()
    parser.feed(fetch_page(session, "/dashboard.asp"))
    match = re.search(
        r"CODE\s+CLIENT\s+(\d+)",
        " ".join(parser.parts),
        re.IGNORECASE,
    )
    if not match:
        raise RuntimeError("Impossible de trouver le code client du centre.")
    return match.group(1)


def fetch_access_code(
    session: requests.Session,
    event: dict[str, Any],
    center_id: str,
) -> str:
    required_fields = ("resourceId", "date_reservation", "id", "prix", "id_client")
    missing_fields = [field for field in required_fields if field not in event]
    if missing_fields:
        raise RuntimeError(
            "Données de réservation manquantes : " + ", ".join(missing_fields)
        )

    response = session.get(
        RESERVATION_URL,
        params={
            "terrain": event["resourceId"],
            "date_reservation": event["date_reservation"],
            "id_reservation": event["id"],
            "prix": event["prix"],
            "id_client": event["id_client"],
            "idc": center_id,
            "token": "",
        },
        timeout=15,
    )
    response.raise_for_status()

    parser = _AccessCodeParser()
    parser.feed(response.text)
    if len(parser.values) != 1:
        raise RuntimeError(
            "La page de détail ne contient pas exactement un champ code_acces."
        )
    return parser.values[0]


def fetch_reservations_with_access_codes(
    login: str,
    password: str,
    calendar_date: date,
) -> list[dict[str, Any]]:
    session = create_authenticated_session(login, password)
    reservations = fetch_calendar_events_for_session(session, calendar_date)
    if reservations:
        center_id = get_center_id(session)
        for reservation in reservations:
            reservation["code_acces"] = fetch_access_code(
                session,
                reservation,
                center_id,
            )
    return reservations
