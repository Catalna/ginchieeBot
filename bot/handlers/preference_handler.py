"""
bot/handlers/preference_handler.py
Let users see and remove what Ginchiee remembers about them.
"""

import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from services.personality import strip_markdown_for_telegram
from services.preference_service import (
    delete_preference,
    get_preferences,
    label_for,
)
from services.user_service import user_exists

logger = logging.getLogger(__name__)


def build_preference_keyboard(preferences: dict[str, str]) -> InlineKeyboardMarkup | None:
    buttons = [
        [InlineKeyboardButton(
            f"🗑️ hapus {label_for(key)}",
            callback_data=f"pref_del:{key}",
        )]
        for key in preferences
    ]
    return InlineKeyboardMarkup(buttons) if buttons else None


async def preference_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    if not await user_exists(user_id):
        await update.message.reply_text("Kamu belum terdaftar! Ketik /start dulu ya 😊")
        return

    preferences = await get_preferences(user_id)
    if not preferences:
        await update.message.reply_text(
            "belum ada preferensi yang aku ingat. "
            "coba bilang 'ingat ya panggil aku ...' atau 'tolong ingat aku suka ...'"
        )
        return

    lines = ["🧠 *yang aku ingat soal kamu:*"]
    for key, value in preferences.items():
        lines.append(f"• {label_for(key)}: {strip_markdown_for_telegram(str(value))}")
    lines.append("\n_ketuk tombol untuk menghapus_")

    await update.message.reply_text(
        "\n".join(lines),
        parse_mode="Markdown",
        reply_markup=build_preference_keyboard(preferences),
    )


async def handle_preference_delete(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    key = (query.data or "").split(":", 1)[-1]
    if await delete_preference(update.effective_user.id, key):
        await query.edit_message_text(f"oke, {label_for(key)} sudah aku hapus dari ingatan.")
    else:
        await query.edit_message_text("preferensinya sudah nggak ada ya.")


def build_preference_handlers():
    return [
        CommandHandler("preferensi", preference_command),
        CallbackQueryHandler(handle_preference_delete, pattern=r"^pref_del:"),
    ]
