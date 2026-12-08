"""
services/date_range.py
Pure helpers for natural-language date ranges.

The LLM proposes a `repeat` slot; these local helpers are the deterministic
safety net so "selama seminggu besok" still works when the model forgets it.
Nothing here touches the database or the clock — callers pass today's date.
"""

import re
from datetime import date, timedelta

_WEEK_PATTERN = re.compile(
    r"\b(?:selama\s+(?:satu\s+)?minggu|selama\s+seminggu|seminggu\s+ke\s+depan"
    r"|seminggu\s+kedepan|satu\s+minggu|1\s*minggu|tujuh\s+hari|7\s+hari)\b",
    re.IGNORECASE,
)
_DAYS_PATTERN = re.compile(r"\b(\d{1,2})\s+hari\s+ke?\s*depan\b", re.IGNORECASE)
_DAILY_PATTERN = re.compile(r"\b(?:tiap|setiap)\s+hari\b", re.IGNORECASE)
_AMBIGUOUS_NEXT_WEEK_PATTERN = re.compile(r"\bminggu\s+depan\b", re.IGNORECASE)
_NEXT_SEVEN_DAYS_CLARIFICATION = re.compile(
    r"\b(?:7|tujuh)\s+hari\b|\bmulai\s+besok\b|\b7\s+hari\s+berturut",
    re.IGNORECASE,
)
_CALENDAR_WEEK_CLARIFICATION = re.compile(
    r"\b(?:pekan|minggu)\s+kalender\b|\bsenin\s+sampai\s+minggu\b",
    re.IGNORECASE,
)
# Explicit weekday names win over "besok": "mulai senin besok" means Monday,
# not tomorrow. Word boundaries matter: "seminggu" must NOT be read as "minggu".
_START_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}|hari ini|besok|lusa|senin|selasa|rabu|kamis|jumat|jum'at|sabtu|minggu)\b",
    re.IGNORECASE,
)


def detect_repeat(text: str) -> dict | None:
    """Return {'days': int, 'start_text': str} or None."""
    value = str(text or "")
    if _AMBIGUOUS_NEXT_WEEK_PATTERN.search(value):
        return {
            "days": 7,
            "start_text": "besok",
            "ambiguity": "calendar_week_or_next_seven_days",
        }
    days = 0

    match = _DAYS_PATTERN.search(value)
    if match:
        days = min(30, max(2, int(match.group(1))))
    elif _WEEK_PATTERN.search(value) or _DAILY_PATTERN.search(value):
        days = 7

    if not days:
        return None

    match = _START_RE.search(value)
    start_text = match.group(1).lower() if match else "besok"
    return {"days": days, "start_text": start_text}


def resolve_week_clarification(answer: str, today: date) -> dict | None:
    """Resolve the two choices offered for an ambiguous 'minggu depan'."""
    value = str(answer or "").strip()
    if _NEXT_SEVEN_DAYS_CLARIFICATION.search(value):
        return {"days": 7, "start_text": "besok"}
    if _CALENDAR_WEEK_CLARIFICATION.search(value):
        days_until_monday = (0 - today.weekday()) % 7 or 7
        start = today + timedelta(days=days_until_monday)
        return {"days": 7, "start_text": start.isoformat()}
    return None


def apply_week_clarification(original_request: str, repeat: dict) -> str:
    """Replace the ambiguous wording with the user's explicit range choice."""
    if not repeat or not 2 <= int(repeat.get("days") or 0) <= 30:
        raise ValueError("Invalid clarified repeat range")
    start_text = str(repeat.get("start_text") or "").strip()
    if not start_text:
        raise ValueError("Clarified repeat range needs a start date")
    request = _AMBIGUOUS_NEXT_WEEK_PATTERN.sub("", str(original_request or ""))
    request = re.sub(r"\s+", " ", request).strip()
    return f"{request} {int(repeat['days'])} hari ke depan mulai {start_text}".strip()


def expand_dates(start_iso: str, days: int) -> list[str]:
    """Consecutive ISO dates starting at start_iso."""
    start = date.fromisoformat(str(start_iso)[:10])
    return [(start + timedelta(days=offset)).isoformat() for offset in range(int(days))]


_WEEKDAY_INDEX = {
    "senin": 0, "selasa": 1, "rabu": 2, "kamis": 3,
    "jumat": 4, "jum'at": 4, "sabtu": 5, "minggu": 6,
}
_WEEKDAY_RE = re.compile(
    r"\b(senin|selasa|rabu|kamis|jumat|jum'at|sabtu|minggu)\b",
    re.IGNORECASE,
)


def extract_weekdays(text: str) -> list[int]:
    """Weekday numbers (Monday=0) mentioned in a free-text answer."""
    days: set[int] = set()
    for match in _WEEKDAY_RE.finditer(str(text or "")):
        index = _WEEKDAY_INDEX.get(match.group(1).lower())
        if index is not None:
            days.add(index)
    return sorted(days)


def filter_dates_by_weekdays(dates: list[str], weekdays: list[int]) -> list[str]:
    """Keep only dates falling on the selected weekdays."""
    if not weekdays:
        return list(dates)
    wanted = set(weekdays)
    return [
        value for value in dates
        if date.fromisoformat(str(value)[:10]).weekday() in wanted
    ]


def format_repeat_preview(title: str, dates: list[str]) -> str:
    """One compact line describing a repeated item."""
    return f"{title} — {len(dates)} hari ({dates[0]} s.d. {dates[-1]})"
