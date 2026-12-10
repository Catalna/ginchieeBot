"""Deterministic validation for model-generated multi-day plan drafts."""

from datetime import date
import re

ALLOWED_KINDS = {"meal", "activity", "note"}
ALLOWED_PROPOSED_FIELDS = {"date", "time", "notes"}
_TIME_RE = re.compile(r"^(\d{2}):(\d{2})$")


def validate_plan_items(
    items: list[dict], dates: list[str] | None = None
) -> tuple[list[dict], list[str]]:
    """Normalize safe plan fields and return stable validation error codes."""
    if not isinstance(items, list):
        return [], ["invalid_item"]

    allowed_dates = set(dates or [])
    cleaned: list[dict] = []
    errors: list[str] = []

    for item in items:
        if not isinstance(item, dict):
            if "invalid_item" not in errors:
                errors.append("invalid_item")
            continue

        title = str(item.get("title") or "").strip()[:120]
        kind = str(item.get("kind") or "activity").strip().lower()
        if not title or kind not in ALLOWED_KINDS:
            if "invalid_item" not in errors:
                errors.append("invalid_item")
            continue

        item_date = str(item.get("date") or "").strip()
        if item_date:
            try:
                parsed_date = date.fromisoformat(item_date)
                item_date = parsed_date.isoformat()
            except ValueError:
                item_date = ""
                if "invalid_date" not in errors:
                    errors.append("invalid_date")
            if item_date and allowed_dates and item_date not in allowed_dates:
                if "date_out_of_range" not in errors:
                    errors.append("date_out_of_range")

        item_time = str(item.get("time") or "").strip()
        if item_time:
            match = _TIME_RE.fullmatch(item_time)
            if not match or int(match.group(1)) > 23 or int(match.group(2)) > 59:
                item_time = ""
                if "invalid_time" not in errors:
                    errors.append("invalid_time")

        proposed_raw = item.get("proposed_fields")
        proposed = (
            list(dict.fromkeys(
                field for field in proposed_raw
                if isinstance(field, str) and field in ALLOWED_PROPOSED_FIELDS
            ))
            if isinstance(proposed_raw, list)
            else []
        )
        normalized_item = {
            "title": title,
            "kind": kind,
            "date": item_date,
            "time": item_time,
            "notes": str(item.get("notes") or "").strip(),
            "proposed_fields": proposed,
        }
        raw_weekdays = item.get("weekdays")
        if isinstance(raw_weekdays, list):
            normalized_item["weekdays"] = sorted({
                int(day) for day in raw_weekdays
                if isinstance(day, int) and not isinstance(day, bool) and 0 <= day <= 6
            })
        cleaned.append(normalized_item)

    return cleaned, errors


def apply_plan_revision(
    current_plan: dict, response: dict, dates: list[str] | None = None
) -> dict:
    """Apply a validated model revision while preserving approval scope."""
    status = str((response or {}).get("status") or "").strip().lower()
    if status in {"ambiguous", "unrelated"}:
        question = str(response.get("question") or "").strip()
        if status == "ambiguous" and not question:
            question = "Bagian mana dari rencananya yang mau kamu ubah?"
        return {"status": status, "plan": None, "question": question}

    if status != "updated" or not isinstance(response.get("items"), list):
        return {
            "status": "ambiguous",
            "plan": None,
            "question": "Aku belum menangkap perubahan rencananya. Bagian mana yang mau diubah?",
        }

    items, errors = validate_plan_items(response["items"], dates)
    if errors or not items:
        return {
            "status": "ambiguous",
            "plan": None,
            "question": "Ada detail rencana yang belum cocok. Bisa jelaskan perubahan yang kamu mau?",
        }

    revised = dict(current_plan)
    revised["items"] = items
    revised["revision"] = int(current_plan.get("revision") or 0) + 1
    revised["token"] = ""
    raw_repeat = response.get("repeat")
    if isinstance(raw_repeat, dict):
        from services.date_range import detect_repeat

        days = raw_repeat.get("days")
        start_text = str(raw_repeat.get("start_text") or "")
        spec = detect_repeat(start_text) or detect_repeat(f"{days} hari ke depan")
        if spec and not spec.get("ambiguity") and 2 <= int(spec["days"]) <= 30:
            revised["repeat"] = {
                "days": int(spec["days"]),
                "start_text": start_text or str(spec["start_text"]),
            }
    return {"status": "updated", "plan": revised, "question": ""}
