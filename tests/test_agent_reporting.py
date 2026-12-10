import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot.handlers.message_handler as mh
from services.agent.confirmation import ConfirmationLedger
from services.ai_service import _build_agent_prompt


class AgentReportingTests(unittest.IsolatedAsyncioTestCase):
    async def test_model_saved_claim_is_corrected(self):
        ai = SimpleNamespace(agent_decide=AsyncMock(return_value={
            "response": "siap, aku simpan sekarang jadwalnya ya",
            "actions": [],
        }))
        update = SimpleNamespace(
            message=SimpleNamespace(text="agenda OSD besok jam 9", sent=[], reply_text=AsyncMock()),
            effective_user=SimpleNamespace(id=123),
            effective_chat=SimpleNamespace(id=123),
        )
        update.message.reply_text = AsyncMock(side_effect=lambda text, **kw: update.message.sent.append(text))
        context = SimpleNamespace(
            user_data={},
            bot_data={"ai_service": ai},
            bot=SimpleNamespace(send_chat_action=AsyncMock()),
        )
        with patch.object(mh, "user_exists", new_callable=AsyncMock, return_value=True), \
             patch.object(mh, "save_conversation", new_callable=AsyncMock), \
             patch("services.agent.service._default_deps", return_value={
                 "user": AsyncMock(return_value=({}, {})),
                 "preferences": AsyncMock(return_value={}),
                 "activities": AsyncMock(return_value=[]),
                 "food": AsyncMock(return_value=[]),
                 "nutrition": AsyncMock(return_value={}),
                 "conversations": AsyncMock(return_value=[]),
                 "today": AsyncMock(return_value="2026-12-11"),
                 "now": AsyncMock(return_value="19:00 WIB"),
             }):
            await mh.handle_message(update, context)
        self.assertIn("belum menyimpan", update.message.sent[-1].lower())

    async def test_ledger_is_reused_from_user_data(self):
        ai = SimpleNamespace(agent_decide=AsyncMock(return_value={
            "response": "oke", "actions": [
                {"tool": "activity.create", "args": {
                    "title": "OSD", "date": "2026-12-11", "time": "09:00"
                }}
            ],
        }))
        context = SimpleNamespace(
            user_data={mh.KEY_AGENT_LEDGER: ConfirmationLedger()},
            bot_data={"ai_service": ai},
            bot=SimpleNamespace(send_chat_action=AsyncMock()),
        )
        ledger = context.user_data[mh.KEY_AGENT_LEDGER]
        with patch("services.agent.service._default_deps", return_value={
            "user": AsyncMock(return_value=({}, {})),
            "preferences": AsyncMock(return_value={}),
            "activities": AsyncMock(return_value=[]),
            "food": AsyncMock(return_value=[]),
            "nutrition": AsyncMock(return_value={}),
            "conversations": AsyncMock(return_value=[]),
            "today": AsyncMock(return_value="2026-12-11"),
            "now": AsyncMock(return_value="19:00 WIB"),
        }):
            from services.agent.service import AgentService
            agent = AgentService(ai)
            agent.ledger = ledger
            decision = await agent.turn(123, "agenda OSD besok jam 9")
        self.assertIs(context.user_data[mh.KEY_AGENT_LEDGER], ledger)
        self.assertIn(decision["token"], [e["token"] for e in ledger.entries.values()])

    def test_prompt_forbids_false_saved_claims(self):
        prompt = _build_agent_prompt("agenda besok", {})
        self.assertIn("belum", prompt.lower())
        self.assertIn("konfirmasi", prompt.lower())
        self.assertIn("jangan mengklaim", prompt.lower())


if __name__ == "__main__":
    unittest.main()
