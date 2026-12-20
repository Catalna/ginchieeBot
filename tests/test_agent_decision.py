import unittest
from unittest.mock import AsyncMock

from services.agent.decision import normalize_decision


class DecisionTests(unittest.TestCase):
    def test_text_only_response(self):
        d = normalize_decision({"response": "halo!", "actions": []})
        self.assertEqual(d["kind"], "answer")
        self.assertEqual(d["response"], "halo!")
        self.assertFalse(d["needs_confirmation"])

    def test_proposal_from_actions(self):
        d = normalize_decision({"response": "mau disimpan?", "actions": [
            {"tool": "activity.create", "args": {
                "title": "lari", "date": "2026-12-11", "time": "07:00"
            }}
        ]})
        self.assertEqual(d["kind"], "proposal")
        self.assertTrue(d["needs_confirmation"])
        self.assertEqual(d["actions"][0]["tool"], "activity.create")

    def test_unknown_tool_is_dropped(self):
        d = normalize_decision({"actions": [
            {"tool": "tool.bad", "args": {}},
            {"tool": "activity.create", "args": {
                "title": "lari", "date": "2026-12-11", "time": "07:00"
            }},
        ]})
        self.assertEqual(len(d["actions"]), 1)

    def test_function_call_parts(self):
        d = normalize_decision(None, text="mau disimpan?", message="buat jadwal lari besok", function_calls=[
            {"name": "activity.create", "args": {
                "title": "lari", "date": "2026-12-11", "time": "07:00"
            }}
        ])
        self.assertEqual(d["kind"], "proposal")

    def test_clarification_wins_over_actions(self):
        d = normalize_decision({"response": "yang mana?", "actions": [], "clarification": {
            "question": "Maksudmu 7 hari atau pekan kalender?",
            "options": ["7 hari", "pekan kalender"],
        }})
        self.assertEqual(d["kind"], "clarification")
        self.assertFalse(d["needs_confirmation"])

    def test_invalid_action_is_dropped(self):
        d = normalize_decision({"actions": [
            {"tool": "activity.create", "args": {"title": "lari", "time": "99:99"}}
        ]})
        self.assertEqual(len(d["actions"]), 0)
        self.assertEqual(d["kind"], "answer")


    def test_llm_clarification_and_draft_are_preserved(self):
        d = normalize_decision({
            "response": "Mau aku isi jamnya berapa?",
            "clarification": {"question": "Mau aku isi jamnya berapa?"},
            "draft": {"kind": "agenda", "items": []},
            "actions": [],
        }, message="buatin agenda besok")
        self.assertEqual(
            d["clarification"]["question"], "Mau aku isi jamnya berapa?")
        self.assertEqual(d["draft"]["kind"], "agenda")

    def test_prompt_requires_suggested_time_instead_of_question(self):
        from services.ai_service import _build_agent_prompt

        prompt = _build_agent_prompt(
            "buatkan agenda besok", {"context.today": "2026-12-20"})
        self.assertIn("jangan bertanya jam", prompt.lower())
        self.assertIn("suggested", prompt.lower())

    def test_known_activity_with_datetime_is_not_unrequested(self):
        d = normalize_decision({
            "actions": [{
                "tool": "activity.create",
                "args": {"title": "Jogging", "date": "2026-12-21", "time": "07:00"},
                "source": "gemini_function_call",
            }],
        }, message="Besok aku ada kegiatan jogging sama belajar nih Ginchiee")
        self.assertEqual(len(d["actions"]), 1)
        self.assertEqual(d["kind"], "proposal")

    def test_explicit_chit_chat_still_drops_activity(self):
        d = normalize_decision({
            "intent_kind": "chit_chat",
            "actions": [{
                "tool": "activity.create",
                "args": {"title": "Jogging", "date": "2026-12-21", "time": "07:00"},
            }],
        }, message="Besok aku ada kegiatan jogging nih")
        self.assertEqual(len(d["actions"]), 0)
        self.assertEqual(d["kind"], "clarification")

    def test_activity_create_token_fields_survive_normalization(self):
        d = normalize_decision({"actions": [{
            "tool": "activity.create",
            "args": {
                "title": "Ujian", "date": "2026-12-21", "time": "09:00",
                "ref": "A1",
                "field_sources": {"title": "user", "date": "user", "time": "suggested"},
            },
        }]})
        self.assertEqual(d["actions"][0]["args"]["ref"], "A1")
        self.assertEqual(
            d["actions"][0]["args"]["field_sources"]["time"], "suggested")


class AgentDecideTests(unittest.IsolatedAsyncioTestCase):
    async def test_function_call_response_is_normalized(self):
        from services.ai_service import AIService
        svc = object.__new__(AIService)
        svc._agent_model = type("Model", (), {})()
        part = type("Part", (), {
            "function_call": type("Fn", (), {
                "name": "activity.create",
                "args": {"title": "lari", "date": "2026-12-11", "time": "07:00"},
            })(),
            "text": None,
        })()
        content = type("Content", (), {"parts": [part]})()
        candidate = type("Candidate", (), {"content": content})()
        svc._agent_model.generate_content = lambda prompt: type("Resp", (), {
            "text": "", "candidates": [candidate],
        })()
        result = await svc.agent_decide("lari besok", {}, registry=None)
        self.assertEqual(result["actions"][0]["tool"], "activity.create")

    async def test_plain_text_clarification_is_used_instead_of_template(self):
        from services.ai_service import AIService

        natural = "Mau jogging dan belajar kapan nih, Ayy? Sebut tanggal dan jamnya ya~"
        svc = object.__new__(AIService)
        part = type("Part", (), {
            "function_call": type("Fn", (), {"name": "", "args": {}})(),
            "text": None,
        })()
        content = type("Content", (), {"parts": [part]})()
        candidate = type("Candidate", (), {"content": content})()
        svc._agent_model = type("Model", (), {
            "generate_content": lambda self, prompt: type("Resp", (), {
                "text": natural, "candidates": [candidate],
            })(),
        })()
        result = await svc.agent_decide(
            "Ginchiee buatkan saya agenda jogging dan belajar", {}, registry=None)
        self.assertEqual(result["clarification"]["question"], natural)
        self.assertNotIn("Aku nangkep", result["clarification"]["question"])

    async def test_proto_map_field_sources_are_normalized(self):
        from services.ai_service import AIService

        class MapLike:
            def __init__(self, data):
                self._data = data

            def items(self):
                return self._data.items()

        svc = object.__new__(AIService)
        part = type("Part", (), {
            "function_call": type("Fn", (), {
                "name": "activity.create",
                "args": {
                    "title": "Jogging", "date": "2026-12-21", "time": "06:00",
                    "field_sources": MapLike({
                        "title": "user", "date": "user", "time": "suggested",
                    }),
                },
            })(),
            "text": None,
        })()
        content = type("Content", (), {"parts": [part]})()
        candidate = type("Candidate", (), {"content": content})()
        svc._agent_model = type("Model", (), {
            "generate_content": lambda self, prompt: type("Resp", (), {
                "text": "", "candidates": [candidate],
            })(),
        })()
        result = await svc.agent_decide("buatkan jogging besok", {}, registry=None)
        self.assertEqual(result["actions"][0]["tool"], "activity.create")
        self.assertEqual(
            result["actions"][0]["args"]["field_sources"]["time"], "suggested")

    async def test_function_call_and_json_text_are_merged(self):
        from services.ai_service import AIService

        svc = object.__new__(AIService)
        part = type("Part", (), {
            "function_call": type("Fn", (), {
                "name": "activity.create",
                "args": {
                    "title": "Ujian", "date": "2026-12-21", "time": "09:00",
                    "field_sources": {
                        "title": "user", "date": "user", "time": "suggested",
                    },
                },
            })(),
            "text": None,
        })()
        content = type("Content", (), {"parts": [part]})()
        candidate = type("Candidate", (), {"content": content})()
        svc._agent_model = type("Model", (), {
            "generate_content": lambda self, prompt: type("Resp", (), {
                "text": '{"clarification":{"question":"Jamnya mau diubah?"}}',
                "candidates": [candidate],
            })(),
        })()
        result = await svc.agent_decide("buatin ujian", {}, registry=None)
        self.assertEqual(result["actions"][0]["tool"], "activity.create")
        self.assertIn("diubah", result["clarification"]["question"])


if __name__ == "__main__":
    unittest.main()
