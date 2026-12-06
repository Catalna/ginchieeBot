"""Unit tests for the /preferensi listing keyboard."""

import unittest
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from bot.handlers.preference_handler import build_preference_keyboard  # noqa: E402


class PreferenceKeyboardTests(unittest.TestCase):
    def test_keyboard_has_one_delete_button_per_preference(self) -> None:
        markup = build_preference_keyboard({
            "nama_panggilan": "Incess",
            "gaya_balasan": "singkat",
        })
        buttons = [b for row in markup.inline_keyboard for b in row]
        self.assertEqual(len(buttons), 2)
        self.assertEqual(buttons[0].callback_data, "pref_del:nama_panggilan")
        self.assertEqual(buttons[1].callback_data, "pref_del:gaya_balasan")

    def test_empty_preferences_has_no_keyboard(self) -> None:
        self.assertIsNone(build_preference_keyboard({}))


if __name__ == "__main__":
    unittest.main()
