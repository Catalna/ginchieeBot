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
