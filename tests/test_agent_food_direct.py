"""Tests for immediate food logging, estimation and cross-check."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from nutrition.parser import ParsedFoodItem, parse_food_from_llm
from nutrition.food_database import FOOD_DB


class FakeAI:
    def __init__(self, payload):
        self.payload = payload
        self.prompts = []

    async def generate_raw(self, prompt):
        self.prompts.append(prompt)
        return json.dumps(self.payload)


class FoodEstimationTests(unittest.IsolatedAsyncioTestCase):
    async def test_arbitrary_food_is_estimated_generically(self):
        ai = FakeAI([{
            "food": "mie ayam", "amount_g": 250, "unit": "porsi",
            "calories": 480, "protein_g": 22.0, "carbs_g": 60.0, "fat_g": 16.0,
        }])
        items = await parse_food_from_llm("aku makan mie ayam 1 porsi", ai)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].food_name, "mie ayam")
        self.assertEqual(items[0].calories, 480)
        self.assertEqual(items[0].estimate_confidence, "medium")
        self.assertIn("mie ayam", ai.prompts[0])

    async def test_prompt_forbids_generic_number(self):
        ai = FakeAI([])
        await parse_food_from_llm("aku makan rendang 2 potong", ai)
        prompt = ai.prompts[0]
        self.assertIn("DILARANG", prompt)
        self.assertIn("perkiraan", prompt.lower())

    def test_fallback_entries_exist(self):
        for name in ("pizza", "bakpia", "nasi goreng shainghai"):
            with self.subTest(name=name):
                self.assertIn(name, FOOD_DB)
                self.assertGreater(FOOD_DB[name]["calories"], 0)

    async def test_log_with_estimates_fills_all_items(self):
        from services import nutrition_service as ns

        items = [ParsedFoodItem("salad buah", 200, "porsi", "200g")]
        estimates = [ParsedFoodItem(
            "salad buah", 200, "porsi", "200g",
            calories=120, protein_g=2.0, carbs_g=25.0, fat_g=1.0)]
        logged = [{"id": 7, "food_name": "salad buah", "calories": 120}]

        with patch.object(ns, "parse_food_from_llm", new_callable=AsyncMock, return_value=estimates), \
             patch.object(ns, "log_food_items", new_callable=AsyncMock, return_value=logged), \
             patch.object(ns, "get_food_logs_by_ids", new_callable=AsyncMock, return_value=logged):
            result = await ns.log_food_with_estimates(1, items, ai_service=FakeAI([]))
        self.assertEqual(result, logged)
        self.assertEqual(items[0].calories, 120)

    async def test_cross_check_failure_raises(self):
        from services import nutrition_service as ns

        items = [ParsedFoodItem("nasi kerabu", 200, "porsi", "200g", calories=300)]
        logged = [{"id": 9, "food_name": "nasi kerabu", "calories": 300}]
        with patch.object(ns, "parse_food_from_llm", new_callable=AsyncMock, return_value=[]), \
             patch.object(ns, "log_food_items", new_callable=AsyncMock, return_value=logged), \
             patch.object(ns, "get_food_logs_by_ids", new_callable=AsyncMock, return_value=[]):
            with self.assertRaises(ValueError):
                await ns.log_food_with_estimates(1, items, ai_service=FakeAI([]))


class ImmediateFoodExecutionTests(unittest.IsolatedAsyncioTestCase):
    def _snapshot(self):
        return {
            "context.today": "2026-12-14",
            "context.who": {"user": {"timezone": "Asia/Jakarta"}},
            "context.activities": [],
            "context.conversation": [],
        }

    async def test_food_log_executes_without_confirmation(self):
        from services.agent.service import AgentService

        ai = AsyncMock()
        ai.agent_decide.return_value = {
            "response": "mantap!",
            "actions": [{
                "tool": "food.log",
                "args": {"items": [{"food": "pizza reguler", "grams": 510}]},
            }],
        }
        fake = {
            "detail": "pizza reguler (510g) — 1350 kcal · P 56g · K 168g · L 51g",
            "items": [{"id": 7}],
            "ids": [7],
        }
        with patch(
            "services.agent.confirmation.execute_action",
            new_callable=AsyncMock, return_value=fake,
        ):
            result = await AgentService(ai).turn(
                123, "aku makan pizza reguler 6 potong, hitung kalorinya",
                snapshot=self._snapshot())
        self.assertFalse(result["needs_confirmation"])
        self.assertEqual(result["kind"], "answer")
        self.assertIn("1350 kcal", result["response"])
        self.assertIn("Tercatat", result["response"])
        self.assertEqual(result["food_action_keyboard"], [7])

    async def test_failed_food_log_is_not_claimed_as_saved(self):
        from services.agent.service import AgentService

        ai = AsyncMock()
        ai.agent_decide.return_value = {
            "response": "mantap!",
            "actions": [{
                "tool": "food.log",
                "args": {"items": [{"food": "rendang", "grams": 200}]},
            }],
        }
        with patch(
            "services.agent.confirmation.execute_action",
            new_callable=AsyncMock, side_effect=ValueError("cross-check gagal"),
        ):
            result = await AgentService(ai).turn(
                123, "aku makan rendang 2 potong, hitung kalorinya",
                snapshot=self._snapshot())
        self.assertIn("Gagal menyimpan", result["response"])
        self.assertNotIn("✅ Tercatat", result["response"])
        self.assertIsNone(result["food_action_keyboard"])


class FoodKeyboardTests(unittest.IsolatedAsyncioTestCase):
    async def test_keyboard_rendered_for_saved_food(self):
        import bot.handlers.message_handler as mh

        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(message=message)
        context = SimpleNamespace(user_data={}, bot_data={})
        result = {
            "kind": "answer",
            "response": "✅ Tercatat (perkiraan): pizza 1350 kcal",
            "food_action_keyboard": [7],
        }
        ai = SimpleNamespace(agent_decide=AsyncMock())
        with patch("services.agent.service.AgentService.turn",
                   new_callable=AsyncMock, return_value=result), \
             patch.object(mh, "_remember", new_callable=AsyncMock):
            handled = await mh._try_agent_turn(
                update, context, 123, "aku makan pizza 6 potong", ai)
        self.assertTrue(handled)
        markup = message.reply_text.await_args.kwargs["reply_markup"]
        data = [button.callback_data for row in markup.inline_keyboard for button in row]
        self.assertIn("foodcorrect:7", data)
        self.assertIn("fooddel:7", data)

    async def test_delete_callback_removes_log(self):
        import bot.handlers.message_handler as mh

        query = SimpleNamespace(
            data="fooddel:7", answer=AsyncMock(), edit_message_text=AsyncMock())
        update = SimpleNamespace(
            callback_query=query, effective_user=SimpleNamespace(id=123))
        context = SimpleNamespace(user_data={})
        with patch("services.nutrition_service.delete_food_log",
                   new_callable=AsyncMock,
                   return_value={"food_name": "pizza"}), \
             patch.object(mh, "_remember", new_callable=AsyncMock):
            await mh.handle_food_delete(update, context)
        self.assertIn("dihapus", query.edit_message_text.await_args.args[0])

    async def test_correct_callback_starts_pending_correction(self):
        import bot.handlers.message_handler as mh

        query = SimpleNamespace(
            data="foodcorrect:7", answer=AsyncMock(), edit_message_text=AsyncMock())
        update = SimpleNamespace(
            callback_query=query, effective_user=SimpleNamespace(id=123))
        context = SimpleNamespace(user_data={})
        await mh.handle_food_correct(update, context)
        pending = context.user_data[mh.KEY_FOOD_CORRECT]
        self.assertEqual(pending["id"], 7)
        self.assertIn("Ketik", query.edit_message_text.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
