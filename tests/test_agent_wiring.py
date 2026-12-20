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
    async def test_callback_confirmation_uses_same_ledger_and_clears_state(self):
        from services.agent.confirmation import ConfirmationLedger

        ledger = ConfirmationLedger()
        entry = ledger.create(123, [{
            "tool": "activity.create",
            "args": {"title": "lari", "date": "2026-12-11", "time": "07:00"},
        }])
        query = SimpleNamespace(
            data=f"agent:{entry['token']}:1:yes",
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=123),
        )
        context = SimpleNamespace(user_data={
            mh.KEY_AGENT_STATE: {
                "phase": "PROPOSED", "proposal": {}, "ledger": ledger
            }
        })
        with patch(
            "services.agent.confirmation.execute_action",
            new_callable=AsyncMock,
            return_value="jadwal tersimpan",
        ), patch.object(mh, "_remember", new_callable=AsyncMock):
            await mh.handle_agent_confirm(update, context)

        self.assertEqual(context.user_data[mh.KEY_AGENT_STATE]["phase"], "IDLE")
        self.assertNotIn(123, ledger.entries)
        self.assertIn("berhasil", query.edit_message_text.await_args.args[0].lower())

    async def test_affirmative_without_pending_proposal_is_ordinary_text(self):
        ai = _ai({"response": "iya, aku dengar", "actions": []})
        update, context = _update("Iya"), _context(ai)
        with patch("services.agent.service._default_deps", return_value=_deps()), \
             patch.object(mh, "_remember", new_callable=AsyncMock):
            handled = await mh._try_agent_turn(update, context, 123, "Iya", ai)

        self.assertTrue(handled)
        ai.agent_decide.assert_awaited_once()
        self.assertEqual(context.user_data[mh.KEY_AGENT_STATE]["phase"], "IDLE")

    async def test_affirmative_text_executes_latest_pending_proposal(self):
        from services.agent.confirmation import ConfirmationLedger

        ai = _ai({"response": "this must not be called", "actions": []})
        ledger = ConfirmationLedger()
        entry = ledger.create(123, [{
            "tool": "activity.create",
            "args": {"title": "lari", "date": "2026-12-11", "time": "07:00"},
        }])
        update, context = _update("Boleh"), _context(ai)
        context.user_data[mh.KEY_AGENT_LEDGER] = ledger

        with patch.object(mh, "_remember", new_callable=AsyncMock), \
             patch("services.agent.confirmation.execute_action", new_callable=AsyncMock, return_value="jadwal lari tersimpan") as execute:
            handled = await mh._try_agent_turn(update, context, 123, "Boleh", ai)

        self.assertTrue(handled)
        ai.agent_decide.assert_not_awaited()
        execute.assert_awaited_once()
        self.assertNotIn(123, ledger.entries)
        self.assertEqual(context.user_data[mh.KEY_AGENT_STATE]["phase"], "IDLE")
        self.assertIn("berhasil", update.message.sent[-1][0].lower())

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
        context.user_data.update({
            mh.KEY_DRAFT: {"action": "legacy"},
            mh.KEY_RANGE_CLARIFICATION: {"original_request": "legacy"},
            mh.KEY_PENDING: {"action": "legacy"},
            "ginchiee_plan_state": {"items": []},
        })
        with patch.object(mh, "user_exists", new_callable=AsyncMock, return_value=True), \
             patch.object(mh, "save_conversation", new_callable=AsyncMock), \
             patch("services.agent.service._default_deps", return_value=_deps()):
            await mh.handle_message(update, context)
            self.assertIn("belum tercatat", update.message.sent[-1][0])
            update.message.text = "tidak ada"
            await mh.handle_message(update, context)
        reply, kwargs = update.message.sent[-1]
        self.assertIn("lari", reply)
        markup = kwargs["reply_markup"].inline_keyboard[0]
        self.assertTrue(markup[0].callback_data.startswith("agent:"))
        self.assertIn(":yes", markup[0].callback_data)

    async def test_agent_unavailable_does_not_fall_back_to_legacy_router(self):
        update, context = _update(), _context(SimpleNamespace(chat=AsyncMock(return_value="halo")))
        with patch.object(mh, "user_exists", new_callable=AsyncMock, return_value=True), \
             patch.object(mh, "route_message", new_callable=AsyncMock) as route:
            await mh.handle_message(update, context)
        route.assert_not_awaited()
        self.assertIn("belum ada perubahan data", update.message.sent[-1][0].lower())


from unittest.mock import patch  # noqa: E402


if __name__ == "__main__":
    unittest.main()
