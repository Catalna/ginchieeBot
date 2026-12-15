"""Regression tests for the consistency clean-up pass (unit, hints, wiring)."""

import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from services.agent.agenda_report import (
    agenda_report_day,
    is_agenda_list_question,
)
from services.agent.resolver import resolve_activity_targets
from services.agent.service import AgentService
from services.agent.tools import validate_tool_call


class FoodUnitTests(unittest.TestCase):
    def test_unit_becomes_grams_when_grams_are_missing(self):
        ok, error, cleaned = validate_tool_call(
            "food.log", {"items": [{"food": "pizza", "unit": "potong"}]})
        self.assertTrue(ok, error)
        self.assertEqual(cleaned["items"][0]["unit"], "potong")
        self.assertEqual(cleaned["items"][0]["grams"], 120.0)

    def test_explicit_grams_win_over_unit(self):
        ok, _, cleaned = validate_tool_call(
            "food.log", {"items": [{"food": "nasi", "unit": "porsi", "grams": 150}]})
        self.assertTrue(ok)
        self.assertEqual(cleaned["items"][0]["grams"], 150.0)

    def test_unit_alias_is_normalised(self):
        ok, _, cleaned = validate_tool_call(
            "food.log", {"items": [{"food": "ayam", "unit": "Potongan"}]})
        self.assertTrue(ok)
        self.assertEqual(cleaned["items"][0]["unit"], "potong")
        self.assertEqual(cleaned["items"][0]["grams"], 120.0)

    def test_impossible_grams_fall_back_to_a_sane_portion(self):
        for value in (0, -50, 99999, "banyak"):
            with self.subTest(value=value):
                ok, _, cleaned = validate_tool_call(
                    "food.log", {"items": [{"food": "nasi", "grams": value}]})
                self.assertTrue(ok)
                self.assertEqual(cleaned["items"][0]["grams"], 100.0)

    def test_unknown_unit_uses_default_portion(self):
        ok, _, cleaned = validate_tool_call(
            "food.log", {"items": [{"food": "soto", "unit": "centong"}]})
        self.assertTrue(ok)
        self.assertEqual(cleaned["items"][0]["unit"], "centong")
        self.assertEqual(cleaned["items"][0]["grams"], 100.0)

    def test_macros_and_negative_guards_still_apply(self):
        ok, error, _ = validate_tool_call(
            "food.log", {"items": [{"food": "nasi", "calories": -1}]})
        self.assertFalse(ok)
        self.assertEqual(error, "invalid_calories")

        ok, _, cleaned = validate_tool_call("food.log", {"items": [{
            "food": "nasi", "grams": 150, "calories": 195,
            "protein_g": 4, "carbs_g": 42, "fat_g": 0.5,
        }]})
        self.assertTrue(ok)
        self.assertEqual(cleaned["items"][0]["calories"], 195.0)

    def test_food_correct_accepts_portions_and_macros(self):
        ok, error, cleaned = validate_tool_call("food.correct", {
            "target": "17",
            "items": [{"food": "nasi", "unit": "porsi", "calories": 210}],
        })
        self.assertTrue(ok, error)
        item = cleaned["items"][0]
        self.assertEqual(item["grams"], 200.0)
        self.assertEqual(item["calories"], 210.0)

    def test_food_correct_requires_replacement_items(self):
        ok, error, _ = validate_tool_call("food.correct", {"target": "17"})
        self.assertFalse(ok)
        self.assertEqual(error, "missing_items")

    def test_metric_units_are_converted(self):
        ok, _, cleaned = validate_tool_call(
            "food.log", {"items": [{"food": "susu", "unit": "ml"}]})
        self.assertTrue(ok)
        self.assertEqual(cleaned["items"][0]["grams"], 1.0)

    def test_dropped_food_action_asks_for_detail(self):
        from services.agent.decision import normalize_decision

        decision = normalize_decision(
            {"response": "siap", "actions": [{"tool": "food.log", "args": {"items": []}}]},
            message="aku makan tadi",
        )
        self.assertEqual(decision["kind"], "clarification")
        self.assertIn("porsinya", decision["clarification"]["question"])

    def test_food_row_detail_shows_the_spoken_unit(self):
        from services.agent.confirmation import _food_row_detail

        line = _food_row_detail({
            "food_name": "mie ayam", "amount_g": 250, "unit": "porsi",
            "calories": 480, "protein_g": 22, "carbs_g": 60, "fat_g": 16,
        })
        self.assertIn("250g, porsi", line)
        self.assertIn("480 kcal", line)

    def test_gram_rows_do_not_repeat_the_unit(self):
        from services.agent.confirmation import _food_row_detail

        line = _food_row_detail({
            "food_name": "nasi", "amount_g": 150, "unit": "gram",
            "calories": 195,
        })
        self.assertIn("(150g)", line)
        self.assertNotIn("gram)", line)


class DateHintTests(unittest.IsolatedAsyncioTestCase):
    def test_validator_keeps_natural_language_hint(self):
        ok, error, cleaned = validate_tool_call(
            "activity.update", {"target": "jogging", "date_hint": "besok"})
        self.assertTrue(ok, error)
        self.assertEqual(cleaned["date_hint"], "besok")

    def test_validator_rejects_impossible_iso_hint(self):
        ok, error, _ = validate_tool_call(
            "activity.update", {"target": "jogging", "date_hint": "2026-99-99"})
        self.assertFalse(ok)
        self.assertEqual(error, "invalid_date_hint")

    async def test_resolver_uses_user_day_for_relative_hint(self):
        rows = [
            {"id": 1, "title": "Jogging", "activity_dt": datetime(2026, 12, 15, 6, 0)},
            {"id": 2, "title": "Jogging", "activity_dt": datetime(2026, 12, 16, 6, 0)},
        ]
        snapshot = {"context.activities": rows, "context.today": "2026-12-14"}
        actions, clarification = await resolve_activity_targets(
            1,
            [{"tool": "activity.update", "args": {
                "target": "jogging", "date_hint": "besok", "time": "07:00"}}],
            {"activities_all": AsyncMock(return_value=rows)},
            snapshot,
        )
        self.assertIsNone(clarification)
        self.assertEqual(actions[0]["args"]["target"], "1")

    async def test_resolver_still_uses_iso_hint(self):
        rows = [
            {"id": 1, "title": "Jogging", "activity_dt": datetime(2026, 12, 15, 6, 0)},
            {"id": 2, "title": "Jogging", "activity_dt": datetime(2026, 12, 16, 6, 0)},
        ]
        actions, _ = await resolve_activity_targets(
            1,
            [{"tool": "activity.update", "args": {
                "target": "jogging", "date_hint": "2026-12-16"}}],
            {"activities_all": AsyncMock(return_value=rows)},
            {"context.activities": rows, "context.today": "2026-12-14"},
        )
        self.assertEqual(actions[0]["args"]["target"], "2")

    async def test_resolver_ignores_unparseable_hint(self):
        rows = [
            {"id": 1, "title": "Jogging", "activity_dt": datetime(2026, 12, 15, 6, 0)},
        ]
        actions, clarification = await resolve_activity_targets(
            1,
            [{"tool": "activity.update", "args": {
                "target": "jogging", "date_hint": "suatu hari"}}],
            {"activities_all": AsyncMock(return_value=rows)},
            {"context.activities": rows, "context.today": "2026-12-14"},
        )
        self.assertIsNone(clarification)
        self.assertEqual(actions[0]["args"]["target"], "1")


class AgendaQuestionDetectionTests(unittest.IsolatedAsyncioTestCase):
    def test_plain_ada_jadwal_is_a_list_question(self):
        self.assertTrue(is_agenda_list_question("ada jadwal"))
        self.assertTrue(is_agenda_list_question("Besok ada jadwal apa saja?"))

    def test_possessive_agenda_questions_are_list_questions(self):
        for message in ("jadwalku apa aja?", "agendanya besok apa?"):
            with self.subTest(message=message):
                self.assertTrue(is_agenda_list_question(message))

    def test_creation_and_edit_intents_are_not_list_questions(self):
        for message in (
            "agenda OSD besok jam 9",
            "buatin agenda jogging besok jam 6",
            "hapus agenda yang tadi",
        ):
            with self.subTest(message=message):
                self.assertFalse(is_agenda_list_question(message))

    def test_agenda_report_day_matches_the_question(self):
        snapshot = {"context.today": "2026-12-14"}
        self.assertEqual(
            agenda_report_day("besok ada jadwal apa saja?", snapshot),
            "2026-12-15",
        )
        self.assertEqual(agenda_report_day("ada jadwal", snapshot), None)
        self.assertEqual(
            agenda_report_day("agenda OSD besok jam 9", snapshot), None)

    async def test_plain_ada_jadwal_renders_the_bubble(self):
        snapshot = {
            "context.today": "2026-12-14",
            "context.activities": [{
                "id": 1, "title": "Jogging",
                "activity_dt": datetime(2026, 12, 15, 6, 0),
            }],
            "context.who": {"user": {"timezone": "Asia/Jakarta"}},
        }
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={"response": "ini", "actions": []}),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        result = await AgentService(ai).turn(
            123, "ada jadwal", deps={}, snapshot=snapshot)
        self.assertEqual(result["kind"], "answer")
        self.assertIn("Berikut untuk planning kita kedepannya:", result["response"])
        self.assertIn("Jogging", result["response"])


class VerifiedFoodReplyTests(unittest.IsolatedAsyncioTestCase):
    def _update(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        return SimpleNamespace(message=message), message

    async def test_verified_food_save_keeps_its_claim(self):
        import bot.handlers.message_handler as mh

        update, message = self._update()
        context = SimpleNamespace(user_data={}, bot_data={})
        result = {
            "kind": "answer",
            "response": "mantap, sudah aku catat ya\n\n✅ Tercatat (perkiraan): nasi",
            "claims_saved": True,
            "food_action_keyboard": [7],
        }
        ai = SimpleNamespace(agent_decide=AsyncMock())
        with patch("services.agent.service.AgentService.turn",
                   new_callable=AsyncMock, return_value=result), \
             patch.object(mh, "_remember", new_callable=AsyncMock):
            handled = await mh._try_agent_turn(
                update, context, 123, "aku makan nasi", ai)
        self.assertTrue(handled)
        sent = message.reply_text.await_args.args[0]
        self.assertIn("Tercatat", sent)
        self.assertNotIn("belum menyimpan", sent.lower())

    async def test_unexecuted_claim_is_still_corrected(self):
        import bot.handlers.message_handler as mh

        update, message = self._update()
        context = SimpleNamespace(user_data={}, bot_data={})
        result = {
            "kind": "answer",
            "response": "sudah aku simpan ya",
            "claims_saved": True,
        }
        ai = SimpleNamespace(agent_decide=AsyncMock())
        with patch("services.agent.service.AgentService.turn",
                   new_callable=AsyncMock, return_value=result), \
             patch.object(mh, "_remember", new_callable=AsyncMock):
            await mh._try_agent_turn(update, context, 123, "agenda besok", ai)
        self.assertIn("belum menyimpan", message.reply_text.await_args.args[0].lower())

    async def test_low_confidence_food_offers_correction(self):
        snapshot = {
            "context.today": "2026-12-14",
            "context.who": {"user": {"timezone": "Asia/Jakarta"}},
            "context.activities": [],
            "context.conversation": [],
        }
        ai = AsyncMock()
        ai.agent_decide.return_value = {
            "response": "oke",
            "actions": [{"tool": "food.log", "args": {
                "items": [{"food": "makanan misterius", "grams": 250}]}}],
        }
        immediate = {
            "detail": "makanan misterius (250g) — 300 kcal · P 10g · K 30g · L 12g",
            "items": [{"id": 9}],
            "ids": [9],
            "low_confidence": True,
        }
        with patch("services.agent.confirmation.execute_action",
                   new_callable=AsyncMock, return_value=immediate):
            result = await AgentService(ai).turn(
                123, "aku makan makanan misterius", snapshot=snapshot)
        self.assertIn("koreksi", result["response"])
        self.assertTrue(result["claims_saved"])


if __name__ == "__main__":
    unittest.main()
