"""One-shot confirmation ledger for the bounded agent.

All confirmable actions share one per-user entry. Only the latest token and
revision may execute, and the entry is consumed before the first write.
"""

import logging
import re
import secrets
import time
from datetime import datetime

from services.agent.tools import TOOL_REGISTRY, validate_tool_call

logger = logging.getLogger(__name__)

_CONFIRM_YES = {"iya", "iyaa", "iya ya", "boleh", "oke", "ok", "sip", "setuju", "ya", "y", "gas", "lanjut"}
_CONFIRM_NO = {
    "batal", "ga jadi", "gak jadi", "nggak jadi", "enggak jadi",
    "nggak", "tidak", "cancel", "jangan",
}


def classify_confirmation(text: str) -> str | None:
    """Classify only an exact, standalone confirmation phrase."""
    normalized = re.sub(r"[.!?]+$", "", str(text or "").strip().lower()).strip()
    if normalized in _CONFIRM_YES:
        return "yes"
    if normalized in _CONFIRM_NO:
        return "no"
    return None


def _parsed_food_items(entries: object) -> list:
    """Build ParsedFoodItem objects from validated tool args."""
    from nutrition.parser import ParsedFoodItem

    items = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("food") or "").strip()
        if not name:
            continue
        grams = float(entry.get("grams") or 100.0)
        items.append(ParsedFoodItem(
            food_name=name,
            amount_g=grams,
            unit=str(entry.get("unit") or "gram"),
            amount_raw=f"{grams:g}g",
            calories=entry.get("calories"),
            protein_g=entry.get("protein_g"),
            carbs_g=entry.get("carbs_g"),
            fat_g=entry.get("fat_g"),
        ))
    return items


def _food_row_detail(row: dict) -> str:
    """One verifiable line per persisted food row (portion, kcal, macros)."""
    amount = float(row.get("amount_g") or 0)
    unit = str(row.get("unit") or "").strip().lower()
    portion = f"{amount:.0f}g"
    if unit and unit not in {"gram", "g", "gr"}:
        portion += f", {unit}"
    return (
        f"{row.get('food_name') or 'makanan'} ({portion}) — "
        f"{float(row.get('calories') or 0):.0f} kcal · "
        f"P {float(row.get('protein_g') or 0):.0f}g · "
        f"K {float(row.get('carbs_g') or 0):.0f}g · "
        f"L {float(row.get('fat_g') or 0):.0f}g"
    )


def _target_id(value: object) -> int:
    match = re.fullmatch(r"(?:id:)?\s*(\d+)\s*", str(value or ""), re.I)
    if not match or int(match.group(1)) <= 0:
        raise ValueError("target must resolve to one owned record ID")
    return int(match.group(1))


async def execute_action(user_id: int, tool: str, args: dict, ai_service=None):
    """Execute one validated action using the existing domain services.

    Returns a string for ordinary tools and a dict for ``food.log`` so the
    orchestrator can build a rich, verifiable reply.
    """
    if tool == "activity.create":
        from services.activity_service import add_activity

        when = f"{args['date']}T{args['time']}:00"
        activity_id = await add_activity(
            user_id, args["title"], when,
            description=str(args.get("notes") or ""),
        )
        if not activity_id:
            raise ValueError("jadwal tidak berhasil dibuat")
        from services.activity_service import get_activity_by_id

        if not await get_activity_by_id(activity_id, user_id):
            raise ValueError("cross-check gagal: jadwal tidak ditemukan setelah disimpan")
        return f"jadwal {args['title']} tersimpan"
    if tool == "food.log":
        from services.nutrition_service import log_food_with_estimates

        items = _parsed_food_items(args.get("items"))
        if not items:
            raise ValueError("makanan belum jelas")
        logged = await log_food_with_estimates(
            user_id, items, meal_type=args.get("meal_type"), ai_service=ai_service
        )
        return {
            "detail": "; ".join(_food_row_detail(row) for row in logged),
            "items": logged,
            "ids": [int(row["id"]) for row in logged],
            "low_confidence": any(
                str(row.get("estimate_confidence") or "") == "low"
                for row in logged
            ),
        }
    if tool == "food.delete":
        from services.nutrition_service import delete_food_log

        deleted = await delete_food_log(user_id, _target_id(args["target"]))
        if not deleted:
            raise ValueError("catatan makanan tidak ditemukan")
        return f"catatan {deleted.get('food_name') or 'makanan'} dihapus"
    if tool == "food.correct":
        from services.nutrition_service import replace_food_log

        items = _parsed_food_items(args.get("items"))
        if not items:
            raise ValueError("makanan pengganti belum jelas")
        replaced = await replace_food_log(
            user_id, _target_id(args["target"]), items
        )
        if not replaced:
            raise ValueError("catatan makanan tidak ditemukan")
        rows = (replaced.get("items") if isinstance(replaced, dict) else None) or []
        detail = "; ".join(_food_row_detail(row) for row in rows)[:400]
        return "catatan makanan dikoreksi" + (f": {detail}" if detail else "")
    if tool == "activity.delete":
        from services.activity_service import delete_activity

        activity_id = _target_id(args["target"])
        if not await delete_activity(activity_id, user_id):
            raise ValueError("jadwal tidak ditemukan")
        return "jadwal dihapus"
    if tool == "activity.update":
        from services.activity_service import (
            get_activity_by_id,
            update_activity,
        )

        activity_id = _target_id(args["target"])
        existing = await get_activity_by_id(activity_id, user_id)
        if not existing:
            raise ValueError("jadwal tidak ditemukan")
        changes = {}
        if args.get("title"):
            changes["title"] = args["title"]
        if args.get("date") or args.get("time"):
            current = existing["activity_dt"]
            if isinstance(current, str):
                current = datetime.fromisoformat(current.replace("Z", "+00:00"))
            date_value = args.get("date") or current.strftime("%Y-%m-%d")
            time_value = args.get("time") or current.strftime("%H:%M")
            changes["activity_dt"] = f"{date_value}T{time_value}:00"
        if args.get("notes") is not None:
            changes["description"] = args["notes"]
        updated = await update_activity(activity_id, user_id, **changes)
        if not updated:
            raise ValueError("jadwal tidak ditemukan")
        if not await get_activity_by_id(activity_id, user_id):
            raise ValueError("cross-check gagal: perubahan jadwal tidak ditemukan")
        return f"jadwal {updated.get('title') or changes.get('title') or existing['title']} diubah"
    if tool == "activity.ask_done":
        from services.activity_service import mark_activity_done

        updated = await mark_activity_done(_target_id(args["target"]), user_id)
        if not updated:
            raise ValueError("jadwal tidak ditemukan")
        return "jadwal ditandai selesai"
    if tool == "preference.set":
        from services.preference_service import set_preference

        if not await set_preference(user_id, args["key"], args["value"]):
            raise ValueError("preferensi tidak berhasil disimpan")
        return "preferensi disimpan"
    if tool == "preference.delete":
        from services.preference_service import delete_preference

        if not await delete_preference(user_id, args["key"]):
            raise ValueError("preferensi tidak ditemukan")
        return "preferensi dihapus"
    if tool == "meal_schedule.set":
        from services.user_service import set_meal_schedule

        meal_type = str(args["meal_type"])
        await set_meal_schedule(
            user_id, meal_type, args["time"],
            bool(args.get("enabled", True)),
        )
        return "jadwal makan diatur"
    if tool == "target.propose":
        from services.target_service import create_target_proposal

        proposal = await create_target_proposal(user_id)
        if not proposal:
            raise ValueError("data belum cukup untuk mengusulkan target")
        return f"usulan target {proposal['calories']} kkal dibuat"
    if tool in {"target.approve", "target.decline"}:
        from database.connection import get_db
        from services.target_service import (
            approve_target_proposal,
            decline_target_proposal,
        )

        db = await get_db()
        pending = await db.execute(
            "SELECT id FROM nutrition_target_proposals WHERE user_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
            (user_id,),
        )
        row = await pending.fetchone()
        if not row:
            raise ValueError("tidak ada usulan target yang menunggu")
        proposal_id = int(row["id"])
        if tool == "target.approve":
            result = await approve_target_proposal(user_id, proposal_id)
            if not result:
                raise ValueError("usulan target sudah tidak aktif")
            return f"target {result['calories']} kkal disetujui"
        if not await decline_target_proposal(user_id, proposal_id):
            raise ValueError("usulan target sudah tidak aktif")
        return "usulan target ditolak"
    if tool == "plan.create":
        items = args.get("items") or []
        if args.get("save_schedule"):
            from services.activity_service import add_activity

            if not items:
                raise ValueError("item jadwal rencana belum tersedia")
            created = []
            failed = []
            for item in items:
                if not item.get("date") or not item.get("time") or not item.get("title"):
                    raise ValueError("setiap jadwal rencana perlu judul, tanggal, dan jam")
                try:
                    activity_id = await add_activity(
                        user_id,
                        item["title"],
                        f"{item['date']}T{item['time']}:00",
                        description=str(item.get("notes") or ""),
                    )
                    if not activity_id:
                        raise ValueError("insert tidak menghasilkan ID")
                    created.append(item["title"])
                except Exception as exc:
                    logger.exception("Planned activity %s failed", item["title"])
                    failed.append(item["title"])
            if failed and not created:
                raise ValueError("jadwal rencana gagal dibuat: " + ", ".join(failed))
            if failed:
                return (
                    "sebagian jadwal dibuat: " + ", ".join(created)
                    + "; gagal: " + ", ".join(failed)
                )
            return f"{len(created)} jadwal dari rencana dibuat: " + ", ".join(created)
        plan_text = str(args.get("plan_text") or "").strip()
        if not plan_text:
            plan_text = "\n".join(
                f"- {item['title']}"
                + (f" — {item.get('date')} {item.get('time')}" if item.get("date") or item.get("time") else "")
                for item in items
            )
        if not plan_text:
            raise ValueError("isi rencana belum tersedia")
        return "rencana disiapkan; tidak ada jadwal yang disimpan"
    if tool == "plan.revise":
        if not str(args.get("plan_text") or "").strip() and not args.get("items"):
            raise ValueError("detail revisi rencana belum tersedia")
        return "draf rencana direvisi"
    raise ValueError(f"unsupported tool: {tool}")


class ConfirmationLedger:
    """Single active confirmation entry per user, bound to latest revision."""

    def __init__(self) -> None:
        self.entries: dict[int, dict] = {}

    def create(self, user_id: int, actions: list[dict], ttl: int = 600) -> dict:
        previous = self.entries.get(user_id)
        revision = int(previous.get("revision") or 0) + 1 if previous else 1
        cleaned_actions = []
        for action in actions or []:
            name = str(action.get("tool") or "")
            ok, _, args = validate_tool_call(name, action.get("args") or {})
            if ok:
                cleaned_actions.append({"tool": name, "args": args})
        now = time.time()
        entry = {
            "token": secrets.token_urlsafe(6)[:8],
            "revision": revision,
            "user_id": user_id,
            "actions": cleaned_actions,
            "preview": self.render_preview(cleaned_actions),
            "created_at": now,
            "expires_at": now + ttl,
        }
        self.entries[user_id] = entry
        return entry

    @staticmethod
    def render_preview(actions: list[dict]) -> str:
        if not actions:
            return "Tidak ada perubahan yang akan disimpan."
        lines = ["Ini yang akan aku lakukan setelah kamu konfirmasi:"]
        for action in actions:
            spec = TOOL_REGISTRY.get(action["tool"], {})
            label = spec.get("preview", action["tool"])
            args = action.get("args") or {}
            tool = action["tool"]
            detail = args.get("display_target") or args.get("title") or args.get("key") or ""
            if tool == "activity.create":
                detail = f"{args.get('title')} - {args.get('date')} {args.get('time')}"
                sources = args.get("field_sources") or {}
                suggested = [
                    key for key in ("title", "date", "time")
                    if sources.get(key) == "suggested"
                ]
                if suggested:
                    detail += " (saran: " + ", ".join(suggested) + ")"
                if args.get("ref"):
                    detail = f"{args['ref']} · {detail}"
            elif tool == "activity.update":
                changes = []
                if args.get("title"):
                    changes.append(str(args["title"]))
                if args.get("date") or args.get("time"):
                    changes.append(" ".join(str(args.get(key) or "") for key in ("date", "time")).strip())
                detail = f"{args.get('display_target') or args.get('target')}: {', '.join(changes)}"
            elif tool == "food.log":
                detail = ", ".join(
                    f"{item.get('food')} ({item.get('grams', 100):g} g)"
                    for item in args.get("items") or []
                )
            elif tool == "food.correct":
                items = ", ".join(
                    f"{item.get('food')}"
                    + (
                        f" ({item['grams']:g} g)"
                        if item.get("grams") is not None else ""
                    )
                    for item in args.get("items") or []
                )
                detail = f"{args.get('display_target') or args.get('target')} → {items}"
            elif tool == "meal_schedule.set":
                detail = f"{args.get('meal_type')} {args.get('time')}"
            elif tool in {"plan.create", "plan.revise"}:
                detail = args.get("plan_text") or ", ".join(
                    str(item.get("title") or "")
                    for item in args.get("items") or []
                )
            elif tool == "target.propose":
                detail = (
                    f"{args.get('calories')} kkal"
                    if args.get("calories") else args.get("reason") or ""
                )
            elif not detail:
                detail = args.get("target") or ""
            detail = str(detail)[:400]
            lines.append(f"- {label}{': ' + str(detail) if detail else ''}")
        lines.append("Konfirmasi ya—belum ada yang aku simpan.")
        return "\n".join(lines)

    def consume(
        self, user_id: int, token: str, revision: int, decision: str
    ) -> bool:
        entry = self.entries.get(user_id)
        if decision not in ("yes", "no"):
            return False
        if not entry:
            return False
        if (
            entry["token"] != token
            or int(entry["revision"]) != int(revision)
            or int(entry["user_id"]) != int(user_id)
            or time.time() >= entry["expires_at"]
        ):
            return False
        self.entries.pop(user_id, None)
        return True

    async def execute_latest(
        self, user_id: int, decision: str, *, ai_service=None
    ) -> dict:
        """Execute the current proposal through the same token checks as buttons."""
        entry = self.entries.get(user_id)
        if entry is None:
            return {"executed": False, "ok": [], "failed": []}
        return await self.execute(
            user_id, entry["token"], int(entry["revision"]), decision,
            ai_service=ai_service,
        )

    async def execute(
        self, user_id: int, token: str, revision: int, decision: str,
        *, ai_service=None,
    ) -> dict:
        entry = self.entries.get(user_id)
        actions = list(entry["actions"]) if entry else []
        if decision == "no":
            consumed = self.consume(user_id, token, revision, decision)
            return {"executed": False, "cancelled": consumed, "ok": [], "failed": []}
        if not self.consume(user_id, token, revision, decision):
            return {"executed": False, "ok": [], "failed": []}

        ok: list[str] = []
        failed: list[str] = []
        for action in actions:
            try:
                result = await execute_action(
                    user_id, action["tool"], action["args"], ai_service=ai_service
                )
                ok.append(
                    result["detail"] if isinstance(result, dict) else str(result)
                )
            except Exception as exc:
                logger.exception("Agent action %s failed", action["tool"])
                failed.append(f"{action['tool']}: {exc}")
        return {
            "executed": True,
            "ok": ok,
            "failed": failed,
            "actions": actions,
        }
