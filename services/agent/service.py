"""Agent service: one bounded snapshot, one LLM call, one normalized decision."""

import asyncio
import logging
import re
from datetime import datetime
from typing import Any

from services.agent.confirmation import ConfirmationLedger
from services.agent.decision import normalize_decision
from services.agent.tools import TOOL_REGISTRY

logger = logging.getLogger(__name__)


def _stored_agenda_report(message: str, snapshot: dict) -> str | None:
    """Render agenda answers from persisted datetimes, never from LLM prose."""
    if not re.search(r"\b(agenda|jadwal)\b", message, re.I):
        return None
    if not re.search(r"\?|apa saja|ada jadwal|jadwal apa|lihat agenda|tampilkan", message, re.I):
        return None

    from datetime import date, timedelta
    import pytz
    from services.activity_service import format_activity_datetime

    today_text = str(snapshot.get("context.today") or "")[:10]
    try:
        today = date.fromisoformat(today_text)
    except ValueError:
        return None
    user = ((snapshot.get("context.who") or {}).get("user") or {})
    tz_name = str(user.get("timezone") or "Asia/Jakarta")
    try:
        zone = pytz.timezone(tz_name)
    except pytz.UnknownTimeZoneError:
        tz_name = "Asia/Jakarta"
        zone = pytz.timezone(tz_name)
    wanted_day = today + timedelta(days=1) if re.search(r"\bbesok\b", message, re.I) else (
        today if re.search(r"\bhari ini\b|\bsekarang\b", message, re.I) else None
    )
    lines = []
    for activity in snapshot.get("context.activities") or []:
        raw_dt = activity.get("activity_dt")
        if not raw_dt:
            continue
        try:
            dt = raw_dt if isinstance(raw_dt, datetime) else datetime.fromisoformat(
                str(raw_dt).replace("Z", "+00:00")
            )
        except ValueError:
            logger.warning("Skipping malformed stored activity datetime: %r", raw_dt)
            continue
        local_dt = zone.localize(dt) if dt.tzinfo is None else dt.astimezone(zone)
        if wanted_day and local_dt.date() != wanted_day:
            continue
        formatted = format_activity_datetime(raw_dt, tz_name=tz_name)
        lines.append(f"- {activity.get('title') or 'Kegiatan'} — {formatted}")
    if not lines:
        suffix = f" untuk {wanted_day.isoformat()}" if wanted_day else ""
        return f"Belum ada agenda tersimpan{suffix}."
    return "Agenda tersimpan:\n" + "\n".join(lines)


def _agenda_report_day(message: str, snapshot: dict) -> str | None:
    """Return a local ISO day for supported relative-day agenda questions."""
    if not re.search(r"\b(agenda|jadwal)\b", message, re.I):
        return None
    if not re.search(r"\?|apa saja|ada jadwal|jadwal apa|lihat agenda|tampilkan", message, re.I):
        return None
    try:
        today = datetime.fromisoformat(
            str(snapshot.get("context.today") or "")[:10]
        ).date()
    except ValueError:
        return None
    if re.search(r"\bbesok\b", message, re.I):
        from datetime import timedelta

        return (today + timedelta(days=1)).isoformat()
    if re.search(r"\bhari ini\b|\bsekarang\b", message, re.I):
        return today.isoformat()
    return None


def _default_deps() -> dict[str, Any]:
    """Real dependency callables; tests may inject their own."""
    from services.activity_service import get_all_user_activities
    from services.activity_service import get_activities_for_date
    from services.nutrition_service import (
        get_daily_consumed,
        get_recent_food_logs,
        user_today,
    )
    from services.preference_service import get_preferences
    from services.target_service import get_active_target
    from services.user_service import (
        get_diet_profile, get_meal_schedules, get_recent_conversations, get_user
    )

    async def now_local(user_id):
        from config.settings import APP_TIMEZONE
        import pytz

        user = await get_user(user_id)
        zone = (user or {}).get("timezone") or APP_TIMEZONE
        return datetime.now(pytz.timezone(zone)).strftime("%d %B %Y %H:%M")

    return {
        "user": lambda uid: asyncio.gather(get_user(uid), get_diet_profile(uid)),
        "preferences": get_preferences,
        "meal_schedules": get_meal_schedules,
        "target": get_active_target,
        "activities": lambda uid: get_all_user_activities(uid, limit=5),
        "activities_all": lambda uid: get_all_user_activities(uid, limit=200),
        "activities_for_day": get_activities_for_date,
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
            meal_schedules,
            target,
            activities,
            food,
            nutrition,
            conversations,
            today,
            now,
        ) = await asyncio.gather(
            call("user", user_id),
            call("preferences", user_id),
            call("meal_schedules", user_id),
            call("target", user_id),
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
                "meal_schedules": meal_schedules or [],
                "target": target or {},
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
        conversation_state: dict | None = None,
    ) -> dict:
        """Run exactly one LLM call and return a normalized decision."""
        deps = deps if deps is not None else _default_deps()
        snapshot = snapshot if snapshot is not None else await self._snapshot(user_id, deps)
        report_day = _agenda_report_day(message, snapshot)
        report_read_failed = False
        read_for_day = deps.get("activities_for_day")
        if report_day and read_for_day:
            try:
                rows = read_for_day(user_id, report_day)
                if asyncio.iscoroutine(rows) or isinstance(rows, asyncio.Future):
                    rows = await rows
                snapshot = dict(snapshot)
                snapshot["context.activities"] = list(rows or [])
            except Exception:
                logger.exception("Agent agenda report read failed")
                report_read_failed = True
        if conversation_state:
            snapshot = dict(snapshot)
            snapshot["context.agent_state"] = {
                key: conversation_state.get(key)
                for key in ("phase", "draft", "clarification", "started_at")
            }
        raw = await self.ai.agent_decide(message, snapshot)
        decision = normalize_decision(
            raw,
            message=message,
            today=str(snapshot.get("context.today") or ""),
            snapshot=snapshot,
        )

        # 1. Resolve name-based edit/delete targets against ALL owned activities.
        from services.agent.resolver import resolve_activity_targets

        actions, resolver_clarification = await resolve_activity_targets(
            user_id, decision["actions"], deps, snapshot)
        decision["actions"] = actions
        if resolver_clarification:
            decision.update(
                kind="clarification", clarification=resolver_clarification,
                actions=[], needs_confirmation=False)

        # 2. Deterministic date resolution + past-time rollover.
        if not resolver_clarification:
            from datetime import date as _date, datetime as _datetime

            from services.agent.date_parser import resolve_activity_datetime

            try:
                today_date = _date.fromisoformat(
                    str(snapshot.get("context.today") or "")[:10])
            except ValueError:
                today_date = None
            if today_date:
                import pytz
                from config.settings import APP_TIMEZONE

                tz_name = str(
                    ((snapshot.get("context.who") or {}).get("user") or {}).get("timezone")
                    or APP_TIMEZONE
                )
                try:
                    now_dt = _datetime.now(pytz.timezone(tz_name))
                except pytz.UnknownTimeZoneError:
                    now_dt = _datetime.now(pytz.timezone(APP_TIMEZONE))
                ambiguous_date = False
                for action in decision["actions"]:
                    if action["tool"] not in {"activity.create", "activity.update"}:
                        continue
                    if not action["args"].get("time"):
                        continue
                    parsed = resolve_activity_datetime(
                        message, str(action["args"]["time"]), today_date, now_dt)
                    if parsed.status == "ok":
                        if (
                            action["tool"] == "activity.create"
                            and parsed.source == "assumption"
                            and parsed.label
                        ):
                            action["args"]["assumption_note"] = parsed.label
                        # An edit keeps the stored date unless the user names a
                        # new one. Never silently move an existing agenda.
                        if action["tool"] == "activity.create" and (
                            not action["args"].get("date") or parsed.source == "user"
                        ):
                            action["args"]["date"] = parsed.value
                        elif (
                            action["tool"] == "activity.update"
                            and parsed.source == "user"
                            and not action["args"].get("date")
                        ):
                            action["args"]["date"] = parsed.value
                    elif parsed.status == "ambiguous":
                        ambiguous_date = True
                        break
                if ambiguous_date:
                    decision.update(
                        kind="clarification",
                        clarification={
                            "question": (
                                "'minggu depan' itu maksudmu 7 hari mulai besok "
                                "atau pekan kalender? Pilih salah satu ya."
                            ),
                            "options": ["7 hari mulai besok", "pekan kalender"],
                        },
                        actions=[], needs_confirmation=False,
                    )

        # 3. Immediate actions (food.log): write, verify, then report with detail.
        if decision["kind"] != "clarification":
            from services.agent.confirmation import execute_action

            remaining = []
            immediate = []
            for action in decision["actions"]:
                if TOOL_REGISTRY.get(action["tool"], {}).get("executes_immediate"):
                    try:
                        result = await execute_action(
                            user_id, action["tool"], action["args"],
                            ai_service=self.ai)
                        immediate.append(result)
                    except Exception as exc:
                        logger.exception("Immediate action %s failed", action["tool"])
                        decision["execution_failed"] = str(exc)
                else:
                    remaining.append(action)
            decision["actions"] = remaining
            decision["immediate_results"] = immediate
            if decision.get("execution_failed"):
                decision["response"] = (
                    f"⚠️ Gagal menyimpan: {decision['execution_failed']}."
                )
            if immediate:
                details = [
                    item["detail"] if isinstance(item, dict) else str(item)
                    for item in immediate
                ]
                ids = [
                    int(value)
                    for item in immediate if isinstance(item, dict)
                    for value in item.get("ids", [])
                ]
                failed = str(decision.get("execution_failed") or "")
                if failed:
                    decision["response"] = (
                        f"⚠️ Gagal menyimpan: {failed}. " + "; ".join(details))
                else:
                    base = str(decision.get("response") or "").strip()
                    if (
                        not base
                        or re.search(
                            r"belum (menyimpan|ada yang|aku simpan)|konfirmasi dulu",
                            base, re.I,
                        )
                    ):
                        base = "Oke, aku catat ya 🌸"
                    decision["response"] = (
                        f"{base}\n\n✅ Tercatat (perkiraan):\n" + "; ".join(details))
                    decision["food_action_keyboard"] = ids
            decision["needs_confirmation"] = bool(decision["actions"]) and any(
                TOOL_REGISTRY.get(action["tool"], {}).get("requires_confirmation", False)
                for action in decision["actions"]
            )
            if not decision["needs_confirmation"]:
                decision["kind"] = "answer"

        if report_read_failed:
            decision.update(
                kind="answer",
                response="Aku belum bisa membaca agenda tersimpan sekarang—coba lagi sebentar ya.",
                actions=[], clarification={}, needs_confirmation=False,
            )

        # 4. Agenda-list questions get the deterministic 3-part bubble.
        from services.agent.agenda_report import (
            build_agenda_bubble, is_agenda_list_question,
        )

        if is_agenda_list_question(message) and not report_read_failed:
            bubble, _ = await build_agenda_bubble(message, snapshot, self.ai)
            decision.update(
                kind="answer", response=bubble, actions=[], clarification={},
                needs_confirmation=False,
            )
        else:
            read_only_turn = all(
                not TOOL_REGISTRY.get(action.get("tool"), {}).get(
                    "requires_confirmation", False
                )
                for action in decision["actions"]
            )
            if not report_read_failed and read_only_turn:
                report = _stored_agenda_report(message, snapshot)
                if report is not None:
                    decision["response"] = report
                    if decision["kind"] != "answer":
                        decision.update(
                            kind="answer", actions=[], clarification={},
                            needs_confirmation=False,
                        )

        result = {**decision, "snapshot": snapshot, "user_id": user_id}

        if decision["needs_confirmation"]:
            entry = self.ledger.create(user_id, decision["actions"])
            result["token"] = entry["token"]
            result["revision"] = entry["revision"]
            result["preview"] = entry["preview"]
            if immediate:
                detail_line = "Sudah tercatat: " + "; ".join(details) + "\n\n"
                result["preview"] = detail_line + result["preview"]
        return result
