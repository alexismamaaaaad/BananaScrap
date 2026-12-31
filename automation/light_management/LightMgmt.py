import logging
import os
import re
import statistics
import time
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time as datetime_time, timedelta
from html import escape
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
import resend
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from tuya_connector import TUYA_LOGGER, TuyaOpenAPI

URL = "https://gestion-370.livexperience.fr/"
LOCAL_TIMEZONE = ZoneInfo("Europe/Paris")
TUYA_ENDPOINT = "https://openapi.tuyaeu.com"
TUYA_SWITCH_CODE = "switch_1"
ANTICIPATION = timedelta(minutes=15)
NO_BOOKING_LOOKAHEAD = timedelta(hours=1)
OFF_DELAY = timedelta(minutes=30)

FRENCH_MONTHS = (
    "janvier",
    "fevrier",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "aout",
    "septembre",
    "octobre",
    "novembre",
    "decembre",
)
ENGLISH_MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)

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


def _normalize_text(value: str) -> str:
    return "".join(
        character
        for character in unicodedata.normalize("NFD", value.lower())
        if not unicodedata.combining(character)
    )


def _heading_matches_date(heading: str, expected_date: date) -> bool:
    normalized = _normalize_text(heading)
    tokens = set(re.findall(r"\b[\w]+\b", normalized))
    month_names = {
        FRENCH_MONTHS[expected_date.month - 1],
        ENGLISH_MONTHS[expected_date.month - 1],
    }
    expected_day = str(expected_date.day)
    if expected_date.day == 1:
        day_matches = expected_day in tokens or "1er" in tokens
    else:
        day_matches = expected_day in tokens
    return (
        day_matches
        and str(expected_date.year) in tokens
        and bool(month_names.intersection(tokens))
    )


def _round_to_quarter_hour(minutes: float, field_name: str) -> int:
    rounded = int(round(minutes / 15) * 15)
    if abs(minutes - rounded) > 4:
        raise ValueError(
            f"Position de calendrier incohérente pour {field_name} ({minutes:.1f} min)."
        )
    return rounded


def bookings_from_calendar_layout(
    calendar_date: date,
    labels: list[dict[str, Any]],
    events: list[dict[str, float]],
) -> list[Booking]:
    hourly_labels: dict[int, float] = {}
    for label in labels:
        match = re.fullmatch(r"(\d{1,2}):(\d{2})", str(label["time"]).strip())
        if match:
            minutes = int(match.group(1)) * 60 + int(match.group(2))
            hourly_labels[minutes] = float(label["y"])

    ordered_labels = sorted(hourly_labels.items())
    if len(ordered_labels) < 2:
        raise ValueError("Les repères horaires du calendrier sont introuvables.")

    scale_samples = [
        (next_y - current_y) / (next_minute - current_minute)
        for (current_minute, current_y), (next_minute, next_y) in zip(
            ordered_labels, ordered_labels[1:]
        )
        if next_minute > current_minute and next_y > current_y
    ]
    if not scale_samples:
        raise ValueError("Échelle horaire du calendrier invalide.")
    pixels_per_minute = statistics.median(scale_samples)
    if pixels_per_minute <= 0:
        raise ValueError("Échelle horaire du calendrier invalide.")

    base_minutes, base_y = ordered_labels[0]
    midnight = datetime.combine(calendar_date, datetime_time.min, tzinfo=LOCAL_TIMEZONE)
    bookings = []
    for event in events:
        top = float(event["top"])
        height = float(event["height"])
        if height <= 0:
            raise ValueError("Un événement du calendrier a une hauteur invalide.")

        start_minutes = _round_to_quarter_hour(
            base_minutes + (top - base_y) / pixels_per_minute,
            "début",
        )
        duration_minutes = _round_to_quarter_hour(
            height / pixels_per_minute,
            "durée",
        )
        if duration_minutes <= 0:
            raise ValueError("Durée de réservation invalide.")

        start = midnight + timedelta(minutes=start_minutes)
        bookings.append(
            Booking(start=start, end=start + timedelta(minutes=duration_minutes))
        )

    return bookings


def _calendar_request_count(driver: webdriver.Chrome) -> int:
    return int(
        driver.execute_script(
            """
            return performance.getEntriesByType('resource')
                .filter(entry => entry.name.toLowerCase().includes('/loadcalendrier.asp'))
                .length;
            """
        )
    )


def _read_calendar_layout(driver: webdriver.Chrome) -> dict[str, Any]:
    return driver.execute_script(
        """
        const heading = document.querySelector('.fc-toolbar .fc-center h2');
        const labels = [...document.querySelectorAll('.fc-time-grid .fc-axis')]
            .map(element => {
                const rect = element.getBoundingClientRect();
                return {
                    time: (element.innerText || '').trim(),
                    y: Math.round(rect.top * 100) / 100
                };
            })
            .filter(label => /^\\d{1,2}:\\d{2}$/.test(label.time));
        const events = [...document.querySelectorAll(
            '.fc-time-grid-event, .fc-timegrid-event'
        )].map(element => {
            const rect = element.getBoundingClientRect();
            return {
                top: Math.round(rect.top * 100) / 100,
                height: Math.round(rect.height * 100) / 100
            };
        });
        return {
            heading: heading ? heading.innerText.trim() : '',
            labels,
            events
        };
        """
    )


def _wait_for_stable_calendar(
    driver: webdriver.Chrome,
    expected_date: date,
) -> dict[str, Any]:
    deadline = time.monotonic() + 15
    previous_layout = None
    stable_reads = 0
    last_heading = ""

    while time.monotonic() < deadline:
        layout = _read_calendar_layout(driver)
        last_heading = layout["heading"]
        if (
            _heading_matches_date(last_heading, expected_date)
            and len(layout["labels"]) >= 2
        ):
            if layout == previous_layout:
                stable_reads += 1
                if stable_reads >= 2:
                    return layout
            else:
                stable_reads = 0
                previous_layout = layout
        else:
            previous_layout = None
            stable_reads = 0
        time.sleep(0.25)

    raise TimeoutError(
        f"Le calendrier n'a pas affiché la date attendue "
        f"{expected_date:%d/%m/%Y} (dernier titre : {last_heading!r})."
    )


def _wait_for_calendar_request(
    driver: webdriver.Chrome,
    previous_count: int,
    expected_date: date,
) -> dict[str, Any]:
    WebDriverWait(driver, 30).until(
        lambda current_driver: _calendar_request_count(current_driver) > previous_count
    )
    return _wait_for_stable_calendar(driver, expected_date)


def _load_previous_day(
    driver: webdriver.Chrome,
    today: date,
) -> dict[str, Any]:
    previous_count = _calendar_request_count(driver)
    previous_button = WebDriverWait(driver, 15).until(
        EC.element_to_be_clickable((By.CSS_SELECTOR, ".fc-prev-button"))
    )
    driver.execute_script("arguments[0].click();", previous_button)
    return _wait_for_calendar_request(
        driver,
        previous_count,
        today - timedelta(days=1),
    )


def _build_driver() -> webdriver.Chrome:
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1920,1080")
    driver = webdriver.Chrome(options=options)
    driver.execute_cdp_cmd(
        "Emulation.setTimezoneOverride",
        {"timezoneId": LOCAL_TIMEZONE.key},
    )
    return driver


def _login_and_load_today(
    driver: webdriver.Chrome,
    login: str,
    password: str,
    today: date,
) -> dict[str, Any]:
    driver.get(URL)
    login_input = WebDriverWait(driver, 20).until(
        EC.element_to_be_clickable(
            (
                By.CSS_SELECTOR,
                "input[name='login'], input[type='text'], input[type='email']",
            )
        )
    )
    password_input = driver.find_element(
        By.CSS_SELECTOR,
        "input[name='mot_de_passe'], input[name='password'], input[type='password']",
    )

    login_input.clear()
    login_input.send_keys(login)
    password_input.clear()
    password_input.send_keys(password)
    form = password_input.find_element(By.XPATH, "./ancestor::form")
    driver.execute_script("arguments[0].submit();", form)

    WebDriverWait(driver, 20).until(
        lambda current_driver: any(
            page_path in current_driver.current_url.lower()
            for page_path in ("/dashboard.asp", "/creneaux.asp")
        )
    )
    calendar_url = (
        f"{URL.rstrip('/')}/creneaux.asp?"
        f"date_reservation={today.isoformat()}&token="
    )
    driver.get(calendar_url)

    return _wait_for_calendar_request(driver, 0, today)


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
    driver = _build_driver()
    try:
        today_layout = _login_and_load_today(
            driver,
            app_login,
            app_password,
            today,
        )
        today_bookings = bookings_from_calendar_layout(
            today,
            today_layout["labels"],
            today_layout["events"],
        )
        yesterday_layout = _load_previous_day(driver, today)
        yesterday_bookings = bookings_from_calendar_layout(
            today - timedelta(days=1),
            yesterday_layout["labels"],
            yesterday_layout["events"],
        )
    finally:
        driver.quit()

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
