import calendar
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import gspread
import pandas as pd
import resend
from dotenv import load_dotenv
from google.oauth2.service_account import Credentials

from automation.daily_statistics.liveexperience_reports import (
    parse_cancellation_rows,
    parse_dashboard_badges,
    parse_payment_totals,
)
from automation.livexperience_api import (
    create_authenticated_session,
    fetch_calendar_events_for_session,
    fetch_page,
)

# 1. Définir les scopes d'accès
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

SPREADSHEET_KEY = "1lxlpYSTBcErHX_40_t3ygcLFmLrMWKwS8SSgxCZSlRc"

PROJECT_DIRECTORY = Path(__file__).resolve().parent
REPOSITORY_DIRECTORY = PROJECT_DIRECTORY.parents[1]
load_dotenv(REPOSITORY_DIRECTORY / ".env")
resend.api_key = os.getenv("RESEND_API_KEY")
LOGIN = os.getenv("APP_LOG")
PASSWORD = os.getenv("APP_PWD")
LOCAL_TIMEZONE = ZoneInfo("Europe/Paris")


def local_now() -> datetime:
    return datetime.now(LOCAL_TIMEZONE)

OUTPUT_DIRECTORY = PROJECT_DIRECTORY / "results"
OUTPUT_XLSX_PATH = OUTPUT_DIRECTORY / "DailyStats.xlsx"
OUTPUT_TEMPLATE_HTML_PATH = OUTPUT_DIRECTORY / "template_daily_result.html"

STATS_HEADERS = [
    "Date yyyymmdd",
    "Total Payé",
    "Total Frais",
    "Total Club",
    "Total Payé Mois",
    "Total Frais Mois",
    "Total Club Mois",
    "Inscriptions",
    "Réservations",
    "Créneaux joués",
    "Joué Double 1",
    "Joué Double 2",
    "Joué Simple",
    "Annulations",
    "Détail annulations",
]


def get_gspread_client():
    SCOPES = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    credentials_path = PROJECT_DIRECTORY / "GoogleCloudCredentials.json"
    if credentials_path.exists():
        creds = Credentials.from_service_account_file(credentials_path, scopes=SCOPES)
    elif "GOOGLE_CREDENTIALS" in os.environ:
        creds_json = json.loads(os.environ["GOOGLE_CREDENTIALS"])
        creds = Credentials.from_service_account_info(creds_json, scopes=SCOPES)
    else:
        raise ValueError("Aucun identifiant Google trouvé.")
    return gspread.authorize(creds)


def log_step(step_name: str):
    """Affiche une bannière claire dans les logs GitHub Actions pour suivre la progression."""
    print("\n==================================================")
    print(f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] 🚀 ÉTAPE : {step_name}")
    print("==================================================")


def save_to_excel(row: list[str]) -> None:
    log_step("Sauvegarde des données dans le fichier Excel")
    OUTPUT_XLSX_PATH.parent.mkdir(exist_ok=True)

    if OUTPUT_XLSX_PATH.exists():
        df = pd.read_excel(OUTPUT_XLSX_PATH)
    else:
        df = pd.DataFrame(columns=STATS_HEADERS)

    if "Date yyyymmdd" not in df.columns:
        df = pd.DataFrame(columns=STATS_HEADERS)

    new_row = pd.DataFrame([row], columns=STATS_HEADERS)
    date_column = "Date yyyymmdd"

    def normalize_date(value) -> str:
        text = str(value).strip()
        if not text:
            return ""
        if text.replace(".", "", 1).isdigit():
            return str(int(float(text)))
        return text

    def normalize_number(value):
        if value is None or value == "":
            return value
        if isinstance(value, str):
            text = value.replace("\u00a0", "").replace(" ", "")
            text = text.replace("€", "")
            if "," in text and "." not in text:
                text = text.replace(",", ".")
            value = text
        return pd.to_numeric(value, errors="coerce")

    if date_column in df.columns:
        df[date_column] = df[date_column].apply(normalize_date)

    if date_column in new_row.columns:
        new_row[date_column] = new_row[date_column].apply(normalize_date)

    for column in [
        date_column,
        "Total Payé",
        "Total Frais",
        "Total Club",
        "Total Payé Mois",
        "Total Frais Mois",
        "Total Club Mois",
        "Inscriptions",
        "Réservations",
        "Créneaux joués",
        "Joué Double 1",
        "Joué Double 2",
        "Joué Simple",
        "Annulations",
    ]:
        if column in df.columns:
            df[column] = df[column].map(normalize_number)
        if column in new_row.columns:
            new_row[column] = new_row[column].map(normalize_number)

    for column in [
        "Total Payé",
        "Total Frais",
        "Total Club",
        "Total Payé Mois",
        "Total Frais Mois",
        "Total Club Mois",
    ]:
        if column in df.columns:
            df[column] = df[column].astype("float64")
        if column in new_row.columns:
            new_row[column] = new_row[column].astype("float64")

    date_value = normalize_date(row[0])
    existing_match = None

    if date_column in df.columns:
        for idx, existing_value in enumerate(
            df[date_column].astype(str).str.strip().tolist()
        ):
            if normalize_date(existing_value) == date_value:
                existing_match = idx
                break

    if existing_match is not None:
        for column in STATS_HEADERS:
            if column in df.columns and column in new_row.columns:
                df.at[existing_match, column] = new_row.iloc[0][column]
    else:
        df = pd.concat([df, new_row], ignore_index=True)

    df.to_excel(OUTPUT_XLSX_PATH, index=False)
    print("✅ Excel sauvegardé.")


def save_to_google_sheet(row: list[str]) -> None:
    log_step("Sauvegarde des données dans le fichier Excel")

    client = get_gspread_client()
    spreadsheet = client.open_by_key(SPREADSHEET_KEY)
    sheet = spreadsheet.sheet1

    def normalize_date(value) -> str:
        text = str(value).strip()
        if not text:
            return ""
        if text.replace(".", "", 1).isdigit():
            return str(int(float(text)))
        return text

    values = sheet.get_all_values()
    if not values:
        sheet.append_row(STATS_HEADERS, value_input_option="USER_ENTERED")
        values = [STATS_HEADERS]

    headers = values[0]
    if "Date yyyymmdd" not in headers:
        raise ValueError("La colonne 'Date yyyymmdd' est absente de la feuille Google.")

    date_index = headers.index("Date yyyymmdd")
    date_value = normalize_date(row[0])
    existing_sheet_row = None

    for sheet_row, values_row in enumerate(values[1:], start=2):
        if date_index < len(values_row) and normalize_date(values_row[date_index]) == date_value:
            existing_sheet_row = sheet_row
            break

    row_values = list(row)
    if existing_sheet_row is not None:
        # Met à jour uniquement la ligne de la date trouvée; toutes les autres restent intactes.
        sheet.update(
            f"A{existing_sheet_row}:O{existing_sheet_row}",
            [row_values],
            value_input_option="USER_ENTERED",
        )
        print(f"✅ Ligne du {date_value} mise à jour sans toucher aux autres lignes.")
    else:
        sheet.append_row(row_values, value_input_option="USER_ENTERED")
        print(f"✅ Nouvelle ligne du {date_value} ajoutée sans modifier les lignes existantes.")

    print("✅ Excel sauvegardé.")


def extract_numeric_value(value: str):
    import re

    if value is None:
        return ""

    cleaned = re.sub(r"\s+", "", str(value))
    cleaned = re.sub(r"[^0-9,.-]", "", cleaned)

    if not cleaned:
        return ""

    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")

    try:
        return float(cleaned)
    except ValueError:
        return ""


def get_month_progress_days() -> float:
    today = local_now()
    total_days = calendar.monthrange(today.year, today.month)[1]
    return (today.day / total_days) * 100


def build_daily_stats_email_html(stats_row: list[str]) -> str:
    if not OUTPUT_TEMPLATE_HTML_PATH.exists():
        raise FileNotFoundError(
            f"Template HTML introuvable : {OUTPUT_TEMPLATE_HTML_PATH}"
        )

    html = OUTPUT_TEMPLATE_HTML_PATH.read_text(encoding="utf-8")

    date_value = (
        stats_row[0]
        if len(stats_row) > 0
        else local_now().strftime("%Y%m%d")
    )
    try:
        parsed_date = datetime.strptime(date_value, "%Y%m%d")
        human_date = parsed_date.strftime("%A %d %B %Y")
        human_date = (
            human_date.replace("Monday", "Lundi")
            .replace("Tuesday", "Mardi")
            .replace("Wednesday", "Mercredi")
            .replace("Thursday", "Jeudi")
            .replace("Friday", "Vendredi")
            .replace("Saturday", "Samedi")
            .replace("Sunday", "Dimanche")
        )
        human_date = (
            human_date.replace("January", "janvier")
            .replace("February", "février")
            .replace("March", "mars")
            .replace("April", "avril")
            .replace("May", "mai")
            .replace("June", "juin")
            .replace("July", "juillet")
            .replace("August", "août")
            .replace("September", "septembre")
            .replace("October", "octobre")
            .replace("November", "novembre")
            .replace("December", "décembre")
        )
    except ValueError:
        human_date = date_value

    daily_goal = 240

    def to_number(val, default: float = 0.0) -> float:
        try:
            if val is None or val == "":
                return float(default)
            return float(val)
        except Exception:
            return float(default)

    ca_day = to_number(stats_row[1]) if len(stats_row) > 1 else 0.0
    frais_day = to_number(stats_row[2]) if len(stats_row) > 2 else 0.0
    real_day = to_number(stats_row[3]) if len(stats_row) > 3 else 0.0

    try:
        percent_goal = (ca_day / daily_goal) * 100 - 100
    except Exception:
        percent_goal = 0.0

    month_goal = 7200
    ca_month = to_number(stats_row[4]) if len(stats_row) > 4 else 0.0
    frais_month = to_number(stats_row[5]) if len(stats_row) > 5 else 0.0
    real_month = to_number(stats_row[6]) if len(stats_row) > 6 else 0.0
    percent_of_month_done = get_month_progress_days()
    try:
        goal_today_month = month_goal * percent_of_month_done / 100
    except Exception:
        goal_today_month = 0.0

    try:
        percent_month_goal = (
            (real_month / goal_today_month) * 100 - 100 if goal_today_month else 0.0
        )
    except Exception:
        percent_month_goal = 0.0

    if percent_goal >= 0:
        DAY_GOAL_STYLE = "background-color:#F0FDF4;border:2px solid #22C55E;"
        DAY_GOAL_TITLE_STYLE = "color:#15803D;"
        DAY_GOAL_VALUE_STYLE = "color:#16A34A;"
    else:
        DAY_GOAL_STYLE = "background-color:#FFF2F2;border:2px solid #E53E3E;"
        DAY_GOAL_TITLE_STYLE = "color:#9B2C2C;"
        DAY_GOAL_VALUE_STYLE = "color:#E53E3E;"

    if percent_month_goal >= 0:
        MONTH_GOAL_STYLE = "background-color:#F0FDF4;border:2px solid #22C55E;"
        MONTH_GOAL_TITLE_STYLE = "color:#15803D;"
        MONTH_GOAL_VALUE_STYLE = "color:#16A34A;"
    else:
        MONTH_GOAL_STYLE = "background-color:#FFF2F2;border:2px solid #E53E3E;"
        MONTH_GOAL_TITLE_STYLE = "color:#9B2C2C;"
        MONTH_GOAL_VALUE_STYLE = "color:#E53E3E;"

    replacements = {
        "{{DATE_DAY}}": human_date,
        "{{CA_DAY}}": str(ca_day) + " €" if len(stats_row) > 1 else "0",
        "{{FRAIS_DAY}}": str(frais_day) + " €" if len(stats_row) > 2 else "0",
        "{{REAL_DAY}}": str(real_day) if len(stats_row) > 3 else "0",
        "{{GOAL_DAY}}": ("✅ +" if ca_day >= daily_goal else "❌ ")
        + str(round(percent_goal, 2))
        + "%",
        "{{CLASS_DAY_GOAL}}": " capsulesuccess "
        if ca_day >= daily_goal
        else " capsuleerror ",
        "{{DOUBLE_1}}": str(stats_row[10]) if len(stats_row) > 10 else "0",
        "{{DOUBLE_2}}": str(stats_row[11]) if len(stats_row) > 11 else "0",
        "{{SIMPLE}}": str(stats_row[12]) if len(stats_row) > 12 else "0",
        "{{GOAL_RESA}}": "9",
        "{{GOAL_ANNU}}": "0",
        "{{RESERVATIONS}}": str(stats_row[8]) if len(stats_row) > 8 else "0",
        "{{MATCHS_JOUES}}": str(stats_row[9]) if len(stats_row) > 9 else "0",
        "{{ANNULATIONS}}": str(stats_row[13]) if len(stats_row) > 13 else "0",
        "{{DETAIL_ANNULATIONS}}": (
            stats_row[14] if len(stats_row) > 14 else "Aucun"
        ).replace("\n", "<br>"),
        "{{COMPTES_CREES}}": str(stats_row[7]) if len(stats_row) > 7 else "0",
        "{{CA_MONTH}}": str(ca_month) + " €" if len(stats_row) > 4 else "0",
        "{{FRAIS_MONTH}}": str(frais_month) + " €" if len(stats_row) > 5 else "0",
        "{{REAL_MONTH}}": str(real_month) + " €" if len(stats_row) > 6 else "0",
        "{{GOAL_MONTH}}": ("✅ +" if percent_month_goal > 0 else "❌ ")
        + str(round(percent_month_goal, 2))
        + "%",
        "{{CLASS_MONTH_GOAL}}": " capsulesuccess "
        if percent_month_goal > 0
        else " capsuleerror ",
        "{{MONTH_TO_DATE}}": str(round(goal_today_month, 0)),
        "{{DAY_GOAL_STYLE}}": DAY_GOAL_STYLE,
        "{{DAY_GOAL_TITLE_STYLE}}": DAY_GOAL_TITLE_STYLE,
        "{{DAY_GOAL_VALUE_STYLE}}": DAY_GOAL_VALUE_STYLE,
        "{{MONTH_GOAL_STYLE}}": MONTH_GOAL_STYLE,
        "{{MONTH_GOAL_TITLE_STYLE}}": MONTH_GOAL_TITLE_STYLE,
        "{{MONTH_GOAL_VALUE_STYLE}}": MONTH_GOAL_VALUE_STYLE,
    }

    for placeholder, value in replacements.items():
        html = html.replace(placeholder, value)

    return html


def save_daily_stats_html(stats_row: list[str]) -> None:
    try:
        html_body = build_daily_stats_email_html(stats_row)
        date_value = (
            stats_row[0]
            if len(stats_row) > 0
            else local_now().strftime("%Y%m%d")
        )
        output_html_path = OUTPUT_DIRECTORY / f"daily_result_{date_value}.html"
        output_html_path.write_text(html_body, encoding="utf-8")
        print(f"✅ HTML enregistré : {output_html_path}")

        with open(output_html_path, "r", encoding="utf-8") as f:
            html = f.read()

        resend.Emails.send(
            {
                "from": "Banana_Stats@resend.dev",
                "to": ["roc4invest@gmail.com"],
                "subject": f"Banana Stats - Résumé du jour : {date_value}",
                "html": html,
            }
        )

    except Exception as exc:
        print(f"⚠️ Échec de la génération du fichier HTML : {exc}")


RESOURCE_CATEGORIES = {
    "2769": "DOUBLE 1",
    "2770": "DOUBLE 2",
    "2768": "Simple",
}


def count_slots_by_resource_id(
    events: list[dict[str, Any]],
) -> dict[str, int]:
    counts = {"DOUBLE 1": 0, "DOUBLE 2": 0, "Simple": 0}
    for event in events:
        if "id_client" not in event:
            continue
        resource_id = str(event.get("resourceId", ""))
        category = RESOURCE_CATEGORIES.get(resource_id)
        if category is None:
            raise RuntimeError(
                f"Identifiant de terrain LiveExperience inconnu : {resource_id!r}."
            )
        counts[category] += 1
    return counts


def main() -> None:
    log_step("Connexion HTTP LiveExperience")
    if not LOGIN or not PASSWORD:
        raise ValueError("APP_LOG ou APP_PWD est manquant dans les secrets GitHub !")

    today = local_now().date()
    session = create_authenticated_session(LOGIN.strip(), PASSWORD)

    log_step("Loading calendar bookings")
    calendar_events = fetch_calendar_events_for_session(session, today)
    slot_counts = count_slots_by_resource_id(calendar_events)
    played_slots = sum(slot_counts.values())
    double1_slots = slot_counts["DOUBLE 1"]
    double2_slots = slot_counts["DOUBLE 2"]
    simple_slots = slot_counts["Simple"]

    log_step("Loading daily payment totals")
    daily_payment_rows = parse_payment_totals(
        fetch_page(session, "/paiements_web.asp")
    )
    total_paye = extract_numeric_value(daily_payment_rows[0].replace(" ", ""))
    total_frais = extract_numeric_value(daily_payment_rows[1].replace(" ", ""))
    total_club = extract_numeric_value(daily_payment_rows[2].replace(" ", ""))

    log_step("Loading monthly payment totals")
    monthly_payment_rows = parse_payment_totals(
        fetch_page(session, "/paiements_web_mensuels.asp")
    )
    total_paye_mois = extract_numeric_value(monthly_payment_rows[0].replace(" ", ""))
    total_frais_mois = extract_numeric_value(monthly_payment_rows[1].replace(" ", ""))
    total_club_mois = extract_numeric_value(monthly_payment_rows[2].replace(" ", ""))

    log_step("Loading dashboard counters")
    inscriptions, reservations = parse_dashboard_badges(
        fetch_page(session, "/dashboard.asp")
    )

    log_step("Loading cancellations")
    cancellation_rows = parse_cancellation_rows(
        fetch_page(
            session,
            "/annulations.asp",
            params={"date_annulation": today.isoformat()},
        )
    )
    cancellation_details: list[str] = []
    for index, cells in enumerate(cancellation_rows, start=1):
        if len(cells) < 9:
            raise RuntimeError(
                f"Cancellation row {index} is incomplete ({len(cells)} columns)."
            )
        detail = f"{cells[1]} | {cells[4]} | {cells[5]} | {cells[6]} | {cells[8]}"
        cancellation_details.append(detail)
        print(f"  Cancellation #{index}: {detail}")

    cancellation_count = len(cancellation_details)
    stats_row = [
        local_now().strftime("%Y%m%d"),
        total_paye,
        total_frais,
        total_club,
        total_paye_mois,
        total_frais_mois,
        total_club_mois,
        inscriptions,
        reservations,
        str(played_slots),
        str(double1_slots),
        str(double2_slots),
        str(simple_slots),
        str(cancellation_count),
        "\n".join(cancellation_details),
    ]

    if not cancellation_details:
        print("  No cancellations today.")

    log_step("Saving and generating final report")
    save_to_excel(stats_row)
    save_to_google_sheet(stats_row)
    save_daily_stats_html(stats_row)
    print("Processing completed successfully.")


if __name__ == "__main__":
    main()
