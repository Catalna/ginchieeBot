"""Durable inactivity check-in state and decisions.

The bot sends at most one check-in and one admin notification per inactivity
episode. Decisions are pure so they can be tested without a database or clock.
"""

from datetime import datetime, timedelta, timezone
from typing import Optional

from database.connection import get_db


async def record_interaction(user_id: int) -> None:
    """Mark the user as alive. Called from any incoming update."""
    db = await get_db()
    await db.execute(
        """
        INSERT INTO user_interactions (user_id, last_interaction_at, updated_at)
        SELECT user_id, now(), now() FROM users WHERE user_id = ?
        ON CONFLICT (user_id) DO UPDATE SET
            last_interaction_at = now(),
            updated_at = now()
        """,
        (user_id,),
    )


async def get_last_interaction(user_id: int) -> Optional[datetime]:
    db = await get_db()
    result = await db.execute(
        "SELECT last_interaction_at FROM user_interactions WHERE user_id = ?",
        (user_id,),
    )
    row = await result.fetchone()
    return row["last_interaction_at"] if row else None


async def get_open_notice(user_id: int) -> Optional[dict]:
    db = await get_db()
    result = await db.execute(
        """
        SELECT id, checkin_sent_at, admin_notified_at
        FROM inactivity_notices
        WHERE user_id = ? AND resolved_at IS NULL
        ORDER BY id DESC LIMIT 1
        """,
        (user_id,),
    )
    row = await result.fetchone()
    return dict(row) if row else None


async def start_notice(user_id: int, episode_started_at: datetime) -> Optional[dict]:
    """Create one open notice for an inactivity episode."""
    db = await get_db()
    result = await db.execute(
        """
        INSERT INTO inactivity_notices (user_id, episode_started_at)
        VALUES (?, ?)
        ON CONFLICT (user_id) WHERE resolved_at IS NULL DO NOTHING
        RETURNING id, checkin_sent_at, admin_notified_at
        """,
        (user_id, episode_started_at),
    )
    row = await result.fetchone()
    return dict(row) if row else await get_open_notice(user_id)


async def mark_checkin_sent(notice_id: int, sent_at: datetime) -> None:
    db = await get_db()
    await db.execute(
        "UPDATE inactivity_notices SET checkin_sent_at = ? WHERE id = ?",
        (sent_at, notice_id),
    )


async def mark_admin_notified(notice_id: int, sent_at: datetime) -> None:
    db = await get_db()
    await db.execute(
        "UPDATE inactivity_notices SET admin_notified_at = ? WHERE id = ?",
        (sent_at, notice_id),
    )


async def resolve_open_notice(user_id: int, resolved_at: Optional[datetime] = None) -> None:
    db = await get_db()
    await db.execute(
        """
        UPDATE inactivity_notices
        SET resolved_at = ?
        WHERE user_id = ? AND resolved_at IS NULL
        """,
        (resolved_at or datetime.now(timezone.utc), user_id),
    )


def decide_inactivity_action(
    last_interaction_at: Optional[datetime],
    notice: Optional[dict],
    *,
    now: Optional[datetime] = None,
    days: int = 3,
) -> str:
    """Choose the next action for a monitored user.

    Returns ``send_checkin``, ``notify_admin`` or ``none``.
    """
    now = now or datetime.now(timezone.utc)
    if last_interaction_at is None:
        return "none"

    if last_interaction_at.tzinfo is None:
        last_interaction_at = last_interaction_at.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    if now - last_interaction_at < timedelta(days=days):
        return "none"

    if notice is None:
        return "send_checkin"
    if not notice.get("checkin_sent_at"):
        return "send_checkin"
    checkin_sent_at = notice.get("checkin_sent_at")
    if (
        checkin_sent_at
        and not notice.get("admin_notified_at")
        and now - checkin_sent_at >= timedelta(days=1)
    ):
        return "notify_admin"
    return "none"
