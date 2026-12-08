import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot.handlers.message_handler as message_handler
from services.intent_service import ACTION_CHAT, ACTION_PLAN_WEEK, Intent


class _Message:
    def __init__(self, text):
        self.text = text
        self.sent = []

    async def reply_text(self, text, **kwargs):
        self.sent.append(text)


class _Update:
    def __init__(self, text):
        self.message = _Message(text)
        self.effective_user = SimpleNamespace(id=123)
        self.effective_chat = SimpleNamespace(id=123)


class _Context:
    def __init__(self):
        self.user_data = {}
        self.bot_data = {"ai_service": object()}
        self.bot = SimpleNamespace(send_chat_action=AsyncMock())


def _route_dependencies(route_intent, route_mock=None):
    return patch.multiple(
        message_handler,
        user_exists=AsyncMock(return_value=True),
        _profile_block=AsyncMock(return_value={}),
        get_all_user_activities=AsyncMock(return_value=[]),
        get_recent_food_logs=AsyncMock(return_value=[]),
        get_preferences=AsyncMock(return_value={}),
        get_user=AsyncMock(return_value={"timezone": "Asia/Jakarta"}),
        route_message=route_mock or AsyncMock(return_value=route_intent),
    )


class PlanRangeClarificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_complete_plan_routes_followup_to_revision_flow(self):
        update = _Update("ubah jogging ke sore")
        context = _Context()
        context.user_data[message_handler.KEY_PLAN] = {
            "items": [{"title": "jogging", "kind": "activity", "time": "07:00"}],
            "index": 1,
            "started_at": 1e12,
        }
        with patch.object(message_handler, "user_exists", new_callable=AsyncMock, return_value=True), \
             patch.object(message_handler, "handle_plan_revision", new_callable=AsyncMock, return_value=True, create=True) as revise, \
             patch.object(message_handler, "handle_plan_answer", new_callable=AsyncMock) as fill:
            await message_handler.handle_message(update, context)

        revise.assert_awaited_once_with(
            update, context, 123, "ubah jogging ke sore", context.bot_data["ai_service"]
        )
        fill.assert_not_awaited()

    async def test_ambiguous_week_asks_and_does_not_start_plan(self):
        update = _Update("buat jadwal makan dan jogging minggu depan")
        context = _Context()
        intent = Intent(action=ACTION_CHAT, slots={})
        with _route_dependencies(intent), \
             patch.object(message_handler, "_handle_chat", new_callable=AsyncMock) as chat, \
             patch.object(message_handler, "start_plan", new_callable=AsyncMock) as start_plan:
            await message_handler.handle_message(update, context)

        key = getattr(message_handler, "KEY_RANGE_CLARIFICATION", None)
        self.assertIsNotNone(key)
        self.assertIn(key, context.user_data)
        self.assertIn("pekan kalender", update.message.sent[-1].lower())
        chat.assert_not_awaited()
        start_plan.assert_not_awaited()

    async def test_clarification_resumes_plan_with_resolved_iso_start(self):
        update = _Update("pekan kalender")
        context = _Context()
        key = getattr(message_handler, "KEY_RANGE_CLARIFICATION", "ginchiee_range_clarification")
        context.user_data[key] = {
            "original_request": "buat jadwal makan minggu depan",
            "started_at": 1e12,
        }
        intent = Intent(action=ACTION_PLAN_WEEK, slots={"items": []})
        route_mock = AsyncMock(return_value=intent)
        with _route_dependencies(intent, route_mock), \
             patch.object(message_handler, "user_today", new_callable=AsyncMock) as today, \
             patch.object(message_handler, "start_plan", new_callable=AsyncMock) as start_plan:
            today.return_value = date(2026, 12, 9)
            await message_handler.handle_message(update, context)

        self.assertNotIn(key, context.user_data)
        routed_text = route_mock.await_args.kwargs["message"]
        self.assertIn("7 hari ke depan mulai 2026-12-14", routed_text)
        start_plan.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
