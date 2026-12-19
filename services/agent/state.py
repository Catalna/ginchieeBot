"""Serializable per-user conversation state for the free-text agent runtime."""

import time
from typing import Any

STATE_KEY = "ginchiee_agent_state"
LEGACY_LEDGER_KEY = "ginchiee_agent_ledger"
VALID_PHASES = {"IDLE", "CLARIFYING", "PROPOSED"}


def ensure_agent_state(user_data: dict[str, Any]) -> dict[str, Any]:
    """Return the single runtime state, migrating the prior ledger key once."""
    state = user_data.get(STATE_KEY)
    if not isinstance(state, dict) or state.get("phase") not in VALID_PHASES:
        state = {
            "phase": "IDLE",
            "proposal": None,
            "draft": None,
            "clarification": None,
            "started_at": time.time(),
            "updated_at": time.time(),
        }
        user_data[STATE_KEY] = state

    if "ledger" not in state:
        ledger = user_data.pop(LEGACY_LEDGER_KEY, None)
        if ledger is None:
            from services.agent.confirmation import ConfirmationLedger

            ledger = ConfirmationLedger()
        state["ledger"] = ledger

    entries = getattr(state["ledger"], "entries", {})
    entry = next(iter(entries.values()), None)
    if entry and entry.get("expires_at", 0) > time.time():
        state["phase"] = "PROPOSED"
        state["proposal"] = {
            "token": entry["token"],
            "revision": entry["revision"],
            "actions": entry["actions"],
            "preview": entry["preview"],
            "expires_at": entry["expires_at"],
            "user_id": entry["user_id"],
        }
    elif state["phase"] == "PROPOSED":
        state["phase"] = "IDLE"
        state["proposal"] = None
    elif (
        state["phase"] == "CLARIFYING"
        and time.time() - float(state.get("started_at") or 0) > 600
    ):
        state.update(
            phase="IDLE", proposal=None, draft=None, clarification=None
        )
    draft = state.get("draft")
    if (
        isinstance(draft, dict)
        and draft.get("kind") == "plan"
        and time.time() - float(draft.get("updated_at") or 0) > 86400
    ):
        state["draft"] = None
    if (
        isinstance(draft, dict)
        and draft.get("kind") == "agenda"
        and time.time() - float(draft.get("updated_at") or 0) > 600
    ):
        state["draft"] = None

    state["updated_at"] = time.time()
    return state
