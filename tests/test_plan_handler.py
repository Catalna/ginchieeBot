"""Unit tests for the multi-item plan flow (no LLM, no Telegram network)."""

import unittest
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from bot.handlers.plan_handler import (  # noqa: E402
    build_plan_preview,
    detail_needed,
    plan_summary_text,
)
from services.date_range import expand_dates  # noqa: E402


class PlanHelpersTests(unittest.TestCase):
    def test_detail_needed_per_kind(self) -> None:
        self.assertEqual(detail_needed({"kind": "meal", "title": "makan"}), ["time"])
        self.assertEqual(detail_needed({"kind": "activity", "title": "lari"}), ["date", "time"])
        self.assertEqual(detail_needed({"kind": "note", "title": "menu"}), [])

    def test_unknown_kind_treated_as_activity(self) -> None:
        self.assertEqual(detail_needed({"title": "kegiatan"}), ["date", "time"])

    def test_repeated_activity_only_needs_time(self) -> None:
        self.assertEqual(
            detail_needed({"kind": "activity", "title": "lari"}, repeated=True), ["time"]
        )

    def test_title_is_asked_when_missing(self) -> None:
        self.assertEqual(detail_needed({"kind": "activity", "title": ""}), ["title", "date", "time"])

    def test_repeat_preview_uses_each_items_own_days(self) -> None:
        from bot.handlers.plan_handler import build_repeat_preview

        preview = build_repeat_preview(
            [
                {"title": "meeting", "kind": "activity", "time": "19:00", "weekdays": [0, 2]},
                {"title": "olahraga", "kind": "activity", "time": "07:00", "weekdays": []},
            ],
            expand_dates("2026-12-08", 7),
        )
        self.assertIn("meeting (19:00) — 2 hari (2026-12-09 s.d. 2026-12-14)", preview)
        self.assertIn("olahraga (07:00) — 7 hari (2026-12-08 s.d. 2026-12-14)", preview)

    def test_save_button_has_no_chat_only_option(self) -> None:
        from bot.handlers.plan_handler import build_plan_keyboard

        buttons = [b for row in build_plan_keyboard("abc").inline_keyboard for b in row]
        labels = " ".join(str(b.text) for b in buttons)
        self.assertNotIn("chat saja", labels)
        self.assertIn("simpan", labels.lower())

    def test_repeat_preview_lists_all_dates(self) -> None:
        from bot.handlers.plan_handler import build_repeat_preview

        preview = build_repeat_preview(
            [{"title": "lari pagi", "kind": "activity", "date": "2026-12-08", "time": "07:00"}],
            ["2026-12-08", "2026-12-09", "2026-12-10"],
        )
        self.assertIn("lari pagi", preview)
        self.assertIn("3 hari", preview)
        self.assertIn("2026-12-10", preview)

    def test_summary_lists_every_item(self) -> None:
        plan = {
            "plan_text": "Senin sarapan oat, Rabu lari 30 menit.",
            "items": [
                {"title": "jam makan", "kind": "meal", "date": "", "time": "07:00"},
                {"title": "menu makan", "kind": "note", "date": "", "time": ""},
                {"title": "jadwal lari", "kind": "activity", "date": "", "time": ""},
            ],
        }
        text = plan_summary_text(plan)
        for title in ("jam makan", "menu makan", "jadwal lari"):
            self.assertIn(title, text)
        self.assertIn("Senin sarapan", text)
        self.assertNotIn("sudah dikirim", text.lower())
        self.assertNotIn("sudah tersimpan", text.lower())

    def test_preview_asks_for_confirmation(self) -> None:
        preview = build_plan_preview({
            "plan_text": "Rencana singkat",
            "save_schedule": True,
            "items": [],
        })
        self.assertIn("konfirmasi", preview.lower())
        self.assertIn("Rencana singkat", preview)

    def test_proposed_values_are_labeled_as_suggestions(self) -> None:
        preview = build_plan_preview({
            "plan_text": "Rencana jogging",
            "items": [{
                "title": "jogging",
                "kind": "activity",
                "date": "2026-12-10",
                "time": "07:00",
                "proposed_fields": ["time"],
            }],
        })
        self.assertIn("07:00", preview)
        self.assertIn("usulan", preview.lower())
        self.assertIn("Gin", preview)

    def test_written_only_preview_does_not_ask_to_save(self) -> None:
        preview = build_plan_preview({
            "plan_text": "Menu dan jogging",
            "save_schedule": False,
            "items": [],
        })
        self.assertIn("belum aku simpan", preview.lower())
        self.assertNotIn("konfirmasi dulu", preview.lower())

    def test_done_items_marked(self) -> None:
        plan = {
            "plan_text": "Rencana",
            "items": [{"title": "lari", "kind": "activity", "date": "2026-12-08", "time": "07:00"}],
        }
        text = plan_summary_text(plan)
        self.assertIn("2026-12-08", text)
        self.assertIn("07:00", text)


if __name__ == "__main__":
    unittest.main()
