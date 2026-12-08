import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import services.ai_service as ai_module
import bot.handlers.plan_handler as plan_module


class PlanRevisionPromptTests(unittest.TestCase):
    def test_revision_prompt_preserves_unspecified_items_and_never_saves(self):
        builder = getattr(ai_module, "_build_plan_revision_prompt", None)
        if not callable(builder):
            self.fail("_build_plan_revision_prompt is not implemented")
        prompt = builder(
            "ubah jogging ke sore",
            {
                "items": [
                    {"title": "jogging", "kind": "activity", "time": "07:00"},
                    {"title": "sarapan", "kind": "meal", "time": "08:00"},
                ],
            },
        )
        self.assertIn("jogging ke sore", prompt)
        self.assertIn("pertahankan", prompt.lower())
        self.assertIn("proposed_fields", prompt)
        self.assertIn("jangan mengubah status penyimpanan", prompt.lower())


class AIPlanRevisionTests(unittest.IsolatedAsyncioTestCase):
    async def test_revise_plan_returns_validated_revision(self):
        service = object.__new__(ai_module.AIService)
        revise = getattr(service, "revise_plan", None)
        if not callable(revise):
            self.fail("AIService.revise_plan is not implemented")
        service.generate_json = AsyncMock(return_value={
            "status": "updated",
            "items": [
                {"title": "jogging", "kind": "activity", "date": "", "time": "18:00"},
                {"title": "sarapan", "kind": "meal", "date": "", "time": "08:00"},
            ],
            "question": "",
        })
        current = {
            "revision": 1,
            "token": "old",
            "save_schedule": True,
            "repeat": {"days": 3},
            "items": [
                {"title": "jogging", "kind": "activity", "date": "", "time": "07:00"},
                {"title": "sarapan", "kind": "meal", "date": "", "time": "08:00"},
            ],
        }
        result = await revise("ubah jogging ke sore", current, [])
        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["plan"]["items"][0]["time"], "18:00")
        self.assertEqual(result["plan"]["revision"], 2)
        self.assertEqual(result["plan"]["token"], "")
        self.assertTrue(result["plan"]["save_schedule"])
        service.generate_json.assert_awaited_once()


class PlanRevisionFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_updated_plan_rotates_token_and_revision(self):
        handler = getattr(plan_module, "handle_plan_revision", None)
        self.assertTrue(callable(handler), "handle_plan_revision is not implemented")

        class Message:
            def __init__(self):
                self.sent = []

            async def reply_text(self, text, **kwargs):
                self.sent.append((text, kwargs))

        update = SimpleNamespace(message=Message())
        original = {
            "revision": 2,
            "token": "old-token",
            "user_id": 123,
            "save_schedule": True,
            "items": [{
                "title": "jogging",
                "kind": "activity",
                "date": "2026-12-10",
                "time": "07:00",
            }],
        }
        context = SimpleNamespace(user_data={plan_module.KEY_PLAN: original})
        ai = SimpleNamespace(revise_plan=AsyncMock(return_value={
            "status": "updated",
            "plan": {
                **original,
                "revision": 3,
                "token": "",
                "items": [{
                    "title": "jogging",
                    "kind": "activity",
                    "date": "2026-12-10",
                    "time": "18:00",
                }],
            },
            "question": "",
        }))

        handled = await handler(update, context, 123, "ubah jogging ke sore", ai)

        self.assertTrue(handled)
        revised = context.user_data[plan_module.KEY_PLAN]
        self.assertEqual(revised["revision"], 3)
        self.assertNotEqual(revised["token"], "old-token")
        self.assertIn("18:00", update.message.sent[-1][0])
        buttons = update.message.sent[-1][1]["reply_markup"].inline_keyboard[0]
        self.assertIn(":3:yes", buttons[0].callback_data)

    async def test_old_revision_callback_is_rejected_without_execution(self):
        class Query:
            data = "plan:old-token:2:yes"

            def __init__(self):
                self.edited = []

            async def answer(self):
                pass

            async def edit_message_text(self, text, **kwargs):
                self.edited.append(text)

        query = Query()
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=123),
        )
        context = SimpleNamespace(user_data={
            plan_module.KEY_PLAN: {
                "token": "new-token",
                "revision": 3,
                "user_id": 123,
                "save_schedule": True,
                "items": [],
            },
        })

        await plan_module.handle_plan_callback(update, context)

        self.assertTrue(query.edited)
        self.assertIn("kadaluarsa", query.edited[-1].lower())
        self.assertIn(plan_module.KEY_PLAN, context.user_data)


if __name__ == "__main__":
    unittest.main()
