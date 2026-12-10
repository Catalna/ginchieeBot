"""Normalize LLM output into the agent decision contract.

Both native Gemini function calls and JSON fallback produce the same shape:
{understanding, response, actions, clarification, kind, needs_confirmation,
 confidence, sources}.
"""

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
    try:
        confidence = float(payload.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0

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
    }
