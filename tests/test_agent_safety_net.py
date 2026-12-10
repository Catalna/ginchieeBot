import unittest

from services.agent.decision import normalize_decision


class SafetyNetTests(unittest.TestCase):
    def test_schedule_request_with_time_becomes_proposal(self):
        decision = normalize_decision(
            {"response": "boleh banget, jam berapa?"},
            message="Buatkan saya agenda OSD besok jam 9 pagi",
            today="2026-12-11",
        )
        self.assertEqual(decision["kind"], "proposal")
        self.assertEqual(decision["actions"][0]["tool"], "activity.create")
        self.assertEqual(decision["actions"][0]["args"]["time"], "09:00")
        self.assertEqual(decision["actions"][0]["args"]["date"], "2026-12-11")

    def test_plain_chat_is_not_promoted(self):
        decision = normalize_decision(
            {"response": "halo!"}, message="halo", today="2026-12-11"
        )
        self.assertEqual(decision["kind"], "answer")
        self.assertEqual(decision["actions"], [])

    def test_schedule_request_without_time_stays_answer(self):
        decision = normalize_decision(
            {"response": "jam berapa?"},
            message="ingatkan aku besok ya",
            today="2026-12-11",
        )
        self.assertEqual(decision["kind"], "answer")


if __name__ == "__main__":
    unittest.main()
