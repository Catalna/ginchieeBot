import unittest

from services.agent.tools import (
    TOOL_REGISTRY,
    build_function_declarations,
    validate_tool_call,
)


class ToolRegistryTests(unittest.TestCase):
    def test_activity_create_requires_valid_explicit_fields(self):
        ok, error, _ = validate_tool_call(
            "activity.create", {"title": "lari.", "date": "2026-12-11", "time": "07:00"}
        )
        self.assertFalse(ok)
        self.assertEqual(error, "invalid_title")

        ok, error, _ = validate_tool_call("activity.create", {"title": "lari"})
        self.assertFalse(ok)
        self.assertEqual(error, "missing_date")

    def test_meal_schedule_requires_explicit_meal_and_time(self):
        ok, error, _ = validate_tool_call("meal_schedule.set", {"meal_type": "breakfast"})
        self.assertFalse(ok)
        self.assertEqual(error, "missing_time")

    def test_read_tools_do_not_require_confirmation(self):
        self.assertFalse(TOOL_REGISTRY["time.local"]["requires_confirmation"])

    def test_write_tools_require_confirmation(self):
        self.assertTrue(TOOL_REGISTRY["activity.create"]["requires_confirmation"])

    def test_unknown_tool_is_rejected(self):
        ok, error, cleaned = validate_tool_call("tool.does_not_exist", {})
        self.assertFalse(ok)
        self.assertEqual(error, "unknown_tool")
        self.assertEqual(cleaned, {})

    def test_activity_create_validates_args(self):
        ok, error, cleaned = validate_tool_call("activity.create", {
            "title": "meeting",
            "date": "2026-12-11",
            "time": "10:00",
        })
        self.assertTrue(ok)
        self.assertEqual(error, "")
        self.assertEqual(cleaned["title"], "meeting")
        self.assertEqual(cleaned["date"], "2026-12-11")
        self.assertEqual(cleaned["time"], "10:00")

    def test_activity_create_rejects_bad_time(self):
        ok, error, cleaned = validate_tool_call("activity.create", {
            "title": "meeting", "date": "2026-12-11", "time": "99:99"
        })
        self.assertFalse(ok)
        self.assertEqual(error, "invalid_time")
        self.assertEqual(cleaned["time"], "")

    def test_activity_create_rejects_bad_date(self):
        ok, error, _ = validate_tool_call("activity.create", {
            "title": "meeting", "date": "2026-99-99", "time": "10:00"
        })
        self.assertFalse(ok)
        self.assertEqual(error, "invalid_date")

    def test_missing_required_field_is_rejected(self):
        ok, error, _ = validate_tool_call("activity.create", {"date": "2026-12-11"})
        self.assertFalse(ok)
        self.assertEqual(error, "missing_title")

    def test_food_log_normalises_items(self):
        ok, error, cleaned = validate_tool_call("food.log", {
            "items": [{"food": "nasi", "grams": 100}]
        })
        self.assertTrue(ok)
        self.assertEqual(error, "")
        self.assertEqual(cleaned["items"][0]["food"], "nasi")

    def test_activity_create_accepts_tokenized_draft_fields(self):
        ok, error, cleaned = validate_tool_call("activity.create", {
            "title": "Ujian", "date": "2026-12-21", "time": "09:00",
            "ref": "A1",
            "field_sources": {
                "title": "user", "date": "user", "time": "suggested",
            },
            "assumption_note": "jam pagi",
        })
        self.assertTrue(ok, error)
        self.assertEqual(cleaned["ref"], "A1")
        self.assertEqual(cleaned["field_sources"]["time"], "suggested")

    def test_activity_create_rejects_bad_field_source(self):
        ok, error, _ = validate_tool_call("activity.create", {
            "title": "Ujian", "date": "2026-12-21", "time": "09:00",
            "field_sources": {
                "title": "auto", "date": "user", "time": "user",
            },
        })
        self.assertFalse(ok)
        self.assertEqual(error, "invalid_field_sources")

    def test_activity_create_rejects_bad_ref(self):
        ok, error, _ = validate_tool_call("activity.create", {
            "title": "Ujian", "date": "2026-12-21", "time": "09:00",
            "ref": "todo",
        })
        self.assertFalse(ok)
        self.assertEqual(error, "invalid_ref")

    def test_function_declarations_cover_registry(self):
        declarations = build_function_declarations()
        names = {d.name for d in declarations}
        self.assertEqual(names, set(TOOL_REGISTRY))


if __name__ == "__main__":
    unittest.main()
