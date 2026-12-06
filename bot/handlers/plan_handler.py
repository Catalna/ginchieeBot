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

logger = logging.getLogger(__name__)

KEY_PLAN = "ginchiee_plan"
PLAN_TTL_SECONDS = 15 * 60

SLOT_LABELS = {"date": "tanggal", "time": "jam"}
KIND_LABELS = {"meal": "jadwal makan", "activity": "kegiatan", "note": "catatan rencana"}


def detail_needed(item: dict) -> list[str]:
    """Which slots must be collected before this item can be saved."""
    kind = str((item or {}).get("kind") or "activity").lower()
    if kind == "meal":
        return ["time"]
    if kind == "note":
        return []
    return ["date", "time"]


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
                detail.append(str(item["date"]))
            if item.get("time"):
                detail.append(str(item["time"]))
            suffix = f" ({', '.join(detail)})" if detail else ""
            lines.append(f"{index}. {strip_markdown_for_telegram(str(item.get('title', '')))} — {label}{suffix}")
    return "\n".join(lines)


def build_plan_preview(plan: dict) -> str:
    """Confirmation prompt shown after every detail has been collected."""
    return (
        plan_summary_text(plan)
        + "\n\nini rencana tertulisnya. mau aku SIMPAN juga jadwal/jamnya "
        + "biar aku ingatkan? konfirmasi dulu ya~"
    )


def build_plan_keyboard(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ iya, simpan jadwalnya", callback_data=f"plan:{token}:yes"),
        InlineKeyboardButton("❌ cukup di chat saja", callback_data=f"plan:{token}:no"),
    ]])


# ── Flow ───────────────────────────────────────────────────────────────────────

async def start_plan(update, context, user_id: int, intent, ai_service=None) -> None:
    """Stage a new plan and ask for the first missing detail."""
    items = list(intent.slots.get("items") or [])
    plan = {
        "plan_text": str(intent.slots.get("plan_text") or ""),
        "items": items,
        "index": 0,
        "started_at": time.time(),
        "token": "",
    }
    context.user_data[KEY_PLAN] = plan

    titles = ", ".join(str(i.get("title", "")) for i in items)
    echo = (
        f"oke, aku tangkep kamu mau {len(items)} bagian: {titles}.\n"
        "aku susun dulu rencana mingguannya, lalu kita isi detailnya satu per satu ya ✨"
    )
    await update.message.reply_text(echo)
    await _advance(update, context, user_id, plan)


async def _advance(update, context, user_id: int, plan: dict) -> None:
    """Ask for the next missing slot, or present the confirmation preview."""
    items = plan["items"]
    while plan["index"] < len(items):
        item = items[plan["index"]]
        needed = [s for s in detail_needed(item) if not _slot_value(item, s)]
        if needed:
            await update.message.reply_text(
                f"bagian *{strip_markdown_for_telegram(str(item.get('title', '')))}* — "
                f"{SLOT_LABELS.get(needed[0], needed[0])} berapa nih?",
                parse_mode="Markdown",
            )
            return
        plan["index"] += 1

    plan["token"] = secrets.token_urlsafe(6)[:8]
    context.user_data[KEY_PLAN] = plan
    await update.message.reply_text(
        build_plan_preview(plan),
        parse_mode="Markdown",
        reply_markup=build_plan_keyboard(plan["token"]),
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
    needed = [s for s in detail_needed(item) if not _slot_value(item, s)]
    if not needed:
        await _advance(update, context, user_id, plan)
        return True

    slot = needed[0]
    value = _extract_slot(text, slot, await _today_for(user_id))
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
    if len(parts) != 3:
        await query.edit_message_text("tombolnya agak aneh, coba lagi ya")
        return

    _, token, decision = parts
    plan = context.user_data.get(KEY_PLAN)
    if not plan or plan.get("token") != token:
        await query.edit_message_text("konfirmasinya sudah kadaluarsa. mau kita buat lagi?")
        return

    context.user_data.pop(KEY_PLAN, None)
    if decision != "yes":
        await query.edit_message_text(
            plan_summary_text(plan) + "\n\n_oke, aku simpan sebagai rencana chat saja ya_",
            parse_mode="Markdown",
        )
        return

    activities = 0
    meals = 0
    for item in plan.get("items") or []:
        kind = str(item.get("kind") or "activity").lower()
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        if kind == "meal":
            from services.user_service import set_meal_schedule

            meal_type = _meal_type_from_time(str(item.get("time") or ""))
            await set_meal_schedule(
                update.effective_user.id, meal_type,
                str(item.get("time") or "07:00"), True,
            )
            meals += 1
        elif kind == "activity":
            from services.activity_service import add_activity

            when = f"{item.get('date')}T{item.get('time')}:00"
            await add_activity(
                update.effective_user.id, title, when,
                description=str(item.get("notes") or ""),
            )
            activities += 1

    await query.edit_message_text(
        plan_summary_text(plan)
        + f"\n\n✅ *tersimpan:* {activities} kegiatan dan {meals} jadwal makan. "
        + "Rencana tertulisnya tetap bisa kamu baca di atas ya 🌸",
        parse_mode="Markdown",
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


def build_plan_handlers():
    return [CallbackQueryHandler(handle_plan_callback, pattern=r"^plan:")]
