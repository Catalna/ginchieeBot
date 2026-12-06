"""
services/preference_service.py
Explicit preference memory.

Only preferences the user stated directly are stored here. Ginchiee never
infers moods, character traits, or emotional states from chat.
"""

import logging
import re
from datetime import datetime, timezone

from database.connection import get_db

logger = logging.getLogger(__name__)

# Whitelist keeps memory predictable and reviewable by the user.
PREFERENCE_KEYS: frozenset[str] = frozenset({
    "nama_panggilan",
    "gaya_balasan",
    "jam_makan",
    "jam_olahraga",
    "catatan_pribadi",
})

_LABELS = {
    "nama_panggilan": "nama panggilan",
    "gaya_balasan": "gaya balasan",
    "jam_makan": "jam makan",
    "jam_olahraga": "jam olahraga",
    "catatan_pribadi": "catatan pribadi",
}


def normalize_key(value: object) -> str | None:
    """Map a free-form key from the LLM onto the whitelist, or None."""
    if value is None:
        return None
    key = re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower()).strip("_")
    if not key:
        return None
    aliases = {
        "nama": "nama_panggilan",
        "panggilan": "nama_panggilan",
        "nickname": "nama_panggilan",
        "gaya": "gaya_balasan",
        "style": "gaya_balasan",
        "cara_balas": "gaya_balasan",
        "waktu_makan": "jam_makan",
        "jadwal_makan": "jam_makan",
        "olahraga": "jam_olahraga",
        "catatan": "catatan_pribadi",
    }
    key = aliases.get(key, key)
    return key if key in PREFERENCE_KEYS else None


def label_for(key: str) -> str:
    return _LABELS.get(key, key)


def format_preferences_block(preferences: dict[str, str]) -> str:
    """Prompt block injected into the router and chat context."""
    if not preferences:
        return ""
    lines = ["[Preferensi yang user minta diingat - pakai ROMAN, jangan dibaca ulang]"]
    for key, value in preferences.items():
        if value:
            lines.append(f"- {key} ({label_for(str(key))}): {value}")
    lines.append("JANGAN dibaca ulang ke user sebagai laporan; pakai untuk menanggapi lebih personal.")
    return "\n".join(lines)


async def set_preference(user_id: int, key: str, value: str) -> str | None:
    """Upsert one preference. Returns the normalized key, or None if invalid."""
    normalized = normalize_key(key)
    clean = str(value or "").strip()
    if normalized is None or not clean:
        return None

    db = await get_db()
    await db.execute(
        """
        INSERT INTO user_preferences (user_id, key, value, updated_at)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (user_id, key) DO UPDATE SET
            value = excluded.value,
            updated_at = excluded.updated_at
        """,
        (user_id, normalized, clean, datetime.now(timezone.utc)),
    )
    logger.info("Preference %s saved for user %s", normalized, user_id)
    return normalized


async def get_preferences(user_id: int) -> dict[str, str]:
    db = await get_db()
    rows = await db.execute(
        "SELECT key, value FROM user_preferences WHERE user_id = $1 ORDER BY key",
        (user_id,),
    ).fetchall()
    return {row["key"]: row["value"] for row in rows}


async def delete_preference(user_id: int, key: str) -> bool:
    normalized = normalize_key(key)
    if normalized is None:
        return False
    db = await get_db()
    deleted = await db.execute(
        "DELETE FROM user_preferences WHERE user_id = $1 AND key = $2 RETURNING key",
        (user_id, normalized),
    ).fetchval()
    return deleted is not None
