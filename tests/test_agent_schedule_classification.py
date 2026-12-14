"""Meaning-first classification: conversation is not an agenda."""

import unittest

from services.agent.decision import normalize_decision


def create(title, date="2026-12-15", time="09:00"):
    return {"tool": "activity.create", "args": {
        "title": title, "date": date, "time": time}}


def decide(payload_actions, message, **kwargs):
    return normalize_decision(
        {"actions": payload_actions, "response": "oke"},
        message=message,
        today="2026-12-14",
        **kwargs,
    )


class ScheduleClassificationTests(unittest.TestCase):
    def test_question_does_not_create(self):
        result = decide([create("OSD")], "Serius belum ada agenda?")
        self.assertEqual(result["actions"], [])
        self.assertEqual(result["kind"], "clarification")

    def test_conversational_sentence_does_not_create(self):
        text = "eh ampun, iya ya! tadi aku sempet mau nyatet tapi malah kelupaan masukin beneran"
        result = decide([create(text)], text)
        self.assertEqual(result["actions"], [])
        self.assertIn("judul", result["clarification"]["question"].lower())

    def test_assistant_echo_does_not_create(self):
        echoed = "eh ampun, iya ya! tadi aku sempet mau nyatet tapi malah kelupaan masukin beneran"
        snapshot = {"context.conversation": [
            {"role": "model", "content": echoed},
        ]}
        result = decide([create(echoed)], "iya", snapshot=snapshot)
        self.assertEqual(result["actions"], [])

    def test_mention_only_offers(self):
        result = decide([create("jogging")], "aku pengen jogging")
        self.assertEqual(result["actions"], [])
        self.assertIn("mau", result["clarification"]["question"].lower())

    def test_explicit_request_creates(self):
        result = decide(
            [create("jogging", "2026-12-15", "06:00")],
            "buatin jadwal jogging besok jam 6 pagi",
        )
        self.assertEqual(len(result["actions"]), 1)
        self.assertEqual(result["actions"][0]["args"]["title"], "jogging")

    def test_intent_kind_overrides_regex(self):
        result = normalize_decision(
            {"actions": [create("jogging")], "intent_kind": "chit_chat",
             "response": "oke"},
            message="buatin jadwal jogging besok jam 9",
        )
        self.assertEqual(result["actions"], [])

    def test_multi_activity_times_are_bound_to_titles(self):
        message = (
            "besok buatkan aku jadwal jogging sama makan ya. "
            "Jam 6 pagi buat jogging, jam 1 untuk makan nya nih"
        )
        result = decide(
            [create("jogging", "2026-12-15", "06:00"),
             create("makan", "2026-12-15", "13:00")],
            message,
        )
        self.assertEqual(len(result["actions"]), 2)
        times = {a["args"]["title"]: a["args"]["time"] for a in result["actions"]}
        self.assertEqual(times, {"jogging": "06:00", "makan": "13:00"})

    def test_swapped_time_is_rejected(self):
        message = "besok buatkan jadwal jogging jam 6 pagi sama makan jam 1"
        result = decide(
            [create("jogging", "2026-12-15", "13:00")], message)
        self.assertEqual(result["actions"], [])
        self.assertIn("jam", result["clarification"]["question"].lower())


if __name__ == "__main__":
    unittest.main()
