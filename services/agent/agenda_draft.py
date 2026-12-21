"""Tokenized agenda draft: temporary, editable, never written to the database.

One item is one agenda. Each item has a stable application-generated ref and
three recognised fields. Field sources distinguish what the user said from
what Gemini suggested. All edits happen here; the confirmation ledger is the
only write path.
"""

import re
import time
from datetime import date, datetime, time as dt_time

from services.agent.date_parser import resolve_date_expression
from services.agent.time_parser import parse_indonesian_time

_REF_RE = re.compile(r"\bA(\d+)\b", re.I)
_ORDINAL_RE = re.compile(
    r"\b(?:agenda\s+)?(pertama|kedua|ketiga|keempat|kelima|ke-?[1-5])\b", re.I)
_ORDINAL = {
    "pertama": 1, "kedua": 2, "ketiga": 3, "keempat": 4, "kelima": 5,
    "1": 1, "2": 2, "3": 3, "4": 4, "5": 5,
}
_EDIT_WORDS_RE = re.compile(
    r"\b(ganti|gantiin|rubah|rubahnya|merubah|merubahnya|ubah|diubah|"
    r"diubahnya|jadi|namanya|judulnya|disebut|tambah|tambahin|tolong|please)\b", re.I)
_FILLER_RE = re.compile(
    r"\b(aku|saya|gue|mau|pengen|pingin|tuh|ya|nih|dong|kok|bisa|bantuin|"
    r"ginchiee|jadwal|deh|nya)\b", re.I)
_TIME_HINT_RE = re.compile(
    r"\b(jam|pukul)\b|\b\d{1,2}[.:]\d{2}\b"
    r"|\b\d{1,2}\s*(pagi|siang|sore|malam)\b"
    r"|\b(pagi|siang|sore|malam)\b", re.I)
_DATE_HINT_RE = re.compile(
    r"\b(besok|hari\s+ini|lusa|tanggal|senin|selasa|rabu|kamis|jumat|sabtu|minggu)\b"
    r"|\b\d{4}-\d{2}-\d{2}\b", re.I)
_TIME_FALLBACK_RE = re.compile(
    r"\b(?:jam|pukul)\s*(1[0-9]|2[0-3]|[0-9])(?:[.:](\d{2}))?\b", re.I)
_FIELDS = ("title", "date", "time")
_SOURCES = {"user", "suggested"}


def _today_from(snapshot: dict) -> date | None:
    """User-local day from the snapshot; never the server clock."""
    try:
        return date.fromisoformat(str((snapshot or {}).get("context.today") or "")[:10])
    except (TypeError, ValueError):
        return None


def _norm(value: object) -> str:
    return str(value or "").strip().casefold()


def _copy_item(item: dict) -> dict:
    copied = dict(item)
    copied["field_sources"] = dict(item.get("field_sources") or {})
    return copied


def _copy_draft(draft: dict) -> dict:
    copied = dict(draft or {})
    copied["items"] = [_copy_item(item) for item in (draft or {}).get("items") or []]
    return copied


def _user_said(value: object, message: str) -> bool:
    needle = _norm(value)
    text = _norm(message)
    return bool(needle and needle in text)


def _field_is_user(field: str, value: object, message: str, snapshot: dict) -> bool:
    """A value is User-sourced if the message literally or semantically said it."""
    if _user_said(value, message):
        return True
    if field == "date":
        today = _today_from(snapshot)
        if today is not None:
            parsed = resolve_date_expression(
                message, today, datetime.combine(today, dt_time(12, 0)))
            if parsed.status == "ok" and parsed.value == str(value)[:10]:
                return True
    if field == "time":
        if _parse_time(message) == str(value)[:5]:
            return True
        match = re.search(
            r"\b(?:jam|pukul)\s*(\d{1,2})(?:[.:](\d{2}))?\b",
            str(message or ""), re.I,
        )
        if match:
            spoken = f"{int(match.group(1)):02d}:{match.group(2) or '00'}"
            return spoken == str(value)[:5]
    return False


def _message_core(message: str) -> str:
    """Remove ref, edit verbs, and date/time hints, leaving the title words."""
    text = str(message or "")
    text = _REF_RE.sub(" ", text)
    text = _ORDINAL_RE.sub(" ", text)
    text = re.sub(r"\bagenda\b", " ", text, flags=re.I)
    text = _EDIT_WORDS_RE.sub(" ", text)
    text = _FILLER_RE.sub(" ", text)
    text = _TIME_HINT_RE.sub(" ", text)
    text = _DATE_HINT_RE.sub(" ", text)
    text = re.sub(r"\d{1,2}[.:]\d{2}", " ", text)
    text = re.sub(r"\b\d{1,2}\b", " ", text)
    return re.sub(r"\s+", " ", text).strip(" ,-—")


def build_draft(actions: list, message: str, snapshot: dict) -> dict:
    """Build a draft from validated activity.create actions."""
    items = []
    for action in actions or []:
        if not isinstance(action, dict) or action.get("tool") != "activity.create":
            continue
        args = action.get("args") or {}
        title = str(args.get("title") or "").strip()
        day = str(args.get("date") or "").strip()[:10]
        clock = str(args.get("time") or "").strip()[:5]
        if not title or not day or not clock:
            continue
        given = args.get("field_sources")
        given = given if isinstance(given, dict) else {}
        sources = {}
        for key, value in (("title", title), ("date", day), ("time", clock)):
            declared = str(given.get(key) or "").strip().lower()
            if _field_is_user(key, value, message, snapshot):
                sources[key] = "user"
            else:
                sources[key] = declared if declared in _SOURCES else "suggested"
        index = len(items) + 1
        ref = str(args.get("ref") or "").strip()
        if not re.fullmatch(r"A[1-9][0-9]*", ref, re.I):
            ref = f"A{index}"
        items.append({
            "ref": ref.upper(),
            "title": title,
            "date": day,
            "time": clock,
            "field_sources": sources,
            "assumption_note": str(args.get("assumption_note") or "")[:120],
        })
    if not items:
        return {}
    return {
        "kind": "agenda",
        "original_request": str(message or ""),
        "updated_at": time.time(),
        "items": items,
    }


def resolve_ref(draft: dict, phrase: str) -> int | None | list[int]:
    """Resolve an explicit ref, an ordinal, a title, or the only item."""
    items = (draft or {}).get("items") or []
    if not items:
        return None
    text = str(phrase or "")
    match = _REF_RE.search(text)
    if match:
        index = int(match.group(1)) - 1
        return index if 0 <= index < len(items) else None
    match = _ORDINAL_RE.search(text)
    if match:
        token = match.group(1).lower().replace("ke-", "")
        index = _ORDINAL.get(token, 0) - 1
        return index if 0 <= index < len(items) else None

    needle = _norm(text)
    direct = [
        index for index, item in enumerate(items)
        if _norm(item.get("title")) and _norm(item.get("title")) in needle
    ]
    core = _norm(_message_core(text))
    hits = list(direct)
    if core:
        hits += [
            index for index, item in enumerate(items)
            if _norm(item.get("title")).startswith(core)
            or core in _norm(item.get("title"))
        ]
    hits = list(dict.fromkeys(hits))
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        return hits
    return 0 if len(items) == 1 else None


def _parse_time(message: str) -> str | None:
    parsed = parse_indonesian_time(message)
    if parsed.status == "ok" and parsed.value:
        return parsed.value
    # "jam 12" is a normal way to say noon in Indonesian; hours 1-10 without
    # pagi/siang/sore/malam remain ambiguous and must be asked, not guessed.
    fallback = _TIME_FALLBACK_RE.search(str(message or ""))
    if fallback:
        hour = int(fallback.group(1))
        minute = int(fallback.group(2) or 0)
        if 10 <= hour <= 23 and 0 <= minute <= 59:
            return f"{hour:02d}:{minute:02d}"
    # A time-of-day word alone ("sore", "malam") is still a user hint.
    marker = next(
        (word for word in ("pagi", "siang", "sore", "malam")
         if re.search(rf"\b{word}\b", str(message or ""), re.I)), None)
    return {"pagi": "08:00", "siang": "12:00",
            "sore": "16:00", "malam": "19:00"}.get(marker)


def _parse_date(message: str, snapshot: dict) -> tuple[str | None, str | None]:
    if not _DATE_HINT_RE.search(str(message or "")):
        return None, None
    today = _today_from(snapshot)
    if today is None:
        return None, "Aku belum tahu hari ini, jadi tanggalnya belum bisa aku pastikan."
    parsed = resolve_date_expression(
        message, today, datetime.combine(today, dt_time(12, 0)))
    if parsed.status == "ok" and parsed.value:
        return parsed.value, None
    if parsed.status == "ambiguous":
        return None, f"'{parsed.label or message}' itu maksudnya kapan ya? Tolong perjelas ya."
    return None, "Tanggalnya belum bisa aku baca. Coba sebut tanggalnya lagi ya."


def apply_edit(draft: dict, message: str, snapshot: dict) -> tuple[dict, dict | None, str]:
    """Apply one edit to one item. Returns (draft, question, summary)."""
    current = _copy_draft(draft)
    items = current.get("items") or []
    if not items:
        return current, {"question": "Agenda mana yang mau aku ubah?"}, ""

    target = resolve_ref(current, message)
    pending = current.get("pending_edit") or {}
    if target is None and re.fullmatch(r"A[1-9][0-9]*", str(pending.get("ref") or ""), re.I):
        target = next(
            (index for index, row in enumerate(items)
             if str(row.get("ref") or "").upper() == str(pending["ref"]).upper()),
            None,
        )
    if isinstance(target, list):
        options = ", ".join(
            f"{item.get('ref')} {item.get('title')}" for item in
            [items[index] for index in target]
        )
        return current, {
            "question": f"Ada beberapa agenda yang cocok: {options}. Mana yang mau diubah?"
        }, ""
    if target is None:
        return current, {"question": "Agenda mana yang mau kamu ubah? Sebut ref atau judulnya ya."}, ""

    item = items[target]
    changes = {}
    question = None

    clock = _parse_time(message)
    if clock:
        changes["time"] = clock
    elif _TIME_HINT_RE.search(str(message or "")):
        question = "Jamnya mau berapa? Aku belum bisa memastikannya dari kalimat itu."
        current["pending_edit"] = {"ref": item.get("ref"), "field": "time"}

    day, date_question = _parse_date(message, snapshot)
    if day:
        changes["date"] = day
    elif date_question:
        question = date_question

    core = _message_core(message)
    if core and not question and _norm(core) != _norm(item.get("title")):
        changes["title"] = core

    if not changes:
        if question:
            return current, {"question": question}, ""
        return current, {
            "question": "Bagian agenda mana yang mau diubah: judul, tanggal, atau jam?"
        }, ""

    for key, value in changes.items():
        item[key] = value
        item["field_sources"][key] = "user"
    current["updated_at"] = time.time()
    current.pop("pending_edit", None)
    summary = ", ".join(f"{item['ref']} {key} {value}" for key, value in changes.items())
    return current, None, summary


def render_draft(draft: dict, tz_name: str = "Asia/Jakarta") -> str:
    """Render the whole draft with refs and suggested-field markers."""
    items = (draft or {}).get("items") or []
    if not items:
        return "Belum ada agenda yang disusun."
    lines = ["Draft agenda:"]
    for item in items:
        line = (
            f"- {item.get('ref')}. {item.get('title') or 'Kegiatan'} — "
            f"{item.get('date')} · {item.get('time')} {tz_name}"
        )
        suggested = [
            key for key in _FIELDS
            if (item.get("field_sources") or {}).get(key) == "suggested"
        ]
        if suggested:
            line += " (saran: " + ", ".join(suggested) + ")"
        if item.get("assumption_note"):
            line += f" — {item['assumption_note']}"
        lines.append(line)
    return "\n".join(lines)


def to_actions(draft: dict) -> list[dict]:
    """Convert every draft item into a confirmable activity.create action."""
    actions = []
    for item in (draft or {}).get("items") or []:
        actions.append({
            "tool": "activity.create",
            "source": "draft",
            "args": {
                "title": item.get("title") or "",
                "date": item.get("date") or "",
                "time": item.get("time") or "",
                "ref": item.get("ref") or "",
                "field_sources": dict(item.get("field_sources") or {}),
                "assumption_note": item.get("assumption_note") or "",
            },
        })
    return actions
