"""Telegram callbacks for inactivity check-ins."""

from config.settings import ADMIN_USER_ID, MONITORED_USER_ID
from telegram.ext import ContextTypes


async def handle_checkin_callback(update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None:
        return
    await query.answer()
    user_id = update.effective_user.id if update.effective_user else None
    if user_id != MONITORED_USER_ID:
        return

    if query.data.startswith("target:"):
        await _handle_target_callback(query, user_id)
        return

    if query.data == "checkin:ok":
        await query.edit_message_text("Yess, lega dengernya kamu baik-baik ajaa! ✨")
    elif query.data == "checkin:help":
        await query.edit_message_text(
            "Aku di sini yaa 💛 Cerita aja, bantuan apa yang kamu butuhin?"
        )
        if ADMIN_USER_ID > 0:
            await context.bot.send_message(
                chat_id=ADMIN_USER_ID,
                text="Info dari Ginchiee: user yang kamu pantau menekan tombol 'butuh bantuan'.",
            )

    if query.data in {"checkin:ok", "checkin:help"} and user_id is not None:
        from services.inactivity_service import resolve_open_notice

        await resolve_open_notice(user_id)


def build_checkin_handlers():
    from telegram.ext import CallbackQueryHandler

    return [
        CallbackQueryHandler(
            handle_checkin_callback,
            pattern=r"^(checkin:(ok|help)|target:\d+:(yes|no))$",
        )
    ]


async def _handle_target_callback(query, user_id: int) -> None:
    from services.target_service import (
        approve_target_proposal,
        decline_target_proposal,
    )

    try:
        _, proposal_id, choice = query.data.split(":")
        proposal_id = int(proposal_id)
    except (ValueError, AttributeError):
        await query.edit_message_text("Usulan targetnya tidak valid.")
        return

    if choice == "yes":
        target = await approve_target_proposal(user_id, proposal_id)
        if not target:
            await query.edit_message_text("Usulan ini sudah tidak aktif.")
            return
        await query.edit_message_text(
            "✅ Target baru disimpan setelah persetujuanmu:\n"
            f"Kalori {target['calories']} kcal · protein {target['protein_g']}g · "
            f"karbo {target['carbs_g']}g · lemak {target['fat_g']}g."
        )
        return

    declined = await decline_target_proposal(user_id, proposal_id)
    await query.edit_message_text(
        "Oke, usulan ditutup dan targetmu tidak berubah."
        if declined
        else "Usulan ini sudah tidak aktif."
    )
