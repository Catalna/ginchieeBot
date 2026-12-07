"""Activity timestamps shown to users must follow their own timezone."""

import asyncio
import unittest
from datetime import datetime, timezone
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from services.user_service import create_or_update_user  # noqa: E402

PROBE_ID = 999_999_778
UTC_MOMENT = datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc)  # 07:00 WIB / 09:00 WIT


def _database_url() -> str | None:
    import os

    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env")
    return os.getenv("DATABASE_URL")


@unittest.skipUnless(_database_url(), "DATABASE_URL not available")
class ActivityTimezoneTests(unittest.TestCase):
    def test_display_follows_each_users_timezone(self) -> None:
        asyncio.run(self._run())

    async def _run(self) -> None:
        from database.connection import close_db, init_db
        from services.activity_service import format_activity_for_user

        await init_db()
        try:
            await create_or_update_user(PROBE_ID, "TZ Display", "tzd", "Asia/Jakarta")
            wib = await format_activity_for_user(UTC_MOMENT, PROBE_ID)
            self.assertIn("07:00", wib)

            await create_or_update_user(
                PROBE_ID, "TZ Display", "tzd", "Asia/Jayapura"
            )
            wit = await format_activity_for_user(UTC_MOMENT, PROBE_ID)
            self.assertIn("09:00", wit)
        finally:
            from database.connection import get_db

            db = await get_db()
            await db.execute("DELETE FROM users WHERE user_id = $1", (PROBE_ID,))
            await close_db()


if __name__ == "__main__":
    unittest.main()
