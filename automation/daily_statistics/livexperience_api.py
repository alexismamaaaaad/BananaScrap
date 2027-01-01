import argparse
import json
import os
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from automation.livexperience_api import fetch_reservations_with_access_codes

REPOSITORY_DIRECTORY = Path(__file__).resolve().parents[2]


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Format attendu : AAAA-MM-JJ.") from error


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("date", nargs="?", type=parse_date, default=date.today())
    calendar_date = parser.parse_args().date

    load_dotenv(REPOSITORY_DIRECTORY / ".env")
    login = os.getenv("APP_LOG", "").strip()
    password = os.getenv("APP_PWD", "")
    if not login or not password:
        raise SystemExit("Définis APP_LOG et APP_PWD dans .env.")

    reservations = fetch_reservations_with_access_codes(
        login,
        password,
        calendar_date,
    )
    print(json.dumps(reservations, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
