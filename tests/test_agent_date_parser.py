"""Tests for deterministic Indonesian date parsing and past-time rollover."""

import unittest
from datetime import date, datetime

from services.agent.date_parser import (
    format_id_date,
    resolve_activity_datetime,
    resolve_date_expression,
    time_has_passed,
)

TODAY = date(2026, 12, 14)  # Senin
NOW = datetime(2026, 12, 14, 19, 0)


class DateParserTests(unittest.TestCase):
    def test_relative_days(self):
        cases = {
            "hari ini": "2026-12-14",
            "sekarang": "2026-12-14",
            "besok": "2026-12-15",
            "lusa": "2026-12-16",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                parsed = resolve_date_expression(text, TODAY, NOW)
                self.assertEqual(parsed.status, "ok")
                self.assertEqual(parsed.value, expected)
                self.assertEqual(parsed.source, "user")

    def test_weekday_always_future(self):
        parsed = resolve_date_expression("jogging minggu jam 9", TODAY, NOW)
        self.assertEqual(parsed.value, "2026-12-20")
        self.assertEqual(parsed.label, "Minggu, 20 Desember 2026")

    def test_weekday_same_day_past_time_rolls_to_next_week(self):
        sunday = date(2026, 12, 20)
        sunday_now = datetime(2026, 12, 20, 19, 0)
        parsed = resolve_date_expression("jadwal minggu jam 9 pagi", sunday, sunday_now)
        self.assertEqual(parsed.value, "2026-12-27")
        self.assertIn("Minggu depan", parsed.label or "")

    def test_bare_past_time_rolls_to_tomorrow_as_assumption(self):
        parsed = resolve_activity_datetime("jogging jam 7 pagi", "07:00", TODAY, NOW)
        self.assertEqual(parsed.status, "ok")
        self.assertEqual(parsed.value, "2026-12-15")
        self.assertEqual(parsed.source, "assumption")
        self.assertIn("usulan Ginchiee", parsed.label or "")

    def test_bare_future_time_stays_today(self):
        parsed = resolve_activity_datetime("jogging jam 11 malam", "23:00", TODAY, NOW)
        self.assertEqual(parsed.value, "2026-12-14")
        self.assertEqual(parsed.source, "assumption")

    def test_explicit_date(self):
        parsed = resolve_date_expression("21 Desember 2026", TODAY, NOW)
        self.assertEqual(parsed.value, "2026-12-21")
        self.assertEqual(parsed.source, "user")

    def test_numeric_date(self):
        parsed = resolve_date_expression("21/12/2026", TODAY, NOW)
        self.assertEqual(parsed.value, "2026-12-21")

    def test_ambiguous_next_week(self):
        parsed = resolve_date_expression("minggu depan", TODAY, NOW)
        self.assertEqual(parsed.status, "ambiguous")

    def test_missing_date(self):
        parsed = resolve_date_expression("jogging saja", TODAY, NOW)
        self.assertEqual(parsed.status, "missing")

    def test_time_has_passed(self):
        self.assertTrue(time_has_passed("07:00", NOW))
        self.assertFalse(time_has_passed("23:00", NOW))

    def test_format_id_date(self):
        self.assertEqual(format_id_date(TODAY), "Senin, 14 Desember 2026")


if __name__ == "__main__":
    unittest.main()
