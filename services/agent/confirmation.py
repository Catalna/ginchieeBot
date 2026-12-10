"""One-shot confirmation ledger for the bounded agent.

All confirmable actions share one per-user entry. Only the latest token and
revision may execute, and the entry is consumed before the first write.
"""

import logging
import secrets
import time
from datetime import datetime

from services.agent.tools import TOOL_REGISTRY, validate_tool_call

logger = logging.getLogger(__name__)


async def execute_action(user_id: int, tool: str, args: dict) -> str:
    """Execute one validated action using the existing domain services."""
    if tool == "activity.create":
        from services.activity_service import add_activity

        when = f"{args['date']}T{args['time']}:00"
        await add_activity(
            user_id, args["title"], when,
            description=str(args.get("notes") or ""),
        )
        return f"jadwal {args['title']} tersimpan"
    if tool == "food.log":
        from services.nutrition_service import log_food_items

        items = []
        for entry in args.get("items") or []:
            items.append({
                "name": entry["food"],
                "amount_g": float(entry.get("grams") or 100.0),
            })
        await log_food_items(user_id, items, meal_type=args.get("meal_type"))
        return "makanan tercatat"
    if tool == "activity.delete":
        from services.activity_service import delete_activity

        activity_id = int(str(args["target"]).split(":")[-1])
        await delete_activity(activity_id, user_id)
        return "jadwal dihapus"
    if tool == "preference.set":
        from services.preference_service import set_preference

        await set_preference(user_id, args["key"], args["value"])
        return "preferensi disimpan"
    if tool == "meal_schedule.set":
        from services.user_service import set_meal_schedule

        meal_type = str(args.get("meal_type") or "breakfast")
        await set_meal_schedule(
            user_id, meal_type, args.get("time") or "07:00", True
        )
        return "jadwal makan diatur"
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
            detail = args.get("title") or args.get("food") or args.get("key") or ""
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
        if decision == "no":
            self.entries.pop(user_id, None)
            return False
        if (
            entry["token"] != token
            or int(entry["revision"]) != int(revision)
            or int(entry["user_id"]) != int(user_id)
            or time.time() > entry["expires_at"]
        ):
            return False
        self.entries.pop(user_id, None)
        return True

    async def execute(
        self, user_id: int, token: str, revision: int, decision: str
    ) -> dict:
        entry = self.entries.get(user_id)
        actions = list(entry["actions"]) if entry else []
        if not self.consume(user_id, token, revision, decision):
            return {"executed": False, "ok": [], "failed": []}

        ok: list[str] = []
        failed: list[str] = []
        for action in actions:
            try:
                result = await execute_action(
                    user_id, action["tool"], action["args"]
                )
                ok.append(result)
            except Exception as exc:
                logger.exception("Agent action %s failed", action["tool"])
                failed.append(f"{action['tool']}: {exc}")
        return {
            "executed": True,
            "ok": ok,
            "failed": failed,
            "actions": actions,
        }
