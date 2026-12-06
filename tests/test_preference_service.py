"""Unit tests for explicit preference memory (no database required)."""

import unittest
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from services.preference_service import (  # noqa: E402
    PREFERENCE_KEYS,
    format_preferences_block,
    normalize_key,
)


class PreferenceHelpersTests(unittest.TestCase):
    def test_known_keys(self) -> None:
        self.assertIn("nama_panggilan", PREFERENCE_KEYS)
        self.assertIn("gaya_balasan", PREFERENCE_KEYS)
        self.assertIn("jam_makan", PREFERENCE_KEYS)

    def test_normalize_key(self) -> None:
        self.assertEqual(normalize_key("Nama Panggilan"), "nama_panggilan")
        self.assertEqual(normalize_key("  GAYA BALASAN  "), "gaya_balasan")
        self.assertEqual(normalize_key("jam-makan"), "jam_makan")

    def test_unknown_key_is_none(self) -> None:
        self.assertIsNone(normalize_key("rahasia gelap用户"))

    def test_format_block(self) -> None:
        block = format_preferences_block({
            "nama_panggilan": "Incess",
            "gaya_balasan": "singkat dan ceria",
        })
        self.assertIn("nama_panggilan", block)
        self.assertIn("Incess", block)
        self.assertIn("singkat dan ceria", block)
        self.assertIn("JANGAN dibaca ulang", block)

    def test_empty_block(self) -> None:
        self.assertEqual(format_preferences_block({}), "")


if __name__ == "__main__":
    unittest.main()
