import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock


class InactivitySchedulerTests(unittest.IsolatedAsyncioTestCase):
    def test_checkin_message_is_warm_and_not_diet_framed(self):
        from services.scheduler_service import CHECKIN_MESSAGE

        self.assertIn("baik-baik ajaa", CHECKIN_MESSAGE)
        self.assertNotIn("diet", CHECKIN_MESSAGE.lower())

    async def test_send_checkin_has_no_diet_framing(self):
        from services.scheduler_service import _run_inactivity_check

        bot = AsyncMock()
        sent_at = datetime(2026, 12, 8, 2, tzinfo=timezone.utc)
        last = sent_at - timedelta(days=3, hours=1)
        notice = {"id": 42, "checkin_sent_at": None, "admin_notified_at": None}

        with unittest.mock.patch("services.scheduler_service.get_last_interaction", AsyncMock(return_value=last)), \
             unittest.mock.patch("services.scheduler_service.get_open_notice", AsyncMock(return_value=None)), \
             unittest.mock.patch("services.scheduler_service.start_notice", AsyncMock(return_value=notice)), \
             unittest.mock.patch("services.scheduler_service.mark_checkin_sent", AsyncMock()) as mark_sent:
            await _run_inactivity_check(
                bot,
                user_id=6668307937,
                admin_user_id=8531988372,
                monitored_user_id=6668307937,
                days=3,
                checkin_hour=9,
                now=sent_at,
            )

        kwargs = bot.send_message.await_args.kwargs
        text = kwargs["chat_id"], kwargs["text"]
        rendered = kwargs["text"]
        self.assertIn("baik-baik ajaa", rendered)
        self.assertNotIn("kalori", rendered.lower())
        self.assertNotIn("diet", rendered.lower())
        self.assertEqual(text[0], 6668307937)
        mark_sent.assert_awaited_once()

    async def test_no_checkin_outside_local_scheduled_hour(self):
        from services.scheduler_service import _run_inactivity_check

        bot = AsyncMock()
        sent_at = datetime(2026, 12, 8, 3, tzinfo=timezone.utc)
        last = sent_at - timedelta(days=4)
        with unittest.mock.patch("services.scheduler_service.get_last_interaction", AsyncMock(return_value=last)) as get_last:
            await _run_inactivity_check(
                bot,
                user_id=6668307937,
                admin_user_id=8531988372,
                monitored_user_id=6668307937,
                days=3,
                checkin_hour=9,
                now=sent_at,
            )

        bot.send_message.assert_not_awaited()
        get_last.assert_not_awaited()

    async def test_notify_admin_after_unanswered_checkin_once(self):
        from services.scheduler_service import _run_inactivity_check

        bot = AsyncMock()
        now = datetime(2026, 12, 9, 2, tzinfo=timezone.utc)
        last = now - timedelta(days=4)
        notice = {
            "id": 42,
            "checkin_sent_at": now - timedelta(days=1),
            "admin_notified_at": None,
        }
        with unittest.mock.patch("services.scheduler_service.get_last_interaction", AsyncMock(return_value=last)), \
             unittest.mock.patch("services.scheduler_service.get_open_notice", AsyncMock(return_value=notice)), \
             unittest.mock.patch("services.scheduler_service.mark_admin_notified", AsyncMock()) as mark_admin:
            await _run_inactivity_check(
                bot,
                user_id=6668307937,
                admin_user_id=8531988372,
                monitored_user_id=6668307937,
                days=3,
                checkin_hour=9,
                now=now,
            )

        kwargs = bot.send_message.await_args.kwargs
        self.assertEqual(kwargs["chat_id"], 8531988372)
        self.assertIn("belum merespons", kwargs["text"].lower())
        self.assertNotIn("makan", kwargs["text"].lower())
        mark_admin.assert_awaited_once()

    async def test_weekly_target_review_is_separate_and_confirmable(self):
        from services.scheduler_service import _run_weekly_target_review

        bot = AsyncMock()
        now = datetime(2026, 12, 7, 2, tzinfo=timezone.utc)  # Monday, 09:00 WIB
        last = now - timedelta(hours=2)
        notice = None
        proposal = {
            "id": 77,
            "calories": 1900,
            "protein_g": 143,
            "carbs_g": 190,
            "fat_g": 63,
            "reason": "Pola asupan menunjukkan tren kelebihan kalori.",
        }
        with unittest.mock.patch("services.scheduler_service.get_last_interaction", AsyncMock(return_value=last)), \
             unittest.mock.patch("services.scheduler_service.get_open_notice", AsyncMock(return_value=notice)), \
             unittest.mock.patch("services.scheduler_service.create_target_proposal", AsyncMock(return_value=proposal)):
            await _run_weekly_target_review(
                bot,
                user_id=6668307937,
                monitored_user_id=6668307937,
                timezone_name="Asia/Jakarta",
                now=now,
            )

        kwargs = bot.send_message.await_args.kwargs
        self.assertIn("usulan target", kwargs["text"].lower())
        self.assertIn("1900", kwargs["text"])
        self.assertIsNotNone(kwargs["reply_markup"])


if __name__ == "__main__":
    unittest.main()
