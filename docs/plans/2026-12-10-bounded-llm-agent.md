# Bounded LLM Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace Ginchiee's chat routing with a bounded agent: one LLM call produces an answer and/or validated tool calls, and all data changes require confirmation of the latest proposal.

**Architecture:** `AgentService` assembles one bounded snapshot, calls Gemini once with native function declarations, normalizes the result, and executes tools through a registry. A single `ConfirmationLedger` binds token, revision, user, TTL, and action batch; only the latest confirmation may execute. Existing domain services remain the executors.

**Tech Stack:** Python 3.10, python-telegram-bot, google-generativeai 0.8.3 (`FunctionDeclaration`, `Tool`, `FunctionLibrary`), PostgreSQL via existing services, unittest.

---

## File Structure

- Create `services/agent/__init__.py` — package marker.
- Create `services/agent/tools.py` — tool schemas, validators, executors, previews.
- Create `services/agent/decision.py` — normalize function-call/JSON output to decision contract.
- Create `services/agent/confirmation.py` — ledger, token/revision/user/TTL checks, batch execution.
- Create `services/agent/service.py` — snapshot assembler, one-call turn, JSON fallback.
- Modify `services/ai_service.py` — function-calling model and `agent_decide()` API.
- Modify `bot/handlers/message_handler.py` — route text through `AgentService.turn()`.
- Modify `bot/handlers/plan_handler.py` — range mutation, no fixed "mingguan" echo.
- Tests: `tests/test_agent_tools.py`, `tests/test_agent_decision.py`, `tests/test_agent_service.py`, `tests/test_agent_confirmation.py`, plus existing planner suites.

---

### Task 1: Tool registry and validators

**Files:**
- Create: `services/agent/__init__.py`
- Create: `services/agent/tools.py`
- Test: `tests/test_agent_tools.py`

- [ ] **Step 1: Write failing tests for tool registry contract**

```python
import unittest
from services.agent.tools import (
    TOOL_REGISTRY,
    validate_tool_call,
    build_function_declarations,
)

class ToolRegistryTests(unittest.TestCase):
    def test_read_tools_do_not_require_confirmation(self):
        self.assertFalse(TOOL_REGISTRY["time.local"]["requires_confirmation"])

    def test_write_tools_require_confirmation(self):
        self.assertTrue(TOOL_REGISTRY["activity.create"]["requires_confirmation"])

    def test_unknown_tool_is_rejected(self):
        ok, error, cleaned = validate_tool_call("tool.does_not_exist", {})
        self.assertFalse(ok)
        self.assertEqual(error, "unknown_tool")

    def test_activity_create_validates_args(self):
        ok, error, cleaned = validate_tool_call("activity.create", {
            "title": "meeting",
            "date": "2026-12-11",
            "time": "10:00",
        })
        self.assertTrue(ok)
        self.assertEqual(error, "")
        self.assertEqual(cleaned["title"], "meeting")

    def test_activity_create_rejects_bad_time(self):
        ok, error, _ = validate_tool_call("activity.create", {
            "title": "meeting", "date": "2026-12-11", "time": "99:99"
        })
        self.assertFalse(ok)
        self.assertEqual(error, "invalid_time")

    def test_function_declarations_cover_registry(self):
        declarations = build_function_declarations()
        names = {d.name for d in declarations}
        self.assertEqual(names, set(TOOL_REGISTRY))
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_agent_tools -v`
Expected: FAIL because `services.agent` does not exist.

- [ ] **Step 3: Implement tool registry**

Create `services/agent/__init__.py` empty.

Create `services/agent/tools.py` with:
- `TOOL_REGISTRY`: dict of tool name -> `{description, args, required, requires_confirmation, preview, source}`.
- Read tools: `context.who`, `context.nutrition`, `context.activities`, `context.conversation`, `time.local`.
- Write tools: `food.log`, `food.correct`, `food.delete`, `activity.create`, `activity.update`, `activity.delete`, `activity.ask_done`, `meal_schedule.set`, `preference.set`, `preference.delete`, `target.propose`, `target.approve`, `target.decline`, `plan.create`, `plan.revise`.
- `validate_tool_call(name, args) -> (bool, str, cleaned)` using `datetime.date.fromisoformat` and `re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d")`.
- `build_function_declarations()` returns `types.FunctionDeclaration` objects using `types.Schema` with string/boolean/object fields.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_agent_tools -v`
Expected: OK.

- [ ] **Step 5: Commit**

```bash
git add services/agent tests/test_agent_tools.py
git commit -m "feat: add bounded agent tool registry"
```

---

### Task 2: Decision normalization

**Files:**
- Create: `services/agent/decision.py`
- Test: `tests/test_agent_decision.py`

- [ ] **Step 1: Write failing tests**

```python
import unittest
from services.agent.decision import normalize_decision

class DecisionTests(unittest.TestCase):
    def test_text_only_response(self):
        d = normalize_decision({"response": "halo!", "actions": []})
        self.assertEqual(d["kind"], "answer")
        self.assertEqual(d["response"], "halo!")

    def test_proposal_from_actions(self):
        d = normalize_decision({"response": "mau disimpan?", "actions": [
            {"tool": "activity.create", "args": {"title": "lari"}}
        ]})
        self.assertEqual(d["kind"], "proposal")
        self.assertTrue(d["needs_confirmation"])

    def test_unknown_tool_is_dropped(self):
        d = normalize_decision({"actions": [
            {"tool": "tool.bad", "args": {}},
            {"tool": "activity.create", "args": {"title": "lari"}},
        ]})
        self.assertEqual(len(d["actions"]), 1)

    def test_function_call_parts(self):
        d = normalize_decision(None, text="mau disimpan?", function_calls=[
            {"name": "activity.create", "args": {"title": "lari"}}
        ])
        self.assertEqual(d["kind"], "proposal")
```

- [ ] **Step 2: Verify failures**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_agent_decision -v`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement `normalize_decision()`**

Signature: `normalize_decision(payload=None, *, text="", function_calls=None) -> dict`.
Rules: accept dict or None; read `response`/`understanding`/`actions`/`confidence`; add `clarification` when supplied; use `function_calls` when payload absent; filter actions through `validate_tool_call`; set `kind` to `clarification` if clarification question exists, else `proposal` if actions need confirmation, else `answer`; set `needs_confirmation` accordingly.

- [ ] **Step 4: Verify pass**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_agent_decision -v`
Expected: OK.

- [ ] **Step 5: Commit**

```bash
git add services/agent/decision.py tests/test_agent_decision.py
git commit -m "feat: normalize agent decisions"
```

---

### Task 3: Confirmation ledger

**Files:**
- Create: `services/agent/confirmation.py`
- Test: `tests/test_agent_confirmation.py`

- [ ] **Step 1: Write failing tests**

```python
import time, unittest
from unittest.mock import AsyncMock
from services.agent.confirmation import ConfirmationLedger

class LedgerTests(unittest.IsolatedAsyncioTestCase):
    async def test_latest_revision_only(self):
        ledger = ConfirmationLedger()
        entry = ledger.create(123, [{"tool": "activity.create", "args": {"title": "lari", "date": "2026-12-11", "time": "07:00"}}])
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

    async def test_execute_only_after_consume(self):
        ledger = ConfirmationLedger()
        entry = ledger.create(123, [{"tool": "activity.create", "args": {"title": "lari", "date": "2026-12-11", "time": "07:00"}}])
        with patch("services.activity_service.add_activity", new_callable=AsyncMock, return_value=1) as add:
            result = await ledger.execute(123, entry["token"], 1, "yes")
        self.assertEqual(result["ok"], 1)
        add.assert_awaited_once()
```

- [ ] **Step 2: Verify failures**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_agent_confirmation -v`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement ledger**

`ConfirmationLedger` keeps `dict[user_id] = entry`.
- `create(user_id, actions, ttl=600)` builds opaque token, revision = previous+1, `expires_at`, preview text from tool previews.
- `consume(user_id, token, revision, decision) -> bool` checks `no`/cancel cleanup, TTL, token, revision, user; pops entry on success.
- `async execute(user_id, token, revision, decision) -> dict` validates actions again, calls executors via tool registry, returns per-action `ok`/`failed` lists.
- Executors call existing services with `user_id` only; no new SQL.

- [ ] **Step 4: Verify pass**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_agent_confirmation -v`
Expected: OK.

- [ ] **Step 5: Commit**

```bash
git add services/agent/confirmation.py tests/test_agent_confirmation.py
git commit -m "feat: add one-shot confirmation ledger"
```

---

### Task 4: Agent service with one LLM call

**Files:**
- Create: `services/agent/service.py`
- Test: `tests/test_agent_service.py`

- [ ] **Step 1: Write failing tests**

```python
import unittest
from unittest.mock import AsyncMock
from services.agent.service import AgentService

class AgentServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_turn_uses_one_llm_call_and_one_snapshot(self):
        ai = AsyncMock()
        ai.agent_decide.return_value = {"response": "halo", "actions": []}
        svc = AgentService(ai)
        result = await svc.turn(123, "halo", deps={})
        self.assertEqual(result["kind"], "answer")
        self.assertEqual(ai.agent_decide.await_count, 1)

    async def test_proposal_creates_ledger_entry(self):
        ai = AsyncMock()
        ai.agent_decide.return_value = {"response": "simpan?", "actions": [
            {"tool": "activity.create", "args": {"title": "lari", "date": "2026-12-11", "time": "07:00"}}
        ]}
        svc = AgentService(ai)
        result = await svc.turn(123, "buatin agenda lari besok jam 7", deps={})
        self.assertEqual(result["kind"], "proposal")
        self.assertIn("token", result)
```

- [ ] **Step 2: Verify failures**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_agent_service -v`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement `AgentService`**

- `__init__(ai_service, ledger=None)`.
- `async _snapshot(user_id, deps)` gathers: user/profile/preferences, activities, food, nutrition, conversations, local time. Uses injected `deps` async callables in tests.
- `async turn(user_id, message, *, deps=None, state=None)`: build snapshot; call `ai_service.agent_decide(message, snapshot, registry=TOOL_REGISTRY)` exactly once; normalize; if proposal, `ledger.create`; return decision + preview + token/revision.
- JSON fallback is inside `AIService.agent_decide`, not here.

- [ ] **Step 4: Verify pass**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_agent_service -v`
Expected: OK.

- [ ] **Step 5: Commit**

```bash
git add services/agent/service.py tests/test_agent_service.py
git commit -m "feat: add one-call agent turn"
```

---

### Task 5: AIService function calling and fallback

**Files:**
- Modify: `services/ai_service.py`
- Test: `tests/test_agent_decision.py` (extend)

- [ ] **Step 1: Add failing test for agent_decide**

```python
class AgentDecideTests(unittest.IsolatedAsyncioTestCase):
    async def test_function_call_response_is_normalized(self):
        from services.ai_service import AIService
        svc = object.__new__(AIService)
        svc._agent_model = AsyncMock()
        svc._agent_model.generate_content = AsyncMock(return_value=type("R", (), {
            "text": "",
            "candidates": [type("C", (), {"content": type("M", (), {"parts": [
                type("P", (), {"function_call": type("F", (), {"name": "activity.create", "args": {"title": "lari"}})(), "text": ""})()
            ]})()})()],
        })())
        result = await svc.agent_decide("lari besok", {}, registry={})
        self.assertEqual(result["actions"][0]["tool"], "activity.create")
```

- [ ] **Step 2: Verify failure**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_agent_decision.AgentDecideTests -v`
Expected: FAIL (`agent_decide` missing).

- [ ] **Step 3: Implement function-calling model and `agent_decide()`**

- In `AIService.__init__`, create `_agent_model` with `tools=[types.Tool(function_declarations=...)]`, `system_instruction=PERSONA+ETHICS`, and same generation config.
- `async agent_decide(message, snapshot, registry)`: call model once in thread; if `function_call` parts exist, build `function_calls`; otherwise parse JSON fallback from `response.text`; call `normalize_decision()`; never raise.
- Keep existing `_model`/`_json_model` untouched.

- [ ] **Step 4: Verify pass**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_agent_decision -v`
Expected: OK.

- [ ] **Step 5: Commit**

```bash
git add services/ai_service.py tests/test_agent_decision.py
git commit -m "feat: add native function calling to agent"
```

---

### Task 6: Wire agent into message handler

**Files:**
- Modify: `bot/handlers/message_handler.py`
- Test: `tests/test_message_planning.py` (extend) or new `tests/test_agent_wiring.py`

- [ ] **Step 1: Add failing wiring test**

```python
class AgentWiringTests(unittest.IsolatedAsyncioTestCase):
    async def test_message_routes_through_agent_turn(self):
        from bot.handlers import message_handler as mh
        update = mh.Update  # placeholder only in test; use existing _Update helper
        with patch.object(mh, "AgentService", autospec=True) as svc:
            svc.return_value.turn = AsyncMock(return_value={"kind": "answer", "response": "halo", "reply": "halo"})
            # call mh.handle_message(...) using existing test helpers
```

- [ ] **Step 2: Verify failure**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_agent_wiring -v`
Expected: FAIL (no AgentService in handler).

- [ ] **Step 3: Replace routing path**

In `handle_message()`, after user/ai checks:
- construct `AgentService(ai_service)` and call `await agent.turn(user_id, text, deps=...)`.
- For `kind == "answer"` send `decision["response"]` and remember conversation.
- For `kind == "clarification"` send clarification question.
- For `kind == "proposal"` send preview + confirmation buttons `agent:{token}:{revision}:yes|no`.
- Keep command handlers and callback registration unchanged.
- Remove `route_message`/`_handle_chat` usage from this path.

- [ ] **Step 4: Register confirmation callback**

In `main.py`, register `CallbackQueryHandler(handle_agent_confirm, pattern=r"^agent:")`.
`handle_agent_confirm` parses 4 fields, calls `ledger.execute`, reports per-action results.

- [ ] **Step 5: Verify pass**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_agent_wiring tests.test_message_planning -v`
Expected: OK.

- [ ] **Step 6: Commit**

```bash
git add bot/handlers/message_handler.py main.py tests/test_agent_wiring.py
git commit -m "feat: route messages through bounded agent"
```

---

### Task 7: Fix observed planner bugs

**Files:**
- Modify: `bot/handlers/plan_handler.py`
- Test: `tests/test_plan_revision.py`, `tests/test_planning_service.py`

- [ ] **Step 1: Add failing range-change test**

```python
def test_revision_updates_repeat_range(self):
    from services.planning_service import apply_plan_revision
    current = {"repeat": {"days": 7, "start_date": "2026-12-11"}, "items": [{"title": "jogging", "kind": "activity", "time": "07:00"}]}
    result = apply_plan_revision(current, {"status": "updated", "items": [{"title": "jogging", "kind": "activity", "time": "08:00"}], "repeat": {"days": 7, "start_date": "2026-12-11"}}, ["2026-12-11"])
    self.assertEqual(result["plan"]["repeat"]["days"], 7)
```

- [ ] **Step 2: Verify failure**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_planning_service -v`
Expected: FAIL.

- [ ] **Step 3: Implement range-aware revision**

- `apply_plan_revision` accepts optional `repeat` from response and preserves/validates it via `services.date_range`.
- In `handle_plan_revision`, detect range phrases in text using `detect_repeat`; update `revised["repeat"]`, recompute dates, rebuild preview.
- Remove fixed "rencana mingguannya" echo for non-repeat plans; use "aku susun dulu rencananya".
- Direct time questions: add `time.local` tool and route "jam berapa" queries to a grounded answer.

- [ ] **Step 4: Verify pass**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_plan_revision tests.test_planning_service tests.test_message_planning -v`
Expected: OK.

- [ ] **Step 5: Commit**

```bash
git add bot/handlers/plan_handler.py services/planning_service.py services/date_range.py tests/test_plan_revision.py tests/test_planning_service.py
git commit -m "fix: range-aware plan revisions and grounded time"
```

---

### Task 8: Full verification

- [ ] **Step 1: Focused suites**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_agent_tools tests.test_agent_decision tests.test_agent_service tests.test_agent_confirmation tests.test_message_planning tests.test_plan_revision tests.test_planning_service -v`
Expected: OK.

- [ ] **Step 2: Full suite**

Run: `.\.venv\Scripts\python.exe -m unittest discover -s tests`
Expected: OK.

- [ ] **Step 3: Compile/import/diff**

Run:
```bash
.\.venv\Scripts\python.exe -m py_compile main.py services/ai_service.py services/agent/*.py bot/handlers/message_handler.py bot/handlers/plan_handler.py
.\.venv\Scripts\python.exe -c "import main; print('main import OK')"
git diff --check
```

- [ ] **Step 4: Commit remaining docs/checklist and report**
