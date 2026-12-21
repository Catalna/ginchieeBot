"""Tests for the tokenized in-memory agenda draft module."""

import time
import unittest

from services.agent.agenda_draft import (
    apply_edit, build_draft, render_draft, resolve_ref, to_actions,
)

SNAPSHOT = {
    "context.today": "2026-12-20",
    "time.local": "20 December 2026 20:00",
    "context.who": {"user": {"timezone": "Asia/Jakarta"}},
}


class DraftTests(unittest.TestCase):
    def test_build_draft_assigns_refs_and_sources(self):
        actions = [
            {"tool": "activity.create", "args": {
                "title": "Ujian", "date": "2026-12-21", "time": "09:00",
            }},
            {"tool": "activity.create", "args": {
                "title": "Makan", "date": "2026-12-21", "time": "12:00",
                "field_sources": {"time": "suggested"},
            }},
        ]
        draft = build_draft(actions, "besok aku mau Ujian dan Makan", SNAPSHOT)
        self.assertEqual([i["ref"] for i in draft["items"]], ["A1", "A2"])
        self.assertEqual(draft["items"][1]["field_sources"]["time"], "suggested")
        self.assertEqual(draft["original_request"], "besok aku mau Ujian dan Makan")
        self.assertGreater(draft["updated_at"], 0)

    def test_apply_edit_changes_only_one_field(self):
        draft = build_draft([
            {"tool": "activity.create", "args": {
                "title": "Ujian", "date": "2026-12-21", "time": "09:00",
            }},
            {"tool": "activity.create", "args": {
                "title": "Makan", "date": "2026-12-21", "time": "12:00",
            }},
        ], "besok aku mau Ujian dan Makan", SNAPSHOT)
        updated, question, summary = apply_edit(draft, "A2 jam 13:00", SNAPSHOT)
        self.assertIsNone(question)
        self.assertEqual(updated["items"][0]["time"], "09:00")
        self.assertEqual(updated["items"][1]["time"], "13:00")
        self.assertEqual(updated["items"][1]["field_sources"]["time"], "user")
        self.assertIn("A2", summary)

    def test_ambiguous_title_edit_asks(self):
        draft = build_draft([
            {"tool": "activity.create", "args": {
                "title": "Makan", "date": "2026-12-21", "time": "12:00",
            }},
            {"tool": "activity.create", "args": {
                "title": "Makan ringan", "date": "2026-12-21", "time": "15:00",
            }},
        ], "aku mau Makan dan Makan ringan", SNAPSHOT)
        updated, question, _ = apply_edit(draft, "Makan jam 14:00", SNAPSHOT)
        self.assertIsNotNone(question)
        self.assertEqual(updated, draft)

    def test_edit_by_ordinal_and_date(self):
        draft = build_draft([
            {"tool": "activity.create", "args": {
                "title": "Ujian", "date": "2026-12-21", "time": "09:00",
            }},
            {"tool": "activity.create", "args": {
                "title": "Makan", "date": "2026-12-21", "time": "12:00",
            }},
        ], "besok ujian dan makan", SNAPSHOT)
        updated, question, _ = apply_edit(draft, "agenda kedua besok", SNAPSHOT)
        self.assertIsNone(question)
        self.assertEqual(updated["items"][1]["date"], "2026-12-21")
        self.assertEqual(updated["items"][0]["date"], "2026-12-21")

    def test_unknown_time_without_marker_asks(self):
        draft = build_draft([
            {"tool": "activity.create", "args": {
                "title": "Jogging", "date": "2026-12-21", "time": "06:00",
            }},
        ], "besok jogging", SNAPSHOT)
        updated, question, _ = apply_edit(draft, "jam 9", SNAPSHOT)
        self.assertIsNotNone(question)
        self.assertEqual(updated["items"], draft["items"])
        self.assertEqual(updated["pending_edit"]["field"], "time")

    def test_relative_date_and_spoken_time_count_as_user(self):
        draft = build_draft([
            {"tool": "activity.create", "args": {
                "title": "Jogging", "date": "2026-12-21", "time": "06:00",
            }},
        ], "besok jogging jam 6 pagi", SNAPSHOT)
        sources = draft["items"][0]["field_sources"]
        self.assertEqual(sources["title"], "user")
        self.assertEqual(sources["date"], "user")
        self.assertEqual(sources["time"], "user")

    def test_declared_suggested_cannot_override_user_date(self):
        draft = build_draft([
            {"tool": "activity.create", "args": {
                "title": "Jogging", "date": "2026-12-21", "time": "06:00",
                "field_sources": {
                    "title": "user", "date": "suggested", "time": "suggested",
                },
            }},
        ], "besok jogging", SNAPSHOT)
        self.assertEqual(draft["items"][0]["field_sources"]["date"], "user")

    def test_render_and_actions(self):
        draft = build_draft([
            {"tool": "activity.create", "args": {
                "title": "Jogging Pagi", "date": "2026-12-21", "time": "06:00",
                "field_sources": {"time": "suggested"},
            }},
        ], "besok jogging", SNAPSHOT)
        rendered = render_draft(draft, "Asia/Jakarta")
        self.assertIn("A1", rendered)
        self.assertIn("saran", rendered)
        actions = to_actions(draft)
        self.assertEqual(actions[0]["tool"], "activity.create")
        self.assertEqual(actions[0]["args"]["ref"], "A1")
        self.assertEqual(actions[0]["args"]["field_sources"]["time"], "suggested")

    def test_resolve_ref(self):
        draft = build_draft([
            {"tool": "activity.create", "args": {
                "title": "Ujian", "date": "2026-12-21", "time": "09:00",
            }},
        ], "besok ujian", SNAPSHOT)
        self.assertEqual(resolve_ref(draft, "A1"), 0)
        self.assertIsNone(resolve_ref(draft, "A9"))


if __name__ == "__main__":
    unittest.main()
