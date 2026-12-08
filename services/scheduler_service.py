"""
services/scheduler_service.py
APScheduler setup — checks due meal reminders and activity reminders every minute.
"""

import logging
from datetime import datetime, timedelta

import pytz
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from services.activity_service import get_due_activity_reminders, mark_reminded
from services.inactivity_service import (
    decide_inactivity_action,
    get_last_interaction,
    get_open_notice,
    mark_admin_notified,
    mark_checkin_sent,
    start_notice,
)
from services.reminder_service import generate_reminder_message
from services.target_service import create_target_proposal
from services.user_service import get_all_active_schedules, get_user

logger = logging.getLogger(__name__)

CHECKIN_MESSAGE = (
    "Haii, aku cuma mau cek kamu baik-baik ajaa 💛 "
    "Kalau sempat, kabarin aku yaa!"
)

_scheduler: AsyncIOScheduler | None = None

#: In-memory guard so a meal reminder is sent at most once per user/meal/day,
#: even though the matching window spans several scheduler ticks.
_sent_today: set[tuple[int, str, str]] = set()


def get_scheduler() -> AsyncIOScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler()
    return _scheduler


async def _run_inactivity_check(
    bot,
    *,
    user_id: int,
    admin_user_id: int,
    monitored_user_id: int,
    days: int,
    checkin_hour: int,
    now: datetime | None = None,
    timezone_name: str = "Asia/Jakarta",
) -> None:
    """Send a check-in at the user's local hour and alert the admin once."""
    if user_id != monitored_user_id:
        return

    now = now or datetime.now(pytz.utc)
    try:
        user_tz = pytz.timezone(timezone_name)
    except Exception:
        user_tz = pytz.timezone("Asia/Jakarta")
    now_local = now.astimezone(user_tz)
    if now_local.hour != checkin_hour:
        return

    last_interaction = await get_last_interaction(user_id)
    notice = await get_open_notice(user_id)
    action = decide_inactivity_action(last_interaction, notice, now=now, days=days)

    if action == "send_checkin":
        notice = await start_notice(user_id, last_interaction)
        if not notice:
            return
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ aku baik-baik saja", callback_data="checkin:ok"),
            InlineKeyboardButton("🆘 butuh bantuan", callback_data="checkin:help"),
        ]])
        await bot.send_message(
            chat_id=user_id,
            text=CHECKIN_MESSAGE,
            reply_markup=keyboard,
        )
        await mark_checkin_sent(notice["id"], now)
        return

    if action == "notify_admin" and notice:
        await bot.send_message(
            chat_id=admin_user_id,
            text="Info dari Ginchiee: user yang kamu pantau belum merespons check-in selama 24 jam.",
        )
        await mark_admin_notified(notice["id"], now)


async def _check_monitored_user_inactivity(
    bot,
    *,
    monitored_user_id: int,
    admin_user_id: int,
    days: int,
    checkin_hour: int,
) -> None:
    if monitored_user_id <= 0 or admin_user_id <= 0:
        return
    user = await get_user(monitored_user_id)
    await _run_inactivity_check(
        bot,
        user_id=monitored_user_id,
        admin_user_id=admin_user_id,
        monitored_user_id=monitored_user_id,
        days=days,
        checkin_hour=checkin_hour,
        timezone_name=(user or {}).get("timezone") or "Asia/Jakarta",
    )


async def _run_weekly_target_review(
    bot,
    *,
    user_id: int,
    monitored_user_id: int,
    timezone_name: str,
    now: datetime | None = None,
) -> None:
    """Offer a separate weekly target review only to an active user."""
    if user_id != monitored_user_id:
        return
    now = now or datetime.now(pytz.utc)
    try:
        user_tz = pytz.timezone(timezone_name)
    except Exception:
        user_tz = pytz.timezone("Asia/Jakarta")
    local_now = now.astimezone(user_tz)
    if local_now.weekday() != 0 or local_now.hour != 9:
        return

    last_interaction = await get_last_interaction(user_id)
    if last_interaction is None or now - last_interaction >= timedelta(days=3):
        return
    if await get_open_notice(user_id):
        return

    proposal = await create_target_proposal(user_id)
    if not proposal:
        return

    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "✅ pakai target ini",
            callback_data=f"target:{proposal['id']}:yes",
        ),
        InlineKeyboardButton(
            "nanti saja",
            callback_data=f"target:{proposal['id']}:no",
        ),
    ]])
    await bot.send_message(
        chat_id=user_id,
        text=(
            "📊 Evaluasi pola makan mingguan\n"
            f"{proposal['reason']}\n"
            f"Usulan target: {proposal['calories']} kcal · "
            f"protein {proposal['protein_g']}g · karbo {proposal['carbs_g']}g · "
            f"lemak {proposal['fat_g']}g.\n"
            "Target hanya berubah kalau kamu menyetujui."
        ),
        reply_markup=keyboard,
    )


async def _check_monitored_user_weekly_review(bot, *, monitored_user_id: int) -> None:
    if monitored_user_id <= 0:
        return
    user = await get_user(monitored_user_id)
    await _run_weekly_target_review(
        bot,
        user_id=monitored_user_id,
        monitored_user_id=monitored_user_id,
        timezone_name=(user or {}).get("timezone") or "Asia/Jakarta",
    )


async def _check_reminders(bot, ai_service) -> None:
    """
    Runs every minute at :00. Sends meal reminders that are due.

    Matching used to require `current_hhmm == meal_time` exactly, which silently
    dropped a whole day's reminder whenever the event loop was blocked for more
    than 60s by a slow model call (max_instances=1). A 5-minute window with a
    `last_sent` guard keeps it at-most-once per day while tolerating a slow tick.
    """
    schedules = await get_all_active_schedules()
    now_utc = datetime.now(pytz.utc)

    for sched in schedules:
        user_id = sched["user_id"]
        meal_type = sched["meal_type"]
        meal_time = sched["time"]          # HH:MM
        user_tz_str = sched.get("timezone") or "Asia/Jakarta"

        try:
            user_tz = pytz.timezone(user_tz_str)
            now_local = now_utc.astimezone(user_tz)
            current_hhmm = now_local.strftime("%H:%M")

            if not _within_window(current_hhmm, meal_time):
                continue

            # At-most-once per user/meal/day even if the window overlaps ticks.
            sent_key = (user_id, meal_type, now_local.strftime("%Y-%m-%d"))
            if sent_key in _sent_today:
                continue

            logger.info("Sending %s reminder to user %s at %s", meal_type, user_id, meal_time)
            message = await generate_reminder_message(
                user_id=user_id,
                meal_type=meal_type,
                ai_service=ai_service,
            )
            await bot.send_message(chat_id=user_id, text=message)

            # Only mark as sent after a successful delivery, so a failed send is
            # retried on the next tick inside the same window.
            _sent_today.add(sent_key)
            _prune_sent_cache(now_local)

        except Exception as e:
            logger.error(f"Error processing meal reminder for user {user_id}: {e}")


def _within_window(current_hhmm: str, target_hhmm: str, grace_minutes: int = 5) -> bool:
    """True when `current_hhmm` is at or after `target_hhmm` within grace."""
    def to_minutes(value: str) -> int | None:
        try:
            hours, minutes = value.split(":")
            total = int(hours) * 60 + int(minutes)
            return total if 0 <= total < 24 * 60 else None
        except (ValueError, AttributeError):
            return None

    now = to_minutes(current_hhmm)
    target = to_minutes(target_hhmm)
    if now is None or target is None:
        return False

    # Same-minute window, extended by the grace period so a slow tick still fires.
    return target <= now <= target + grace_minutes


def _prune_sent_cache(now_local: datetime) -> None:
    """Keep the in-memory dedupe set small and relevant."""
    if len(_sent_today) < 500:
        return
    today = now_local.strftime("%Y-%m-%d")
    for key in [k for k in _sent_today if k[2] != today]:
        _sent_today.discard(key)


async def _check_activity_reminders(bot, ai_service) -> None:
    """
    Runs every minute. Finds all due activity reminders and sends them.
    """
    try:
        due = await get_due_activity_reminders()
    except Exception as e:
        logger.error(f"Error fetching due activity reminders: {e}")
        return

    for activity in due:
        user_id = activity["user_id"]
        activity_id = activity["id"]
        try:
            context = {
                "title": activity["title"],
                "description": activity.get("description", ""),
                "activity_dt": activity["activity_dt"],
                "remind_mins": activity["remind_mins"],
                "user_name": activity.get("user_name", "kamu"),
            }
            message = await ai_service.generate_activity_reminder(context)
            await bot.send_message(
                chat_id=user_id,
                text=message,
                parse_mode="Markdown",
            )
            await mark_reminded(activity_id)
            logger.info(
                f"Sent activity reminder for '{activity['title']}' to user {user_id}"
            )
        except Exception as e:
            logger.error(
                f"Error sending activity reminder id={activity_id} to user {user_id}: {e}"
            )


def start_scheduler(bot, ai_service) -> AsyncIOScheduler:
    """Initialize and start the APScheduler."""
    scheduler = get_scheduler()

    # Meal reminder check — every minute at :00 seconds
    scheduler.add_job(
        _check_reminders,
        trigger=CronTrigger(second=0),
        args=[bot, ai_service],
        id="reminder_check",
        replace_existing=True,
        max_instances=1,
    )

    from config.settings import (
        ADMIN_USER_ID,
        INACTIVITY_CHECKIN_HOUR,
        INACTIVITY_DAYS,
        MONITORED_USER_ID,
    )

    # Evaluate hourly and act only at 09:00 in the monitored user's timezone.
    scheduler.add_job(
        _check_monitored_user_inactivity,
        trigger=CronTrigger(minute=0),
        kwargs={
            "bot": bot,
            "monitored_user_id": MONITORED_USER_ID,
            "admin_user_id": ADMIN_USER_ID,
            "days": INACTIVITY_DAYS,
            "checkin_hour": INACTIVITY_CHECKIN_HOUR,
        },
        id="inactivity_checkin",
        replace_existing=True,
        max_instances=1,
    )

    scheduler.add_job(
        _check_monitored_user_weekly_review,
        trigger=CronTrigger(minute=0),
        kwargs={
            "bot": bot,
            "monitored_user_id": MONITORED_USER_ID,
        },
        id="weekly_target_review",
        replace_existing=True,
        max_instances=1,
    )

    # Activity reminder check — every minute at :30 seconds (offset to avoid overlap)
    scheduler.add_job(
        _check_activity_reminders,
        trigger=CronTrigger(second=30),
        args=[bot, ai_service],
        id="activity_reminder_check",
        replace_existing=True,
        max_instances=1,
    )

    scheduler.start()
    logger.info("Scheduler started — checking meal & activity reminders every minute.")
    return scheduler


def stop_scheduler() -> None:
    scheduler = get_scheduler()
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped.")
