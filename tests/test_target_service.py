import unittest
from unittest.mock import AsyncMock


class TargetProposalTests(unittest.IsolatedAsyncioTestCase):
    async def test_requires_two_meaningful_days(self):
        from services.target_service import calculate_target_proposal

        proposal = calculate_target_proposal(
            base={"calories": 2000, "protein_g": 150, "carbs_g": 200, "fat_g": 67},
            history=[{"calories": 1800, "logged_entries": 2}],
        )

        self.assertIsNone(proposal)

    async def test_returns_capped_proposal_with_reason(self):
        from services.target_service import calculate_target_proposal

        proposal = calculate_target_proposal(
            base={"calories": 2000, "protein_g": 150, "carbs_g": 200, "fat_g": 67},
            history=[
                {"calories": 2800, "logged_entries": 3},
                {"calories": 2700, "logged_entries": 2},
                {"calories": 2600, "logged_entries": 2},
            ],
        )

        self.assertEqual(proposal["calories"], 1800)
        self.assertEqual(proposal["adjustment_kcal"], -200)
        self.assertIn("kelebihan", proposal["reason"])

    async def test_approve_persists_target(self):
        from services.target_service import approve_target_proposal

        db = _FakeDb(row={
            "id": 8,
            "user_id": 6668307937,
            "calories": 1850,
            "protein_g": 120,
            "carbs_g": 180,
            "fat_g": 60,
        })
        with unittest.mock.patch("services.target_service.get_db", AsyncMock(return_value=db)):
            result = await approve_target_proposal(6668307937, 8)

        self.assertEqual(result["calories"], 1850)
        self.assertEqual(len(db.sql), 2)
        self.assertIn("confirmed_nutrition_targets", db.sql[1])


class _FakeResult:
    def __init__(self, row):
        self.row = row

    async def fetchone(self):
        return self.row


class _FakeDb:
    def __init__(self, row):
        self.row = row
        self.sql = []

    async def execute(self, sql, params=()):
        self.sql.append(sql)
        return _FakeResult(self.row)

    def transaction(self):
        return _FakeTransaction(self)


class _FakeTransaction:
    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, *args):
        return False


if __name__ == "__main__":
    unittest.main()
