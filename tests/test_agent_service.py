import unittest
from unittest.mock import AsyncMock

from services.agent.service import AgentService


class AgentServiceTests(unittest.IsolatedAsyncioTestCase):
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
