import unittest

from services.agent.state import ensure_agent_state


class AgentStateTests(unittest.TestCase):
    def test_state_is_a_single_serializable_shape(self):
        data = {}
        state = ensure_agent_state(data)
        self.assertIs(data["ginchiee_agent_state"], state)
        self.assertEqual(state["phase"], "IDLE")
        self.assertIsNone(state["proposal"])
        self.assertIsNone(state["clarification"])

    def test_legacy_ledger_is_migrated_into_agent_state(self):
        from services.agent.confirmation import ConfirmationLedger

        ledger = ConfirmationLedger()
        entry = ledger.create(7, [])
        data = {"ginchiee_agent_ledger": ledger}
        state = ensure_agent_state(data)
        self.assertIs(state["ledger"], ledger)
        self.assertEqual(state["phase"], "PROPOSED")
        self.assertEqual(state["proposal"]["token"], entry["token"])
        self.assertNotIn("ginchiee_agent_ledger", data)


if __name__ == "__main__":
    unittest.main()
