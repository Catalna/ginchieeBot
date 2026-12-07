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
    r"|satu\s+minggu|1\s*minggu|tujuh\s+hari|7\s+hari)\b",
    re.IGNORECASE,
)
_DAYS_PATTERN = re.compile(r"\b(\d{1,2})\s+hari\s+ke\s+depan\b", re.IGNORECASE)
_DAILY_PATTERN = re.compile(r"\b(?:tiap|setiap)\s+hari\b", re.IGNORECASE)
# Explicit weekday names win over "besok": "mulai senin besok" means Monday,
# not tomorrow. Word boundaries matter: "seminggu" must NOT be read as "minggu".
_START_RE = re.compile(
    r"\b(hari ini|besok|lusa|senin|selasa|rabu|kamis|jumat|jum'at|sabtu|minggu)\b",
    re.IGNORECASE,
)


def detect_repeat(text: str) -> dict | None:
    """Return {'days': int, 'start_text': str} or None."""
    value = str(text or "")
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
