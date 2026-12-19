"""Flow tests for tokenized agenda drafts in the agent service and Telegram handler."""

import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from services.agent.confirmation import ConfirmationLedger
from services.agent.service import AgentService
from services.agent.state import STATE_KEY, ensure_agent_state

SNAPSHOT = {
    "context.today": "2026-12-20",
    "time.local": "20 December 2026 20:00",
    "context.who": {"user": {"timezone": "Asia/Jakarta"}},
    "context.activities": [],
    "context.food": [],
    "context.conversation": [],
    "context.nutrition": {},
}


def _draft():
    return {
        "kind": "agenda",
        "updated_at": time.time(),
        "original_request": "besok mau Ujian dan Makan",
        "items": [
            {
                "ref": "A1", "title": "Ujian", "date": "2026-12-21",
                "time": "09:00",
                "field_sources": {"title": "user", "date": "user", "time": "suggested"},
            },
        ],
    }


class DraftFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_active_draft_edit_does_not_write_db(self):
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={"response": "oke", "actions": []}),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        result = await AgentService(ai).turn(
            1, "A1 jam 10", snapshot=SNAPSHOT,
            conversation_state={"draft": _draft()},
        )
        self.assertEqual(result["draft"]["items"][0]["time"], "10:00")
        self.assertEqual(result["draft"]["items"][0]["field_sources"]["time"], "user")
        self.assertTrue(result["needs_confirmation"])
        self.assertEqual(len(result["actions"]), 1)
        self.assertEqual(result["actions"][0]["tool"], "activity.create")

    async def test_llm_clarification_is_kept_when_draft_is_ambiguous(self):
        draft = _draft()
        draft["items"].append({
            "ref": "A2", "title": "Makan", "date": "2026-12-21",
            "time": "12:00",
            "field_sources": {"title": "user", "date": "user", "time": "user"},
        })
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={"response": "mana?", "actions": []}),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        result = await AgentService(ai).turn(
            1, "agenda kedua jam 13", snapshot=SNAPSHOT,
            conversation_state={"draft": draft},
        )
        self.assertEqual(result["kind"], "proposal")
        self.assertEqual(result["draft"]["items"][1]["time"], "13:00")
        self.assertEqual(result["draft"]["items"][0]["time"], "09:00")

    async def test_build_draft_from_llm_actions(self):
        ai = SimpleNamespace(
            agent_decide=AsyncMock(return_value={
                "response": "oke",
                "actions": [{
                    "tool": "activity.create",
                    "args": {"title": "Ujian", "date": "2026-12-21", "time": "09:00"},
                }],
            }),
            generate_agenda_framing=AsyncMock(return_value=None),
        )
        result = await AgentService(ai).turn(1, "buatin ujian besok jam 9 pagi", snapshot=SNAPSHOT)
        self.assertEqual(result["draft"]["kind"], "agenda")
        self.assertEqual(result["draft"]["items"][0]["ref"], "A1")
        self.assertEqual(result["kind"], "proposal")


class DraftStateTests(unittest.TestCase):
    def test_agenda_draft_expires_after_ten_minutes(self):
        state = {
            "phase": "IDLE",
            "draft": {"kind": "agenda", "updated_at": time.time() - 601, "items": []},
            "clarification": None,
            "started_at": time.time(),
            "ledger": ConfirmationLedger(),
        }
        wrapped = {STATE_KEY: state}
        result = ensure_agent_state(wrapped)
        self.assertIsNone(result["draft"])

    def test_fresh_agenda_draft_survives(self):
        draft = _draft()
        state = {
            "phase": "IDLE", "draft": draft, "clarification": None,
            "started_at": time.time(), "ledger": ConfirmationLedger(),
        }
        wrapped = {STATE_KEY: state}
        result = ensure_agent_state(wrapped)
        self.assertEqual(result["draft"]["items"][0]["ref"], "A1")


if __name__ == "__main__":
    unittest.main()
