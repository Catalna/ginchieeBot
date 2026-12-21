"""Flow tests for tokenized agenda drafts in the agent service and Telegram handler."""

import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from services.agent.confirmation import ConfirmationLedger
from services.agent.service import AgentService
from services.agent.state import STATE_KEY, ensure_agent_state

SNAPSHOT = {
    "context.today": "2026-12-20",
    "time.local": "20 December 2026 20:00",
    "context.who": {"user": {"timezone": "Asia/Jakarta"}},
    "context.activities": [],
    "context.food": [],
    "context.conversation": [],
    "context.nutrition": {},
}


def _draft():
    return {
        "kind": "agenda",
        "updated_at": time.time(),
        "original_request": "besok mau Ujian dan Makan",
        "items": [
            {
                "ref": "A1", "title": "Ujian", "date": "2026-12-21",
                "time": "09:00",
                "field_sources": {"title": "user", "date": "user", "time": "suggested"},
            },
        ],
    }


class DraftFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_active_draft_edit_does_not_write_db(self):
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={"response": "oke", "actions": []}),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        result = await AgentService(ai).turn(
            1, "A1 jam 10", snapshot=SNAPSHOT,
            conversation_state={"draft": _draft()},
        )
        self.assertEqual(result["draft"]["items"][0]["time"], "10:00")
        self.assertEqual(result["draft"]["items"][0]["field_sources"]["time"], "user")
        self.assertTrue(result["needs_confirmation"])
        self.assertEqual(len(result["actions"]), 1)
        self.assertEqual(result["actions"][0]["tool"], "activity.create")

    async def test_edit_with_rubah_and_filler_words(self):
        draft = _draft()
        draft["items"][0]["title"] = "Jogging"
        draft["items"].append({
            "ref": "A2", "title": "Belajar", "date": "2026-12-21",
            "time": "09:00",
            "field_sources": {"title": "user", "date": "user", "time": "suggested"},
        })
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={"response": "oke", "actions": []}),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        result = await AgentService(ai).turn(
            1, "Aku mau rubah jogging jadi jam 4 sore", snapshot=SNAPSHOT,
            conversation_state={"draft": draft},
        )
        self.assertEqual(result["kind"], "proposal")
        self.assertEqual(result["draft"]["items"][0]["time"], "16:00")
        self.assertEqual(result["draft"]["items"][0]["title"], "Jogging")
        self.assertEqual(result["draft"]["items"][1]["time"], "09:00")

    async def test_affirmation_reuses_existing_draft(self):
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={"response": "oke", "actions": []}),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        result = await AgentService(ai).turn(
            1, "Boleh tuh", snapshot=SNAPSHOT,
            conversation_state={"draft": _draft()},
        )
        self.assertEqual(result["kind"], "proposal")
        self.assertEqual(len(result["actions"]), 1)

    async def test_reference_to_suggested_schedule_reuses_draft(self):
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={"response": "oke", "actions": []}),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        result = await AgentService(ai).turn(
            1, "Buatkan jadwalnya", snapshot=SNAPSHOT,
            conversation_state={"draft": _draft()},
        )
        self.assertEqual(result["kind"], "proposal")
        self.assertEqual(
            result["draft"]["items"][0]["ref"], "A1")

    async def test_suggestion_reads_existing_day_agenda(self):
        rows = [{"id": 1, "title": "Rapat",
                 "activity_dt": "2026-12-21T07:00:00"}]
        read_day = AsyncMock(return_value=rows)
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={
                "response": "oke",
                "actions": [{
                    "tool": "activity.create",
                    "args": {
                        "title": "Jogging", "date": "2026-12-21", "time": "09:00",
                        "field_sources": {
                            "title": "user", "date": "user", "time": "suggested",
                        },
                    },
                }],
            }),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        await AgentService(ai).turn(
            1, "buatkan jogging besok", snapshot=SNAPSHOT,
            deps={"activities_for_day": read_day},
        )
        prompt_snapshot = ai.agent_decide.await_args.args[1]
        self.assertEqual(
            prompt_snapshot["context.day_activities"][0]["title"], "Rapat")

    async def test_extra_commitment_shifts_suggested_time(self):
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={
                "response": "oke",
                "actions": [{
                    "tool": "activity.create",
                    "args": {
                        "title": "Jogging", "date": "2026-12-21", "time": "07:00",
                        "field_sources": {
                            "title": "user", "date": "user", "time": "suggested",
                        },
                    },
                }],
            }),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        first = await AgentService(ai).turn(
            1, "buatkan jogging besok", snapshot=SNAPSHOT)
        second = await AgentService(ai).turn(
            1, "ada kelas jam 7 pagi", snapshot=SNAPSHOT,
            conversation_state={"draft": first["draft"]})
        self.assertEqual(second["kind"], "proposal")
        self.assertEqual(second["draft"]["items"][0]["time"], "08:00")
        self.assertIn("tabrakan", second["draft"]["items"][0]["assumption_note"])

    async def test_class_range_is_captured(self):
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={
                "response": "oke",
                "actions": [{
                    "tool": "activity.create",
                    "args": {
                        "title": "Jogging", "date": "2026-12-21", "time": "07:00",
                        "field_sources": {
                            "title": "user", "date": "user", "time": "suggested",
                        },
                    },
                }],
            }),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        first = await AgentService(ai).turn(
            1, "buatkan jogging besok", snapshot=SNAPSHOT)
        second = await AgentService(ai).turn(
            1, "Aku ada kelas jam 14.30 sampai 15.00", snapshot=SNAPSHOT,
            conversation_state={"draft": first["draft"]})
        self.assertEqual(
            second["draft"]["blocked_intervals"], [["14:30", "15:00"]])

    async def test_marker_only_time_edit_keeps_title(self):
        draft = _draft()
        draft["items"][0]["title"] = "Jogging"
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={"response": "oke", "actions": []}),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        result = await AgentService(ai).turn(
            1, "Jadwal jogging sore deh", snapshot=SNAPSHOT,
            conversation_state={"draft": draft})
        self.assertEqual(result["kind"], "proposal")
        self.assertEqual(result["draft"]["items"][0]["title"], "Jogging")
        self.assertEqual(result["draft"]["items"][0]["time"], "16:00")

    async def test_pending_time_edit_followup(self):
        draft = _draft()
        draft["items"][0]["title"] = "Jogging"
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={"response": "oke", "actions": []}),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        first = await AgentService(ai).turn(
            1, "Ubah jam jogging jadi setelah kelas", snapshot=SNAPSHOT,
            conversation_state={"draft": draft})
        self.assertEqual(first["kind"], "clarification")
        self.assertEqual(first["draft"]["pending_edit"]["ref"], "A1")
        second = await AgentService(ai).turn(
            1, "jam 16.00", snapshot=SNAPSHOT,
            conversation_state={"draft": first["draft"]})
        self.assertEqual(second["kind"], "proposal")
        self.assertEqual(second["draft"]["items"][0]["time"], "16:00")
        self.assertEqual(second["draft"]["items"][0]["title"], "Jogging")
        self.assertNotIn("pending_edit", second["draft"])

    async def test_llm_clarification_is_kept_when_draft_is_ambiguous(self):
        draft = _draft()
        draft["items"].append({
            "ref": "A2", "title": "Makan", "date": "2026-12-21",
            "time": "12:00",
            "field_sources": {"title": "user", "date": "user", "time": "user"},
        })
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={"response": "mana?", "actions": []}),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        result = await AgentService(ai).turn(
            1, "agenda kedua jam 13", snapshot=SNAPSHOT,
            conversation_state={"draft": draft},
        )
        self.assertEqual(result["kind"], "proposal")
        self.assertEqual(result["draft"]["items"][1]["time"], "13:00")
        self.assertEqual(result["draft"]["items"][0]["time"], "09:00")

    async def test_build_draft_from_llm_actions(self):
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={
                "response": "oke",
                "actions": [{
                    "tool": "activity.create",
                    "args": {"title": "Ujian", "date": "2026-12-21", "time": "09:00"},
                }],
            }),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        result = await AgentService(ai).turn(1, "buatin ujian besok jam 9 pagi", snapshot=SNAPSHOT)
        self.assertEqual(result["draft"]["kind"], "agenda")
        self.assertEqual(result["draft"]["items"][0]["ref"], "A1")
        self.assertEqual(result["kind"], "proposal")


    async def test_suggested_time_becomes_draft_not_question(self):
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={
                "response": "oke",
                "actions": [{
                    "tool": "activity.create",
                    "args": {
                        "title": "Jogging", "date": "2026-12-21", "time": "06:00",
                        "field_sources": {
                            "title": "user", "date": "user", "time": "suggested",
                        },
                        "assumption_note": "waktu pagi yang lazim",
                    },
                }],
            }),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        first = await AgentService(ai).turn(
            1, "buatkan agenda jogging besok", snapshot=SNAPSHOT)
        self.assertEqual(first["kind"], "clarification")
        self.assertIn("belum tercatat", first["clarification"]["question"])
        second = await AgentService(ai).turn(
            1, "tidak ada", snapshot=SNAPSHOT,
            conversation_state={"draft": first["draft"]})
        self.assertEqual(second["kind"], "proposal")
        self.assertEqual(
            second["draft"]["items"][0]["field_sources"]["time"], "suggested")
        self.assertIn("saran", second["preview"])


class DraftStateTests(unittest.TestCase):
    def test_agenda_draft_expires_after_ten_minutes(self):
        state = {
            "phase": "IDLE",
            "draft": {"kind": "agenda", "updated_at": time.time() - 601, "items": []},
            "clarification": None,
            "started_at": time.time(),
            "ledger": ConfirmationLedger(),
        }
        wrapped = {STATE_KEY: state}
        result = ensure_agent_state(wrapped)
        self.assertIsNone(result["draft"])

    def test_fresh_agenda_draft_survives(self):
        draft = _draft()
        state = {
            "phase": "IDLE", "draft": draft, "clarification": None,
            "started_at": time.time(), "ledger": ConfirmationLedger(),
        }
        wrapped = {STATE_KEY: state}
        result = ensure_agent_state(wrapped)
        self.assertEqual(result["draft"]["items"][0]["ref"], "A1")


class DraftHandlerTests(unittest.IsolatedAsyncioTestCase):
    def _update(self):
        return SimpleNamespace(
            message=SimpleNamespace(reply_text=AsyncMock()),
            effective_user=SimpleNamespace(id=1),
            effective_chat=SimpleNamespace(id=1),
            callback_query=None,
        )

    async def test_draft_survives_proposal(self):
        import bot.handlers.message_handler as mh

        result = {
            "kind": "proposal", "response": "draft", "preview": "draft preview",
            "token": "t", "revision": 1, "draft": _draft(), "actions": [],
        }
        update = self._update()
        context = SimpleNamespace(user_data={}, bot_data={})
        with patch("services.agent.service.AgentService.turn",
                   new_callable=AsyncMock, return_value=result), \
             patch.object(mh, "_remember", new_callable=AsyncMock):
            handled = await mh._try_agent_turn(
                update, context, 1, "besok ujian", AsyncMock())
        self.assertTrue(handled)
        self.assertEqual(
            context.user_data[STATE_KEY]["draft"]["kind"], "agenda")

    async def test_draft_is_cleared_after_confirm(self):
        import bot.handlers.message_handler as mh

        context = SimpleNamespace(user_data={}, bot_data={})
        state = ensure_agent_state(context.user_data)
        entry = state["ledger"].create(1, [{
            "tool": "activity.create",
            "args": {"title": "Ujian", "date": "2026-12-21", "time": "09:00"},
        }])
        state["draft"] = _draft()
        query = SimpleNamespace(
            data=f"agent:{entry['token']}:{entry['revision']}:yes",
            answer=AsyncMock(), edit_message_text=AsyncMock(),
        )
        update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=1))
        with patch("services.agent.confirmation.execute_action",
                   new_callable=AsyncMock, return_value="jadwal tersimpan"), \
             patch.object(mh, "_remember", new_callable=AsyncMock):
            await mh.handle_agent_confirm(update, context)
        self.assertIsNone(context.user_data[STATE_KEY]["draft"])


if __name__ == "__main__":
    unittest.main()
