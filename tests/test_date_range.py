"""Tests for natural-language date-range detection."""

import unittest
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from services.date_range import (  # noqa: E402
    detect_repeat,
    expand_dates,
    extract_weekdays,
    filter_dates_by_weekdays,
    format_repeat_preview,
)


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

    def test_three_day_phrase_without_space_starts_tomorrow(self) -> None:
        self.assertEqual(
            detect_repeat("buat rencana 3 hari kedepan"),
            {"days": 3, "start_text": "besok"},
        )

    def test_seminggu_ke_depan_starts_tomorrow(self) -> None:
        self.assertEqual(
            detect_repeat("seminggu ke depan"),
            {"days": 7, "start_text": "besok"},
        )

    def test_explicit_iso_start_is_preserved(self) -> None:
        self.assertEqual(
            detect_repeat("7 hari ke depan mulai 2026-12-14"),
            {"days": 7, "start_text": "2026-12-14"},
        )

    def test_bare_minggu_depan_is_ambiguous(self) -> None:
        self.assertEqual(
            detect_repeat("buat jadwal minggu depan"),
            {
                "days": 7,
                "start_text": "besok",
                "ambiguity": "calendar_week_or_next_seven_days",
            },
        )

    def test_next_seven_days_clarification_uses_tomorrow(self) -> None:
        from datetime import date
        import services.date_range as date_range

        self.assertEqual(
            date_range.resolve_week_clarification(
                "7 hari mulai besok", date(2026, 12, 9)
            ),
            {"days": 7, "start_text": "besok"},
        )

    def test_calendar_week_clarification_uses_next_monday(self) -> None:
        from datetime import date
        import services.date_range as date_range

        self.assertEqual(
            date_range.resolve_week_clarification(
                "pekan kalender", date(2026, 12, 9)
            ),
            {"days": 7, "start_text": "2026-12-14"},
        )

    def test_clarified_request_replaces_ambiguous_phrase(self) -> None:
        import services.date_range as date_range

        self.assertEqual(
            date_range.apply_week_clarification(
                "buat jadwal makan minggu depan",
                {"days": 7, "start_text": "2026-12-14"},
            ),
            "buat jadwal makan 7 hari ke depan mulai 2026-12-14",
        )

    def test_weekday_wins_over_besok(self) -> None:
        self.assertEqual(
            detect_repeat("selama seminggu mulai senin besok"),
            {"days": 7, "start_text": "senin"},
        )

    def test_no_range(self) -> None:
        for text in ("besok jam 10 meeting", "aku ada rapat senin", "jadwal seminggu"):
            with self.subTest(text=text):
                self.assertIsNone(detect_repeat(text))


class WeekdayFilterTests(unittest.TestCase):
    def test_extracts_several_weekdays(self) -> None:
        self.assertEqual(extract_weekdays("Hari Senin dan Rabu di jam 19.00"), [0, 2])
        self.assertEqual(extract_weekdays("tiap Selasa, Kamis dan Sabtu"), [1, 3, 5])

    def test_no_weekday_means_every_day(self) -> None:
        self.assertEqual(extract_weekdays("jam 7.00"), [])

    def test_filters_only_those_days_in_the_range(self) -> None:
        dates = expand_dates("2026-12-08", 7)
        self.assertEqual(
            filter_dates_by_weekdays(dates, [0, 2]),
            ["2026-12-09", "2026-12-14"],
        )

    def test_empty_weekdays_keeps_all(self) -> None:
        dates = expand_dates("2026-12-08", 7)
        self.assertEqual(filter_dates_by_weekdays(dates, []), dates)


class RangedPlanTests(unittest.TestCase):
    """A vague range request must not be lost when the router says CHAT."""

    def test_chat_with_range_is_promoted_to_a_plan(self) -> None:
        from services.intent_service import ACTION_CHAT, Intent
        from bot.handlers.message_handler import ranged_plan_from

        repeat = detect_repeat("selama seminggu besok")
        intent = ranged_plan_from(
            "selama seminggu besok", Intent(action=ACTION_CHAT, slots={}), repeat
        )
        self.assertIsNotNone(intent)
        self.assertEqual(len(intent.slots["items"]), 1)
        self.assertEqual(intent.slots["repeat"], repeat)

    def test_plain_chat_is_not_promoted(self) -> None:
        from services.intent_service import ACTION_CHAT, Intent
        from bot.handlers.message_handler import ranged_plan_from

        self.assertIsNone(ranged_plan_from("halo", Intent(action=ACTION_CHAT, slots={}), None))

    def test_ambiguous_next_week_is_not_promoted_without_clarification(self) -> None:
        from services.intent_service import ACTION_CHAT, Intent
        from bot.handlers.message_handler import ranged_plan_from

        repeat = detect_repeat("buat jadwal minggu depan")
        self.assertIsNone(
            ranged_plan_from(
                "buat jadwal minggu depan", Intent(action=ACTION_CHAT, slots={}), repeat
            )
        )


class ExpandTests(unittest.TestCase):
    def test_seven_consecutive_days(self) -> None:
        self.assertEqual(
            expand_dates("2026-12-08", 7),
            [
                "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11",
                "2026-12-12", "2026-12-13", "2026-12-14",
            ],
        )

    def test_crosses_month_and_year_boundary(self) -> None:
        dates = expand_dates("2026-12-30", 7)
        self.assertEqual(len(dates), 7)
        self.assertEqual(dates[0], "2026-12-30")
        self.assertEqual(dates[1], "2026-12-31")
        self.assertEqual(dates[2], "2027-01-01")
        self.assertEqual(dates[-1], "2027-01-05")

    def test_preview_mentions_count_and_days(self) -> None:
        preview = format_repeat_preview("lari pagi", expand_dates("2026-12-08", 7))
        self.assertIn("lari pagi", preview)
        self.assertIn("7 hari", preview)
        self.assertIn("2026-12-08", preview)
        self.assertIn("2026-12-14", preview)


if __name__ == "__main__":
    unittest.main()
