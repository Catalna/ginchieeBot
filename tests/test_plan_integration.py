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

from bot.handlers.message_handler import handle_edit_answer  # noqa: E402
from bot.handlers.plan_handler import (  # noqa: E402
    KEY_EDIT,
    KEY_PLAN,
    handle_edit_callback,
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
        self.markups: list = []

    async def answer(self) -> None:
        pass

    async def edit_message_text(self, text, **kwargs) -> None:
        self.edited.append(str(text))
        self.markups.append(kwargs.get("reply_markup"))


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
    def test_weekdays_and_edit_are_saved(self) -> None:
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
            repeat = detect_repeat("selama seminggu untuk meeting dan olahraga")
            self.assertEqual(repeat, {"days": 7, "start_text": "besok"})

            intent = Intent(
                action=ACTION_PLAN_WEEK,
                slots={
                    "plan_text": "meeting dan olahraga selama seminggu",
                    "save_schedule": True,
                    "items": [
                        {"title": "meeting", "kind": "activity", "date": "", "time": "", "notes": ""},
                        {"title": "olahraga", "kind": "activity", "date": "", "time": "", "notes": ""},
                    ],
                    "repeat": repeat,
                },
            )
            update = _Update()
            context = _Context()

            await start_plan(update, context, PROBE_ID, intent, None, repeat)
            await handle_plan_answer(
                update, context, PROBE_ID, "Hari Senin dan Rabu di jam 19.00"
            )
            await handle_plan_answer(update, context, PROBE_ID, "jam 7.00")

            plan = context.user_data.get(KEY_PLAN)
            self.assertEqual(plan["items"][0]["weekdays"], [0, 2])
            self.assertEqual(plan["items"][0]["time"], "19:00")
            self.assertEqual(plan["items"][1]["time"], "07:00")
            self.assertIn("2 hari", update.message.sent[-1])

            token = plan["token"]
            confirm = _Update(f"plan:{token}:{plan['revision']}:yes")
            await handle_plan_callback(confirm, context)
            self.assertIn("9 kegiatan", confirm.callback_query.edited[-1])
            markup = confirm.callback_query.markups[-1]
            self.assertIsNotNone(markup)
            buttons = [b for row in markup.inline_keyboard for b in row]
            self.assertTrue(any(b.callback_data.startswith("editact:") for b in buttons))

            rows = await db.fetchall(
                "SELECT id, title, activity_dt FROM user_activities WHERE user_id = $1 "
                "ORDER BY activity_dt",
                (PROBE_ID,),
            )
            self.assertEqual(len(rows), 9, f"expected 9 rows, got {len(rows)}")
            meeting = [r for r in rows if r["title"] == "meeting"]
            olahraga = [r for r in rows if r["title"] == "olahraga"]
            self.assertEqual(len(meeting), 2, "meeting should only be Monday and Wednesday")
            self.assertEqual(len(olahraga), 7)

            # Now edit one saved activity from 19:00 WIB to 08:00 WIB (01:00 UTC).
            edit_update = _Update(f"editact:{meeting[0]['id']}")
            await handle_edit_callback(edit_update, context)
            self.assertIn(KEY_EDIT, context.user_data)

            answer = _Update()
            handled = await handle_edit_answer(update=answer, context=context,
                                               user_id=PROBE_ID, text="jam 8 pagi")
            self.assertTrue(handled)
            self.assertNotIn(KEY_EDIT, context.user_data)

            changed = await db.fetchval(
                "SELECT activity_dt FROM user_activities WHERE id = $1",
                (meeting[0]["id"],),
            )
            self.assertEqual(changed.hour, 1, "08:00 WIB must be 01:00 UTC")
        finally:
            await db.execute("DELETE FROM user_activities WHERE user_id = $1", (PROBE_ID,))
            await db.execute("DELETE FROM users WHERE user_id = $1", (PROBE_ID,))
            await close_db()


if __name__ == "__main__":
    unittest.main()
