import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import bot.handlers.message_handler as mh


def _deps():
    return {
        "user": AsyncMock(return_value=({"name": "Ayy"}, {})),
        "preferences": AsyncMock(return_value={}),
        "activities": AsyncMock(return_value=[]),
        "food": AsyncMock(return_value=[]),
        "nutrition": AsyncMock(return_value={}),
        "conversations": AsyncMock(return_value=[]),
        "today": AsyncMock(return_value="2026-12-11"),
        "now": AsyncMock(return_value="2026-12-11 07:00 WIB"),
    }


class _Msg:
    def __init__(self, text):
        self.text = text
        self.sent = []

    async def reply_text(self, text, **kwargs):
        self.sent.append((text, kwargs))


def _update(text="halo"):
    return SimpleNamespace(
        message=_Msg(text),
        effective_user=SimpleNamespace(id=123),
        effective_chat=SimpleNamespace(id=123),
    )


def _context(ai):
    return SimpleNamespace(
        user_data={},
        bot_data={"ai_service": ai},
        bot=SimpleNamespace(send_chat_action=AsyncMock()),
    )


def _ai(decision):
    ai = SimpleNamespace(agent_decide=AsyncMock(return_value=decision))
    return ai


class AgentWiringTests(unittest.IsolatedAsyncioTestCase):
    async def test_answer_uses_agent_without_router(self):
        ai = _ai({"response": "halo juga!", "actions": []})
        update, context = _update(), _context(ai)
        with patch.object(mh, "user_exists", new_callable=AsyncMock, return_value=True), \
             patch.object(mh, "save_conversation", new_callable=AsyncMock), \
             patch("services.agent.service._default_deps", return_value=_deps()), \
             patch.object(mh, "route_message", new_callable=AsyncMock) as route:
            await mh.handle_message(update, context)
        route.assert_not_awaited()
        self.assertIn("halo juga!", update.message.sent[-1][0])

    async def test_proposal_sends_confirmation_buttons(self):
        ai = _ai({"response": "mau disimpan?", "actions": [
            {"tool": "activity.create", "args": {
                "title": "lari", "date": "2026-12-11", "time": "07:00"
            }}
        ]})
        update, context = _update("buatin agenda lari besok"), _context(ai)
        with patch.object(mh, "user_exists", new_callable=AsyncMock, return_value=True), \
             patch.object(mh, "save_conversation", new_callable=AsyncMock), \
             patch("services.agent.service._default_deps", return_value=_deps()):
            await mh.handle_message(update, context)
        reply, kwargs = update.message.sent[-1]
        self.assertIn("lari", reply)
        markup = kwargs["reply_markup"].inline_keyboard[0]
        self.assertTrue(markup[0].callback_data.startswith("agent:"))
        self.assertIn(":yes", markup[0].callback_data)

    async def test_legacy_ai_service_still_uses_router(self):
        update, context = _update(), _context(SimpleNamespace(chat=AsyncMock(return_value="halo")))
        with patch.object(mh, "user_exists", new_callable=AsyncMock, return_value=True), \
             patch.object(mh, "_profile_block", new_callable=AsyncMock, return_value={}), \
             patch.object(mh, "get_all_user_activities", new_callable=AsyncMock, return_value=[]), \
             patch.object(mh, "get_recent_food_logs", new_callable=AsyncMock, return_value=[]), \
             patch.object(mh, "get_preferences", new_callable=AsyncMock, return_value={}), \
             patch.object(mh, "get_user", new_callable=AsyncMock, return_value={}), \
             patch.object(mh, "get_recent_conversations", new_callable=AsyncMock, return_value=[]), \
             patch.object(mh, "_build_chat_context", new_callable=AsyncMock, return_value={}), \
             patch.object(mh, "save_conversation", new_callable=AsyncMock), \
             patch.object(mh, "route_message", new_callable=AsyncMock, return_value=mh.Intent(action=mh.ACTION_CHAT, slots={})) as route:
            await mh.handle_message(update, context)
        route.assert_awaited_once()


from unittest.mock import patch  # noqa: E402


if __name__ == "__main__":
    unittest.main()
