#!/usr/bin/env python3
"""Coffee tracking and reminder agent backed by Google Sheets."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


SPREADSHEET_NAME = "Coffee Agent"
WORKSHEET_NAME = "Bags"
HEADERS = [
    "Bag Size",
    "Start Date",
    "Brews Per Day",
    "Brews Remaining",
    "Roaster",
    "Flavor Profile",
    "Price",
    "Order Link",
]

GRAMS_PER_BREW = 14
DEFAULT_BREWS_PER_DAY = 1
REMINDER_THRESHOLD = 7
DEFAULT_TIMEZONE = "Europe/London"
DEFAULT_CREDENTIALS_FILE = Path(__file__).resolve().with_name(
    "google-service-account.json"
)
DISCOVERY_AGENT_PROMPT = (
    "Coffee discovery agent: recommend my next bag using my Coffee Agent sheet "
    "history, flavor preferences, current roaster, budget, and order links."
)


@dataclass
class Bag:
    row_number: int
    bag_size: float
    start_date: date
    brews_per_day: float
    brews_remaining: int
    roaster: str
    flavor_profile: str
    price: str
    order_link: str

    @classmethod
    def from_sheet_row(cls, row_number: int, row: dict[str, Any]) -> "Bag":
        return cls(
            row_number=row_number,
            bag_size=parse_float(row.get("Bag Size")),
            start_date=parse_date(row.get("Start Date")),
            brews_per_day=parse_float(row.get("Brews Per Day"), DEFAULT_BREWS_PER_DAY),
            brews_remaining=parse_int(row.get("Brews Remaining"), 0),
            roaster=str(row.get("Roaster", "")).strip(),
            flavor_profile=str(row.get("Flavor Profile", "")).strip(),
            price=str(row.get("Price", "")).strip(),
            order_link=str(row.get("Order Link", "")).strip(),
        )

    @property
    def total_brews(self) -> int:
        return int(self.bag_size // GRAMS_PER_BREW)

    def calculated_brews_remaining(self, today: date) -> int:
        days_elapsed = max((today - self.start_date).days, 0)
        brews_used = int(days_elapsed * self.brews_per_day)
        return max(self.total_brews - brews_used, 0)


def parse_float(value: Any, default: float | None = None) -> float:
    if value in (None, ""):
        if default is None:
            raise ValueError("Missing numeric value")
        return default
    cleaned = str(value).strip().replace(",", "")
    cleaned = re.sub(r"[^0-9.]", "", cleaned)
    if not cleaned:
        if default is None:
            raise ValueError(f"Could not read number from {value!r}")
        return default
    return float(cleaned)


def parse_int(value: Any, default: int | None = None) -> int:
    if value in (None, ""):
        if default is None:
            raise ValueError("Missing integer value")
        return default
    return int(round(parse_float(value)))


def parse_date(value: Any) -> date:
    if value in (None, ""):
        raise ValueError("Missing Start Date")
    return date.fromisoformat(str(value).strip())


def format_number(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def load_gspread() -> Any:
    try:
        import gspread
    except ImportError as error:
        raise RuntimeError(
            "gspread is not installed. Run: python3 -m pip install -r requirements.txt"
        ) from error
    return gspread


def open_worksheet(credentials_file: Path):
    gspread = load_gspread()
    if not credentials_file.exists():
        raise RuntimeError(
            f"Google credentials file not found: {credentials_file}. "
            "Create it from the .env.example instructions in README.md."
        )

    client = gspread.service_account(filename=str(credentials_file))
    spreadsheet = client.open(SPREADSHEET_NAME)
    try:
        worksheet = spreadsheet.worksheet(WORKSHEET_NAME)
    except Exception as error:
        if error.__class__.__name__ != "WorksheetNotFound":
            raise
        worksheet = spreadsheet.add_worksheet(
            title=WORKSHEET_NAME,
            rows=100,
            cols=len(HEADERS),
        )

    ensure_headers(worksheet)
    return worksheet


def ensure_headers(worksheet: Any) -> None:
    current_headers = worksheet.row_values(1)
    if current_headers[: len(HEADERS)] != HEADERS:
        worksheet.update([HEADERS], "A1:H1")


def get_bags(worksheet: Any) -> list[Bag]:
    rows = worksheet.get_all_records(expected_headers=HEADERS)
    bags: list[Bag] = []
    for index, row in enumerate(rows, start=2):
        if not any(str(value).strip() for value in row.values()):
            continue
        bags.append(Bag.from_sheet_row(index, row))
    return bags


def get_current_bag(worksheet: Any) -> Bag | None:
    bags = get_bags(worksheet)
    if not bags:
        return None
    return bags[-1]


def update_brews_remaining(worksheet: Any, today: date) -> Bag | None:
    bags = get_bags(worksheet)
    if not bags:
        return None

    for bag in bags:
        remaining = bag.calculated_brews_remaining(today)
        worksheet.update_cell(bag.row_number, 4, remaining)
        bag.brews_remaining = remaining

    return bags[-1]


def send_pushover_notification(message: str, title: str, url: str | None = None) -> None:
    app_token = os.getenv("PUSHOVER_APP_TOKEN")
    user_key = os.getenv("PUSHOVER_USER_KEY")
    device = os.getenv("PUSHOVER_DEVICE")

    missing = [
        name
        for name, value in {
            "PUSHOVER_APP_TOKEN": app_token,
            "PUSHOVER_USER_KEY": user_key,
        }.items()
        if not value
    ]
    if missing:
        raise RuntimeError(
            "Missing Pushover setting: "
            + ", ".join(missing)
            + ". See README.md for setup."
        )

    payload = {
        "token": app_token,
        "user": user_key,
        "title": title,
        "message": message,
    }
    if device:
        payload["device"] = device
    if url:
        payload["url"] = url
        payload["url_title"] = "Order coffee"

    request = urllib.request.Request(
        "https://api.pushover.net/1/messages.json",
        data=urllib.parse.urlencode(payload).encode("utf-8"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            if response.status >= 300:
                raise RuntimeError(f"Pushover returned HTTP {response.status}")
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Pushover returned HTTP {error.code}: {body}") from error


def build_reminder_message(bag: Bag) -> str:
    prompt = os.getenv("COFFEE_DISCOVERY_PROMPT", DISCOVERY_AGENT_PROMPT)
    return (
        f"You have approximately {bag.brews_remaining} brews left. "
        "Time to order new coffee. Ready for recommendations? "
        "Ask your coffee discovery agent.\n\n"
        f"Prompt: {prompt}"
    )


def check_coffee(args: argparse.Namespace) -> int:
    worksheet = open_worksheet(args.credentials_file)
    today = args.date or date.today()
    current_bag = update_brews_remaining(worksheet, today)

    if current_bag is None:
        print("No bags found yet. Add one with the new-bag command.")
        return 1

    print(
        f"{current_bag.roaster or 'Current bag'}: "
        f"{current_bag.brews_remaining} brews remaining."
    )

    if current_bag.brews_remaining > REMINDER_THRESHOLD:
        print("No notification needed yet.")
        return 0

    message = build_reminder_message(current_bag)
    if args.dry_run:
        print(f"Dry run: would send Pushover notification:\n{message}")
        return 0

    send_pushover_notification(
        message=message,
        title="Coffee running low",
        url=current_bag.order_link or None,
    )
    print("Pushover notification sent.")
    return 0


def append_new_bag(
    worksheet: Any,
    bag_size: float,
    roaster: str,
    flavor_profile: str,
    price: str,
    order_link: str,
    today: date,
) -> Bag:
    total_brews = int(bag_size // GRAMS_PER_BREW)
    row = [
        format_number(bag_size),
        today.isoformat(),
        DEFAULT_BREWS_PER_DAY,
        total_brews,
        roaster,
        flavor_profile,
        price,
        order_link,
    ]
    worksheet.append_row(row, value_input_option="USER_ENTERED")
    row_number = len(worksheet.get_all_values())
    return Bag(
        row_number=row_number,
        bag_size=bag_size,
        start_date=today,
        brews_per_day=DEFAULT_BREWS_PER_DAY,
        brews_remaining=total_brews,
        roaster=roaster,
        flavor_profile=flavor_profile,
        price=price,
        order_link=order_link,
    )


def add_new_bag(args: argparse.Namespace) -> int:
    parsed = parse_new_bag_text(args.text)
    worksheet = open_worksheet(args.credentials_file)
    today = args.date or date.today()
    bag = append_new_bag(worksheet=worksheet, today=today, **parsed)
    print(
        f"Added {format_number(bag.bag_size)}g from {bag.roaster}. "
        f"Starting at {bag.brews_remaining} brews remaining."
    )
    return 0


def parse_new_bag_text(text: str) -> dict[str, Any]:
    parts = [part.strip() for part in text.split(",")]
    if parts and parts[0].lower() == "new bag":
        parts = parts[1:]

    if len(parts) < 5:
        raise ValueError(
            "Use: New bag, 350 grams, roaster name, flavor profile, price, order link"
        )

    return {
        "bag_size": parse_bag_size(parts[0]),
        "roaster": parts[1],
        "flavor_profile": parts[2],
        "price": parts[3],
        "order_link": ", ".join(parts[4:]),
    }


def parse_bag_size(text: str) -> float:
    digit_match = re.search(r"\d+(?:\.\d+)?", text.replace(",", ""))
    if digit_match:
        return float(digit_match.group(0))
    return float(words_to_number(text))


def words_to_number(text: str) -> int:
    units = {
        "zero": 0,
        "one": 1,
        "two": 2,
        "three": 3,
        "four": 4,
        "five": 5,
        "six": 6,
        "seven": 7,
        "eight": 8,
        "nine": 9,
        "ten": 10,
        "eleven": 11,
        "twelve": 12,
        "thirteen": 13,
        "fourteen": 14,
        "fifteen": 15,
        "sixteen": 16,
        "seventeen": 17,
        "eighteen": 18,
        "nineteen": 19,
    }
    tens = {
        "twenty": 20,
        "thirty": 30,
        "forty": 40,
        "fifty": 50,
        "sixty": 60,
        "seventy": 70,
        "eighty": 80,
        "ninety": 90,
    }

    total = 0
    current = 0
    tokens = re.findall(r"[a-z]+", text.lower().replace("-", " "))
    for token in tokens:
        if token in ("and", "grams", "gram", "g"):
            continue
        if token in units:
            current += units[token]
        elif token in tens:
            current += tens[token]
        elif token == "hundred":
            current *= 100
        elif token == "thousand":
            total += current * 1000
            current = 0
        else:
            raise ValueError(f"Could not read bag size word: {token}")

    number = total + current
    if number <= 0:
        raise ValueError(f"Could not read bag size from {text!r}")
    return number


def show_history(args: argparse.Namespace) -> int:
    worksheet = open_worksheet(args.credentials_file)
    bags = get_bags(worksheet)
    if not bags:
        print("No bag history found yet.")
        return 0

    for bag in bags:
        print(
            f"{bag.start_date.isoformat()} | {format_number(bag.bag_size)}g | "
            f"{bag.roaster} | {bag.flavor_profile} | {bag.price} | "
            f"{bag.brews_remaining} brews left | {bag.order_link}"
        )
    return 0


def run_scheduler(args: argparse.Namespace) -> int:
    try:
        from apscheduler.schedulers.blocking import BlockingScheduler
    except ImportError as error:
        raise RuntimeError(
            "APScheduler is not installed. Run: python3 -m pip install -r requirements.txt"
        ) from error

    timezone = ZoneInfo(args.timezone)
    scheduler = BlockingScheduler(timezone=timezone)

    def scheduled_check() -> None:
        checked_at = datetime.now(timezone).isoformat(timespec="seconds")
        print(f"[{checked_at}] Running scheduled coffee check.")
        try:
            check_args = argparse.Namespace(
                credentials_file=args.credentials_file,
                date=None,
                dry_run=False,
            )
            check_coffee(check_args)
        except Exception as error:
            print(f"Scheduled coffee check failed: {error}", file=sys.stderr)

    scheduler.add_job(
        scheduled_check,
        "cron",
        hour=args.hour,
        minute=args.minute,
        id="daily_coffee_agent_check",
        replace_existing=True,
    )

    if args.run_now:
        scheduled_check()

    print(
        "Coffee agent scheduler started. Daily check is set for "
        f"{args.hour:02d}:{args.minute:02d} {args.timezone}."
    )
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        print("Coffee agent scheduler stopped.")
    return 0


def valid_date(value: str) -> date:
    return date.fromisoformat(value)


def base_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Track coffee bags in Google Sheets and send Pushover reminders."
    )
    parser.add_argument(
        "--credentials-file",
        type=Path,
        default=Path(
            os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", DEFAULT_CREDENTIALS_FILE)
        ),
        help=f"Google service account JSON file. Default: {DEFAULT_CREDENTIALS_FILE}",
    )
    return parser


def build_parser() -> argparse.ArgumentParser:
    parser = base_parser()
    subparsers = parser.add_subparsers(dest="command", required=True)

    check_parser = subparsers.add_parser(
        "check",
        help="Update brews remaining and send a Pushover reminder if needed.",
    )
    check_parser.add_argument("--date", type=valid_date, help="Override today's date.")
    check_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Update the sheet and print the notification without sending it.",
    )
    check_parser.set_defaults(func=check_coffee)

    new_bag_parser = subparsers.add_parser(
        "new-bag",
        help="Add a new bag from natural text.",
    )
    new_bag_parser.add_argument(
        "text",
        help=(
            "Example: 'New bag, 350 grams, Roaster, chocolate and citrus, "
            "12.50, https://example.com'"
        ),
    )
    new_bag_parser.add_argument("--date", type=valid_date, help="Override start date.")
    new_bag_parser.set_defaults(func=add_new_bag)

    history_parser = subparsers.add_parser(
        "history",
        help="Print every bag currently logged in the Google Sheet.",
    )
    history_parser.set_defaults(func=show_history)

    schedule_parser = subparsers.add_parser(
        "schedule",
        help="Run the daily 8 a.m. scheduler.",
    )
    schedule_parser.add_argument(
        "--hour",
        type=int,
        default=8,
        help="Hour of day for the scheduled check, 0-23. Default: 8",
    )
    schedule_parser.add_argument(
        "--minute",
        type=int,
        default=0,
        help="Minute for the scheduled check, 0-59. Default: 0",
    )
    schedule_parser.add_argument(
        "--timezone",
        default=DEFAULT_TIMEZONE,
        help=f"Timezone for the scheduled check. Default: {DEFAULT_TIMEZONE}",
    )
    schedule_parser.add_argument(
        "--run-now",
        action="store_true",
        help="Run one check immediately before starting the schedule.",
    )
    schedule_parser.set_defaults(func=run_scheduler)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if hasattr(args, "hour") and not 0 <= args.hour <= 23:
        parser.error("--hour must be between 0 and 23")
    if hasattr(args, "minute") and not 0 <= args.minute <= 59:
        parser.error("--minute must be between 0 and 59")
    if hasattr(args, "timezone"):
        try:
            ZoneInfo(args.timezone)
        except Exception:
            parser.error(f"unknown timezone: {args.timezone}")

    try:
        return args.func(args)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
