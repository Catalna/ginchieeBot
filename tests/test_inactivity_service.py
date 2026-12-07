import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock


class InactivityDecisionTests(unittest.TestCase):
    def test_inactive_user_gets_one_checkin(self):
        from services.inactivity_service import decide_inactivity_action

        now = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
        last = now - timedelta(days=3, hours=1)
        action = decide_inactivity_action(last, None, now=now, days=3)

        self.assertEqual(action, "send_checkin")

    def test_open_unnotified_notice_gets_admin_notification(self):
        from services.inactivity_service import decide_inactivity_action

        now = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
        last = now - timedelta(days=4)
        notice = {"checkin_sent_at": now - timedelta(days=1), "admin_notified_at": None}
        action = decide_inactivity_action(last, notice, now=now, days=3)

        self.assertEqual(action, "notify_admin")

    def test_same_day_checkin_does_not_notify_admin_yet(self):
        from services.inactivity_service import decide_inactivity_action

        now = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
        last = now - timedelta(days=4)
        notice = {"checkin_sent_at": now - timedelta(hours=2), "admin_notified_at": None}
        action = decide_inactivity_action(last, notice, now=now, days=3)

        self.assertEqual(action, "none")

    def test_already_notified_notice_gets_no_action(self):
        from services.inactivity_service import decide_inactivity_action

        now = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
        last = now - timedelta(days=5)
        notice = {
            "checkin_sent_at": now - timedelta(days=2),
            "admin_notified_at": now - timedelta(days=1),
        }
        action = decide_inactivity_action(last, notice, now=now, days=3)

        self.assertEqual(action, "none")

    def test_recent_interaction_gets_no_action(self):
        from services.inactivity_service import decide_inactivity_action

        now = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
        last = now - timedelta(hours=2)
        action = decide_inactivity_action(last, None, now=now, days=3)

        self.assertEqual(action, "none")


class InactivityPersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_record_interaction_binds_one_user_id(self):
        from services.inactivity_service import record_interaction

        db = AsyncMock()
        with unittest.mock.patch(
            "services.inactivity_service.get_db", AsyncMock(return_value=db)
        ):
            await record_interaction(6668307937)

        args = db.execute.await_args.args
        self.assertEqual(args[1], (6668307937,))


if __name__ == "__main__":
    unittest.main()
