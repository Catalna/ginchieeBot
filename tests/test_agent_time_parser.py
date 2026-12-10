import unittest

from services.agent.time_parser import parse_indonesian_time


class AgentTimeParserTests(unittest.TestCase):
    def test_normalizes_digit_and_spoken_times(self):
        cases = {
            "jam 9 pagi": "09:00",
            "jam 3 sore": "15:00",
            "enam pagi": "06:00",
            "jam dua siang": "14:00",
            "jam 12 siang": "12:00",
            "jam 12 malam": "00:00",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                result = parse_indonesian_time(text)
                self.assertEqual(result.status, "ok")
                self.assertEqual(result.value, expected)

    def test_reports_missing_ambiguous_and_invalid_times(self):
        self.assertEqual(parse_indonesian_time("besok").status, "missing")
        self.assertEqual(parse_indonesian_time("jam").status, "missing")
        self.assertEqual(parse_indonesian_time("jam 27 pagi").status, "invalid")
        self.assertEqual(parse_indonesian_time("pukul dua").status, "ambiguous")


if __name__ == "__main__":
    unittest.main()
