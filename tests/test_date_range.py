"""Tests for natural-language date-range detection."""

import unittest
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from services.date_range import detect_repeat, expand_dates, format_repeat_preview  # noqa: E402


class DetectRepeatTests(unittest.TestCase):
    def test_week_range_with_start(self) -> None:
        result = detect_repeat("selama seminggu besok")
        self.assertEqual(result, {"days": 7, "start_text": "besok"})

    def test_daily_week_starting_monday(self) -> None:
        result = detect_repeat("tiap hari selama seminggu mulai senin")
        self.assertEqual(result, {"days": 7, "start_text": "senin"})

    def test_three_day_range(self) -> None:
        result = detect_repeat("lari 3 hari ke depan")
        self.assertEqual(result, {"days": 3, "start_text": "besok"})

    def test_weekday_wins_over_besok(self) -> None:
        self.assertEqual(
            detect_repeat("selama seminggu mulai senin besok"),
            {"days": 7, "start_text": "senin"},
        )

    def test_no_range(self) -> None:
        for text in ("besok jam 10 meeting", "aku ada rapat senin", "jadwal seminggu"):
            with self.subTest(text=text):
                self.assertIsNone(detect_repeat(text))


class ExpandTests(unittest.TestCase):
    def test_seven_consecutive_days(self) -> None:
        self.assertEqual(
            expand_dates("2026-12-08", 7),
            [
                "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11",
                "2026-12-12", "2026-12-13", "2026-12-14",
            ],
        )

    def test_preview_mentions_count_and_days(self) -> None:
        preview = format_repeat_preview("lari pagi", expand_dates("2026-12-08", 7))
        self.assertIn("lari pagi", preview)
        self.assertIn("7 hari", preview)
        self.assertIn("2026-12-08", preview)
        self.assertIn("2026-12-14", preview)


if __name__ == "__main__":
    unittest.main()
