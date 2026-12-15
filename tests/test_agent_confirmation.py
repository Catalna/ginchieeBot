import unittest
from unittest.mock import AsyncMock, patch

from services.agent.confirmation import ConfirmationLedger, classify_confirmation


class LedgerTests(unittest.IsolatedAsyncioTestCase):
    def test_preview_shows_the_actual_change_details(self):
        preview = ConfirmationLedger.render_preview([
            {
                "tool": "activity.create",
                "args": {
                    "title": "Jogging",
                    "date": "2026-12-11",
                    "time": "06:00",
                },
            },
            {
                "tool": "food.log",
                "args": {"items": [{"food": "nasi", "grams": 150}]},
            },
        ])

        self.assertIn("Jogging", preview)
        self.assertIn("2026-12-11", preview)
        self.assertIn("06:00", preview)
        self.assertIn("nasi", preview)
        self.assertIn("150 g", preview)

    async def test_activity_update_dispatches_to_user_scoped_service(self):
        from services import activity_service

        with patch.object(activity_service, "get_activity_by_id", new_callable=AsyncMock, return_value={
            "title": "jogging", "activity_dt": "2026-12-11T07:00:00"
        }), patch.object(activity_service, "update_activity", new_callable=AsyncMock, return_value={"title": "lari"}) as update:
            from services.agent.confirmation import execute_action
            result = await execute_action(
                123,
                "activity.update",
                {"target": "42", "title": "lari", "time": "18:00"},
            )

        update.assert_awaited_once()
        self.assertEqual(update.await_args.args[0:2], (42, 123))
        self.assertEqual(result, "jadwal lari diubah")

    async def test_food_delete_uses_user_scoped_log_id(self):
        from services import nutrition_service

        with patch.object(nutrition_service, "delete_food_log", new_callable=AsyncMock, return_value={
            "id": 17, "food_name": "nasi"
        }) as delete:
            from services.agent.confirmation import execute_action
            result = await execute_action(123, "food.delete", {"target": "17"})

        delete.assert_awaited_once_with(123, 17)
        self.assertEqual(result, "catatan nasi dihapus")

    async def test_food_correction_replaces_owned_log_atomically(self):
        from services import nutrition_service

        stored = {
            "items": [{
                "id": 20, "food_name": "nasi", "amount_g": 150.0,
                "calories": 210.0, "protein_g": 4.0,
                "carbs_g": 42.0, "fat_g": 0.5,
            }],
        }
        with patch.object(
            nutrition_service, "replace_food_log",
            new_callable=AsyncMock, return_value=stored,
        ) as replace:
            from services.agent.confirmation import execute_action
            result = await execute_action(
                123,
                "food.correct",
                {
                    "target": "17",
                    "items": [{
                        "food": "nasi", "grams": 150,
                        "unit": "porsi", "calories": 210,
                        "protein_g": 4, "carbs_g": 42, "fat_g": 0.5,
                    }],
                },
            )

        replace.assert_awaited_once()
        self.assertEqual(replace.await_args.args[0:2], (123, 17))
        sent = replace.await_args.args[2][0]
        self.assertEqual(sent.food_name, "nasi")
        self.assertEqual(sent.unit, "porsi")
        self.assertEqual(sent.calories, 210)
        self.assertIn("dikoreksi", result)
        self.assertIn("210 kcal", result)

    async def test_missing_activity_delete_is_not_reported_as_success(self):
        from services import activity_service

        with patch.object(activity_service, "delete_activity", new_callable=AsyncMock, return_value=False):
            from services.agent.confirmation import execute_action
            with self.assertRaisesRegex(ValueError, "tidak ditemukan"):
                await execute_action(123, "activity.delete", {"target": "42"})

    def test_confirmation_vocabulary_is_exact_and_normalized(self):
        for text in ("Boleh!", " iya ", "Oke", "Sip", "Setuju"):
            with self.subTest(text=text):
                self.assertEqual(classify_confirmation(text), "yes")
        for text in ("Batal", "ga jadi", "Tidak", "jangan"):
            with self.subTest(text=text):
                self.assertEqual(classify_confirmation(text), "no")
        self.assertIsNone(classify_confirmation("iya, tapi ganti jamnya"))

    async def test_execute_latest_proposal_by_text_confirmation(self):
        ledger = ConfirmationLedger()
        entry = ledger.create(123, [{
            "tool": "activity.create",
            "args": {"title": "lari", "date": "2026-12-11", "time": "07:00"},
        }])
        with patch(
            "services.agent.confirmation.execute_action",
            new_callable=AsyncMock,
            return_value="jadwal tersimpan",
        ) as action:
            result = await ledger.execute_latest(123, "yes")

        self.assertTrue(result["executed"])
        action.assert_awaited_once()
        self.assertNotIn(123, ledger.entries)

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

    async def test_stale_cancel_cannot_remove_newer_proposal(self):
        ledger = ConfirmationLedger()
        old = ledger.create(123, [])
        new = ledger.create(123, [])

        self.assertFalse(ledger.consume(123, old["token"], old["revision"], "no"))
        self.assertEqual(ledger.entries[123]["token"], new["token"])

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
