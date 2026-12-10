"""
bot/handlers/plan_handler.py
Multi-item planning flow.

The router understands the request; this module owns the state machine:
echo the request back, collect missing details one item at a time, show a full
preview, ask for confirmation, then save only what was confirmed.

It deliberately never says a plan was "sent" or "saved" before that actually
happened — the old behaviour invented both and annoyed users.
"""

import logging
import secrets
import time
from datetime import date

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import CallbackQueryHandler, ContextTypes

from services.personality import strip_markdown_for_telegram
from services.planning_service import validate_plan_items

logger = logging.getLogger(__name__)

KEY_PLAN = "ginchiee_plan"
KEY_EDIT = "ginchiee_edit_activity"
PLAN_TTL_SECONDS = 15 * 60

SLOT_LABELS = {"date": "tanggal", "time": "jam", "title": "judulnya"}
KIND_LABELS = {"meal": "jadwal makan", "activity": "kegiatan", "note": "catatan rencana"}


def detail_needed(item: dict, repeated: bool = False) -> list[str]:
    """Which slots must be collected before this item can be saved."""
    kind = str((item or {}).get("kind") or "activity").lower()
    if kind == "note":
        return []
    needed: list[str] = []
    if not str((item or {}).get("title") or "").strip():
        needed.append("title")
    if repeated:
        # One time is asked once; dates are generated for the whole range.
        needed.append("time")
    elif kind == "meal":
        needed.append("time")
    else:
        needed.extend(["date", "time"])
    return needed


def _slot_value(item: dict, slot: str):
    return (item or {}).get(slot) or ""


def plan_summary_text(plan: dict) -> str:
    """Full, honest summary of the plan plus every requested item."""
    lines = ["📝 *rencana yang aku tangkep:*"]
    plan_text = str(plan.get("plan_text") or "").strip()
    if plan_text:
        lines.append(strip_markdown_for_telegram(plan_text))

    items = plan.get("items") or []
    if items:
        lines.append("")
        lines.append("*bagian-bagiannya:*")
        for index, item in enumerate(items, 1):
            label = KIND_LABELS.get(str(item.get("kind")), "item")
            detail = []
            if item.get("date"):
                date_text = str(item["date"])
                if "date" in item.get("proposed_fields", []):
                    date_text += " (usulan Ginchiee)"
                detail.append(date_text)
            if item.get("time"):
                time_text = f"jam {item['time']}"
                if "time" in item.get("proposed_fields", []):
                    time_text += " (usulan Ginchiee)"
                detail.append(time_text)
            suffix = f" ({', '.join(detail)})" if detail else ""
            lines.append(f"{index}. {strip_markdown_for_telegram(str(item.get('title', '')))} — {label}{suffix}")
    return "\n".join(lines)


def build_plan_preview(plan: dict) -> str:
    """Confirmation prompt shown after every detail has been collected."""
    if not plan.get("save_schedule", False):
        return (
            plan_summary_text(plan)
            + "\n\nIni rencana tertulis dulu ya—belum aku simpan sebagai jadwal atau reminder."
        )
    return (
        plan_summary_text(plan)
        + "\n\nKalau detailnya sudah pas, konfirmasi ya—baru aku simpan jadwal/remindernya."
    )


def build_repeat_preview(items: list[dict], dates: list[str]) -> str:
    """Show every generated day so nothing is saved behind the user's back."""
    from services.date_range import format_repeat_preview

    from services.date_range import filter_dates_by_weekdays

    lines = [f"📅 *jangka waktu: {len(dates)} hari*"]
    for item in items:
        if str(item.get("kind") or "activity").lower() == "note":
            continue
        own_dates = filter_dates_by_weekdays(dates, list(item.get("weekdays") or []))
        lines.append(
            "• "
            + format_repeat_preview(
                f"{item.get('title', '')} ({item.get('time', '')})", own_dates
            )
        )
    return "\n".join(lines)


def build_plan_keyboard(token: str, revision: int = 1) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "✅ iya, simpan jadwalnya",
            callback_data=f"plan:{token}:{revision}:yes",
        ),
        InlineKeyboardButton("❌ batal", callback_data=f"plan:{token}:{revision}:no"),
    ]])


# ── Flow ───────────────────────────────────────────────────────────────────────

async def start_plan(
    update, context, user_id: int, intent, ai_service=None, repeat: dict | None = None
) -> None:
    """Stage a new plan and ask for the first missing detail.

    `repeat` means the item(s) should be produced every day for a range, e.g.
    "selama seminggu besok". The anchor date is resolved from the user's own
    "today", never from the machine clock.
    """
    items = list(intent.slots.get("items") or [])
    repeat = repeat or intent.slots.get("repeat") or None
    start_date = ""
    if repeat:
        from services.date_range import detect_repeat

        spec = detect_repeat(str(repeat.get("start_text") or "besok")) or {
            "days": int(repeat.get("days") or 7), "start_text": "besok"
        }
        today = await _today_for(user_id)
        from bot.handlers.message_handler import _extract_date

        start_date = _extract_date(str(repeat.get("start_text") or "besok"), today)
        if not start_date:
            start_date = _extract_date("besok", today)
        if not spec.get("days"):
            spec["days"] = 7
        repeat = {**repeat, "days": int(spec["days"]), "start_date": start_date}

    plan = {
        "plan_text": str(intent.slots.get("plan_text") or ""),
        "items": items,
        "index": 0,
        "started_at": time.time(),
        "token": "",
        "revision": 1,
        "user_id": user_id,
        "repeat": repeat,
        "save_schedule": intent.slots.get("save_schedule") is True,
    }
    context.user_data[KEY_PLAN] = plan

    titles = ", ".join(str(i.get("title", "")) for i in items)
    if repeat:
        echo = (
            f"oke, aku tangkep: {titles} — setiap hari selama {repeat['days']} hari "
            f"mulai {start_date}.\nAku isi jamnya dulu ya ✨"
        )
    else:
        echo = (
            f"oke, aku tangkep kamu mau {len(items)} bagian: {titles}.\n"
            "aku susun dulu rencananya, lalu kita isi detailnya satu per satu ya ✨"
        )
    await update.message.reply_text(echo)
    await _advance(update, context, user_id, plan)


async def _advance(update, context, user_id: int, plan: dict) -> None:
    """Ask for the next missing slot, or present the confirmation preview."""
    items = plan["items"]
    repeated = bool(plan.get("repeat"))
    while plan["index"] < len(items):
        item = items[plan["index"]]
        needed = [s for s in detail_needed(item, repeated) if not _slot_value(item, s)]
        if needed:
            title = str(item.get("title") or "").strip()
            if needed[0] == "title":
                question = "kegiatannya apa nih? sebutkan judulnya ya"
            else:
                question = (
                    f"bagian *{strip_markdown_for_telegram(title)}* — "
                    f"{SLOT_LABELS.get(needed[0], needed[0])} berapa nih?"
                )
            await update.message.reply_text(question, parse_mode="Markdown")
            return
        plan["index"] += 1

    dates = []
    if repeated:
        from services.date_range import expand_dates

        dates = expand_dates(
            str(plan["repeat"].get("start_date")), int(plan["repeat"].get("days"))
        )
    else:
        dates = sorted({str(item.get("date")) for item in items if item.get("date")})

    normalized, errors = validate_plan_items(items, dates)
    if errors:
        plan["items"] = normalized
        context.user_data[KEY_PLAN] = plan
        await update.message.reply_text(
            "Ada detail tanggal atau jam yang belum valid di draf ini. "
            "Coba kirim koreksinya, atau ketik 'batal' ya."
        )
        return
    plan["items"] = normalized

    preview = build_plan_preview(plan)
    if repeated:
        preview = build_repeat_preview(items, dates) + "\n\n" + preview
    if not plan.get("save_schedule"):
        context.user_data[KEY_PLAN] = plan
        await update.message.reply_text(preview, parse_mode="Markdown")
        return

    plan["token"] = secrets.token_urlsafe(6)[:8]
    context.user_data[KEY_PLAN] = plan
    await update.message.reply_text(
        preview,
        parse_mode="Markdown",
        reply_markup=build_plan_keyboard(
            plan["token"], int(plan.get("revision") or 1)
        ),
    )


async def handle_plan_answer(update, context, user_id: int, text: str) -> bool:
    """Absorb a free-text answer into the active plan. Returns True if handled."""
    plan = context.user_data.get(KEY_PLAN)
    if not plan:
        return False

    if time.time() - plan.get("started_at", 0) > PLAN_TTL_SECONDS:
        context.user_data.pop(KEY_PLAN, None)
        await update.message.reply_text("draft rencananya sudah kadaluarsa. mau kita mulai lagi?")
        return True

    items = plan.get("items") or []
    if plan["index"] >= len(items):
        await update.message.reply_text(
            "rencananya sudah lengkap. tinggal konfirmasi tombol di atas ya~"
        )
        return True

    item = items[plan["index"]]
    needed = [
        s for s in detail_needed(item, bool(plan.get("repeat")))
        if not _slot_value(item, s)
    ]
    if not needed:
        await _advance(update, context, user_id, plan)
        return True

    slot = needed[0]
    if slot == "title":
        value = text.strip()[:120]
    else:
        value = _extract_slot(text, slot, await _today_for(user_id))
        if slot == "time" and value:
            from services.date_range import extract_weekdays

            weekdays = extract_weekdays(text)
            if weekdays:
                item["weekdays"] = weekdays
    if not value:
        await update.message.reply_text(
            f"aku belum nangkep {SLOT_LABELS.get(slot, slot)}-nya 😅 "
            f"coba sebutkan dengan jelas (misal 'jam 7 pagi' atau 'besok')"
        )
        return True

    item[slot] = value
    context.user_data[KEY_PLAN] = plan
    await _advance(update, context, user_id, plan)
    return True


async def handle_plan_revision(
    update, context, user_id: int, text: str, ai_service
) -> bool:
    """Revise a complete active draft; unrelated messages fall through."""
    plan = context.user_data.get(KEY_PLAN)
    if not plan or not ai_service or not hasattr(ai_service, "revise_plan"):
        return False
    if time.time() - plan.get("started_at", 0) > PLAN_TTL_SECONDS:
        context.user_data.pop(KEY_PLAN, None)
        await update.message.reply_text("draf rencananya sudah kadaluarsa. mau kita mulai lagi?")
        return True

    result = await ai_service.revise_plan(text, plan)
    if result.get("status") == "updated" and isinstance(result.get("plan"), dict):
        from services.date_range import detect_repeat

        range_spec = detect_repeat(text)
        if range_spec and not range_spec.get("ambiguity"):
            today = await _today_for(user_id)
            from bot.handlers.message_handler import _extract_date

            start_date = _extract_date(str(range_spec.get("start_text") or "besok"), today)
            if start_date:
                result["plan"]["repeat"] = {
                    "days": int(range_spec["days"]),
                    "start_date": start_date,
                }
    status = result.get("status")
    if status == "unrelated":
        return False
    if status != "updated" or not isinstance(result.get("plan"), dict):
        question = str(result.get("question") or "").strip()
        await update.message.reply_text(
            question or "Bagian mana dari rencananya yang mau kamu ubah?"
        )
        return True

    revised = result["plan"]
    revised["user_id"] = user_id
    revised["token"] = (
        secrets.token_urlsafe(6)[:8] if revised.get("save_schedule") else ""
    )
    context.user_data[KEY_PLAN] = revised

    dates: list[str] = []
    repeated = revised.get("repeat")
    if repeated and repeated.get("start_date") and repeated.get("days"):
        from services.date_range import expand_dates

        dates = expand_dates(
            str(repeated["start_date"]), int(repeated["days"])
        )
    else:
        dates = sorted({
            str(item.get("date"))
            for item in revised.get("items") or []
            if item.get("date")
        })

    preview = build_plan_preview(revised)
    if repeated:
        preview = (
            build_repeat_preview(revised.get("items") or [], dates)
            + "\n\n"
            + preview
        )
    await update.message.reply_text(
        preview,
        parse_mode="Markdown",
        reply_markup=(
            build_plan_keyboard(revised["token"], revised["revision"])
            if revised.get("save_schedule")
            else None
        ),
    )
    return True


def _extract_slot(text: str, slot: str, today: date) -> str:
    from bot.handlers.message_handler import _extract_date, _extract_time

    found = _extract_time(text) if slot == "time" else _extract_date(text, today)
    return found or ""


async def _today_for(user_id: int) -> date:
    from services.nutrition_service import user_today

    return await user_today(user_id)


async def handle_plan_callback(update, context) -> None:
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    parts = (query.data or "").split(":")
    if len(parts) != 4:
        await query.edit_message_text("konfirmasinya sudah kadaluarsa. mau kita buat lagi?")
        return

    _, token, revision_text, decision = parts
    try:
        revision = int(revision_text)
    except ValueError:
        await query.edit_message_text("konfirmasinya sudah kadaluarsa. mau kita buat lagi?")
        return
    plan = context.user_data.get(KEY_PLAN)
    user_id = update.effective_user.id if update.effective_user else None
    if (
        not plan
        or plan.get("token") != token
        or int(plan.get("revision") or 1) != revision
        or (plan.get("user_id") is not None and plan.get("user_id") != user_id)
    ):
        await query.edit_message_text("konfirmasinya sudah kadaluarsa. mau kita buat lagi?")
        return

    if not plan.get("save_schedule"):
        await query.edit_message_text(
            "Ini rencana tertulis saja ya—tidak ada jadwal yang disimpan."
        )
        return

    if decision != "yes":
        context.user_data.pop(KEY_PLAN, None)
        await query.edit_message_text("oke, jadwalnya kubatalkan ya")
        return

    repeated = plan.get("repeat")
    dates: list[str] = []
    if repeated:
        from services.date_range import expand_dates

        try:
            days = int(repeated.get("days") or 0)
            start_date = str(repeated.get("start_date") or "")
            if not 2 <= days <= 30:
                raise ValueError("invalid repeat duration")
            dates = expand_dates(start_date, days)
        except (TypeError, ValueError):
            await query.edit_message_text(
                "Rentang tanggalnya belum valid. Kirim koreksi dulu ya—belum ada yang disimpan."
            )
            return
    else:
        dates = sorted({
            str(item.get("date"))
            for item in plan.get("items") or []
            if item.get("date")
        })

    items, errors = validate_plan_items(plan.get("items") or [], dates)
    missing_details = [
        (str(item.get("title") or "rencana"), detail_needed(item, bool(repeated)))
        for item in items
        if any(
            not _slot_value(item, slot)
            for slot in detail_needed(item, bool(repeated))
        )
    ]
    if errors or missing_details:
        await query.edit_message_text(
            "Ada detail tanggal atau jam yang belum valid. Kirim koreksinya dulu ya—belum ada yang disimpan."
        )
        return

    # Consume the one-shot approval before the first external write, so a
    # duplicate callback cannot replay a partially completed plan.
    context.user_data.pop(KEY_PLAN, None)
    activities = 0
    meals = 0
    saved_ids: list[int] = []
    saved_items: list[str] = []
    failed_items: list[str] = []

    for item in items:
        kind = str(item.get("kind") or "").lower()
        title = str(item.get("title") or "").strip()
        if kind == "meal":
            from services.user_service import set_meal_schedule

            meal_type = _meal_type_from_time(str(item.get("time") or ""))
            try:
                await set_meal_schedule(
                    user_id, meal_type, str(item["time"]), True,
                )
                meals += 1
                saved_items.append(f"{title} (jam {item['time']})")
            except Exception:
                logger.exception("Failed to persist planned meal %r for user %s", title, user_id)
                failed_items.append(title)
        elif kind == "activity":
            from services.activity_service import add_activity
            from services.date_range import filter_dates_by_weekdays

            item_dates = (
                filter_dates_by_weekdays(dates, list(item.get("weekdays") or []))
                if repeated else [str(item.get("date") or "")]
            )
            for day in item_dates:
                if not day:
                    continue
                try:
                    when = f"{day}T{item['time']}:00"
                    activity_id = await add_activity(
                        user_id, title, when,
                        description=str(item.get("notes") or ""),
                    )
                    saved_ids.append(activity_id)
                    activities += 1
                    saved_items.append(f"{title} ({day})")
                except Exception:
                    logger.exception(
                        "Failed to persist planned activity %r on %s for user %s",
                        title, day, user_id,
                    )
                    failed_items.append(f"{title} ({day})")

    if failed_items:
        success_text = ", ".join(dict.fromkeys(saved_items)) or "belum ada"
        failure_text = ", ".join(dict.fromkeys(failed_items))
        result_text = (
            f"⚠️ Hasilnya sebagian ya. Berhasil disimpan: {success_text} "
            f"({activities} kegiatan dan {meals} jadwal makan). "
            f"Gagal disimpan: {failure_text}. Cek lagi ya sebelum kita coba ulang."
        )
    else:
        result_text = (
            f"✅ *tersimpan di database:* {activities} kegiatan dan "
            f"{meals} jadwal makan. Tinggal ketuk ubah kalau mau diedit 🌸"
        )

    await query.edit_message_text(
        plan_summary_text(plan) + "\n\n" + result_text,
        parse_mode="Markdown",
        reply_markup=build_edit_keyboard(saved_ids),
    )


def _meal_type_from_time(value: str) -> str:
    try:
        hour = int(str(value).split(":")[0])
    except (ValueError, IndexError):
        hour = 7
    if 3 <= hour < 10:
        return "breakfast"
    if 10 <= hour < 15:
        return "lunch"
    if 15 <= hour < 18:
        return "snack"
    return "dinner"


def build_edit_keyboard(activity_ids: list[int]) -> InlineKeyboardMarkup | None:
    if not activity_ids:
        return None
    rows = []
    for activity_id in activity_ids[:10]:
        rows.append([
            InlineKeyboardButton(
                "✏️ ubah", callback_data=f"editact:{activity_id}"
            ),
            InlineKeyboardButton(
                "🗑️ hapus", callback_data=f"del_activity:{activity_id}"
            ),
        ])
    return InlineKeyboardMarkup(rows)


async def handle_edit_callback(update, context) -> None:
    """Start an edit flow for one saved activity."""
    query = update.callback_query
    if query is None:
        return
    await query.answer()
    try:
        activity_id = int((query.data or "").split(":", 1)[1])
    except (ValueError, IndexError):
        await query.edit_message_text("id-nya aneh, coba lagi ya")
        return

    context.user_data[KEY_EDIT] = {
        "activity_id": activity_id,
        "started_at": time.time(),
    }
    await query.edit_message_text(
        "mau ubah jam atau tanggalnya? ketik misalnya 'jam 8 pagi' "
        "atau 'besok jam 8'. ketik 'batal' kalau nggak jadi."
    )


def build_plan_handlers():
    return [
        CallbackQueryHandler(handle_plan_callback, pattern=r"^plan:"),
        CallbackQueryHandler(handle_edit_callback, pattern=r"^editact:"),
    ]
