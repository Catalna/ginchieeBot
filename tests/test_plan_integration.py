"""
End-to-end test for the ranged planning flow against a real PostgreSQL database.

Uses a probe user and cleans up afterwards. Skipped when DATABASE_URL is absent.
"""

import asyncio
import unittest
from datetime import date
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from datetime import timedelta  # noqa: E402

from bot.handlers.plan_handler import (  # noqa: E402
    KEY_PLAN,
    handle_plan_answer,
    handle_plan_callback,
    start_plan,
)
from services.date_range import detect_repeat, expand_dates  # noqa: E402
from services.intent_service import ACTION_PLAN_WEEK, Intent  # noqa: E402
from services.user_service import create_or_update_user  # noqa: E402

PROBE_ID = 999_999_777


def _database_url() -> str | None:
    import os

    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env")
    return os.getenv("DATABASE_URL")


class _Message:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def reply_text(self, text, **kwargs) -> None:
        self.sent.append(str(text))


class _Query:
    def __init__(self, data: str) -> None:
        self.data = data
        self.edited: list[str] = []

    async def answer(self) -> None:
        pass

    async def edit_message_text(self, text, **kwargs) -> None:
        self.edited.append(str(text))


class _Update:
    def __init__(self, data: str = "") -> None:
        self.message = _Message()
        self.callback_query = _Query(data) if data else None
        self.effective_user = type("User", (), {"id": PROBE_ID})()


class _Context:
    def __init__(self) -> None:
        self.user_data: dict = {}
        self.bot_data: dict = {}


@unittest.skipUnless(_database_url(), "DATABASE_URL not available")
class RangedPlanIntegrationTests(unittest.TestCase):
    def test_seven_activities_are_saved_after_confirmation(self) -> None:
        asyncio.run(self._run())

    async def _run(self) -> None:
        from database.connection import close_db, get_db, init_db
        from database.migrations import run_migrations

        await init_db()
        await run_migrations()
        db = await get_db()
        await db.execute("DELETE FROM user_activities WHERE user_id = $1", (PROBE_ID,))
        await db.execute("DELETE FROM users WHERE user_id = $1", (PROBE_ID,))
        await create_or_update_user(PROBE_ID, "Range Probe", "range", "Asia/Jakarta")

        try:
            text = "lari selama seminggu mulai besok"
            repeat = detect_repeat(text)
            self.assertEqual(repeat, {"days": 7, "start_text": "besok"})

            intent = Intent(
                action=ACTION_PLAN_WEEK,
                slots={
                    "plan_text": "lari tiap hari",
                    "items": [{
                        "title": "lari pagi",
                        "kind": "activity",
                        "date": "",
                        "time": "",
                        "notes": "",
                    }],
                    "repeat": repeat,
                },
            )
            update = _Update()
            context = _Context()

            await start_plan(update, context, PROBE_ID, intent, None, repeat)
            self.assertIn("jam", update.message.sent[-1].lower())

            await handle_plan_answer(update, context, PROBE_ID, "jam 7 pagi")
            plan = context.user_data.get(KEY_PLAN)
            self.assertIsNotNone(plan)
            self.assertEqual(plan["items"][0]["time"], "07:00")
            self.assertIn("7 hari", update.message.sent[-1])

            token = plan["token"]
            confirm = _Update(f"plan:{token}:yes")
            await handle_plan_callback(confirm, context)
            self.assertTrue(confirm.callback_query.edited)
            self.assertIn("7 kegiatan", confirm.callback_query.edited[-1])

            rows = await db.fetchall(
                "SELECT title, activity_dt FROM user_activities WHERE user_id = $1 "
                "ORDER BY activity_dt",
                (PROBE_ID,),
            )
            self.assertEqual(len(rows), 7, f"expected 7 rows, got {len(rows)}")
            self.assertTrue(all(r["title"] == "lari pagi" for r in rows))

            # 07:00 WIB (UTC+7) must be stored as 00:00 UTC.
            hours = {r["activity_dt"].hour for r in rows}
            self.assertEqual(hours, {0}, f"unexpected UTC hours: {hours}")
        finally:
            await db.execute("DELETE FROM user_activities WHERE user_id = $1", (PROBE_ID,))
            await db.execute("DELETE FROM users WHERE user_id = $1", (PROBE_ID,))
            await close_db()


if __name__ == "__main__":
    unittest.main()
