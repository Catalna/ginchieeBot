"""Deterministic parsing for Indonesian time expressions used by agent tools."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class TimeParse:
    status: str
    value: str | None = None


_NUMBERS = {
    "satu": 1, "se": 1, "dua": 2, "tiga": 3, "empat": 4,
    "lima": 5, "enam": 6, "tujuh": 7, "delapan": 8,
    "sembilan": 9, "sepuluh": 10, "sebelas": 11, "dua belas": 12,
}
_MARKERS = {"pagi", "siang", "sore", "malam"}
_TIME_RE = re.compile(
    r"(?:(?:jam|pukul)\s*)?(\d{1,2})(?:[.:](\d{2}))?\s*(pagi|siang|sore|malam)?",
    re.I,
)


def _to_24_hour(hour: int, marker: str | None) -> int | None:
    if not 1 <= hour <= 12:
        return None
    if marker is None:
        return hour if hour >= 13 else None
    if marker == "pagi":
        return 0 if hour == 12 else hour
    if marker == "siang":
        return 12 if hour == 12 else hour + 12 if hour < 11 else hour
    if marker in {"sore", "malam"}:
        if marker == "malam" and hour == 12:
            return 0
        return hour if hour == 12 else hour + 12
    return None


def parse_indonesian_time(text: str) -> TimeParse:
    """Parse numeric or spoken hour expressions without guessing AM/PM."""
    value = re.sub(r"[,.!?]+", " ", str(text or "").lower()).strip()
    if not value or not (
        re.search(r"\b(jam|pukul)\b|\b\d{1,2}(?:[.:]\d{2})?\b", value)
        or any(word in value.split() for word in (*_NUMBERS, *_MARKERS))
    ):
        return TimeParse("missing")

    marker = next((word for word in _MARKERS if re.search(rf"\b{word}\b", value)), None)
    numeric = _TIME_RE.search(value)
    hour: int | None = None
    minute = 0
    if numeric:
        hour = int(numeric.group(1))
        minute = int(numeric.group(2) or 0)
        marker = (numeric.group(3) or marker or "").lower() or None
        if marker is None and numeric.group(2) is not None:
            if hour > 23 or minute > 59:
                return TimeParse("invalid")
            return TimeParse("ok", f"{hour:02d}:{minute:02d}")
        if marker is None and hour >= 13:
            return TimeParse("ok", f"{hour:02d}:{minute:02d}") if hour <= 23 else TimeParse("invalid")
    else:
        normalized = re.sub(r"\b(jam|pukul)\b", " ", value)
        spoken = next(
            ((phrase, number) for phrase, number in sorted(_NUMBERS.items(), key=lambda x: -len(x[0]))
             if re.search(rf"\b{phrase}\b", normalized)),
            None,
        )
        if spoken:
            hour = spoken[1]
        elif re.search(r"\b(jam|pukul)\b", value):
            return TimeParse("missing")

    if hour is None:
        return TimeParse("missing")
    if not 0 <= minute <= 59 or not 1 <= hour <= 12:
        return TimeParse("invalid")
    converted = _to_24_hour(hour, marker)
    if converted is None:
        return TimeParse("ambiguous")
    return TimeParse("ok", f"{converted:02d}:{minute:02d}")
