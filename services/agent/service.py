"""Agent service: one bounded snapshot, one LLM call, one normalized decision."""

import asyncio
import logging
from datetime import datetime
from typing import Any

from services.agent.confirmation import ConfirmationLedger
from services.agent.decision import normalize_decision

logger = logging.getLogger(__name__)


def _default_deps() -> dict[str, Any]:
    """Real dependency callables; tests may inject their own."""
    from services.activity_service import get_all_user_activities
    from services.nutrition_service import (
        get_daily_consumed,
        get_recent_food_logs,
        user_today,
    )
    from services.preference_service import get_preferences
    from services.user_service import get_diet_profile, get_recent_conversations, get_user

    async def now_local(user_id):
        from config.settings import APP_TIMEZONE
        import pytz

        user = await get_user(user_id)
        zone = (user or {}).get("timezone") or APP_TIMEZONE
        return datetime.now(pytz.timezone(zone)).strftime("%d %B %Y %H:%M")

    return {
        "user": lambda uid: asyncio.gather(get_user(uid), get_diet_profile(uid)),
        "preferences": get_preferences,
        "activities": lambda uid: get_all_user_activities(uid, limit=5),
        "food": lambda uid: get_recent_food_logs(uid, limit=5),
        "nutrition": get_daily_consumed,
        "conversations": lambda uid: get_recent_conversations(uid, limit=3),
        "today": user_today,
        "now": now_local,
    }


class AgentService:
    """Turn a user message into a bounded decision and optional proposal."""

    def __init__(self, ai_service, ledger: ConfirmationLedger | None = None):
        self.ai = ai_service
        self.ledger = ledger or ConfirmationLedger()

    async def _snapshot(self, user_id: int, deps: dict[str, Any]) -> dict:
        async def call(key: str, *args):
            fn = deps.get(key)
            if fn is None:
                return None
            try:
                result = fn(*args)
                if asyncio.iscoroutine(result) or isinstance(result, asyncio.Future):
                    return await result
                return result
            except Exception as exc:
                logger.warning("Agent snapshot %s failed: %s", key, exc)
                return None

        (
            user_data,
            preferences,
            activities,
            food,
            nutrition,
            conversations,
            today,
            now,
        ) = await asyncio.gather(
            call("user", user_id),
            call("preferences", user_id),
            call("activities", user_id),
            call("food", user_id),
            call("nutrition", user_id),
            call("conversations", user_id),
            call("today", user_id),
            call("now", user_id),
        )
        user, profile = (user_data if isinstance(user_data, tuple) else (user_data, None))
        return {
            "time.local": str(now or ""),
            "context.today": str(today or ""),
            "context.who": {
                "user": user or {},
                "profile": profile or {},
                "preferences": preferences or {},
            },
            "context.nutrition": nutrition or {},
            "context.activities": (activities or [])[:5],
            "context.food": (food or [])[:5],
            "context.conversation": (conversations or [])[:3],
        }

    async def turn(
        self,
        user_id: int,
        message: str,
        *,
        deps: dict[str, Any] | None = None,
        snapshot: dict | None = None,
    ) -> dict:
        """Run exactly one LLM call and return a normalized decision."""
        deps = deps if deps is not None else _default_deps()
        snapshot = snapshot if snapshot is not None else await self._snapshot(user_id, deps)
        raw = await self.ai.agent_decide(message, snapshot)
        decision = normalize_decision(
            raw,
            message=message,
            today=str(snapshot.get("context.today") or ""),
        )
        result = {**decision, "snapshot": snapshot, "user_id": user_id}

        if decision["needs_confirmation"]:
            entry = self.ledger.create(user_id, decision["actions"])
            result["token"] = entry["token"]
            result["revision"] = entry["revision"]
            result["preview"] = entry["preview"]
        return result
