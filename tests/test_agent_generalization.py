"""Prove the agent works with names outside the spec's illustration examples."""

import unittest
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from services.agent.decision import normalize_decision
from services.agent.date_parser import resolve_date_expression
from services.agent.resolver import resolve_activity_targets


FOODS = ("mie ayam", "rendang", "salad buah")
ACTIVITIES = ("senam aerobik", "rapat tim", "konsultasi dokter")


class GeneralizationTests(unittest.IsolatedAsyncioTestCase):
    def test_classification_with_unlisted_activities(self):
        for title in ACTIVITIES:
            with self.subTest(title=title):
                result = normalize_decision(
                    {"actions": [{"tool": "activity.create", "args": {
                        "title": title, "date": "2026-12-16", "time": "08:00"}}]},
                    message=f"bikinin jadwal {title} besok jam 8 pagi",
                )
                self.assertEqual(len(result["actions"]), 1)
                self.assertEqual(result["actions"][0]["args"]["title"], title)

    def test_mention_with_unlisted_activity_is_not_saved(self):
        for title in ACTIVITIES:
            with self.subTest(title=title):
                result = normalize_decision(
                    {"actions": [{"tool": "activity.create", "args": {
                        "title": title, "date": "2026-12-16", "time": "08:00"}}]},
                    message=f"aku pengen {title}",
                )
                self.assertEqual(result["actions"], [])

    async def test_estimation_with_unlisted_foods(self):
        import json

        from nutrition.parser import parse_food_from_llm

        class AI:
            def __init__(self, name):
                self.name = name

            async def generate_raw(self, prompt):
                return json.dumps([{
                    "food": self.name, "amount_g": 200,
                    "calories": 350, "protein_g": 15,
                    "carbs_g": 40, "fat_g": 12,
                }])

        for food in FOODS:
            with self.subTest(food=food):
                items = await parse_food_from_llm(f"aku makan {food}", AI(food))
                self.assertEqual(items[0].food_name, food)
                self.assertEqual(items[0].calories, 350)

    async def test_resolver_with_unlisted_names_and_vague_reference(self):
        rows = [
            {"id": 21, "title": "Senam aerobik", "activity_dt": datetime(2026, 12, 16, 8, 0)},
            {"id": 22, "title": "Rapat tim", "activity_dt": datetime(2026, 12, 17, 10, 0)},
        ]
        deps = {"activities_all": AsyncMock(return_value=rows)}
        snapshot = {
            "context.activities": rows,
            "context.conversation": [
                {"role": "model", "content": "ingat rapat tim jam 10 ya"},
            ],
        }
        actions, _ = await resolve_activity_targets(
            1,
            [{"tool": "activity.update", "args": {"target": "yang tadi", "time": "11:00"}}],
            deps, snapshot,
        )
        self.assertEqual(actions[0]["args"]["target"], "22")

    def test_echo_rejection_with_arbitrary_assistant_text(self):
        echoed = "wah, besok ada senam aerobik jam 7 ya, semangat!"
        result = normalize_decision(
            {"actions": [{"tool": "activity.create", "args": {
                "title": echoed, "date": "2026-12-16", "time": "07:00"}}]},
            message="iya",
            snapshot={"context.conversation": [
                {"role": "model", "content": echoed}]},
        )
        self.assertEqual(result["actions"], [])

    def test_date_parser_uses_language_grammar_not_examples(self):
        parsed = resolve_date_expression(
            "rapat tim rabu jam 9", date(2026, 12, 14), datetime(2026, 12, 14, 19, 0))
        self.assertEqual(parsed.value, "2026-12-16")

    def test_agent_modules_have_no_hardcoded_example_branches(self):
        root = Path(__file__).resolve().parent.parent
        modules = (
            "services/agent/date_parser.py", "services/agent/resolver.py",
            "services/agent/decision.py", "services/agent/service.py",
            "services/agent/agenda_report.py",
        )
        banned = ("pizza", "bakpia", "jogging")
        for relative in modules:
            source = (root / relative).read_text(encoding="utf-8")
            for word in banned:
                with self.subTest(module=relative, word=word):
                    self.assertNotIn(word, source.casefold())


if __name__ == "__main__":
    unittest.main()
