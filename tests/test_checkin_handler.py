import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock


class _Message:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))


class _Query:
    def __init__(self, data):
        self.data = data
        self.answer = AsyncMock()
        self.edit_message_text = AsyncMock()


class _Update:
    def __init__(self, user_id, query=None, message=None):
        self.effective_user = type("User", (), {"id": user_id})()
        self.callback_query = query
        self.message = message or _Message()


class CheckinHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_ok_button_closes_checkin_without_diet_question(self):
        from bot.handlers.checkin_handler import handle_checkin_callback

        query = _Query("checkin:ok")
        with unittest.mock.patch(
            "services.inactivity_service.resolve_open_notice", AsyncMock()
        ) as resolve:
            await handle_checkin_callback(
                _Update(6668307937, query), SimpleNamespace(bot=AsyncMock())
            )

        query.answer.assert_awaited_once()
        text = query.edit_message_text.await_args.args[0]
        self.assertIn("baik-baik ajaa", text)
        self.assertNotIn("kalori", text.lower())
        self.assertNotIn("target", text.lower())
        resolve.assert_awaited_once_with(6668307937)

    async def test_need_help_button_asks_what_user_needs_without_medical_claims(self):
        from bot.handlers.checkin_handler import handle_checkin_callback

        query = _Query("checkin:help")
        bot = AsyncMock()
        with unittest.mock.patch(
            "services.inactivity_service.resolve_open_notice", AsyncMock()
        ):
            await handle_checkin_callback(
                _Update(6668307937, query), SimpleNamespace(bot=bot)
            )

        text = query.edit_message_text.await_args.args[0]
        self.assertIn("bantuan", text.lower())
        self.assertNotIn("diagnosis", text.lower())
        bot.send_message.assert_awaited_once()

    async def test_unknown_callback_does_nothing(self):
        from bot.handlers.checkin_handler import handle_checkin_callback

        query = _Query("checkin:unknown")
        await handle_checkin_callback(_Update(6668307937, query), None)

        query.answer.assert_awaited_once()
        query.edit_message_text.assert_not_awaited()

    async def test_target_approval_applies_only_for_owner(self):
        from bot.handlers.checkin_handler import handle_checkin_callback

        query = _Query("target:9:yes")
        update = _Update(6668307937, query)
        target = {
            "calories": 1850,
            "protein_g": 139,
            "carbs_g": 185,
            "fat_g": 62,
        }
        with unittest.mock.patch(
            "services.target_service.approve_target_proposal",
            AsyncMock(return_value=target),
        ) as approve:
            await handle_checkin_callback(update, None)

        approve.assert_awaited_once_with(6668307937, 9)
        self.assertIn("1850", query.edit_message_text.await_args.args[0])

    async def test_target_decline_does_not_apply_target(self):
        from bot.handlers.checkin_handler import handle_checkin_callback

        query = _Query("target:9:no")
        update = _Update(6668307937, query)
        with unittest.mock.patch(
            "services.target_service.decline_target_proposal",
            AsyncMock(return_value=True),
        ) as decline:
            await handle_checkin_callback(update, None)

        decline.assert_awaited_once_with(6668307937, 9)
        self.assertIn("tidak berubah", query.edit_message_text.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
