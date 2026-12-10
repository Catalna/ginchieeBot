"""Normalize LLM output into the agent decision contract.

Both native Gemini function calls and JSON fallback produce the same shape:
{understanding, response, actions, clarification, kind, needs_confirmation,
 confidence, sources}.
"""

import re
from typing import Any

from services.agent.tools import TOOL_REGISTRY, validate_tool_call


def _clean_action(raw: Any) -> dict | None:
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("tool") or raw.get("name") or "").strip()
    if name not in TOOL_REGISTRY:
        return None
    args = raw.get("args")
    if not isinstance(args, dict):
        args = raw.get("arguments") if isinstance(raw.get("arguments"), dict) else {}
    ok, error, cleaned = validate_tool_call(name, args)
    if not ok:
        return None
    return {
        "tool": name,
        "args": cleaned,
        "source": str(raw.get("source") or "user_request"),
        "reason": str(raw.get("reason") or ""),
    }


def normalize_decision(
    payload: Any = None,
    *,
    text: str = "",
    function_calls: list[dict] | None = None,
    message: str = "",
    today: str = "",
    snapshot: dict | None = None,
) -> dict:
    """Build a bounded decision from either JSON or native function calls."""
    payload = payload if isinstance(payload, dict) else {}
    actions_raw = payload.get("actions")
    if not actions_raw and function_calls:
        actions_raw = [
            {
                "tool": call.get("name"),
                "args": call.get("args") or {},
                "source": "user_request",
            }
            for call in function_calls if isinstance(call, dict)
        ]
    actions = []
    for raw in actions_raw or []:
        cleaned = _clean_action(raw)
        if cleaned:
            actions.append(cleaned)

    clarification = payload.get("clarification")
    if not isinstance(clarification, dict):
        clarification = {}
    question = str(clarification.get("question") or "").strip()
    if question:
        clarification = {
            "question": question,
            "options": [str(o) for o in clarification.get("options", []) if isinstance(o, str)][:4],
        }
    else:
        clarification = {}

    response = str(payload.get("response") or text or "").strip()
    understanding = str(payload.get("understanding") or "").strip()
    prompt_text = str(message or payload.get("message") or text or "")
    user_text = prompt_text.casefold()
    verified_actions = []
    invented_activity_title = False
    ambiguous_target = False
    for action in actions:
        if (
            action["tool"] in {"activity.create", "activity.update"}
            and action["args"].get("title")
            and prompt_text
            and action["args"]["title"].casefold() not in user_text
        ):
            invented_activity_title = True
            continue
        if snapshot:
            target_domains = {
                "activity.update": "context.activities",
                "activity.delete": "context.activities",
                "activity.ask_done": "context.activities",
                "food.correct": "context.food",
                "food.delete": "context.food",
            }
            domain = target_domains.get(action["tool"])
            if domain:
                target = str(action["args"].get("target") or "")
                match = re.fullmatch(r"(?:id:\s*)?(\d+)", target, re.I)
                rows = snapshot.get(domain) or []
                owned_ids = {str(row.get("id")) for row in rows if row.get("id") is not None}
                if not match or match.group(1) not in owned_ids:
                    ambiguous_target = True
                    continue
                row = next(row for row in rows if str(row.get("id")) == match.group(1))
                action["args"]["display_target"] = str(
                    row.get("title") or row.get("food_name") or row.get("id")
                )
            if action["tool"] == "preference.delete":
                prefs = (
                    ((snapshot.get("context.who") or {}).get("preferences") or {})
                )
                if action["args"].get("key") not in prefs:
                    ambiguous_target = True
                    continue
        verified_actions.append(action)
    actions = verified_actions
    if (invented_activity_title or ambiguous_target) and not clarification:
        clarification = {
            "question": (
                "Kegiatannya mau aku sebut apa? Tulis judul singkatnya ya."
                if invented_activity_title
                else "Catatan atau jadwal yang mana yang mau kamu ubah? Sebutkan judulnya atau detail yang membedakannya ya."
            ),
            "options": [],
        }
    try:
        confidence = float(payload.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0

    if (
        not actions
        and not clarification
        and re.search(
            r"\b(ingatkan|buatin|buatkan|atur|jadwalkan|tambahkan|catat)\b",
            prompt_text,
            re.I,
        )
    ):
        clarification = {
            "question": (
                "Aku nangkep kamu ingin mengatur agenda. Detail kegiatan atau "
                "waktunya yang perlu aku pastikan apa ya?"
            ),
            "options": [],
        }

    needs_confirmation = any(
        TOOL_REGISTRY.get(a["tool"], {}).get("requires_confirmation", False)
        for a in actions
    ) and not clarification
    if clarification:
        kind = "clarification"
    elif needs_confirmation:
        kind = "proposal"
    else:
        kind = "answer"

    return {
        "understanding": understanding,
        "response": response,
        "actions": actions,
        "clarification": clarification,
        "kind": kind,
        "needs_confirmation": needs_confirmation,
        "confidence": confidence,
        "claims_saved": bool(payload.get("claims_saved", False)),
    }
