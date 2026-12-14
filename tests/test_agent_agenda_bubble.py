"""Tests for the three-part agenda bubble."""

import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from services.agent.agenda_report import (
    build_agenda_bubble,
    is_agenda_list_question,
    render_agenda_lines,
)


def snapshot(*activities):
    return {
        "context.today": "2026-12-14",
        "context.who": {"user": {"timezone": "Asia/Jakarta"}},
        "context.activities": list(activities),
    }


def activity(title, when, done=False):
    return {"title": title, "activity_dt": when, "done": done}


class AgendaBubbleTests(unittest.IsolatedAsyncioTestCase):
    def test_question_detection(self):
        for text in (
            "ada agenda apa kedepannya?",
            "Besok ada jadwal apa saja?",
            "tampilkan agenda",
            "list planning aku",
        ):
            with self.subTest(text=text):
                self.assertTrue(is_agenda_list_question(text))
        for text in (
            "ubah jadwal jogging jadi jam 7",
            "hapus agenda besok",
            "buatin agenda OSD besok jam 9",
        ):
            with self.subTest(text=text):
                self.assertFalse(is_agenda_list_question(text))

    def test_render_lines_with_day_group(self):
        items = [
            activity("Jogging", datetime(2026, 12, 14, 6, 0)),
            activity("Makan siang", datetime(2026, 12, 14, 13, 0)),
        ]
        lines = render_agenda_lines(items, "Asia/Jakarta")
        self.assertIn("Senin, 14 Desember 2026", lines)
        self.assertIn("📌 Jogging — Senin, 14 Desember 2026 · 06.00 WIB", lines)
        self.assertIn("📌 Makan siang — Senin, 14 Desember 2026 · 13.00 WIB", lines)

    def test_done_marker(self):
        lines = render_agenda_lines(
            [activity("Rapat", datetime(2026, 12, 15, 10, 0), done=True)],
            "Asia/Jakarta")
        self.assertIn("✅ Rapat", lines)

    def test_empty_state(self):
        lines = render_agenda_lines([], "Asia/Jakarta")
        self.assertIn("Belum ada agenda tersimpan", lines)

    async def test_bubble_has_three_parts(self):
        ai = SimpleNamespace(generate_agenda_framing=AsyncMock(return_value={
            "opening": "Aku cek dulu ya 🌸",
            "closing": "Mau aku ubah yang mana?",
        }))
        bubble, from_llm = await build_agenda_bubble(
            "ada agenda apa kedepannya?",
            snapshot(activity("Jogging", datetime(2026, 12, 14, 6, 0))),
            ai,
        )
        self.assertTrue(from_llm)
        self.assertLess(bubble.index("Aku cek dulu ya"), bubble.index("Berikut untuk planning"))
        self.assertIn("Berikut untuk planning kita kedepannya:", bubble)
        self.assertIn("📌 Jogging", bubble)
        self.assertLess(bubble.index("📌 Jogging"), bubble.index("Ada yang salah atau mau diubah?"))
        self.assertTrue(bubble.rstrip().endswith("Mau aku ubah yang mana?"))

    async def test_fallback_when_gemini_fails(self):
        ai = SimpleNamespace(generate_agenda_framing=AsyncMock(return_value=None))
        bubble, from_llm = await build_agenda_bubble(
            "agenda apa?", snapshot(), ai)
        self.assertFalse(from_llm)
        self.assertIn("Berikut untuk planning kita kedepannya:", bubble)
        self.assertIn("Belum ada agenda tersimpan", bubble)
        self.assertIn("Ada yang salah atau mau diubah?", bubble)


if __name__ == "__main__":
    unittest.main()
