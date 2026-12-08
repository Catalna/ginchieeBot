import unittest

from bot.handlers.food_handler import FOOD_SUCCESS_OPENING
from bot.handlers.plan_handler import build_plan_preview
from bot.handlers.schedule_handler import SCHEDULE_PROMPT
from services.scheduler_service import CHECKIN_MESSAGE


class PersonaTemplateTests(unittest.TestCase):
    def test_checkin_is_warm_without_diet_language(self):
        self.assertIn("baik-baik ajaa", CHECKIN_MESSAGE)
        self.assertNotIn("diet", CHECKIN_MESSAGE.lower())

    def test_schedule_prompt_is_casual(self):
        self.assertIn("nih", SCHEDULE_PROMPT)

    def test_food_success_is_enthusiastic(self):
        self.assertIn("Yess", FOOD_SUCCESS_OPENING)

    def test_plan_preview_preserves_title_and_time(self):
        preview = build_plan_preview({
            "plan_text": "kontrol dokter",
            "items": [{
                "kind": "activity",
                "title": "kontrol dokter",
                "date": "2026-12-09",
                "time": "09:00",
            }],
        })
        self.assertIn("kontrol dokter", preview)
        self.assertIn("09:00", preview)


if __name__ == "__main__":
    unittest.main()
