import unittest
from unittest.mock import AsyncMock

from services.agent.service import AgentService


class AgentServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_agenda_question_reads_all_rows_for_requested_day(self):
        activities = [
            {"id": i, "title": f"event-{i}", "activity_dt": f"2026-12-11T0{i}:00:00+07:00"}
            for i in range(1, 7)
        ]
        read_day = AsyncMock(return_value=activities)
        ai = AsyncMock()
        ai.agent_decide.return_value = {"response": "jadwalnya jam berapa?", "actions": []}

        result = await AgentService(ai).turn(
            123,
            "Besok ada jadwal apa saja?",
            deps={
                "today": AsyncMock(return_value="2026-12-10"),
                "activities_for_day": read_day,
            },
        )

        read_day.assert_awaited_once_with(123, "2026-12-11")
        self.assertIn("event-6", result["response"])

    async def test_clarification_draft_is_injected_into_next_turn_context(self):
        ai = AsyncMock()
        ai.agent_decide.return_value = {"response": "jam berapa?", "actions": []}
        state = {
            "phase": "CLARIFYING",
            "draft": {"original_request": "buat jadwal jogging dan makan besok"},
            "clarification": {"question": "Jam berapa?"},
        }

        await AgentService(ai).turn(123, "jam 6 pagi", snapshot={}, conversation_state=state)

        snapshot = ai.agent_decide.await_args.args[1]
        self.assertEqual(snapshot["context.agent_state"]["draft"], state["draft"])

    async def test_agenda_report_uses_stored_activity_datetime(self):
        ai = AsyncMock()
        ai.agent_decide.return_value = {
            "response": "Agenda kamu jam enam pagi.",
            "actions": [{"tool": "context.activities", "args": {}}],
        }
        snapshot = {
            "time.local": "11 Dec 2026 07:00",
            "context.today": "2026-12-10",
            "context.who": {"user": {"timezone": "Asia/Jakarta"}},
            "context.activities": [{
                "title": "Jogging",
                "activity_dt": "2026-12-11T06:00:00+07:00",
            }],
            "context.food": [],
            "context.nutrition": {},
            "context.conversation": [],
        }
        result = await AgentService(ai).turn(
            123,
            "Besok ada jadwal apa saja?",
            snapshot=snapshot,
            deps={
                "activities_for_day": AsyncMock(return_value=snapshot["context.activities"])
            },
        )

        self.assertIn("06:00", result["response"])
        self.assertNotIn("jam enam pagi", result["response"])

    async def test_agenda_query_cannot_turn_into_a_write_proposal(self):
        ai = AsyncMock()
        ai.agent_decide.return_value = {
            "response": "Aku akan membuat agenda besok.",
            "actions": [{
                "tool": "activity.create",
                "args": {
                    "title": "agenda besok",
                    "date": "2026-12-11",
                    "time": "08:00",
                },
            }],
        }
        snapshot = {
            "context.today": "2026-12-10",
            "context.who": {"user": {"timezone": "Asia/Jakarta"}},
            "context.activities": [],
        }

        result = await AgentService(ai).turn(
            123,
            "Besok ada jadwal apa saja?",
            snapshot=snapshot,
            deps={"activities_for_day": AsyncMock(return_value=[])},
        )

        self.assertEqual(result["kind"], "answer")
        self.assertFalse(result["needs_confirmation"])
        self.assertEqual(result["actions"], [])
        self.assertIn("belum ada agenda tersimpan", result["response"].lower())

    async def test_gathered_user_and_profile_are_unpacked(self):
        # The default `user` dependency uses asyncio.gather(), which returns a
        # LIST. A real snapshot must not hand that list to code expecting a
        # user dict (timezone lookup in Step 2, bubble rendering, etc.).
        ai = AsyncMock()
        ai.agent_decide.return_value = {"response": "halo", "actions": []}
        deps = {
            "user": AsyncMock(return_value=[
                {"name": "Ayy", "timezone": "Asia/Jakarta"},
                {"calories": 2000},
            ]),
            "today": AsyncMock(return_value="2026-12-16"),
        }

        result = await AgentService(ai).turn(123, "halo", deps=deps)

        self.assertEqual(result["kind"], "answer")
        who = result["snapshot"]["context.who"]
        self.assertEqual(who["user"]["timezone"], "Asia/Jakarta")
        self.assertEqual(who["profile"]["calories"], 2000)

    async def test_turn_uses_one_llm_call(self):
        ai = AsyncMock()
        ai.agent_decide.return_value = {"response": "halo", "actions": []}
        deps = {
            "user": AsyncMock(return_value={"name": "Ayy"}),
            "preferences": AsyncMock(return_value={}),
            "activities": AsyncMock(return_value=[]),
            "food": AsyncMock(return_value=[]),
            "nutrition": AsyncMock(return_value={}),
            "conversations": AsyncMock(return_value=[]),
            "today": AsyncMock(return_value="2026-12-11"),
            "now": AsyncMock(return_value="2026-12-11 07:00 WIB"),
        }
        svc = AgentService(ai)
        result = await svc.turn(123, "halo", deps=deps)
        self.assertEqual(result["kind"], "answer")
        self.assertEqual(result["response"], "halo")
        self.assertEqual(ai.agent_decide.await_count, 1)
        self.assertIn("time.local", result["snapshot"])

    async def test_proposal_creates_ledger_entry(self):
        ai = AsyncMock()
        ai.agent_decide.return_value = {"response": "mau disimpan?", "actions": [
            {"tool": "activity.create", "args": {
                "title": "lari", "date": "2026-12-11", "time": "07:00"
            }}
        ]}
        deps = {
            "user": AsyncMock(return_value={}),
            "preferences": AsyncMock(return_value={}),
            "activities": AsyncMock(return_value=[]),
            "food": AsyncMock(return_value=[]),
            "nutrition": AsyncMock(return_value={}),
            "conversations": AsyncMock(return_value=[]),
            "today": AsyncMock(return_value="2026-12-11"),
            "now": AsyncMock(return_value="2026-12-11 07:00 WIB"),
        }
        svc = AgentService(ai)
        result = await svc.turn(123, "buatin agenda lari besok jam 7", deps=deps)
        self.assertEqual(result["kind"], "proposal")
        self.assertTrue(result["needs_confirmation"])
        self.assertIn("token", result)
        self.assertEqual(result["revision"], 1)

    async def test_snapshot_is_bounded(self):
        ai = AsyncMock()
        ai.agent_decide.return_value = {"response": "oke", "actions": []}
        deps = {
            "user": AsyncMock(return_value={"name": "Ayy"}),
            "preferences": AsyncMock(return_value={"jam_olahraga": "18:00"}),
            "activities": AsyncMock(return_value=[{"title": f"a{i}"} for i in range(20)]),
            "food": AsyncMock(return_value=[{"food_name": f"f{i}"} for i in range(20)]),
            "nutrition": AsyncMock(return_value={"calories": 100}),
            "conversations": AsyncMock(return_value=[{"role": "user", "content": "hi"}] * 20),
            "today": AsyncMock(return_value="2026-12-11"),
            "now": AsyncMock(return_value="2026-12-11 07:00 WIB"),
        }
        svc = AgentService(ai)
        result = await svc.turn(1, "halo", deps=deps)
        snapshot = result["snapshot"]["time.local"]
        self.assertIsNotNone(snapshot)
        sent = ai.agent_decide.await_args.args[1]
        self.assertLessEqual(len(sent["context.activities"]), 5)
        self.assertLessEqual(len(sent["context.food"]), 5)
        self.assertLessEqual(len(sent["context.conversation"]), 3)


if __name__ == "__main__":
    unittest.main()
