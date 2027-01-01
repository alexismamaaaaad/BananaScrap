import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
import resend
from tuya_connector import TUYA_LOGGER, TuyaOpenAPI

from automation.livexperience_api import (
    create_authenticated_session,
    fetch_calendar_events_for_session,
)

LOCAL_TIMEZONE = ZoneInfo("Europe/Paris")
TUYA_ENDPOINT = "https://openapi.tuyaeu.com"
TUYA_SWITCH_CODE = "switch_1"
ANTICIPATION = timedelta(minutes=15)
NO_BOOKING_LOOKAHEAD = timedelta(hours=1)
OFF_DELAY = timedelta(minutes=30)

TUYA_LOGGER.setLevel(logging.ERROR)


@dataclass(frozen=True)
class Booking:
    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValueError("Les dates des réservations doivent inclure un fuseau horaire.")
        if self.end <= self.start:
            raise ValueError("La fin d'une réservation doit être après son début.")


@dataclass(frozen=True)
class LightDecision:
    desired_on: bool | None
    reason: str


def decide_light_action(bookings: list[Booking], now: datetime) -> LightDecision:
    if now.tzinfo is None:
        raise ValueError("L'heure courante doit inclure un fuseau horaire.")

    active_bookings = sorted(
        (
            booking
            for booking in bookings
            if booking.start <= now < booking.end
        ),
        key=lambda booking: booking.start,
    )
    if active_bookings:
        active_periods = ", ".join(
            f"{booking.start:%H:%M}-{booking.end:%H:%M}"
            for booking in active_bookings
        )
        return LightDecision(
            True,
            f"Créneau(x) en cours : {active_periods}.",
        )

    upcoming_bookings = sorted(
        (booking for booking in bookings if now <= booking.start),
        key=lambda booking: booking.start,
    )
    if upcoming_bookings:
        next_booking = upcoming_bookings[0]
        minutes_until_start = int(
            (next_booking.start - now).total_seconds() // 60
        )
        if next_booking.start <= now + ANTICIPATION:
            return LightDecision(
                True,
                f"Prochain créneau à {next_booking.start:%H:%M}, "
                f"dans {minutes_until_start} min.",
            )

        if next_booking.start < now + NO_BOOKING_LOOKAHEAD:
            return LightDecision(
                None,
                f"Prochain créneau à {next_booking.start:%H:%M}, "
                f"dans {minutes_until_start} min ; état inchangé.",
            )

    last_booking_end = max(
        (booking.end for booking in bookings if booking.end <= now),
        default=None,
    )
    if last_booking_end is not None and now >= last_booking_end + OFF_DELAY:
        if upcoming_bookings:
            next_start_reason = (
                f"Prochain créneau à {upcoming_bookings[0].start:%H:%M}, "
                "hors de l'heure à venir."
            )
        else:
            next_start_reason = "Aucun autre créneau n'est programmé."
        return LightDecision(
            False,
            f"Dernier créneau terminé à {last_booking_end:%H:%M} ; "
            f"délai de 30 min écoulé. {next_start_reason}",
        )

    return LightDecision(None, "Aucune action nécessaire pour le moment.")


def _parse_calendar_datetime(value: Any, field_name: str) -> datetime:
    if not isinstance(value, str):
        raise RuntimeError(f"Calendar event has no valid {field_name}.")
    try:
        parsed = datetime.fromisoformat(value.replace(" ", "T", 1))
    except ValueError as error:
        raise RuntimeError(f"Invalid calendar {field_name}: {value!r}.") from error
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=LOCAL_TIMEZONE)
    return parsed.astimezone(LOCAL_TIMEZONE)


def bookings_from_calendar_events(
    events: list[dict[str, Any]],
) -> list[Booking]:
    bookings = []
    for event in events:
        if "id_client" not in event:
            continue
        start = _parse_calendar_datetime(event.get("start"), "start")
        end = _parse_calendar_datetime(event.get("end"), "end")
        bookings.append(Booking(start=start, end=end))
    return bookings


def _required_environment_value(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"La variable d'environnement {name} est obligatoire.")
    return value


def _load_environment() -> None:
    source_directory = Path(__file__).resolve().parent
    load_dotenv(source_directory / ".env")
    load_dotenv(source_directory.parents[1] / ".env")


class SmartPlugController:
    def __init__(
        self,
        endpoint: str,
        access_id: str,
        access_secret: str,
        device_id: str,
        switch_code: str = TUYA_SWITCH_CODE,
    ) -> None:
        self.api = TuyaOpenAPI(endpoint, access_id, access_secret)
        self.api.connect()
        self.device_id = device_id
        self.switch_code = switch_code

    def get_power_state(self) -> bool:
        response = self.api.get(f"/v1.0/devices/{self.device_id}/status")
        if not response.get("success"):
            raise RuntimeError(
                "Lecture de l'état Tuya impossible "
                f"({response.get('code', 'code inconnu')}: "
                f"{response.get('msg', 'sans détail')})."
            )

        statuses = response.get("result")
        if not isinstance(statuses, list):
            raise RuntimeError("Réponse Tuya invalide pour l'état de l'appareil.")

        for status in statuses:
            if not isinstance(status, dict):
                raise RuntimeError("Élément de statut Tuya invalide.")
            if status.get("code") != self.switch_code:
                continue
            value = status.get("value")
            if isinstance(value, bool):
                return value
            if isinstance(value, str) and value.lower() in {"true", "false"}:
                return value.lower() == "true"
            if isinstance(value, int) and value in {0, 1}:
                return bool(value)
            raise RuntimeError("Valeur d'état du relais Tuya invalide.")

        raise RuntimeError(
            f"Le code d'état {self.switch_code!r} est absent de la réponse Tuya."
        )

    def _set_power_state(self, desired_on: bool) -> None:
        response = self.api.post(
            f"/v1.0/devices/{self.device_id}/commands",
            {
                "commands": [
                    {"code": self.switch_code, "value": desired_on}
                ]
            },
        )
        if not response.get("success"):
            action = "allumage" if desired_on else "extinction"
            raise RuntimeError(
                f"Commande Tuya d'{action} refusée "
                f"({response.get('code', 'code inconnu')}: "
                f"{response.get('msg', 'sans détail')})."
            )

    def ensure_power_state(self, desired_on: bool) -> bool:
        if self.get_power_state() == desired_on:
            logging.info("La lumière est déjà dans l'état demandé.")
            return False
        # Décommenter pour réactiver le pilotage physique de la lumière.
        # self._set_power_state(desired_on)
        logging.info(
            "Simulation : commande Tuya ignorée, la lumière serait %s.",
            "allumée" if desired_on else "éteinte",
        )
        return True


def send_light_transition_email(
    desired_on: bool,
    reason: str,
    changed_at: datetime,
    api_key: str,
) -> None:
    resend.api_key = api_key
    action = "allumer" if desired_on else "éteindre"
    state = "allumée" if desired_on else "éteinte"
    action_label = "Allumage" if desired_on else "Extinction"
    timestamp = changed_at.astimezone(LOCAL_TIMEZONE).strftime("%d/%m/%Y à %H:%M")
    html_body = (
        f"<p>Il faut <strong>{action}</strong> la lumière.</p>"
        f"<p><strong>Heure :</strong> {escape(timestamp)}</p>"
        f"<p><strong>État demandé :</strong> {state}</p>"
        f"<p><strong>Raison :</strong> {escape(reason)}</p>"
    )
    resend.Emails.send(
        {
            "from": "Banana_Stats@resend.dev",
            "to": ["roc4invest@gmail.com"],
            "subject": f"Banana Padel - {action_label} de la lumière",
            "html": html_body,
        }
    )
    logging.info("Email de transition envoyé.")


def _apply_light_decision(
    controller: SmartPlugController,
    decision: LightDecision,
    changed_at: datetime,
    resend_api_key: str,
) -> bool:
    if decision.desired_on is None:
        return False
    if not controller.ensure_power_state(decision.desired_on):
        return False

    logging.info("Changement d'état demandé : %s", decision.reason)
    send_light_transition_email(
        decision.desired_on,
        decision.reason,
        changed_at,
        resend_api_key,
    )
    return True


def main() -> None:
    _load_environment()
    app_login = _required_environment_value("APP_LOG")
    app_password = _required_environment_value("APP_PWD")
    tuya_access_id = _required_environment_value("TUYA_ACCESS_ID")
    tuya_access_secret = _required_environment_value("TUYA_ACCESS_SECRET")
    tuya_device_id = _required_environment_value("TUYA_DEVICE_ID")
    resend_api_key = _required_environment_value("RESEND_API_KEY")
    tuya_endpoint = os.getenv("TUYA_ENDPOINT", TUYA_ENDPOINT).strip()
    switch_code = os.getenv("TUYA_DP_SWITCH_CODE", TUYA_SWITCH_CODE).strip()

    now = datetime.now(LOCAL_TIMEZONE)
    today = now.date()
    session = create_authenticated_session(app_login, app_password)
    today_events = fetch_calendar_events_for_session(session, today)
    yesterday_date = today - timedelta(days=1)
    yesterday_events = fetch_calendar_events_for_session(session, yesterday_date)
    today_bookings = bookings_from_calendar_events(today_events)
    yesterday_bookings = bookings_from_calendar_events(yesterday_events)

    bookings = yesterday_bookings + today_bookings
    decision = decide_light_action(bookings, datetime.now(LOCAL_TIMEZONE))
    logging.info(
        "Réservations analysées : %d. Décision : %s (%s)",
        len(bookings),
        "allumer" if decision.desired_on is True else (
            "éteindre" if decision.desired_on is False else "ne rien changer"
        ),
        decision.reason,
    )

    if decision.desired_on is None:
        return

    controller = SmartPlugController(
        endpoint=tuya_endpoint or TUYA_ENDPOINT,
        access_id=tuya_access_id,
        access_secret=tuya_access_secret,
        device_id=tuya_device_id,
        switch_code=switch_code or TUYA_SWITCH_CODE,
    )
    _apply_light_decision(
        controller,
        decision,
        datetime.now(LOCAL_TIMEZONE),
        resend_api_key,
    )


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    main()
