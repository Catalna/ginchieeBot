"""Tests for resolving activity targets by name and contextual references."""

import unittest
from datetime import datetime
from unittest.mock import AsyncMock

from services.agent.resolver import resolve_activity_targets


def action(tool="activity.update", target="jogging", **extra):
    return {"tool": tool, "args": {"target": target, **extra}, "source": "user_request"}


class ResolverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.activities = [
            {"id": 11, "title": "Jogging", "activity_dt": datetime(2026, 12, 15, 6, 0)},
            {"id": 12, "title": "Makan siang", "activity_dt": datetime(2026, 12, 15, 13, 0)},
        ]
        self.deps = {"activities_all": AsyncMock(return_value=self.activities)}
        self.snapshot = {"context.activities": self.activities[:2]}

    async def test_single_name_match_becomes_id(self):
        actions, clarification = await resolve_activity_targets(
            1, [action(target="jogging")], self.deps, self.snapshot)
        self.assertEqual(actions[0]["args"]["target"], "11")
        self.assertEqual(actions[0]["args"]["display_target"], "Jogging")
        self.assertEqual(actions[0]["args"]["resolved_by"], "name")
        self.assertIsNone(clarification)

    async def test_multiple_matches_ask_which_one(self):
        self.activities.append(
            {"id": 13, "title": "Jogging pagi", "activity_dt": datetime(2026, 12, 20, 6, 0)})
        actions, clarification = await resolve_activity_targets(
            1, [action(target="jogging")], self.deps, self.snapshot)
        self.assertEqual(actions, [])
        self.assertIn("Jogging", clarification["question"])

    async def test_date_hint_disambiguates(self):
        self.activities.append(
            {"id": 13, "title": "Jogging pagi", "activity_dt": datetime(2026, 12, 20, 6, 0)})
        actions, clarification = await resolve_activity_targets(
            1,
            [action(target="jogging", date_hint="2026-12-20")],
            self.deps, self.snapshot,
        )
        self.assertEqual(actions[0]["args"]["target"], "13")
        self.assertIsNone(clarification)

    async def test_unknown_name_offers_to_create(self):
        actions, clarification = await resolve_activity_targets(
            1, [action(target="konsultasi dokter")], self.deps, self.snapshot)
        self.assertEqual(actions, [])
        self.assertIn("buat", clarification["question"].lower())

    async def test_numeric_id_still_works(self):
        actions, clarification = await resolve_activity_targets(
            1, [action(target="12")], self.deps, self.snapshot)
        self.assertEqual(actions[0]["args"]["target"], "12")
        self.assertIsNone(clarification)

    async def test_vague_reference_uses_last_activity(self):
        snapshot = dict(self.snapshot)
        snapshot["context.conversation"] = [
            {"role": "user", "content": "gimana jadwal makan siangku?"},
            {"role": "model", "content": "jadwal makan siang jam 1 ya"},
        ]
        actions, clarification = await resolve_activity_targets(
            1, [action(target="yang tadi")], self.deps, snapshot)
        self.assertEqual(actions[0]["args"]["target"], "12")
        self.assertEqual(actions[0]["args"]["resolved_by"], "context")

    async def test_delete_and_done_supported(self):
        for tool in ("activity.delete", "activity.ask_done"):
            with self.subTest(tool=tool):
                actions, _ = await resolve_activity_targets(
                    1, [action(tool=tool, target="makan siang")], self.deps, self.snapshot)
                self.assertEqual(actions[0]["args"]["target"], "12")


if __name__ == "__main__":
    unittest.main()
