import unittest
from unittest.mock import AsyncMock, patch

from services.agent.confirmation import ConfirmationLedger


class LedgerTests(unittest.IsolatedAsyncioTestCase):
    async def test_latest_revision_only(self):
        ledger = ConfirmationLedger()
        entry = ledger.create(123, [])
        self.assertTrue(ledger.consume(123, entry["token"], 1, "yes"))
        self.assertFalse(ledger.consume(123, entry["token"], 1, "yes"))

    async def test_wrong_user_rejected(self):
        ledger = ConfirmationLedger()
        entry = ledger.create(123, [])
        self.assertFalse(ledger.consume(456, entry["token"], 1, "yes"))

    async def test_expired_rejected(self):
        ledger = ConfirmationLedger()
        entry = ledger.create(123, [], ttl=-1)
        self.assertFalse(ledger.consume(123, entry["token"], 1, "yes"))

    async def test_new_proposal_invalidates_old_token(self):
        ledger = ConfirmationLedger()
        old = ledger.create(123, [])
        new = ledger.create(123, [])
        self.assertEqual(new["revision"], 2)
        self.assertFalse(ledger.consume(123, old["token"], 1, "yes"))
        self.assertTrue(ledger.consume(123, new["token"], 2, "yes"))

    async def test_cancel_is_side_effect_free(self):
        ledger = ConfirmationLedger()
        entry = ledger.create(123, [])
        with patch("services.agent.confirmation.execute_action", new_callable=AsyncMock) as action:
            result = await ledger.execute(123, entry["token"], 1, "no")
        self.assertFalse(result["executed"])
        action.assert_not_awaited()
        self.assertNotIn(123, ledger.entries)

    async def test_execute_only_after_consume(self):
        ledger = ConfirmationLedger()
        entry = ledger.create(123, [{
            "tool": "activity.create",
            "args": {"title": "lari", "date": "2026-12-11", "time": "07:00"},
        }])
        with patch(
            "services.agent.confirmation.execute_action",
            new_callable=AsyncMock,
            return_value="oke",
        ) as action:
            result = await ledger.execute(123, entry["token"], 1, "yes")
        self.assertEqual(len(result["ok"]), 1)
        self.assertEqual(result["failed"], [])
        action.assert_awaited_once()

    async def test_execute_reports_partial_failure(self):
        ledger = ConfirmationLedger()
        entry = ledger.create(123, [
            {"tool": "activity.create", "args": {"title": "lari", "date": "2026-12-11", "time": "07:00"}},
            {"tool": "activity.create", "args": {"title": "yoga", "date": "2026-12-12", "time": "18:00"}},
        ])
        with patch(
            "services.agent.confirmation.execute_action",
            new_callable=AsyncMock,
            side_effect=[RuntimeError("gagal"), "oke"],
        ):
            result = await ledger.execute(123, entry["token"], 1, "yes")
        self.assertEqual(result["ok"], ["oke"])
        self.assertEqual(len(result["failed"]), 1)
        self.assertNotIn(123, ledger.entries)


if __name__ == "__main__":
    unittest.main()
