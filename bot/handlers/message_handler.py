"""
bot/handlers/message_handler.py
Free-form chat, driven by the intent router.

Flow per message:
    1. If a pending draft (e.g. an activity missing its date) exists, merge the
       message into it before routing.
    2. Route the message to exactly one intent.
    3. Execute directly (LOG_FOOD, VIEW_AGENDA, CHAT) or stage a confirmation
       for anything that changes data (corrections, deletes, renames, activities).

Confirmation state lives in `context.user_data`, keyed by an opaque token with a
TTL, so a stale inline button can never re-trigger an old action and a container
restart simply invalidates whatever was pending.
"""

import asyncio
import inspect
import logging
import re
import secrets
import time
from datetime import date, timedelta

import pytz

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, MessageHandler, filters

from services.activity_service import (
    _tz_for,
    add_activity,
    delete_activity,
    find_activity_by_reference,
    get_activity_by_id,
    format_activity_datetime,
    format_activity_for_user,
    get_all_user_activities,
    get_today_activities,
    get_upcoming_activities,
    mark_activity_done,
    unmark_activity_done,
    update_activity,
)
from services.intent_service import (
    ACTION_ADD_ACTIVITY,
    ACTION_CHANGE_NAME,
    ACTION_CHAT,
    ACTION_CORRECT_FOOD,
    ACTION_DELETE_ACTIVITY,
    ACTION_DELETE_FOOD,
    ACTION_LOG_FOOD,
    ACTION_MARK_DONE,
    ACTION_PLAN_WEEK,
    ACTION_SET_PREFERENCE,
    ACTION_UPDATE_ACTIVITY,
    ACTION_VIEW_AGENDA,
    Intent,
    route_message,
)
from services.nutrition_service import (
    delete_food_log_by_name,
    delete_last_food_log,
    delete_todays_food_logs,
    get_daily_consumed,
    get_daily_progress,
    get_nutrition_history,
    get_recent_food_logs,
    get_today_food_logs,
    log_food_items,
    replace_food_log,
    user_today,
)
from services.date_range import (
    apply_week_clarification,
    detect_repeat,
    resolve_week_clarification,
)
from services.target_service import get_active_target
from services.personality import strip_markdown_for_telegram
from services.preference_service import get_preferences, set_preference
from bot.handlers.plan_handler import (
    KEY_EDIT,
    KEY_PLAN,
    handle_plan_answer,
    handle_plan_revision,
    start_plan,
)
from services.user_service import (
    get_diet_profile,
    get_meal_schedules,
    get_recent_conversations,
    get_user,
    save_conversation,
    update_user_name,
    user_exists,
)

logger = logging.getLogger(__name__)

#: How long a staged confirmation stays valid.
CONFIRM_TTL_MINUTES = 10

#: context.user_data keys.
KEY_PENDING = "ginchiee_pending_confirm"
KEY_DRAFT = "ginchiee_slots_draft"
KEY_RANGE_CLARIFICATION = "ginchiee_range_clarification"
KEY_AGENT_LEDGER = "ginchiee_agent_ledger"
KEY_AGENT_STATE = "ginchiee_agent_state"
KEY_FOOD_CORRECT = "ginchiee_food_correct"

_SAVED_CLAIM_RE = re.compile(
    r"(aku|saya)\s+(simpan|menyimpan|tersimpan|sudah\s+simpan)"
    r"|tersimpan\s+sekarang|sudah\s+kusimpan|berhasil\s+disimpan"
    r"|\b(berhasil|sudah|telah)\b.{0,40}\b(disimpan|dicatat|tercatat|"
    r"dihapus|diubah|dibuat|diatur|menghapus|menyimpan|mencatat|mengubah|atur)\b"
    r"|\b(aku|saya)\s+(sudah\s+)?(menghapus|mengubah|mencatat|membuat|mengatur)\b",
    re.IGNORECASE,
)


def _claims_saved(text: str) -> bool:
    return bool(_SAVED_CLAIM_RE.search(str(text or "")))


def _record_confirmed_plan(state: dict, result: dict) -> None:
    failed_tools = {
        str(item).split(":", 1)[0] for item in result.get("failed") or []
    }
    for action in result.get("actions") or []:
        tool = action.get("tool")
        if tool not in {"plan.create", "plan.revise"} or tool in failed_tools:
            continue
        args = action.get("args") or {}
        state["draft"] = {
            "kind": "plan",
            "plan_text": str(args.get("plan_text") or ""),
            "items": args.get("items") or [],
            "save_schedule": bool(args.get("save_schedule")),
            "updated_at": time.time(),
        }

#: Questions used to collect missing activity slots.
SLOT_QUESTIONS = {
    "title": "judulnya apa nih?",
    "date": "hari apa tanggal berapa?",
    "time": "jam berapa?",
    "name": "nama panggilan baru kamu apa nih?",
}

#: Slots an activity needs, in the order they should be asked for.
_ACTIVITY_SLOT_ORDER = ("title", "date", "time")

#: Kept for backwards compatibility with older call sites.
_REQUIRED_ACTIVITY_SLOTS = _ACTIVITY_SLOT_ORDER

#: Required slots per action, used when completing a draft.
_REQUIRED_SLOTS_FOR = {
    ACTION_ADD_ACTIVITY: _ACTIVITY_SLOT_ORDER,
    ACTION_CHANGE_NAME: ("name",),
}

#: A draft older than this is abandoned rather than kept alive forever.
DRAFT_TTL_SECONDS = 15 * 60


# ── Formatting helpers ────────────────────────────────────────────────────────

def _md(value) -> str:
    """Escape user-controlled text for legacy Markdown messages."""
    return strip_markdown_for_telegram(str(value))


def _fmt_activity(activity: dict) -> str:
    return f"{activity.get('title')} ({format_activity_datetime(activity.get('activity_dt'))})"


# ── Entry point ───────────────────────────────────────────────────────────────

_NAME_CHANGE_RE = re.compile(
    r"\b(ganti|ubah|tukar|gantiin)\b.*\b(nama|panggil|panggilan|panggilanku)\b"
    r"|\bpanggil(anku)?\s+aku\b"
    r"|\bnama(ku)?\s+(sekarang|jadi|udah)\b"
    r"|\b(ganti|ubah)\s+panggilan",
    re.IGNORECASE,
)


def _is_name_change_request(text: str) -> bool:
    """True when the user is explicitly asking to change their nickname.

    Used to break out of a stale draft: 'Panggil aku Ary' must never be treated
    as the answer to an old 'jam berapa?' question.
    """
    return bool(_NAME_CHANGE_RE.search(str(text or "")))


def ranged_plan_from(text: str, intent: Intent, repeat: dict | None):
    """Promote a vague range request into a plan the user can confirm.

    The router may answer CHAT for "selama seminggu besok" because there is no
    explicit verb. The local range signal must still win, otherwise the whole
    request silently becomes small talk.
    """
    if (
        not repeat
        or repeat.get("ambiguity")
        or intent.action not in (ACTION_CHAT, ACTION_ADD_ACTIVITY)
    ):
        return None

    from services.intent_service import ACTION_PLAN_WEEK

    days = int(repeat.get("days") or 7)
    title = str(intent.slots.get("title") or "").strip()
    return Intent(
        action=ACTION_PLAN_WEEK,
        slots={
            "plan_text": (
                f"{title} — setiap hari selama {days} hari" if title
                else f"Setiap hari selama {days} hari"
            ),
            "items": [{
                "title": title,
                "kind": "activity",
                "date": str(intent.slots.get("date") or ""),
                "time": str(intent.slots.get("time") or ""),
                "notes": str(intent.slots.get("description") or ""),
            }],
            "repeat": repeat,
        },
    )


async def handle_edit_answer(update, context, user_id: int, text: str) -> bool:
    """Apply a text answer to the activity being edited."""
    from bot.handlers.plan_handler import build_edit_keyboard

    state = context.user_data.get(KEY_EDIT)
    if not state:
        return False

    if time.time() - state.get("started_at", 0) > DRAFT_TTL_SECONDS:
        context.user_data.pop(KEY_EDIT, None)
        await update.message.reply_text("waktunya habis, coba ketuk ubah lagi ya")
        return True

    if text.strip().lower() in ("batal", "cancel", "ga jadi", "gak jadi"):
        context.user_data.pop(KEY_EDIT, None)
        await update.message.reply_text("oke, nggak aku ubah")
        return True

    today = await user_today(user_id)
    new_time = _extract_time(text)
    new_date = _extract_date(text, today)
    if not new_time and not new_date:
        await update.message.reply_text(
            "aku belum nangkep jam/tanggalnya. coba 'jam 8 pagi' atau 'besok jam 8' ya"
        )
        return True

    activity_id = state["activity_id"]
    existing = await get_activity_by_id(activity_id, user_id)
    if not existing:
        context.user_data.pop(KEY_EDIT, None)
        await update.message.reply_text("kegiatannya nggak ketemu, mungkin sudah dihapus")
        return True

    local = existing["activity_dt"].astimezone(pytz.timezone(await _tz_for(user_id)))
    date_part = new_date or local.date().isoformat()
    time_part = new_time or local.strftime("%H:%M")
    updated = await update_activity(
        activity_id, user_id, activity_dt=f"{date_part}T{time_part}:00"
    )
    context.user_data.pop(KEY_EDIT, None)
    if not updated:
        await update.message.reply_text("gagal mengubahnya, coba lagi ya")
        return True

    await update.message.reply_text(
        f"✅ oke, sudah aku ubah jadi "
        f"{await format_activity_for_user(updated['activity_dt'], user_id)}",
        parse_mode="Markdown",
        reply_markup=build_edit_keyboard([activity_id]),
    )
    return True


async def _try_agent_turn(update, context, user_id: int, text: str, ai_service) -> bool:
    """Handle a free-text turn without falling through to legacy writes."""
    if not hasattr(ai_service, "agent_decide"):
        return False
    try:
        from services.agent.service import AgentService
        from services.agent.confirmation import classify_confirmation
        from services.agent.state import ensure_agent_state

        agent = AgentService(ai_service)
        state = ensure_agent_state(context.user_data)
        ledger = state["ledger"]
        agent.ledger = ledger
        if ledger is not None:
            confirmation = classify_confirmation(text)
            if (
                confirmation
                and state["phase"] == "PROPOSED"
                and user_id in ledger.entries
            ):
                if confirmation == "no":
                    entry = ledger.entries.get(user_id) or {}
                    cancelled = ledger.consume(
                        user_id,
                        str(entry.get("token") or ""),
                        int(entry.get("revision") or 0),
                        "no",
                    )
                    reply = (
                        "oke, nggak aku lakukan ya"
                        if cancelled
                        else "konfirmasi ini sudah kedaluwarsa. Ajukan lagi ya."
                    )
                else:
                    result = await ledger.execute_latest(user_id, "yes")
                    if not result["executed"]:
                        reply = "konfirmasi ini sudah kedaluwarsa atau bukan proposal terbaru. Ajukan lagi ya."
                    else:
                        parts = []
                        if result["ok"]:
                            parts.append("✅ berhasil: " + "; ".join(result["ok"]))
                        if result["failed"]:
                            parts.append("⚠️ gagal: " + ", ".join(result["failed"]))
                        reply = "\n".join(parts) or "oke, selesai~"
                        _record_confirmed_plan(state, result)
                await update.message.reply_text(reply)
                await _remember(user_id, text, reply)
                state.update(phase="IDLE", proposal=None, clarification=None, draft=None)
                return True
        state_context = (
            {
                key: state.get(key)
                for key in ("phase", "draft", "clarification", "started_at")
            }
            if state["phase"] == "CLARIFYING" or state.get("draft") else None
        )
        result = await agent.turn(
            user_id, text, conversation_state=state_context
        )
        state["ledger"] = agent.ledger
        previous_phase = state["phase"]
        kind = result.get("kind")
        reply = result.get("response") or "oke~"
        markup = None
        if kind == "proposal":
            token = str(result.get("token") or "")
            revision = int(result.get("revision") or 1)
            reply = str(result.get("preview") or reply)
            markup = InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    "✅ konfirmasi", callback_data=f"agent:{token}:{revision}:yes"
                ),
                InlineKeyboardButton(
                    "❌ batal", callback_data=f"agent:{token}:{revision}:no"
                ),
            ]])
        elif kind == "clarification":
            reply = str((result.get("clarification") or {}).get("question") or reply)
        food_ids = result.get("food_action_keyboard")
        if kind != "proposal" and food_ids:
            buttons = []
            for log_id in list(food_ids)[:3]:
                buttons.append([
                    InlineKeyboardButton(
                        "✏️ koreksi", callback_data=f"foodcorrect:{log_id}"),
                    InlineKeyboardButton(
                        "🗑️ hapus", callback_data=f"fooddel:{log_id}"),
                ])
            markup = InlineKeyboardMarkup(buttons)
        state["phase"] = (
            "PROPOSED" if kind == "proposal"
            else "CLARIFYING" if kind == "clarification"
            else "IDLE"
        )
        state["proposal"] = (
            {
                key: result.get(key)
                for key in ("token", "revision", "preview")
            }
            if kind == "proposal" else None
        )
        state["clarification"] = (
            result.get("clarification") if kind == "clarification" else None
        )
        new_draft = result.get("draft")
        if isinstance(new_draft, dict) and new_draft.get("kind") == "agenda":
            state["draft"] = new_draft
        elif kind == "clarification":
            if previous_phase != "CLARIFYING":
                state["started_at"] = time.time()
            state["draft"] = new_draft or state.get("draft") or {
                "original_request": text
            }
        else:
            state["draft"] = None
        model_response = str(result.get("response") or "")
        # A verified immediate write (food.log already cross-checked in the DB)
        # is allowed to say "tercatat"; the guard only protects unexecuted work.
        verified_write = bool(result.get("food_action_keyboard"))
        if (
            (result.get("claims_saved") or _claims_saved(model_response))
            and kind != "proposal"
            and not verified_write
        ):
            reply = "Aku belum menyimpan apa pun ya—tunggu konfirmasi dulu 🌸"
        await update.message.reply_text(reply, reply_markup=markup)
        await _remember(user_id, text, reply)
        return True
    except Exception:
        logger.exception("Agent turn failed")
        await update.message.reply_text(
            "Maaf, aku lagi gagal memproses pesan ini. Belum ada perubahan data yang dibuat; coba lagi ya."
        )
        return True


async def handle_food_delete(update, context) -> None:
    """Remove a food log that was just saved (undo after immediate logging)."""
    query = update.callback_query
    if query is None:
        return
    await query.answer()
    parts = (query.data or "").split(":")
    if len(parts) != 2 or not parts[1].isdigit():
        await query.edit_message_text("catatan ini sudah tidak tersedia ya")
        return
    user_id = update.effective_user.id if update.effective_user else None
    if user_id is None:
        return
    from services.nutrition_service import delete_food_log

    row = await delete_food_log(user_id, int(parts[1]))
    if row:
        await query.edit_message_text(
            f"🗑️ catatan {row.get('food_name') or 'makanan'} dihapus")
    else:
        await query.edit_message_text("catatan tidak ditemukan—mungkin sudah dihapus")
    await _remember(user_id, "[hapus catatan makanan]", "dihapus")


async def handle_food_correct(update, context) -> None:
    """Ask for corrected food text; the next message replaces the saved row."""
    query = update.callback_query
    if query is None:
        return
    await query.answer()
    parts = (query.data or "").split(":")
    if len(parts) != 2 or not parts[1].isdigit():
        await query.edit_message_text("catatan ini sudah tidak tersedia ya")
        return
    context.user_data[KEY_FOOD_CORRECT] = {
        "id": int(parts[1]), "started_at": time.time(),
    }
    await query.edit_message_text(
        "Ketik makanan yang benar ya~ (contoh: nasi 100g, ayam 150g)")


async def handle_agent_confirm(update, context) -> None:
    """Confirm or cancel the latest agent proposal."""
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
    user_id = update.effective_user.id if update.effective_user else None
    if user_id is None:
        return
    if decision not in {"yes", "no"}:
        await query.edit_message_text("konfirmasinya sudah kadaluarsa. mau kita buat lagi?")
        return

    from services.agent.state import ensure_agent_state

    state = ensure_agent_state(context.user_data)
    ledger = state["ledger"]
    if decision != "yes":
        cancelled = ledger.consume(user_id, token, revision, "no")
        if cancelled:
            state.update(phase="IDLE", proposal=None, clarification=None, draft=None)
            await query.edit_message_text("oke, nggak aku lakukan ya")
        else:
            await query.edit_message_text("konfirmasinya sudah kadaluarsa. mau kita buat lagi?")
        return
    result = await ledger.execute(user_id, token, revision, "yes")
    if not result["executed"]:
        await query.edit_message_text("konfirmasinya sudah kadaluarsa. mau kita buat lagi?")
        return
    state.update(phase="IDLE", proposal=None, clarification=None, draft=None)
    _record_confirmed_plan(state, result)
    lines = []
    if result["ok"]:
        lines.append("✅ berhasil: " + ", ".join(result["ok"]))
    if result["failed"]:
        lines.append("⚠️ gagal: " + ", ".join(result["failed"]))
    await query.edit_message_text("\n".join(lines) or "oke, selesai~")
    await _remember(user_id, "[konfirmasi agent]", "\n".join(lines))


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.message:
        return

    user_id = update.effective_user.id
    text = (update.message.text or "").strip()

    logger.info("Incoming message from user %s: %r", user_id, text)

    if not text:
        return

    if not await user_exists(user_id):
        await update.message.reply_text(
            "halo! kayaknya kita belum kenalan nih~\n"
            "ketik /start untuk mulai ya"
        )
        return

    ai_service = context.bot_data.get("ai_service")
    if ai_service is None:
        logger.error("ai_service missing from bot_data")
        await update.message.reply_text("aku lagi error internal nih, coba lagi sebentar ya")
        return

    pending_food = context.user_data.get(KEY_FOOD_CORRECT)
    if pending_food and time.time() - float(pending_food.get("started_at", 0)) <= DRAFT_TTL_SECONDS:
        from nutrition.parser import parse_food_from_llm
        from services.nutrition_service import replace_food_log

        try:
            items = await parse_food_from_llm(text, ai_service)
            if not items:
                reply = "hmm, aku nggak nemu makanannya. coba sebut lagi ya"
            else:
                replaced = await replace_food_log(
                    user_id, int(pending_food["id"]), items)
                rows = (
                    replaced.get("items")
                    if isinstance(replaced, dict) else None
                ) or []
                if not rows:
                    reply = (
                        "⚠️ catatan itu sudah tidak ada—coba tekan ✏️ koreksi "
                        "dari pesan sebelumnya ya")
                else:
                    detail = "; ".join(
                        f"{row.get('food_name')} "
                        f"({float(row.get('amount_g') or 0):.0f}g) — "
                        f"{float(row.get('calories') or 0):.0f} kcal"
                        for row in rows
                    )
                    reply = "✅ oke, catatannya aku koreksi ya"
                    if detail:
                        reply += f"\n{detail}"
        except Exception:
            logger.exception("Food correction failed")
            reply = "⚠️ gagal mengoreksi catatan itu—coba tekan koreksi lagi ya"
        context.user_data.pop(KEY_FOOD_CORRECT, None)
        await update.message.reply_text(reply)
        await _remember(user_id, text, reply)
        return
    context.user_data.pop(KEY_FOOD_CORRECT, None)

    try:
        await context.bot.send_chat_action(
            chat_id=update.effective_chat.id, action="typing"
        )
    except Exception as exc:
        logger.debug("Failed to send typing action: %s", exc)

    # All ordinary text belongs to the agent. Legacy drafts/router remain only
    # for compatibility with command-specific helpers and are never fallbacks.
    if await _try_agent_turn(update, context, user_id, text, ai_service):
        return
    await update.message.reply_text(
        "Aku lagi belum bisa menjalankan agent dengan aman. Belum ada perubahan data yang dibuat."
    )
    return

    # An explicit nickname request always wins over any stale draft. It must
    # never be swallowed as the answer to an old "jam berapa?" question.
    name_change = _is_name_change_request(text)

    pending_range = context.user_data.get(KEY_RANGE_CLARIFICATION)
    if pending_range and (
        name_change
        or time.time() - pending_range.get("started_at", 0) > DRAFT_TTL_SECONDS
    ):
        context.user_data.pop(KEY_RANGE_CLARIFICATION, None)
        pending_range = None
    if pending_range:
        if text.lower() in ("batal", "cancel", "ga jadi", "gak jadi"):
            context.user_data.pop(KEY_RANGE_CLARIFICATION, None)
            await update.message.reply_text("oke, permintaan rencananya aku batalkan ya")
            return
        repeat_choice = resolve_week_clarification(text, await user_today(user_id))
        context.user_data.pop(KEY_RANGE_CLARIFICATION, None)
        if repeat_choice:
            text = apply_week_clarification(
                str(pending_range.get("original_request") or ""), repeat_choice
            )
        # Unclear or unrelated replies continue through normal intent routing.

    if KEY_EDIT in context.user_data:
        if name_change or (
            time.time() - context.user_data[KEY_EDIT].get("started_at", 0)
            > DRAFT_TTL_SECONDS
        ):
            context.user_data.pop(KEY_EDIT, None)
        elif await handle_edit_answer(update, context, user_id, text):
            return

    # Drop a plan that has been sitting idle for hours. Telegram keeps the old
    # inline buttons on screen, but they are already expired; leaving the state
    # alive made a greeting 7 hours later get parsed as a schedule answer.
    if KEY_PLAN in context.user_data and (
        name_change
        or time.time() - context.user_data[KEY_PLAN].get("started_at", 0)
        > DRAFT_TTL_SECONDS
    ):
        context.user_data.pop(KEY_PLAN, None)

    # A plan in progress owns the next text answer. It is checked BEFORE the
    # older single-activity draft so slot filling cannot leak between flows.
    if KEY_PLAN in context.user_data:
        if text.strip().lower() in ("batal", "cancel", "ga jadi", "gak jadi"):
            context.user_data.pop(KEY_PLAN, None)
            await update.message.reply_text("oke, rencananya aku batalkan ya")
            return
        active_plan = context.user_data[KEY_PLAN]
        if int(active_plan.get("index", 0)) >= len(active_plan.get("items") or []):
            if await handle_plan_revision(
                update, context, user_id, text, ai_service
            ):
                return
        elif await handle_plan_answer(update, context, user_id, text):
            return

    if context.user_data.get(KEY_PLAN):
        pass
    elif await _try_agent_turn(update, context, user_id, text, ai_service):
        return

    draft = context.user_data.get(KEY_DRAFT)

    # An abandoned draft must not outlive the conversation that created it,
    # and an explicit nickname request always breaks out of any open draft.
    if draft and (
        name_change
        or (time.time() - draft.get("started_at", 0)) > DRAFT_TTL_SECONDS
    ):
        logger.info("Dropping stale %s draft", draft.get("action"))
        context.user_data.pop(KEY_DRAFT, None)
        draft = None

    pending_note = _draft_note(draft) if draft else ""

    # ── Parallel: all five calls are independent DB reads ──────────────────
    profile_task = _profile_block(user_id)
    activities_task = get_all_user_activities(user_id, limit=10)
    food_task = get_recent_food_logs(user_id, limit=6)
    prefs_task = get_preferences(user_id)
    user_task = get_user(user_id)

    profile, recent_activities, recent_food, preferences, user = await asyncio.gather(
        profile_task,
        activities_task,
        food_task,
        prefs_task,
        user_task,
    )

    intent = await route_message(
        ai_service=ai_service,
        message=text,
        profile=profile,
        recent_activities=recent_activities,
        recent_food=recent_food,
        pending_note=pending_note,
        preferences=preferences,
        tz_name=(user or {}).get("timezone"),
    )

    # A pending activity draft absorbs follow-up slot-filling messages.
    if draft:
        # Only keep the draft when the new message is genuinely part of it:
        # either the router still sees the same action, or the text is a pure
        # schedule answer ("Hari Minggu, 11 Oktober 2026", "Jam 9 pagi").
        #
        # `_looks_like_slot_answer` is NOT used here: it counts any message of
        # eight words or fewer as an answer, so "aku makan sate 10 tusuk dan
        # lontong" kept an activity draft alive and the bot asked for a title
        # instead of logging the food.
        same_action = intent.action == draft.get("action")
        if not same_action and not _is_pure_schedule_answer(text):
            logger.info(
                "Dropping stale %s draft; user moved on to %s",
                draft.get("action"), intent.action,
            )
            context.user_data.pop(KEY_DRAFT, None)
        else:
            merged = (
                _merge_draft(draft, intent, text)
                if draft.get("action") == ACTION_ADD_ACTIVITY
                else _merge_generic_draft(draft, intent)
            )

            # Deterministic safety net: the model sometimes answers CHAT for a
            # plain "Hari Minggu, 11 Oktober 2026" while a draft is open, which
            # used to strand the user mid-flow. Extract dates/times locally so
            # slot filling never depends on the model remembering the draft.
            if draft.get("action") == ACTION_ADD_ACTIVITY:
                merged = _fill_slots_locally(merged, text, await user_today(user_id))

            if _draft_complete(merged):
                context.user_data.pop(KEY_DRAFT, None)
                await _finish_activity_draft(update, context, user_id, merged, text)
                return

            context.user_data[KEY_DRAFT] = merged
            await _ask_for_missing(update, merged)
            return

    if intent.action == ACTION_LOG_FOOD:
        await _execute_log_food(update, context, user_id, text, intent, ai_service)
        return

    if intent.action == ACTION_VIEW_AGENDA:
        await _show_agenda(update, user_id)
        await _remember(user_id, text, "menampilkan agenda")
        return

    repeat = intent.slots.get("repeat") or detect_repeat(text)
    if repeat and repeat.get("ambiguity"):
        context.user_data[KEY_RANGE_CLARIFICATION] = {
            "original_request": text,
            "started_at": time.time(),
        }
        await update.message.reply_text(
            "Maksudmu 7 hari berurutan mulai besok, atau pekan kalender "
            "(Senin–Minggu)? Pilih salah satu yaa."
        )
        return
    ranged = ranged_plan_from(text, intent, repeat)
    if ranged is not None:
        await start_plan(update, context, user_id, ranged, ai_service, repeat)
        return

    if intent.action == ACTION_PLAN_WEEK:
        await start_plan(update, context, user_id, intent, ai_service, repeat)
        return

    if intent.action == ACTION_CHAT:
        await _handle_chat(update, context, user_id, text, ai_service)
        return

    if intent.action == ACTION_CHANGE_NAME and intent.is_complete:
        updated = await update_user_name(
            user_id, str(intent.slots.get("name") or "").strip()
        )
        if updated:
            await update.message.reply_text(
                f"✅ oke, mulai sekarang aku panggil kamu *{_md(updated['name'])}* ya ✨",
                parse_mode="Markdown",
            )
        else:
            await update.message.reply_text("hmm, nama panggilan belum aku tangkep. coba lagi ya")
        return

    if intent.action == ACTION_SET_PREFERENCE:
        key = await set_preference(
            user_id,
            str(intent.slots.get("key") or ""),
            str(intent.slots.get("value") or ""),
        )
        if key:
            await update.message.reply_text("oke, aku ingat ya ✨")
        else:
            await update.message.reply_text("hmm, preferensinya belum aku tangkep. coba sebutkan lagi ya")
        return

    # ── Actions that write data ──────────────────────────────────────────────
    #
    # Adding an activity behaves like logging food: it happens straight away.
    # Asking "are you sure?" before saving something the user just said out
    # loud, then asking again on the result, is what made this feel like double
    # work. Deletion and corrections stay behind a confirmation because those
    # are destructive and easy to trigger by accident.
    if intent.action == ACTION_ADD_ACTIVITY and intent.is_complete:
        await _apply_confirmed_action(
            user_id,
            intent,
            reply_fn=lambda message, keyboard: update.message.reply_text(
                message, parse_mode="Markdown", reply_markup=keyboard
            ),
        )
        await _remember(user_id, text, "kegiatan disimpan")
        return

    if not intent.is_complete:
        context.user_data[KEY_DRAFT] = {
            "action": intent.action,
            "slots": intent.slots,
            "missing": intent.missing,
            "started_at": time.time(),
        }
        await _ask_for_missing(
            update, {"slots": intent.slots, "missing": intent.missing}
        )
        return

    await _stage_confirmation(update, context, user_id, intent, text)


# ── Direct actions ────────────────────────────────────────────────────────────

async def _execute_log_food(update, context, user_id, text, intent, ai_service) -> None:
    from nutrition.parser import ParsedFoodItem

    items = [
        ParsedFoodItem(
            food_name=food["name"],
            amount_g=food["amount_g"],
            unit="porsi",
            amount_raw=f"{food['amount_g']:.0f}g",
            calories=food["calories"],
            protein_g=food["protein_g"],
            carbs_g=food["carbs_g"],
            fat_g=food["fat_g"],
        )
        for food in intent.slots.get("foods", [])
    ]

    logged = await log_food_items(user_id, items)

    # profile and history are independent; fetch both together.
    profile, history = await asyncio.gather(
        get_diet_profile(user_id),
        get_nutrition_history(user_id, days=5),
    )
    progress = await get_daily_progress(user_id) if profile else None
    if progress:
        active_target = await get_active_target(user_id)
        if active_target:
            progress["target"] = active_target

    response = await ai_service.generate_food_response(
        logged_items=logged,
        daily_progress=progress,
        nutrition_history=history,
    )

    lines = ["✅ *oke, aku catat ya!*"]
    total_cal = 0
    for item in logged:
        total_cal += item["calories"]
        lines.append(
            f"• {_md(str(item['food_name']).capitalize())} ({item['amount_g']:.0f}g) — "
            f"{item['calories']:.0f} kcal (P: {item['protein_g']:.1f}g | "
            f"K: {item['carbs_g']:.1f}g | L: {item['fat_g']:.1f}g)"
        )
    lines.append(f"\n🔥 *Total: {total_cal:.0f} kcal*")
    if progress:
        remaining = max(
            0,
            progress["target"]["calories"] - progress["consumed"]["calories"],
        )
        lines.append(
            f"🎯 sisa *{remaining:.0f} kcal* dari target "
            f"{progress['target']['calories']} kcal hari ini"
        )
    lines.append("\n_/today buat lihat progress lengkap_")

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")
    await update.message.reply_text(response)
    await _remember(user_id, text, "\n".join(lines) + "\n" + response)


async def _handle_chat(update, context, user_id, text, ai_service) -> None:
    history, chat_context = await asyncio.gather(
        get_recent_conversations(user_id),
        _build_chat_context(user_id),
    )

    response = await ai_service.chat(message=text, context=chat_context, history=history)
    await update.message.reply_text(response)
    await _remember(user_id, text, response)


async def _show_agenda(update, user_id: int) -> None:
    today, upcoming = await asyncio.gather(
        get_today_activities(user_id),
        get_upcoming_activities(user_id, days=7),
    )
    today_ids = {a["id"] for a in today}
    future = [a for a in upcoming if a["id"] not in today_ids]

    if not today and not future:
        await update.message.reply_text(
            "agendamu masih kosong nih. coba bilang aja kayak "
            "'ingetin aku besok jam 10 meeting' 😊"
        )
        return

    lines = ["📅 *agenda kamu*\n"]
    buttons: list[list[InlineKeyboardButton]] = []

    async def _entry(act: dict) -> str:
        marker = "✅" if act.get("done") else "📌"
        return (
            f"{marker} *{_md(act.get('title'))}*\n   🕒 "
            f"{await format_activity_for_user(act.get('activity_dt'), user_id)}"
        )

    if today:
        lines.append("✨ *hari ini:*")
        for act in today:
            lines.append(await _entry(act))
            buttons.append(_activity_buttons(act))

    if future:
        lines.append("\n🗓️ *7 hari ke depan:*")
        for act in future:
            lines.append(await _entry(act))
            buttons.append(_activity_buttons(act))

    lines.append(
        "\n💡 _ketuk tombol di bawah buat tandai selesai atau hapus_"
    )

    await update.message.reply_text(
        "\n".join(lines),
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(buttons) if buttons else None,
    )


def _activity_buttons(act: dict) -> list[InlineKeyboardButton]:
    """Per-activity actions shown under the agenda listing."""
    activity_id = act["id"]
    if act.get("done"):
        return [
            InlineKeyboardButton(
                "↩️ batalkan selesai", callback_data=f"undone:{activity_id}"
            )
        ]
    return [
        InlineKeyboardButton("✅ selesai", callback_data=f"done:{activity_id}"),
        InlineKeyboardButton("🗑️ hapus", callback_data=f"del_activity:{activity_id}"),
    ]


async def _build_chat_context(user_id: int) -> dict:
    # All eight calls below are independent DB reads — fire them together.
    profile, user, consumed, food_logs, schedules, activities, history, preferences = (
        await asyncio.gather(
            get_diet_profile(user_id),
            get_user(user_id),
            get_daily_consumed(user_id),
            get_today_food_logs(user_id),
            get_meal_schedules(user_id),
            get_upcoming_activities(user_id, days=7),
            get_nutrition_history(user_id, days=7),
            get_preferences(user_id),
        )
    )

    return {
        "profile": {
            **(dict(profile) if profile else {}),
            "name": user["name"] if user else "User",
        },
        "target": None,
        "consumed": consumed,
        "food_logs": food_logs,
        "schedules": schedules,
        "upcoming_activities": activities,
        "nutrition_history": history,
        "adaptive_target": None,
        "preferences": preferences,
        "timezone": (user or {}).get("timezone"),
    }


async def _profile_block(user_id: int) -> dict:
    profile, user = await asyncio.gather(
        get_diet_profile(user_id),
        get_user(user_id),
    )
    if not profile:
        return {"name": user["name"] if user else "User"}
    return {**dict(profile), "name": user["name"] if user else "User"}


async def _remember(user_id: int, user_text: str, bot_text: str) -> None:
    await save_conversation(user_id, "user", user_text)
    await save_conversation(user_id, "model", bot_text)


# ── Slot filling ──────────────────────────────────────────────────────────────

def _draft_note(draft: dict) -> str:
    missing = draft.get("missing") or []
    if not missing:
        return ""
    slots = draft.get("slots") or {}
    joined_questions = " lalu ".join(SLOT_QUESTIONS.get(slot, slot) for slot in missing)
    return (
        f"\nKamu sedang melengkapi data kegiatan BARU "
        f"({slots.get('title') or 'judul belum ada'}). "
        f"Masih kurang: {', '.join(missing)} (pertanyaan: {joined_questions}). "
        f"Jika pesan user menjawab itu (misalnya angka jam atau tanggal), "
        f"gabungkan ke draft dan balas action ADD_ACTIVITY dengan slots yang sudah lengkap. "
        f"PENTING: judul kegiatan BARU hanya boleh diambil dari pesan user, "
        f"JANGAN pernah menyalin judul dari daftar 'Kegiatan milik user yang tersimpan'. "
        f"Kalau user berganti topik, balas action sesuai topik baru."
    )


#: Words that carry no meaning of their own when answering "jam berapa?".
_SCHEDULE_FILLER = {
    "jam", "pukul", "hari", "tanggal", "tgl", "nih", "ya", "dong", "aja", "saja",
    "aku", "kamu", "mau", "ada", "ginchiee", "oke", "oh", "eh", "yang", "ini",
    "itu", "buat", "buatin", "to", "dari", "di", "ke", "jadi", "deh", "sih",
    "pagi", "siang", "sore", "malam", "petang", "subuh", "dini", "wib",
    "besok", "lusa", "minggu", "senin", "selasa", "rabu", "kamis", "jumat",
    "sabtu", "oktober", "okt", "januari", "jan", "februari", "feb", "maret",
    "mar", "april", "apr", "mei", "juni", "jun", "juli", "jul", "agustus",
    "agu", "september", "sep", "november", "nov", "desember", "des",
}


def _content_beyond_schedule(text: str) -> str:
    """Strip date/time tokens, weekday names, and filler words.

    Returns whatever is left, which is only meaningful when it is empty: the
    message then said nothing that could be a title. "Jam 9 pagi ginchiee"
    leaves nothing, "ya betul, exam software engineer" leaves the title.
    """
    cleaned = text or ""

    for pattern in (_CLOCK_HOUR, _BARE_TIME, _DATE_DAY_MONTH, _DATE_NUMERIC):
        cleaned = pattern.sub(" ", cleaned)

    for word in _SCHEDULE_FILLER:
        cleaned = re.sub(
            r"\b" + re.escape(word) + r"\b", " ", cleaned, flags=re.IGNORECASE
        )

    # Digits left over from a partial match ("12", "Okt").
    cleaned = re.sub(r"\b\d+\b", " ", cleaned)

    leftover = re.sub(r"\s+", " ", cleaned).strip()
    # Punctuation-only leftovers ("Hari Minggu,") are not content.
    if not re.search(r"[a-z0-9]", leftover, re.IGNORECASE):
        return ""
    return leftover


def _is_pure_schedule_answer(text: str) -> bool:
    """True when the message only supplies a date/time (and no title at all).

    Enforced locally so a prompt reword cannot undo it: a model-supplied title
    is simply not accepted for these messages.
    """
    lowered = (text or "").lower()

    has_schedule_token = bool(
        _CLOCK_HOUR.search(lowered)
        or _BARE_TIME.search(lowered)
        or _DATE_DAY_MONTH.search(lowered)
        or _DATE_NUMERIC.search(lowered)
        or any(
            word in lowered
            for word in ("besok", "lusa", "hari ini", "minggu", "senin", "selasa",
                         "rabu", "kamis", "jumat", "sabtu")
        )
    )
    if not has_schedule_token:
        return False

    return not _content_beyond_schedule(text)


def _merge_generic_draft(draft: dict, intent: Intent) -> dict:
    """Fold a single-slot intent (e.g. CHANGE_NAME) into its draft."""
    merged = {
        "action": draft.get("action"),
        "slots": dict(draft.get("slots") or {}),
        "missing": list(draft.get("missing") or []),
        "started_at": draft.get("started_at", time.time()),
    }

    incoming = intent.slots or {}
    for key, value in incoming.items():
        if value in (None, "", 0):
            continue
        if not merged["slots"].get(key):
            merged["slots"][key] = value

    required = _REQUIRED_SLOTS_FOR.get(merged["action"], ())
    merged["missing"] = [slot for slot in required if not merged["slots"].get(slot)]
    return merged


def _merge_draft(draft: dict, intent: Intent, text: str = "") -> dict:
    """Fold newly-detected slot values into a pending draft."""
    merged = {
        "action": ACTION_ADD_ACTIVITY,
        "slots": dict(draft.get("slots") or {}),
        "missing": list(draft.get("missing") or []),
        "started_at": draft.get("started_at", time.time()),
    }

    incoming = intent.slots or {}

    # A pure schedule answer ("Jam 9 pagi ginchiee") must never supply a title.
    # Without this, the model copied the title of an already-saved activity
    # from the context list and a brand-new event was created with the old
    # name. This is enforced locally so prompt wording cannot undo it.
    accept_title = not _is_pure_schedule_answer(text) if text else True

    # Only fill blanks; never overwrite what the user already provided.
    for key in ("title", "date", "time", "description", "remind_mins", "target"):
        if key == "title" and not accept_title:
            continue
        value = incoming.get(key)
        if value in (None, "", 0):
            continue
        if not merged["slots"].get(key):
            merged["slots"][key] = value

    merged["missing"] = [
        slot for slot in _ACTIVITY_SLOT_ORDER if not merged["slots"].get(slot)
    ]
    return merged


def _draft_complete(draft: dict) -> bool:
    return not (draft.get("missing") or [])


# ── Deterministic slot extraction ─────────────────────────────────────────────
#
# Filling the date/time of a half-finished activity used to depend entirely on
# the model, which answered CHAT for plain "Hari Minggu, 11 Oktober 2026" and
# left the user stranded mid-flow. The clock is interchangeable, the schedule is
# not, so parse it locally.

_TIME_WORDS = {
    "pagi": 9, "subuh": 5, "dini": 5, "siang": 12, "sore": 15,
    "petang": 17, "malam": 20, "begadang": 23,
}

_DAY_WORDS = {
    "senin": 0, "selasa": 1, "rabu": 2, "kamis": 3,
    "jumat": 4, "jum'at": 4, "sabtu": 5, "minggu": 6,
}

_MONTH_WORDS = {
    "januari": 1, "februari": 2, "maret": 3, "april": 4, "mei": 5, "juni": 6,
    "juli": 7, "agustus": 8, "september": 9, "oktober": 10, "november": 11, "desember": 12,
}

_BARE_TIME = re.compile(r"\b([01]?\d|2[0-3])[.:]([0-5]\d)\b")
_CLOCK_HOUR = re.compile(r"\b(?:jam|pukul)\s+([01]?\d|2[0-3])(?:[.:]([0-5]\d))?\b")
_DATE_NUMERIC = re.compile(r"\b(\d{1,2})[-/](\d{1,2})(?:[-/](\d{2,4}))?\b")
_DATE_DAY_MONTH = re.compile(
    r"\b(\d{1,2})\s+([a-z]+)\s*(?:(\d{4}))?\b", re.IGNORECASE
)


def _extract_time(text: str) -> str | None:
    """Pull an HH:MM out of free text, including 'jam 3 sore'."""
    lowered = text.lower()

    match = _CLOCK_HOUR.search(lowered)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        # "jam 3 sore" means 15:00, not 03:00.
        for word, shift in sorted(_TIME_WORDS.items(), key=lambda kv: -kv[1]):
            if word in lowered and hour < 12 and shift >= 12:
                hour += 12
                break
        return f"{hour:02d}:{minute:02d}"

    match = _BARE_TIME.search(lowered)
    if match:
        return f"{int(match.group(1)):02d}:{int(match.group(2)):02d}"

    for word, hour in sorted(_TIME_WORDS.items(), key=lambda kv: -kv[1]):
        if word in lowered and "jam" not in lowered and "pukul" not in lowered:
            return f"{hour:02d}:00"
    return None


def _extract_date(text: str, today: date) -> str | None:
    """Pull a YYYY-MM-DD out of free text."""
    lowered = text.lower()

    # "Hari Minggu, 11 Oktober 2026" / "11 Oktober"
    match = _DATE_DAY_MONTH.search(lowered)
    if match:
        day = int(match.group(1))
        month = _MONTH_WORDS.get(match.group(2))
        if month:
            year = int(match.group(3)) if match.group(3) else today.year
            try:
                return date(year, month, day).isoformat()
            except ValueError:
                pass

    # "11/10", "11-10", or "11-10-2026". Day/month order (Indonesian habit).
    match = _DATE_NUMERIC.search(lowered)
    if match:
        day, month = int(match.group(1)), int(match.group(2))
        raw_year = match.group(3)
        if raw_year:
            year = int(raw_year)
            if year < 100:
                year += 2000
        else:
            year = today.year
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            pass

    # Weekday names resolve to the NEXT occurrence, so a reminder is never
    # silently scheduled in the past.
    for word, weekday in _DAY_WORDS.items():
        if word in lowered:
            delta = (weekday - today.weekday()) % 7
            delta = delta or 7
            return (today + timedelta(days=delta)).isoformat()

    if "hari ini" in lowered:
        return today.isoformat()
    if "besok" in lowered:
        return (today + timedelta(days=1)).isoformat()
    if "lusa" in lowered:
        return (today + timedelta(days=2)).isoformat()

    return None


def _fill_slots_locally(draft: dict, text: str, today: date | None = None) -> dict:
    """Fill empty date/time slots from the raw message without calling the model.

    `today` must be the USER's local date. Callers pass `await user_today(id)`
    because the machine clock is UTC on Hugging Face; the fallback exists only
    for deterministic unit tests.
    """
    slots = dict(draft.get("slots") or {})
    today = today or _today_for_draft()

    if not slots.get("time"):
        found = _extract_time(text)
        if found:
            slots["time"] = found

    if not slots.get("date"):
        found = _extract_date(text, today)
        if found:
            slots["date"] = found

    draft = dict(draft)
    draft["slots"] = slots
    draft["missing"] = [
        slot for slot in _REQUIRED_ACTIVITY_SLOTS if not slots.get(slot)
    ]
    return draft


def _today_for_draft() -> date:
    return date.today()


async def _finish_activity_draft(update, context, user_id, draft, text) -> None:
    """Finish a draft using its REAL action, not a hardcoded ADD_ACTIVITY.

    The old version always built an ADD_ACTIVITY Intent, so a completed
    CHANGE_NAME draft (name="Ary") was executed as an activity with empty
    date/time and replied "tanggal atau jamnya masih kurang lengkap nih".
    """
    action = draft.get("action") or ACTION_ADD_ACTIVITY
    await _apply_confirmed_action(
        user_id,
        Intent(action=action, slots=draft.get("slots") or {}, missing=[]),
        reply_fn=lambda message, keyboard: update.message.reply_text(
            message, parse_mode="Markdown", reply_markup=keyboard
        ),
    )
    await _remember(user_id, text, "draft diselesaikan")


async def _ask_for_missing(update: Update, draft: dict) -> None:
    """Ask for whatever an activity is still missing, in Ginchiee's voice.

    Shows what is already known so the user can see the draft taking shape,
    instead of the same "boleh, aku catatin~" line on every turn.
    """
    slots = draft.get("slots") or {}
    missing = draft.get("missing") or list(_REQUIRED_ACTIVITY_SLOTS)

    known: list[str] = []
    if slots.get("title"):
        known.append(f"📌 *{_md(slots['title'])}*")
    if slots.get("date"):
        known.append(f"🗓️ {slots['date']}")
    elif slots.get("time"):
        known.append(f"🕒 {slots['time']}")

    # Ask for the highest-priority missing slot, and list the rest so the user
    # knows exactly what is still outstanding. The question is phrased once;
    # repeating it inside the "masih kurang" list made the reply read as if the
    # bot were asking the same thing twice.
    question = SLOT_QUESTIONS.get(missing[0], missing[0])
    if len(missing) > 1:
        others = ", ".join(SLOT_QUESTIONS.get(m, m) for m in missing[1:])
        lines = [
            "oke, ini yang aku tangkep sejauh ini:",
            *known,
            "",
            f"{question}",
            "",
            f"_masih kurang: {others}_",
        ]
    else:
        lines = [
            "oke, ini yang aku tangkep sejauh ini:",
            *known,
            "",
            f"{question}",
        ]

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")
    await _remember(
        update.effective_user.id, update.message.text or "", "\n".join(lines)
    )


# ── Confirmation ──────────────────────────────────────────────────────────────

def _new_token() -> str:
    return secrets.token_urlsafe(8)[:10]


async def _stage_confirmation(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    intent: Intent,
    text: str,
) -> None:
    """Build a preview, store it, and ask the user to confirm."""
    preview = await _build_preview(user_id, intent)

    if preview is None:
        await update.message.reply_text(
            "hmm, aku nggak nemu yang kamu maksud di catatanmu 😅 "
            "cek /agenda atau /today dulu ya"
        )
        return

    token = _new_token()
    context.user_data[KEY_PENDING] = {
        "token": token,
        "intent": intent.action,
        "slots": intent.slots,
        "preview_text": preview,
        "started_at": time.time(),
    }

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ iya, lanjut", callback_data=f"confirm:{token}:yes"),
            InlineKeyboardButton("❌ batal", callback_data=f"confirm:{token}:no"),
        ]
    ])

    await update.message.reply_text(
        f"jadi mau aku {preview}\n\nbener gitu? konfirmasi dulu ya~",
        parse_mode="Markdown",
        reply_markup=keyboard,
    )
    await _remember(user_id, text, preview)


async def _build_preview(user_id: int, intent: Intent) -> str | None:
    """Human-readable 'what will change' preview. None if unresolvable."""
    slots = intent.slots or {}
    action = intent.action

    if action == ACTION_CHANGE_NAME:
        return f"ganti nama panggilan kamu jadi *{_md(slots.get('name'))}*"

    if action == ACTION_DELETE_FOOD:
        target = str(slots.get("target") or "").strip().lower()
        if target in ("semua", "all"):
            logs = await get_recent_food_logs(user_id, limit=100)
            if not logs:
                return None
            total = sum(float(item["calories"] or 0) for item in logs)
            return f"hapus *semua* catatan makanan hari ini ({len(logs)} item, {total:.0f} kcal)"
        if target in ("terakhir", "last"):
            logs = await get_recent_food_logs(user_id, limit=1)
            if not logs:
                return None
            return f"hapus catatan terakhir (*{_md(logs[0]['food_name'])}*)"
        logs = await get_recent_food_logs(user_id, limit=100)
        match = _match_food(logs, target)
        if not match:
            return None
        return f"hapus *{_md(match['food_name'])}* ({match['calories']:.0f} kcal) dari catatan kamu"

    if action == ACTION_CORRECT_FOOD:
        logs = await get_recent_food_logs(user_id, limit=100)
        match = _match_food(logs, str(slots.get("target") or ""))
        if not match:
            return None
        foods = slots.get("foods") or []
        new_text = ", ".join(
            f"{f['name']} {f['amount_g']:.0f}g ({f['calories']:.0f} kcal)" for f in foods
        )
        return (
            f"ganti catatan *{_md(match['food_name'])}* "
            f"({match['calories']:.0f} kcal) jadi {_md(new_text)}"
        )

    if action in (ACTION_ADD_ACTIVITY, ACTION_UPDATE_ACTIVITY):
        title = str(slots.get("title") or "").strip()
        if not title:
            return None
        when = _compose_datetime(slots.get("date"), slots.get("time"))
        if not when:
            return None

        if action == ACTION_UPDATE_ACTIVITY:
            existing = await find_activity_by_reference(user_id, str(slots.get("target") or ""))
            if not existing:
                return None

        verb = "tambah" if action == ACTION_ADD_ACTIVITY else "ubah"
        remind = int(slots.get("remind_mins", 30) or 30)
        return (
            f"{verb} kegiatan *{_md(title)}*\n"
            f"🕒 {await format_activity_for_user(when, user_id)}\n"
            f"⏰ aku ingatkan {remind} menit sebelumnya"
        )

    if action == ACTION_DELETE_ACTIVITY:
        existing = await find_activity_by_reference(user_id, str(slots.get("target") or ""))
        if not existing:
            return None
        return (
            f"hapus kegiatan *{_md(existing.get('title'))}* "
            f"({await format_activity_for_user(existing.get('activity_dt'), user_id)})"
        )

    if action == ACTION_MARK_DONE:
        existing = await find_activity_by_reference(user_id, str(slots.get("target") or ""))
        if not existing:
            return None
        return f"tandai kegiatan *{_md(existing.get('title'))}* sebagai selesai"

    return None


def _match_food(logs: list[dict], target: str) -> dict | None:
    needle = (target or "").strip().lower()
    if not needle:
        return None
    for log in logs:
        if needle in str(log.get("food_name", "")).lower():
            return log
    for log in logs:
        if str(log.get("food_name", "")).lower() in needle:
            return log
    return None


def _compose_datetime(date_str, time_str) -> str | None:
    """Combine 'YYYY-MM-DD' and 'HH:MM' into an ISO datetime string."""
    if not date_str or not time_str:
        return None
    date_part = str(date_str).strip()[:10]
    time_part = str(time_str).strip()[:5]
    if len(time_part) == 4 and ":" in time_part:
        hour, minute = time_part.split(":")
        time_part = f"{hour.zfill(2)}:{minute}"
    return f"{date_part}T{time_part}:00"


# ── Callback handlers ────────────────────────────────────────────────────────

async def handle_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    data = query.data or ""
    try:
        _, token, decision = data.split(":", 2)
    except ValueError:
        await query.edit_message_text("tombolnya agak aneh nih, coba lagi ya")
        return

    pending = context.user_data.get(KEY_PENDING)
    if not pending or pending.get("token") != token:
        await query.edit_message_text(
            "konfirmasi ini sudah kadaluarsa. kirim ulangi aja ya"
        )
        return

    context.user_data.pop(KEY_PENDING, None)

    if decision != "yes":
        await query.edit_message_text("oke, aku batalkan. ada lagi? 😊")
        return

    intent = Intent(
        action=pending.get("intent", ACTION_CHAT),
        slots=pending.get("slots") or {},
        missing=[],
    )

    try:
        message, keyboard = await _apply_confirmed_action(
            update.effective_user.id, intent,
            reply_fn=lambda m, k: query.edit_message_text(
                m, parse_mode="Markdown", reply_markup=k
            ),
        )
    except Exception as exc:
        logger.error("Confirmed action failed: %s", exc, exc_info=True)
        message, keyboard = "aduh, gagal dieksekusi nih. coba lagi ya", None

    await query.edit_message_text(
        message, parse_mode="Markdown", reply_markup=keyboard
    )
    await _remember(update.effective_user.id, f"[konfirmasi {intent.action}]", message)


async def handle_done_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    user_id = update.effective_user.id

    try:
        activity_id = int((query.data or "").split(":", 1)[1])
    except (ValueError, IndexError):
        await query.edit_message_text("id-nya aneh, coba lagi ya")
        return

    updated = await mark_activity_done(activity_id, user_id)
    if not updated:
        await query.edit_message_text("hmm, kegiatannya nggak ketemu")
        return

    # Re-render the entry in place so the row now reads as completed.
    await query.edit_message_text(
        f"✅ *{_md(updated['title'])}* selesai ya. mantap! 🎉\n"
        f"🕒 {await format_activity_for_user(updated['activity_dt'], user_id)}",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([_activity_buttons(updated)]),
    )
    await _remember(user_id, "[tombol tandai selesai]", f"{updated['title']} selesai")


async def handle_undone_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    user_id = update.effective_user.id

    try:
        activity_id = int((query.data or "").split(":", 1)[1])
    except (ValueError, IndexError):
        await query.edit_message_text("id-nya aneh, coba lagi ya")
        return

    updated = await unmark_activity_done(activity_id, user_id)
    if not updated:
        await query.edit_message_text("hmm, kegiatannya nggak ketemu")
        return

    await query.edit_message_text(
        f"📌 *{_md(updated['title'])}*\n"
        f"🕒 {await format_activity_for_user(updated['activity_dt'], user_id)}\n\n"
        f"_oke, aku aktifin lagi ya_",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([_activity_buttons(updated)]),
    )
    await _remember(user_id, "[tombol batalkan selesai]", f"{updated['title']} aktif lagi")


async def _apply_confirmed_action(user_id: int, intent: Intent, reply_fn=None):
    """Run an action and return (message, keyboard_or_None).

    When `reply_fn` is given the result is also delivered through it, which
    lets the same body serve both a fresh chat reply (an activity added
    straight away) and the confirmation callback (which edits the button
    message itself and passes None).
    """
    message, keyboard = await _run_action(user_id, intent)

    if reply_fn is None:
        return message, keyboard

    try:
        result = reply_fn(message, keyboard)
        if inspect.isawaitable(result):
            await result
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to deliver action reply: %s", exc, exc_info=True)

    return message, keyboard


async def _run_action(user_id: int, intent: Intent):
    """Execute an action. Returns (message, keyboard_or_None)."""
    slots = intent.slots or {}
    action = intent.action

    if action == ACTION_CHANGE_NAME:
        updated = await update_user_name(user_id, str(slots.get("name")))
        if not updated:
            return "hmm, gagal ganti nama. coba lagi ya", None
        return (
            f"✅ oke, sekarang aku panggil kamu *{_md(updated['name'])}*! "
            f"boleh panggil aku Ginchiee ya~",
            None,
        )

    if action == ACTION_DELETE_FOOD:
        target = str(slots.get("target") or "").strip().lower()
        if target in ("semua", "all"):
            removed = await delete_todays_food_logs(user_id)
            if not removed:
                return "nggak ada catatan makanan hari ini", None
            total = sum(float(r.get("calories") or 0) for r in removed)
            return f"✅ sudah aku hapus {len(removed)} catatan makanan ({total:.0f} kcal)", None

        if target in ("terakhir", "last"):
            removed = await delete_last_food_log(user_id)
            if not removed:
                return "nggak ada catatan yang bisa dihapus", None
            return (
                f"✅ sudah aku hapus *{_md(removed['food_name'])}* "
                f"({removed['calories']:.0f} kcal)",
                None,
            )

        removed = await delete_food_log_by_name(user_id, str(slots.get("target")))
        if not removed:
            return "hmm, aku nggak nemu catatan itu. mungkin udah kehapus ya", None
        total = sum(float(r.get("calories") or 0) for r in removed)
        return (
            f"✅ sudah aku hapus *{_md(removed[0]['food_name'])}* ({total:.0f} kcal)",
            None,
        )

    if action == ACTION_CORRECT_FOOD:
        logs = await get_recent_food_logs(user_id, limit=100)
        match = _match_food(logs, str(slots.get("target") or ""))
        if not match:
            return "hmm, catatan yang mau diperbaiki nggak ketemu", None

        from nutrition.parser import ParsedFoodItem

        items = [
            ParsedFoodItem(
                food_name=f["name"],
                amount_g=f["amount_g"],
                unit="porsi",
                amount_raw=f"{f['amount_g']:.0f}g",
                calories=f["calories"],
                protein_g=f["protein_g"],
                carbs_g=f["carbs_g"],
                fat_g=f["fat_g"],
            )
            for f in slots.get("foods") or []
        ]
        result = await replace_food_log(user_id, match["id"], items)
        if not result or not result.get("items"):
            return "gagal memperbaiki catatannya. coba lagi ya", None

        old = result["old_totals"]
        new = result["totals"]
        names = ", ".join(_md(item["food_name"]) for item in result["items"])
        return (
            f"✅ udah aku perbaiki!\n\n"
            f"sebelumnya: {old['amount_g']:.0f}g ({old['calories']:.0f} kcal)\n"
            f"sekarang: {new['amount_g']:.0f}g ({new['calories']:.0f} kcal)\n"
            f"• {names}\n\n"
            f"_/today buat lihat total terbaru_",
            None,
        )

    if action == ACTION_ADD_ACTIVITY:
        when = _compose_datetime(slots.get("date"), slots.get("time"))
        if not when:
            return "tanggal atau jamnya masih kurang lengkap nih", None

        title = str(slots.get("title") or "").strip()
        if not title:
            return "judul kegiatannya apa nih? aku belum tangkep", None

        remind = int(slots.get("remind_mins", 30) or 30)
        activity_id = await add_activity(
            user_id=user_id,
            title=title,
            activity_dt=when,
            description=str(slots.get("description") or ""),
            remind_mins=remind,
        )

        message = (
            f"✅ oke, udah aku catat!\n\n"
            f"📌 *{_md(title)}*\n"
            f"🕒 {await format_activity_for_user(when, user_id)}\n"
            f"⏰ aku ingatkan {remind} menit sebelumnya 🔔"
        )
        return message, InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ selesai", callback_data=f"done:{activity_id}"),
            InlineKeyboardButton("🗑️ hapus", callback_data=f"del_activity:{activity_id}"),
        ]])

    if action == ACTION_UPDATE_ACTIVITY:
        existing = await find_activity_by_reference(user_id, str(slots.get("target") or ""))
        if not existing:
            return "kegiatan yang mau diubah nggak ketemu", None
        when = _compose_datetime(slots.get("date"), slots.get("time"))
        updated = await update_activity(
            activity_id=existing["id"],
            user_id=user_id,
            title=slots.get("title") or None,
            activity_dt=when,
            description=slots.get("description") or None,
            remind_mins=int(slots["remind_mins"]) if slots.get("remind_mins") else None,
        )
        if not updated:
            return "gagal memperbarui kegiatannya", None
        return (
            f"✅ udah aku ubah!\n\n📌 *{_md(updated['title'])}*\n"
            f"🕒 {await format_activity_for_user(updated['activity_dt'], user_id)}",
            None,
        )

    if action == ACTION_DELETE_ACTIVITY:
        existing = await find_activity_by_reference(user_id, str(slots.get("target") or ""))
        if not existing:
            return "kegiatan yang mau dihapus nggak ketemu", None
        deleted = await delete_activity(existing["id"], user_id)
        if not deleted:
            return "gagal menghapus kegiatan itu", None
        return f"✅ oke, jadwal *{_md(existing.get('title'))}* sudah aku hapus 🗑️", None

    if action == ACTION_MARK_DONE:
        existing = await find_activity_by_reference(user_id, str(slots.get("target") or ""))
        if not existing:
            return "kegiatannya nggak ketemu", None
        updated = await mark_activity_done(existing["id"], user_id)
        if not updated:
            return "gagal menandai kegiatannya", None
        return f"✅ *{_md(updated['title'])}* ditandai selesai. mantap! 🎉", None

    return "aksi itu belum aku kenal nih", None


def build_message_handlers():
    return [
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message),
    ]



