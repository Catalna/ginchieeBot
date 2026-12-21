"""Agent service: one bounded snapshot, one LLM call, one normalized decision."""

import asyncio
from datetime import date, datetime
import logging
import re
from typing import Any

from services.agent.agenda_report import (
    agenda_report_day,
    build_agenda_bubble,
    is_agenda_list_question,
)
from services.agent.confirmation import ConfirmationLedger
from services.agent.decision import normalize_decision
from services.agent.tools import TOOL_REGISTRY

logger = logging.getLogger(__name__)

#: A new agenda request must not be swallowed as an edit of the active draft.
_NEW_AGENDA_RE = re.compile(
    r"\b(tambah|tambahin|tambahkan|bikin|buatin|buatkan|agenda baru|jadwal baru)\b",
    re.I,
)
_DRAFT_REUSE_RE = re.compile(
    r"\b(jadwalnya|agendanya|itu|boleh|iya|iyaa|oke|sip|gas|lanjut|saja|"
    r"teruskan|pakai itu)\b", re.I,
)
_NO_EXTRA_RE = re.compile(
    r"\b(tidak ada|nggak ada|ga ada|gak ada|nggak|nope|none|no)\b", re.I,
)
_EXTRA_TIME_RE = re.compile(
    r"\b\d{1,2}(?:[.:]\d{2})?\s*(?:pagi|siang|sore|malam)\b"
    r"|\b(?:jam|pukul)\s*\d{1,2}(?:[.:]\d{2})?"
    r"(?!\s*(?:pagi|siang|sore|malam))\b", re.I,
)
_TIME_RANGE_RE = re.compile(
    r"\b(?:jam|pukul)\s*(\d{1,2}[.:]\d{2})\s*"
    r"(?:sampai|to)\s*(\d{1,2}[.:]\d{2})\b", re.I,
)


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
        "conversations": lambda uid: get_recent_conversations(uid, limit=6),
        "today": user_today,
        "now": now_local,
    }


def _availability_question(snapshot: dict, day: str) -> str:
    """Ask about commitments that are not yet in the database."""
    try:
        from services.agent.date_parser import format_id_date

        label = format_id_date(date.fromisoformat(day[:10]))
    except (TypeError, ValueError):
        label = str(day)
    rows = snapshot.get("context.day_activities") or []
    listed = []
    for row in rows[:5]:
        raw = row.get("activity_dt")
        try:
            stamp = (
                raw if isinstance(raw, datetime)
                else datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            )
            listed.append(
                f"{row.get('title') or 'Kegiatan'} {stamp.hour:02d}:{stamp.minute:02d}")
        except (TypeError, ValueError):
            continue
    if listed:
        opening = f"Aku cek dulu, {label} kamu sudah ada {', '.join(listed)}."
    else:
        opening = f"Aku cek dulu, {label} belum ada agenda tersimpan."
    return (
        f"{opening} Ada kegiatan lain yang belum tercatat—kelas, meeting, "
        "atau janji—dan jam berapa? Kalau tidak ada, balas 'tidak ada' ya."
    )


def _extra_times(message: str) -> list[str]:
    from services.agent.time_parser import parse_indonesian_time

    def clock(token: str) -> str | None:
        try:
            hour, minute = (int(part) for part in re.split(r"[.:]", token)[:2])
        except (TypeError, ValueError):
            return None
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return f"{hour:02d}:{minute:02d}"
        return None

    ranged = _TIME_RANGE_RE.search(str(message or ""))
    if ranged:
        pair = [clock(ranged.group(1)), clock(ranged.group(2))]
        return [value for value in pair if value]
    whole = parse_indonesian_time(message)
    if whole.status == "ok" and whole.value:
        return [whole.value]
    found = []
    for match in _EXTRA_TIME_RE.finditer(str(message or "")):
        parsed = parse_indonesian_time(match.group(0))
        if parsed.status == "ok" and parsed.value:
            found.append(parsed.value)
    return found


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
        # asyncio.gather() returns a LIST, not a tuple. The default `user`
        # dependency gathers get_user + get_diet_profile, so treat any 2-item
        # sequence as (user, profile) and keep a plain dict as just the user.
        # Passing the list through made context.who.user a list and crashed
        # every real snapshot at the timezone lookup.
        if isinstance(user_data, (list, tuple)) and len(user_data) == 2:
            user, profile = user_data
        else:
            user, profile = user_data, None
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
        report_day = agenda_report_day(message, snapshot)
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
        # For a new schedule request, give the LLM the user's existing agenda
        # for the requested day so suggested times do not collide with it.
        if not report_day:
            try:
                today_for_request = date.fromisoformat(
                    str(snapshot.get("context.today") or "")[:10])
                from services.agent.date_parser import resolve_date_expression

                requested = resolve_date_expression(
                    message, today_for_request,
                    datetime.combine(today_for_request, datetime.min.time()))
                read_day_for_suggestion = deps.get("activities_for_day")
                if (
                    requested.status == "ok" and requested.value
                    and read_day_for_suggestion
                ):
                    rows = read_day_for_suggestion(user_id, requested.value)
                    if asyncio.iscoroutine(rows) or isinstance(rows, asyncio.Future):
                        rows = await rows
                    snapshot = dict(snapshot)
                    snapshot["context.day_activities"] = list(rows or [])
            except Exception:
                logger.exception("Agent day-activity read failed")
        raw = await self.ai.agent_decide(message, snapshot)
        immediate: list = []
        details: list[str] = []
        decision = normalize_decision(
            raw,
            message=message,
            today=str(snapshot.get("context.today") or ""),
            snapshot=snapshot,
        )

        # 1a. An active tokenized draft owns the turn until it is confirmed.
        # A genuinely new agenda request starts a fresh draft instead.
        active_draft = None
        if conversation_state:
            candidate = conversation_state.get("draft")
            if isinstance(candidate, dict) and candidate.get("kind") == "agenda":
                active_draft = candidate
        draft_handled = False
        tz_name = str(
            ((snapshot.get("context.who") or {}).get("user") or {}).get("timezone")
            or "Asia/Jakarta"
        )
        if active_draft and active_draft.get("availability_pending"):
            from services.agent.agenda_draft import render_draft, to_actions

            if _NO_EXTRA_RE.search(message):
                active_draft.pop("availability_pending", None)
                decision.update(
                    kind="proposal", actions=to_actions(active_draft),
                    response=render_draft(active_draft, tz_name),
                    clarification={}, needs_confirmation=True, draft=active_draft,
                )
            else:
                times = _extra_times(message)
                if not times:
                    decision.update(
                        kind="clarification",
                        clarification={"question": (
                            "Sebut juga jam kegiatan tambahannya ya~ "
                            "Atau balas 'tidak ada' kalau sudah lengkap."
                        )},
                        actions=[], needs_confirmation=False, draft=active_draft,
                    )
                else:
                    if _TIME_RANGE_RE.search(message) and len(times) >= 2:
                        active_draft.setdefault("blocked_intervals", []).append(
                            [times[0], times[-1]])
                    active_draft.setdefault("extra_commitments", []).append(
                        str(message)[:160])
                    for item in active_draft.get("items") or []:
                        if (item.get("field_sources") or {}).get("time") != "suggested":
                            continue
                        try:
                            hour, minute = (
                                int(part) for part in str(item["time"]).split(":")[:2])
                        except (KeyError, TypeError, ValueError):
                            continue
                        shifted = False
                        for extra in times:
                            try:
                                extra_hour, extra_minute = (
                                    int(part) for part in extra.split(":")[:2])
                            except (TypeError, ValueError):
                                continue
                            if abs((hour * 60 + minute)
                                   - (extra_hour * 60 + extra_minute)) < 60:
                                hour, minute = min(23, extra_hour + 1), 0
                                shifted = True
                        for start, end in active_draft.get("blocked_intervals") or []:
                            try:
                                start_hour, start_minute = (
                                    int(part) for part in str(start).split(":")[:2])
                                end_hour, end_minute = (
                                    int(part) for part in str(end).split(":")[:2])
                            except (TypeError, ValueError):
                                continue
                            if (start_hour * 60 + start_minute
                                    <= hour * 60 + minute
                                    <= end_hour * 60 + end_minute):
                                hour, minute = min(23, end_hour + 1), 0
                                shifted = True
                        item["time"] = f"{hour:02d}:{minute:02d}"
                        if shifted:
                            note = str(item.get("assumption_note") or "")
                            item["assumption_note"] = (
                                note + "; digeser agar tidak tabrakan").strip("; ")
                    active_draft.pop("availability_pending", None)
                    decision.update(
                        kind="proposal", actions=to_actions(active_draft),
                        response=render_draft(active_draft, tz_name),
                        clarification={}, needs_confirmation=True, draft=active_draft,
                    )
            draft_handled = True
        elif not active_draft and decision["actions"]:
            from services.agent.agenda_draft import build_draft

            creates = [
                action for action in decision["actions"]
                if action["tool"] == "activity.create"
            ]
            built = build_draft(creates, message, snapshot)
            if built and any(
                (item.get("field_sources") or {}).get("time") == "suggested"
                for item in built.get("items") or []
            ):
                built["availability_pending"] = True
                day = (built.get("items") or [{}])[0].get("date") or ""
                decision.update(
                    kind="clarification",
                    clarification={"question": _availability_question(snapshot, day)},
                    actions=[], needs_confirmation=False, draft=built,
                )
                draft_handled = True
            elif built:
                decision["draft"] = built

        if active_draft and not draft_handled and (
            _DRAFT_REUSE_RE.search(message) or not _NEW_AGENDA_RE.search(message)
        ):
            from services.agent.agenda_draft import apply_edit, render_draft, to_actions

            edited, question, _ = apply_edit(active_draft, message, snapshot)
            decision["draft"] = edited
            if question:
                decision.update(
                    kind="clarification", clarification=question,
                    actions=[], needs_confirmation=False,
                )
            else:
                tz_name = str(
                    ((snapshot.get("context.who") or {}).get("user") or {}).get("timezone")
                    or "Asia/Jakarta"
                )
                decision.update(
                    kind="proposal", actions=to_actions(edited),
                    response=render_draft(edited, tz_name),
                    clarification={}, needs_confirmation=True,
                )
            draft_handled = True

        # 1. Resolve name-based edit/delete targets against ALL owned activities.
        from services.agent.resolver import resolve_activity_targets

        actions, resolver_clarification = ([], None)
        if not draft_handled:
            actions, resolver_clarification = await resolve_activity_targets(
                user_id, decision["actions"], deps, snapshot)
            decision["actions"] = actions
        if resolver_clarification:
            decision.update(
                kind="clarification", clarification=resolver_clarification,
                actions=[], needs_confirmation=False)

        # 2. Deterministic date resolution + past-time rollover.
        if not resolver_clarification and not draft_handled:
            from services.agent.date_parser import resolve_activity_datetime

            try:
                today_date = date.fromisoformat(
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
                    now_dt = datetime.now(pytz.timezone(tz_name))
                except pytz.UnknownTimeZoneError:
                    now_dt = datetime.now(pytz.timezone(APP_TIMEZONE))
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

        # 2a. Fresh schedule requests become an editable tokenized draft.
        if (
            not draft_handled
            and decision["kind"] != "clarification"
            and not decision.get("draft")
        ):
            creates = [
                action for action in decision["actions"]
                if action["tool"] == "activity.create"
            ]
            if creates:
                from services.agent.agenda_draft import build_draft

                built = build_draft(creates, message, snapshot)
                if built:
                    decision["draft"] = built
                    decision["kind"] = "proposal"
                    decision["needs_confirmation"] = True

        # 3. Immediate actions (food.log): write, verify, then report with detail.
        if decision["kind"] != "clarification":
            from services.agent.confirmation import execute_action

            remaining = []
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
            if immediate:
                details[:] = [
                    item["detail"] if isinstance(item, dict) else str(item)
                    for item in immediate
                ]
                ids = [
                    int(value)
                    for item in immediate if isinstance(item, dict)
                    for value in item.get("ids", [])
                ]
                low_confidence = any(
                    isinstance(item, dict) and item.get("low_confidence")
                    for item in immediate
                )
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
                    # A verified database write is a legitimate "saved" claim.
                    decision["claims_saved"] = True
                    if low_confidence:
                        decision["response"] += (
                            "\n\nPorsinya masih perkiraan kasar—tekan ✏️ koreksi "
                            "kalau kurang pas ya.")
            elif decision.get("execution_failed"):
                decision["response"] = (
                    f"⚠️ Gagal menyimpan: {decision['execution_failed']}."
                )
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
        # A food write that just happened is never replaced by a list answer.
        if is_agenda_list_question(message) and not report_read_failed and not immediate:
            if not report_day:
                # The LLM snapshot only holds the nearest few rows; the list
                # itself must be complete, so re-read the upcoming agendas.
                all_rows_fn = deps.get("activities_all")
                if all_rows_fn:
                    try:
                        rows = all_rows_fn(user_id)
                        if asyncio.iscoroutine(rows) or isinstance(rows, asyncio.Future):
                            rows = await rows
                        snapshot = dict(snapshot)
                        snapshot["context.activities"] = list(rows or [])
                    except Exception:
                        logger.exception("Agent agenda list read failed")
            bubble, _ = await build_agenda_bubble(message, snapshot, self.ai)
            decision.update(
                kind="answer", response=bubble, actions=[], clarification={},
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
