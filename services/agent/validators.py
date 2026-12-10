"""Deterministic validation of agent tool arguments."""

from datetime import date

_TIME_RE = __import__("re").compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _valid_date(value: str) -> bool:
    try:
        date.fromisoformat(str(value)[:10])
        return True
    except (TypeError, ValueError):
        return False


def validate_tool_call(name: str, args: dict) -> tuple[bool, str, dict]:
    """Return (ok, error_code, cleaned_args) without touching any service."""
    from services.agent.tools import TOOL_REGISTRY

    spec = TOOL_REGISTRY.get(name)
    if not spec:
        return False, "unknown_tool", {}

    raw = args if isinstance(args, dict) else {}
    cleaned = {}
    for field in spec["required"]:
        if field not in raw or raw[field] in (None, ""):
            return False, f"missing_{field}", {}
        cleaned[field] = raw[field]
    for key, value in raw.items():
        if key not in cleaned:
            cleaned[key] = value

    if name in {"activity.create", "activity.update", "meal_schedule.set"} and cleaned.get("time"):
        if not _TIME_RE.fullmatch(str(cleaned["time"])):
            cleaned["time"] = ""
            return False, "invalid_time", cleaned
    if cleaned.get("date") and not _valid_date(cleaned["date"]):
        cleaned["date"] = ""
        return False, "invalid_date", cleaned
    if cleaned.get("start_date") and not _valid_date(cleaned["start_date"]):
        cleaned["start_date"] = ""
        return False, "invalid_date", cleaned

    if name in {"food.log", "food.correct"} and "items" in cleaned:
        items = cleaned["items"]
        if not isinstance(items, list):
            return False, "invalid_items", cleaned
        normalised = []
        for item in items:
            if not isinstance(item, dict):
                continue
            food = str(item.get("food") or item.get("name") or "").strip()
            if not food:
                continue
            entry = {"food": food}
            if item.get("grams") is not None:
                try:
                    entry["grams"] = float(item["grams"])
                except (TypeError, ValueError):
                    entry["grams"] = 100.0
            normalised.append(entry)
        if not normalised:
            return False, "invalid_items", cleaned
        cleaned["items"] = normalised

    days = cleaned.get("days")
    if days is not None:
        try:
            days_int = int(days)
        except (TypeError, ValueError):
            return False, "invalid_days", cleaned
        if not 2 <= days_int <= 30:
            return False, "invalid_days", cleaned
        cleaned["days"] = days_int

    return True, "", cleaned
