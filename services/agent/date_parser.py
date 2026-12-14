"""Deterministic parsing for Indonesian date expressions used by agent tools.

Meaning ("is this an agenda?") belongs to Gemini; date arithmetic belongs here.
No database or LLM calls are made from this module.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import re

DAY_NAMES_ID = {
    "senin": 0, "selasa": 1, "rabu": 2, "kamis": 3,
    "jumat": 4, "sabtu": 5, "minggu": 6,
}
DAY_NAMES_EN = (
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
)
MONTHS_ID = {
    "januari": 1, "februari": 2, "maret": 3, "april": 4, "mei": 5, "juni": 6,
    "juli": 7, "agustus": 8, "september": 9, "oktober": 10, "november": 11,
    "desember": 12,
}
MONTHS_ID_SHORT = {name[:3]: number for name, number in MONTHS_ID.items()}

_EXPLICIT_MONTH_RE = re.compile(
    r"\b(\d{1,2})\s+(?:hari\s+)?([a-z]+)\s*(\d{4})?\b", re.I)
_NUMERIC_DATE_RE = re.compile(r"\b(\d{1,2})[-/](\d{1,2})(?:[-/](\d{2,4}))?\b")
_WEEKDAY_RE = re.compile(
    r"\b(senin|selasa|rabu|kamis|jumat|sabtu|minggu)\b", re.I)
_TIME_FRAGMENT_RE = re.compile(
    r"\b(?:jam|pukul)\s*\d{1,2}(?:[.:]\d{2})?\s*(?:pagi|siang|sore|malam)?\b"
    r"|\b\d{1,2}\s*(?:pagi|siang|sore|malam)\b",
    re.I,
)


@dataclass(frozen=True)
class DateParse:
    status: str          # ok | missing | invalid | ambiguous
    value: str | None = None
    label: str | None = None
    source: str = "user"  # user | assumption


def format_id_date(d: date) -> str:
    """'2026-12-14' -> 'Senin, 14 Desember 2026'."""
    month_name = next(
        (name for name, number in MONTHS_ID.items() if number == d.month),
        str(d.month),
    )
    return f"{_id_day(d)}, {d.day} {month_name.capitalize()} {d.year}"


def _id_day(d: date) -> str:
    for name, index in DAY_NAMES_ID.items():
        if index == d.weekday():
            return name.capitalize()
    return DAY_NAMES_EN[d.weekday()]


def _month_number(token: str) -> int | None:
    token = token.lower().strip()[:3]
    return MONTHS_ID_SHORT.get(token)


def _embedded_time(text: str) -> str | None:
    """Extract the first time fragment and normalize it to HH:MM."""
    match = _TIME_FRAGMENT_RE.search(str(text or ""))
    if not match:
        return None
    from services.agent.time_parser import parse_indonesian_time

    parsed = parse_indonesian_time(match.group(0))
    return parsed.value if parsed.status == "ok" else None


def time_has_passed(time_value: str, now: datetime) -> bool:
    try:
        hour, minute = (int(part) for part in str(time_value).split(":")[:2])
    except (TypeError, ValueError):
        return False
    return (hour, minute) <= (now.hour, now.minute)


def _same_day_rollover(
    candidate: date, text: str, now: datetime, time_value: str | None
) -> tuple[date, str | None]:
    """If the requested day is today but its time already passed, use next week."""
    if candidate != now.date():
        return candidate, None
    resolved_time = time_value or _embedded_time(text)
    if resolved_time and time_has_passed(resolved_time, now):
        return candidate + timedelta(days=7), f"{_id_day(candidate)} depan"
    return candidate, None


def resolve_date_expression(text: str, today: date, now: datetime) -> DateParse:
    """Resolve an Indonesian date expression relative to `today`/`now`."""
    value = str(text or "").lower()

    if re.search(r"\bminggu\s+depan\b|\bpekan\s+depan\b", value):
        return DateParse("ambiguous", label="minggu depan")
    if re.search(r"\bminggu\s+ini\b", value):
        return DateParse("ok", today.isoformat(), f"{_id_day(today)} ini")

    match = _NUMERIC_DATE_RE.search(value)
    if match:
        day, month = int(match.group(1)), int(match.group(2))
        year = int(match.group(3)) if match.group(3) else today.year
        if len(match.group(3) or "") == 2:
            year += 2000
        try:
            resolved = date(year, month, day)
            return DateParse("ok", resolved.isoformat(), format_id_date(resolved))
        except ValueError:
            return DateParse("invalid")

    match = _EXPLICIT_MONTH_RE.search(value)
    if match:
        month = _month_number(match.group(2))
        if month:
            day = int(match.group(1))
            year = int(match.group(3)) if match.group(3) else today.year
            try:
                resolved = date(year, month, day)
                return DateParse("ok", resolved.isoformat(), format_id_date(resolved))
            except ValueError:
                return DateParse("invalid")

    if re.search(r"\b(hari\s+ini|sekarang)\b", value):
        return DateParse("ok", today.isoformat(), f"hari ini ({format_id_date(today)})")
    if re.search(r"\bbesok\b", value):
        tomorrow = today + timedelta(days=1)
        return DateParse("ok", tomorrow.isoformat(), f"besok ({format_id_date(tomorrow)})")
    if re.search(r"\blusa\b", value):
        day_after = today + timedelta(days=2)
        return DateParse("ok", day_after.isoformat(), f"lusa ({format_id_date(day_after)})")

    weekday_match = _WEEKDAY_RE.search(value)
    if weekday_match:
        wanted = DAY_NAMES_ID[weekday_match.group(1)]
        delta = (wanted - today.weekday()) % 7
        candidate = today + timedelta(days=delta)
        candidate, roll_label = _same_day_rollover(
            candidate, value, now, _embedded_time(value))
        label = format_id_date(candidate)
        if roll_label:
            label = f"{roll_label}, {label}"
        return DateParse("ok", candidate.isoformat(), label)

    return DateParse("missing")


def resolve_activity_datetime(
    text: str, time_value: str | None, today: date, now: datetime
) -> DateParse:
    """Resolve final activity date, rolling a past bare time to tomorrow."""
    parsed = resolve_date_expression(text, today, now)
    if parsed.status == "ambiguous":
        return parsed
    if parsed.status == "invalid":
        return parsed
    if parsed.status == "missing":
        if time_value and time_has_passed(time_value, now):
            tomorrow = today + timedelta(days=1)
            return DateParse(
                "ok", tomorrow.isoformat(),
                "usulan Ginchiee: besok karena jam sudah lewat", "assumption")
        return DateParse("ok", today.isoformat(), "hari ini", "assumption")
    if parsed.status == "ok" and time_value and parsed.value == today.isoformat():
        if time_has_passed(time_value, now):
            tomorrow = today + timedelta(days=1)
            return DateParse(
                "ok", tomorrow.isoformat(),
                "usulan Ginchiee: besok karena jam sudah lewat", "assumption")
    return parsed
