"""Deterministic validation of agent tool arguments."""

from datetime import date
import re

_TITLE_SENTENCE_RE = re.compile(r"[.!?]")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

#: Default portion when the model gives neither grams nor a known unit.
DEFAULT_GRAMS = 100.0
#: Units that mean "no conversion needed".
_GRAM_UNITS = {"", "gram", "grams", "g", "gr"}
#: Plural/compound spellings mapped onto the UNIT_TO_GRAM keys.
_UNIT_ALIASES = {
    "grams": "gram",
    "g": "gram",
    "gr": "gram",
    "potongan": "potong",
    "porsian": "porsi",
    "sendok makan": "sdm",
    "sendok teh": "sdt",
    "mangkok": "mangkuk",
    "kilograms": "kg",
    "kilogram": "kg",
    "litre": "liter",
    "l": "liter",
}


def _grams_for(unit: str, explicit: object) -> float:
    """Turn an optional gram amount or a named unit into a sane gram value."""
    if explicit is not None:
        try:
            value = float(explicit)
        except (TypeError, ValueError):
            return DEFAULT_GRAMS
        # 0g, negative and absurd values would silently poison the day total.
        return value if 0 < value <= 5000 else DEFAULT_GRAMS
    if unit not in _GRAM_UNITS:
        from nutrition.parser import UNIT_TO_GRAM

        if unit in UNIT_TO_GRAM:
            return UNIT_TO_GRAM[unit]
    return DEFAULT_GRAMS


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

    if name == "activity.create":
        if cleaned.get("ref") is not None:
            ref = str(cleaned["ref"]).strip()
            if not re.fullmatch(r"A[1-9][0-9]*", ref, re.I):
                return False, "invalid_ref", cleaned
            cleaned["ref"] = ref.upper()
        if cleaned.get("field_sources") is not None:
            sources = cleaned["field_sources"]
            if not isinstance(sources, dict) or any(
                key not in {"title", "date", "time"} for key in sources
            ) or any(
                str(value).strip().lower() not in {"user", "suggested"}
                for value in sources.values()
            ):
                return False, "invalid_field_sources", cleaned
            cleaned["field_sources"] = {
                key: str(value).strip().lower() for key, value in sources.items()
            }
        if cleaned.get("assumption_note") is not None:
            cleaned["assumption_note"] = str(cleaned["assumption_note"]).strip()[:120]

    if cleaned.get("date_hint"):
        # Natural-language hints ("besok", "senin") stay unresolved here: only
        # the resolver knows the user's date and timezone. Resolving them with
        # the server clock used to shift hints to the wrong day near midnight.
        hint = str(cleaned["date_hint"]).strip()
        if not hint or len(hint) > 40:
            return False, "invalid_date_hint", cleaned
        if _ISO_DATE_RE.match(hint) and not _valid_date(hint):
            cleaned["date_hint"] = ""
            return False, "invalid_date_hint", cleaned
        cleaned["date_hint"] = hint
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
            unit = str(item.get("unit") or "").strip().lower()
            unit = _UNIT_ALIASES.get(unit, unit)
            entry = {
                "food": food,
                "unit": unit or "gram",
                "grams": _grams_for(unit, item.get("grams")),
            }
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
    if name == "food.correct" and not cleaned.get("items"):
        return False, "missing_items", cleaned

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
