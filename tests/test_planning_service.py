import importlib
import unittest


def _validator():
    try:
        module = importlib.import_module("services.planning_service")
    except ImportError:
        return None
    return getattr(module, "validate_plan_items", None)


class PlanValidationTests(unittest.TestCase):
    def test_validates_items_and_preserves_allowed_proposal_metadata(self):
        validate = _validator()
        if not callable(validate):
            self.fail("validate_plan_items is not implemented")
        items = [{
            "title": "jogging",
            "kind": "activity",
            "date": "2026-12-10",
            "time": "07:00",
            "notes": "",
            "proposed_fields": ["time", "user_history"],
        }]
        cleaned, errors = validate(items, ["2026-12-10", "2026-12-11"])
        self.assertEqual(errors, [])
        self.assertEqual(cleaned[0]["proposed_fields"], ["time"])

    def test_preserves_weekday_recurrence_filters(self):
        validate = _validator()
        if not callable(validate):
            self.fail("validate_plan_items is not implemented")
        cleaned, errors = validate(
            [{
                "title": "meeting",
                "kind": "activity",
                "date": "",
                "time": "19:00",
                "weekdays": [0, 2],
            }],
            ["2026-12-14", "2026-12-15", "2026-12-16"],
        )
        self.assertEqual(errors, [])
        self.assertEqual(cleaned[0].get("weekdays"), [0, 2])

    def test_revision_changes_requested_field_and_preserves_plan_scope(self):
        module = importlib.import_module("services.planning_service")
        revise = getattr(module, "apply_plan_revision", None)
        if not callable(revise):
            self.fail("apply_plan_revision is not implemented")
        original = {
            "plan_text": "Jogging dan makan",
            "save_schedule": True,
            "revision": 2,
            "repeat": {"days": 3, "start_date": "2026-12-10"},
            "items": [
                {"title": "jogging", "kind": "activity", "date": "", "time": "07:00"},
                {"title": "sarapan", "kind": "meal", "date": "", "time": "08:00"},
            ],
        }
        result = revise(original, {
            "status": "updated",
            "items": [
                {"title": "jogging", "kind": "activity", "date": "", "time": "18:00"},
                {"title": "sarapan", "kind": "meal", "date": "", "time": "08:00"},
            ],
            "question": "",
        }, ["2026-12-10", "2026-12-11", "2026-12-12"])
        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["plan"]["items"][0]["time"], "18:00")
        self.assertEqual(result["plan"]["items"][1]["time"], "08:00")
        self.assertTrue(result["plan"]["save_schedule"])
        self.assertEqual(result["plan"]["revision"], 3)

    def test_invalid_revision_becomes_clarification_without_plan(self):
        module = importlib.import_module("services.planning_service")
        revise = getattr(module, "apply_plan_revision", None)
        if not callable(revise):
            self.fail("apply_plan_revision is not implemented")
        result = revise(
            {"revision": 4, "items": [{"title": "jogging", "kind": "activity"}]},
            {
                "status": "updated",
                "items": [{"title": "jogging", "kind": "activity", "time": "28:75"}],
                "question": "",
            },
            [],
        )
        self.assertEqual(result["status"], "ambiguous")
        self.assertIsNone(result["plan"])
        self.assertTrue(result["question"])

    def test_rejects_date_outside_requested_range(self):
        validate = _validator()
        if not callable(validate):
            self.fail("validate_plan_items is not implemented")
        items = [{
            "title": "jogging",
            "kind": "activity",
            "date": "2026-12-12",
            "time": "07:00",
        }]
        _, errors = validate(items, ["2026-12-10", "2026-12-11"])
        self.assertIn("date_out_of_range", errors)

    def test_rejects_malformed_time_and_item(self):
        validate = _validator()
        if not callable(validate):
            self.fail("validate_plan_items is not implemented")
        items = [
            {"title": "jogging", "kind": "activity", "date": "2026-12-10", "time": "25:90"},
            {"title": "", "kind": "activity"},
        ]
        cleaned, errors = validate(items, ["2026-12-10"])
        self.assertIn("invalid_time", errors)
        self.assertIn("invalid_item", errors)
        self.assertEqual(len(cleaned), 1)


if __name__ == "__main__":
    unittest.main()
