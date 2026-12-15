"""Render agenda answers from persisted data into the agreed 3-part bubble.

The list itself is never invented by the LLM. Only the opening and closing
sentences come from Gemini (with deterministic fallbacks).
"""

import asyncio
from datetime import date, datetime, timedelta
import re

import pytz

_EDIT_VERBS = re.compile(
    r"\b(ubah|ganti|edit|hapus|tandai|selesai|koreksi|buatin|buatkan|bikin|"
    r"tambah|tambahin|ingetin|ingat|atur|jadwalkan|catat|catatin)\b", re.I)
_TOPIC = re.compile(r"\b(agenda\w*|jadwal\w*|planning|rencana\w*)\b", re.I)
_QUESTION = re.compile(
    r"\?|\b(apa|apakah|list|lihat|tampilkan|kedepan|ke depan)\b|ada jadwal", re.I)
_DAYS_ID = (
    "Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu",
)
_MONTHS_ID = (
    "", "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
)
_TZ_LABEL = {
    "Asia/Jakarta": "WIB",
    "Asia/Makassar": "WITA",
    "Asia/Jayapura": "WIT",
}


def is_agenda_list_question(message: str) -> bool:
    text = str(message or "")
    if _EDIT_VERBS.search(text):
        return False
    return bool(_TOPIC.search(text) and _QUESTION.search(text))


def _wanted_day(text: str, snapshot: dict) -> date | None:
    """The single day a question refers to (besok/hari ini), if any."""
    try:
        today = date.fromisoformat(str(snapshot.get("context.today") or "")[:10])
    except ValueError:
        return None
    if re.search(r"\bbesok\b", text, re.I):
        return today + timedelta(days=1)
    if re.search(r"\bhari\s+ini\b|\bsekarang\b", text, re.I):
        return today
    return None


def agenda_report_day(message: str, snapshot: dict) -> str | None:
    """ISO day an agenda-list question asks about; None means every day."""
    if not is_agenda_list_question(message):
        return None
    wanted = _wanted_day(str(message or ""), snapshot)
    return wanted.isoformat() if wanted else None


def _zone(tz_name: str):
    try:
        return pytz.timezone(tz_name or "Asia/Jakarta")
    except pytz.UnknownTimeZoneError:
        return pytz.timezone("Asia/Jakarta")


def _local_dt(raw, zone):
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=None) if raw.tzinfo is None else raw.astimezone(zone)
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=None) if parsed.tzinfo is None else parsed.astimezone(zone)
    except (TypeError, ValueError):
        return None


def collect_agenda_items(message: str, snapshot: dict) -> tuple[list[dict], str | None]:
    """Return (items, wanted_day_label) filtered for besok/hari ini when asked."""
    text = str(message or "")
    tz_name = str(
        ((snapshot.get("context.who") or {}).get("user") or {}).get("timezone")
        or "Asia/Jakarta"
    )
    zone = _zone(tz_name)
    wanted = _wanted_day(text, snapshot)

    items = []
    for row in snapshot.get("context.activities") or []:
        dt = _local_dt(row.get("activity_dt"), zone)
        if dt is None:
            continue
        if wanted and dt.date() != wanted:
            continue
        items.append({
            "title": row.get("title") or "Kegiatan",
            "dt": dt,
            "done": bool(row.get("done")),
            "notes": str(row.get("description") or row.get("notes") or ""),
        })
    items.sort(key=lambda row: row["dt"])
    label = None
    if wanted:
        label = (
            f"{_DAYS_ID[wanted.weekday()]}, {wanted.day} "
            f"{_MONTHS_ID[wanted.month]} {wanted.year}"
        )
    return items, label


def render_agenda_lines(items: list[dict], tz_name: str) -> str:
    if not items:
        return "Belum ada agenda tersimpan."

    zone = _zone(tz_name)
    zone_label = _TZ_LABEL.get(tz_name)
    lines: list[str] = []
    current = None
    shown = 0
    for row in items[:20]:
        dt = row.get("dt") or _local_dt(row.get("activity_dt"), zone)
        if dt is None:
            continue
        day = dt.date()
        if day != current:
            current = day
            lines.append(
                f"✨ {_DAYS_ID[day.weekday()]}, {day.day} "
                f"{_MONTHS_ID[day.month]} {day.year}"
            )
        marker = "✅" if row.get("done") else "📌"
        day_label = (
            f"{_DAYS_ID[day.weekday()]}, {day.day} "
            f"{_MONTHS_ID[day.month]} {day.year}"
        )
        line = (
            f"{marker} {row.get('title') or 'Kegiatan'} — {day_label} · "
            f"{dt.hour:02d}:{dt.minute:02d} "
            f"{zone_label or dt.tzname() or 'WIB'}"
        )
        if row.get("notes"):
            line += f" ({str(row['notes'])[:60]})"
        lines.append(line)
        shown += 1
    if len(items) > shown:
        lines.append(f"…dan {len(items) - shown} agenda lainnya.")
    return "\n".join(lines)


async def build_agenda_bubble(message: str, snapshot: dict, ai_service) -> tuple[str, bool]:
    """Compose opening + fixed template + closing as ONE bubble string."""
    items, wanted_label = collect_agenda_items(message, snapshot)
    tz_name = str(
        ((snapshot.get("context.who") or {}).get("user") or {}).get("timezone")
        or "Asia/Jakarta"
    )
    lines = render_agenda_lines(items, tz_name)
    if wanted_label and not items:
        lines = f"Belum ada agenda tersimpan untuk {wanted_label}."

    framing = None
    if ai_service is not None and hasattr(ai_service, "generate_agenda_framing"):
        try:
            result = ai_service.generate_agenda_framing(message, lines[:400], len(items))
            if asyncio.iscoroutine(result) or isinstance(result, asyncio.Future):
                result = await result
            if isinstance(result, dict) and result.get("opening") and result.get("closing"):
                framing = result
        except Exception:
            framing = None

    opening = framing["opening"] if framing else "Yuk, aku cek dulu agendanya~"
    closing = framing["closing"] if framing else "Mau aku ubah atau tambah yang mana?"
    bubble = (
        f"{opening}\n\n"
        f"Berikut untuk planning kita kedepannya:\n{lines}\n\n"
        f"Ada yang salah atau mau diubah?\n{closing}"
    )
    return bubble, framing is not None
