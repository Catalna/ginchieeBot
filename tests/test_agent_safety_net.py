import unittest

from services.agent.decision import normalize_decision


class SafetyNetTests(unittest.TestCase):
    def test_schedule_request_without_tool_call_asks_clarification(self):
        decision = normalize_decision(
            {"response": "Siap, aku buatkan."},
            message="Buatkan saya agenda OSD besok jam 9 pagi",
            today="2026-12-11",
        )
        self.assertEqual(decision["kind"], "clarification")
        self.assertEqual(decision["actions"], [])
        self.assertTrue(decision["clarification"]["question"])

    def test_plain_chat_is_not_promoted(self):
        decision = normalize_decision(
            {"response": "halo!"}, message="halo", today="2026-12-11"
        )
        self.assertEqual(decision["kind"], "answer")
        self.assertEqual(decision["actions"], [])

    def test_activity_title_must_come_from_user_message(self):
        decision = normalize_decision(
            {
                "response": "oke, aku siapkan",
                "actions": [{
                    "tool": "activity.create",
                    "args": {
                        "title": "agenda besok",
                        "date": "2026-12-11",
                        "time": "09:00",
                    },
                }],
            },
            message="ingatkan aku besok jam 9 pagi",
            today="2026-12-10",
        )

        self.assertEqual(decision["actions"], [])
        self.assertEqual(decision["kind"], "clarification")

    def test_delete_target_must_match_users_snapshot(self):
        decision = normalize_decision(
            {"actions": [{
                "tool": "activity.delete", "args": {"target": "999"}
            }]},
            message="hapus jadwal",
            snapshot={"context.activities": [{"id": 42, "title": "lari"}]},
        )

        self.assertEqual(decision["actions"], [])
        self.assertEqual(decision["kind"], "clarification")

    def test_schedule_request_without_time_asks_clarification(self):
        decision = normalize_decision(
            {"response": "jam berapa?"},
            message="ingatkan aku besok ya",
            today="2026-12-11",
        )
        self.assertEqual(decision["kind"], "clarification")
        self.assertEqual(decision["actions"], [])


if __name__ == "__main__":
    unittest.main()
