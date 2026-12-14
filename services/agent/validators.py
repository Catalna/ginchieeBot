"""Deterministic validation of agent tool arguments."""

from datetime import date
import re

_TIME_RE = __import__("re").compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_TITLE_SENTENCE_RE = re.compile(r"[.!?]")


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
    required = list(spec["required"])
    for field in required:
        if field not in raw or raw[field] in (None, ""):
            return False, f"missing_{field}", {}
        cleaned[field] = raw[field]
    for key, value in raw.items():
        if key not in cleaned:
            cleaned[key] = value

    if name == "activity.create":
        title = str(cleaned.get("title") or "").strip()
        if not title or len(title) > 80 or _TITLE_SENTENCE_RE.search(title):
            return False, "invalid_title", cleaned

    if name == "meal_schedule.set":
        meal_type = str(cleaned.get("meal_type") or "").strip().lower()
        if meal_type not in {"breakfast", "lunch", "snack", "dinner"}:
            return False, "invalid_meal_type", cleaned
        cleaned["meal_type"] = meal_type

    if name in {"plan.create", "plan.revise"}:
        items = cleaned.get("items")
        plan_text = str(cleaned.get("plan_text") or "").strip()
        if not plan_text and not isinstance(items, list):
            return False, "missing_plan", cleaned
        if items is not None:
            if not isinstance(items, list) or not items:
                return False, "invalid_items", cleaned
            normalized_items = []
            for item in items:
                if not isinstance(item, dict) or not str(item.get("title") or "").strip():
                    return False, "invalid_items", cleaned
                normalized = dict(item)
                if normalized.get("date") and not _valid_date(normalized["date"]):
                    return False, "invalid_date", cleaned
                if cleaned.get("save_schedule"):
                    if not normalized.get("date") or not normalized.get("time"):
                        return False, "missing_schedule_time", cleaned
                    from services.agent.time_parser import parse_indonesian_time

                    parsed_time = parse_indonesian_time(str(normalized["time"]))
                    if parsed_time.status != "ok":
                        return False, "invalid_time", cleaned
                    normalized["time"] = parsed_time.value
                normalized_items.append(normalized)
            cleaned["items"] = normalized_items

    if name in {"activity.create", "activity.update", "meal_schedule.set"} and cleaned.get("time"):
        from services.agent.time_parser import parse_indonesian_time

        parsed = parse_indonesian_time(str(cleaned["time"]))
        if parsed.status != "ok":
            cleaned["time"] = ""
            return False, "invalid_time" if parsed.status == "invalid" else f"{parsed.status}_time", cleaned
        cleaned["time"] = parsed.value
    if cleaned.get("date_hint"):
        hint = str(cleaned["date_hint"]).strip()
        if not _valid_date(hint):
            from datetime import datetime
            from services.agent.date_parser import resolve_date_expression

            today = date.today()
            parsed = resolve_date_expression(hint, today, datetime.now())
            if parsed.status != "ok" or not parsed.value:
                return False, "invalid_date_hint", cleaned
            cleaned["date_hint"] = parsed.value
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
            elif item.get("unit"):
                from nutrition.parser import UNIT_TO_GRAM

                unit = str(item["unit"]).lower().strip()
                entry["grams"] = UNIT_TO_GRAM.get(unit, 100.0)
            else:
                entry["grams"] = 100.0
            for key in ("calories", "protein_g", "carbs_g", "fat_g"):
                if item.get(key) is None:
                    continue
                try:
                    value = float(item[key])
                except (TypeError, ValueError):
                    return False, f"invalid_{key}", cleaned
                if value < 0:
                    return False, f"invalid_{key}", cleaned
                entry[key] = value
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
