"""Wiring regression tests for the flexible-agent update."""

import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock

from services.agent.service import AgentService
from services.ai_service import _build_agent_prompt


class WiringExtensionTests(unittest.IsolatedAsyncioTestCase):
    async def test_edit_by_name_does_not_move_stored_date(self):
        rows = [{
            "id": 21, "title": "Senam aerobik",
            "activity_dt": datetime(2026, 12, 15, 8, 0),
        }]
        ai = AsyncMock()
        ai.agent_decide.return_value = {
            "response": "oke",
            "actions": [{"tool": "activity.update", "args": {
                "target": "senam aerobik", "time": "09:00"}}],
        }
        snapshot = {
            "context.today": "2026-12-14",
            "context.who": {"user": {"timezone": "Asia/Jakarta"}},
            "context.activities": rows,
            "context.conversation": [],
        }
        result = await AgentService(ai).turn(
            123, "ubah jadwal senam aerobik jadi jam 9 pagi",
            deps={"activities_all": AsyncMock(return_value=rows)},
            snapshot=snapshot,
        )
        action = result["actions"][0]
        self.assertEqual(action["args"]["target"], "21")
        self.assertNotIn("date", action["args"])
        self.assertEqual(action["args"]["time"], "09:00")

    def test_prompt_includes_generic_context_rules(self):
        prompt = _build_agent_prompt("aku pengen senam aerobik", {})
        for phrase in (
            "intent_kind", "context.conversation", "context.who.preferences",
            "DILARANG", "food.log", "tanpa tombol konfirmasi",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, prompt)

    def test_new_callbacks_are_registered_in_main(self):
        root = Path(__file__).resolve().parent.parent
        source = (root / "main.py").read_text(encoding="utf-8")
        self.assertIn('pattern=r"^fooddel:"', source)
        self.assertIn('pattern=r"^foodcorrect:"', source)


if __name__ == "__main__":
    unittest.main()
