import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot.handlers.message_handler as mh
from services.agent.confirmation import ConfirmationLedger
from services.agent.decision import normalize_decision
from services.ai_service import _build_agent_prompt


class AgentReportingTests(unittest.IsolatedAsyncioTestCase):
    def test_success_claim_variants_are_detected(self):
        for text in (
            "berhasil: atur jadwal makan",
            "Sudah tercatat ya",
            "aku sudah menghapus jadwal",
        ):
            with self.subTest(text=text):
                self.assertTrue(mh._claims_saved(text))

    def test_structured_saved_claim_flag_is_sanitized(self):
        decision = normalize_decision({
            "response": "rencana sudah selesai",
            "actions": [],
            "claims_saved": True,
        })

        self.assertTrue(decision["claims_saved"])

    async def test_preview_is_not_mistaken_for_a_saved_claim(self):
        preview = ConfirmationLedger.render_preview([{
            "tool": "activity.create",
            "args": {
                "title": "jogging",
                "date": "2026-12-11",
                "time": "06:00",
            },
        }])
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(message=message)
        context = SimpleNamespace(user_data={}, bot_data={})
        result = {
            "kind": "proposal",
            "response": "berhasil, jadwalnya aku simpan",
            "preview": preview,
            "token": "test-token",
            "revision": 1,
        }
        ai = SimpleNamespace(agent_decide=AsyncMock())
        with patch("services.agent.service.AgentService.turn", new_callable=AsyncMock, return_value=result):
            with patch.object(mh, "_remember", new_callable=AsyncMock):
                handled = await mh._try_agent_turn(update, context, 123, "buat jadwal jogging", ai)

        self.assertTrue(handled)
        sent = message.reply_text.await_args.args[0]
        self.assertEqual(sent, preview)
        self.assertNotIn("Aku belum menyimpan apa pun", sent)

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
            user_data={mh.KEY_AGENT_STATE: {
                "phase": "IDLE", "ledger": ConfirmationLedger()
            }},
            bot_data={"ai_service": ai},
            bot=SimpleNamespace(send_chat_action=AsyncMock()),
        )
        ledger = context.user_data[mh.KEY_AGENT_STATE]["ledger"]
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
        self.assertIs(context.user_data[mh.KEY_AGENT_STATE]["ledger"], ledger)
        self.assertIn(decision["token"], [e["token"] for e in ledger.entries.values()])

    def test_prompt_forbids_false_saved_claims(self):
        prompt = _build_agent_prompt("agenda besok", {})
        self.assertIn("belum", prompt.lower())
        self.assertIn("konfirmasi", prompt.lower())
        self.assertIn("jangan mengklaim", prompt.lower())


if __name__ == "__main__":
    unittest.main()
