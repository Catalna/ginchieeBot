# Tokenized Agenda Draft Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Make Ginchiee hold a tokenized, editable multi-agenda draft in memory, use LLM-written clarifications and labelled suggestions, and write every agenda to the database only after explicit confirmation.

**Architecture:** A new `agenda_draft.py` owns the draft contract (`A1`, `A2`, field sources, edits, previews, conversion to `activity.create`). The existing one-LLM-call agent produces suggestions and clarification text; the confirmation ledger remains the only write path. Per-user Telegram state holds the draft for ten minutes.

**Tech Stack:** Python 3.10, python-telegram-bot, `google.generativeai`, asyncpg via `database/connection.py`, `unittest` (`.venv\Scripts\python.exe -m unittest discover -s tests -q`).

---

## File Structure

- Create `services/agent/agenda_draft.py`: draft contract, ref resolution, edits, rendering, action conversion.
- Create `tests/test_agent_agenda_draft.py`: unit tests for the draft module.
- Modify `services/agent/tools.py:118-126`: optional `ref`, `field_sources`, `assumption_note` on `activity.create`.
- Modify `services/agent/validators.py:74-80,138-170`: validate the new optional fields.
- Modify `services/ai_service.py:54-91,286-325`: prompt rules and JSON/text merge in `agent_decide`.
- Modify `services/agent/decision.py:139-149,336-348`: preserve LLM clarification, LLM draft, and new args.
- Modify `services/agent/service.py:129-351`: draft-aware turn orchestration; conversation limit 6.
- Modify `services/agent/state.py:48-64`: ten-minute TTL for agenda drafts.
- Modify `bot/handlers/message_handler.py:300-337,345-412,498-510`: draft lifecycle and confirmation clearing.
- Create `tests/test_agent_agenda_draft_flow.py`: service and handler flow tests.
- Modify `docs/plans/2026-12-19-tokenized-agenda-draft.md`: execution record.

## Task 1: Draft Module and Unit Tests

**Files:**
- Create: `services/agent/agenda_draft.py`
- Create: `tests/test_agent_agenda_draft.py`

- [x] **Step 1: Write the failing tests**

```python
# tests/test_agent_agenda_draft.py
import unittest
from datetime import datetime

from services.agent.agenda_draft import (
    apply_edit, build_draft, render_draft, resolve_ref, to_actions,
)

SNAPSHOT = {"context.today": "2026-12-20", "time.local": "20 December 2026 20:00"}


class DraftTests(unittest.TestCase):
    def test_build_draft_assigns_refs_and_sources(self):
        actions = [
            {"tool": "activity.create", "args": {"title": "Ujian", "date": "2026-12-21", "time": "09:00"}},
            {"tool": "activity.create", "args": {"title": "Makan", "date": "2026-12-21", "time": "12:00",
                "field_sources": {"time": "suggested"}}},
        ]
        draft = build_draft(actions, "besok aku mau Ujian dan Makan", SNAPSHOT)
        self.assertEqual([i["ref"] for i in draft["items"]], ["A1", "A2"])
        self.assertEqual(draft["items"][1]["field_sources"]["time"], "suggested")

    def test_apply_edit_changes_only_one_field(self):
        draft = build_draft([
            {"tool": "activity.create", "args": {"title": "Ujian", "date": "2026-12-21", "time": "09:00"}},
            {"tool": "activity.create", "args": {"title": "Makan", "date": "2026-12-21", "time": "12:00"}},
        ], "besok aku mau Ujian dan Makan", SNAPSHOT)
        updated, question, _ = apply_edit(draft, "A2 jam 13:00", SNAPSHOT)
        self.assertIsNone(question)
        self.assertEqual(updated["items"][0]["time"], "09:00")
        self.assertEqual(updated["items"][1]["time"], "13:00")
        self.assertEqual(updated["items"][1]["field_sources"]["time"], "user")

    def test_ambiguous_title_edit_asks(self):
        draft = build_draft([
            {"tool": "activity.create", "args": {"title": "Makan", "date": "2026-12-21", "time": "12:00"}},
            {"tool": "activity.create", "args": {"title": "Makan ringan", "date": "2026-12-21", "time": "15:00"}},
        ], "aku mau Makan dan Makan ringan", SNAPSHOT)
        updated, question, _ = apply_edit(draft, "Makan jam 14:00", SNAPSHOT)
        self.assertIsNotNone(question)
        self.assertEqual(updated, draft)

    def test_render_and_actions(self):
        draft = build_draft([
            {"tool": "activity.create", "args": {"title": "Jogging Pagi", "date": "2026-12-21", "time": "06:00",
                "field_sources": {"time": "suggested"}}},
        ], "besok jogging", SNAPSHOT)
        self.assertIn("A1", render_draft(draft, "Asia/Jakarta"))
        self.assertIn("saran", render_draft(draft, "Asia/Jakarta"))
        actions = to_actions(draft)
        self.assertEqual(actions[0]["tool"], "activity.create")
        self.assertEqual(actions[0]["args"]["ref"], "A1")
```

- [x] **Step 2: Run the tests and confirm failure**

Run: `.venv\Scripts\python.exe -m unittest tests.test_agent_agenda_draft -q`
Expected: import error because `services.agent.agenda_draft` does not exist.

- [x] **Step 3: Implement the module skeleton**

Create `services/agent/agenda_draft.py` with imports, `SNAPSHOT` helpers, and these signatures: `build_draft`, `apply_edit`, `render_draft`, `to_actions`, `resolve_ref`. Implement `_today_from(snapshot)` using `context.today` and a deterministic noon, never `date.today()`.

- [x] **Step 4: Implement `build_draft`**

Iterate `activity.create` actions, read `title/date/time`, assign `A{n}` refs, derive `field_sources` from LLM args or literal text presence, and set `updated_at` from `time.time()`.

- [x] **Step 5: Implement `resolve_ref` and `apply_edit`**

Match `A<n>`, ordinals (`pertama`, `kedua`), then title tokens. Parse time with `parse_indonesian_time` plus a `jam 12` fallback; parse date with `resolve_date_expression`. Update only detected fields, set their source to `user`, and return a focused question when the target or field is ambiguous.

- [x] **Step 6: Implement `render_draft` and `to_actions`**

Render one line per item with ref, title, date, time, and `(saran)` for suggested fields. Convert each item back to a validated `activity.create` action including `ref`, `field_sources`, and `assumption_note`.

- [x] **Step 7: Run tests and commit**

Run: `.venv\Scripts\python.exe -m unittest tests.test_agent_agenda_draft -q`
Expected: 4 tests OK.
Commit: `feat(agent): add tokenized agenda draft module`.

---

## Task 2: Tool Schema and Validator Support

**Files:**
- Modify: `services/agent/tools.py:118-126`
- Modify: `services/agent/validators.py:74-80,138-170`
- Modify: `tests/test_agent_tools.py`

- [x] **Step 1: Write the failing test**

```python
def test_activity_create_accepts_tokenized_draft_fields(self):
    ok, error, cleaned = validate_tool_call("activity.create", {
        "title": "Ujian", "date": "2026-12-21", "time": "09:00",
        "ref": "A1",
        "field_sources": {"title": "user", "date": "user", "time": "suggested"},
        "assumption_note": "jam pagi",
    })
    self.assertTrue(ok, error)
    self.assertEqual(cleaned["ref"], "A1")
    self.assertEqual(cleaned["field_sources"]["time"], "suggested")

def test_activity_create_rejects_bad_field_source(self):
    ok, error, _ = validate_tool_call("activity.create", {
        "title": "Ujian", "date": "2026-12-21", "time": "09:00",
        "field_sources": {"title": "auto", "date": "user", "time": "user"},
    })
    self.assertFalse(ok)
    self.assertEqual(error, "invalid_field_sources")
```

- [x] **Step 2: Run the tests and confirm failure**

Run: `.venv\Scripts\python.exe -m unittest tests.test_agent_tools -q`
Expected: FAIL because `ref` and `field_sources` are not normalized.

- [x] **Step 3: Extend the tool schema**

In `TOOL_REGISTRY["activity.create"]["args"]`, add optional `ref: _str()`, `field_sources: _obj({title: _str(), date: _str(), time: _str()})`, and `assumption_note: _str()`. Do not change the `required` list.

- [x] **Step 4: Validate the new fields**

In `validators.validate_tool_call`, after time validation:
  - if `ref` exists, keep it only when `re.fullmatch(r"A[1-9][0-9]*", value, re.I)`; otherwise return `invalid_ref`;
  - if `field_sources` exists, require a dict with all three keys and values in `{"user", "suggested"}`; otherwise return `invalid_field_sources`;
  - truncate `assumption_note` to 120 characters.

- [x] **Step 5: Run tests and commit**

Run: `.venv\Scripts\python.exe -m unittest tests.test_agent_tools -q`
Expected: all tools tests OK.
Commit: `feat(agent): validate tokenized agenda draft fields`.

---

## Task 3: LLM Prompt, Decision Normalization, and Merged Output

**Files:**
- Modify: `services/ai_service.py:54-91,286-325`
- Modify: `services/agent/decision.py:139-149,336-348`
- Modify: `tests/test_agent_decision.py`

- [x] **Step 1: Write the failing tests**

```python
def test_llm_clarification_and_draft_are_preserved(self):
    result = normalize_decision({
        "response": "Mau aku isi jamnya berapa?",
        "clarification": {"question": "Mau aku isi jamnya berapa?"},
        "draft": {"kind": "agenda", "items": []},
        "actions": [],
    }, message="buatin agenda besok")
    self.assertEqual(result["clarification"]["question"], "Mau aku isi jamnya berapa?")
    self.assertEqual(result["draft"]["kind"], "agenda")

def test_function_call_and_json_text_are_merged(self):
    ai = AIService.__new__(AIService)
    ai._agent_model = SimpleNamespace(generate_content=lambda prompt: SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[
            SimpleNamespace(function_call=SimpleNamespace(
                name="activity.create",
                args={"title": "Ujian", "date": "2026-12-21", "time": "09:00"}))]))],
        text='{"clarification":{"question":"Jamnya mau diubah?"}}'))
    result = await ai.agent_decide("buatin ujian", SNAPSHOT)
    self.assertEqual(result["actions"][0]["tool"], "activity.create")
    self.assertIn("diubah", result["clarification"]["question"])
```

- [x] **Step 2: Run tests and confirm failure**

Run: `.venv\Scripts\python.exe -m unittest tests.test_agent_decision -q`
Expected: FAIL because `draft` is dropped and JSON text is ignored when function calls exist.

- [x] **Step 3: Update the agent prompt**

In `_build_agent_prompt`, add rules: suggested fields must carry `field_sources`; never invent an activity name; if asking, write `clarification.question` naturally; never use the static phrase “Aku nangkep kamu ingin mengatur agenda”; several agendas produce several `activity.create` calls.

- [x] **Step 4: Merge function calls with JSON text**

In `agent_decide`, parse `text` before the `function_calls` branch. When both exist, build a payload from the parsed JSON, set `payload["actions"]` to the function calls only when the JSON has no actions, then call `normalize_decision(payload, message=..., snapshot=...)`.

- [x] **Step 5: Preserve decision fields**

In `normalize_decision`, include `draft` in the returned dict when it is a dict. Keep `field_sources`, `ref`, and `assumption_note` inside validated action args. Keep the static clarification fallback only when the LLM supplied no question.

- [x] **Step 6: Run tests and commit**

Run: `.venv\Scripts\python.exe -m unittest tests.test_agent_decision tests.test_agent_wiring -q`
Expected: OK.
Commit: `feat(agent): carry LLM draft fields and natural clarifications`.

---

## Task 4: Agent Service Orchestration and State TTL

**Files:**
- Modify: `services/agent/service.py:129-351`
- Modify: `services/agent/state.py:48-64`
- Modify: `tests/test_agent_agenda_draft_flow.py`

- [x] **Step 1: Write the failing tests**

```python
async def test_active_draft_edit_does_not_write_db(self):
    ai = SimpleNamespace(agent_decide=AsyncMock(return_value={"response": "oke", "actions": []}))
    draft = {"kind": "agenda", "updated_at": time.time(),
        "original_request": "besok mau Ujian dan Makan",
        "items": [{"ref": "A1", "title": "Ujian", "date": "2026-12-21", "time": "09:00",
                   "field_sources": {"title": "user", "date": "user", "time": "suggested"}}]}
    result = await AgentService(ai).turn(1, "A1 jam 10", snapshot=SNAPSHOT,
        conversation_state={"draft": draft})
    self.assertEqual(result["draft"]["items"][0]["time"], "10:00")
    self.assertEqual(result["draft"]["items"][0]["field_sources"]["time"], "user")
    self.assertTrue(result["needs_confirmation"])
    self.assertEqual(len(result["actions"]), 1)

async def test_agenda_draft_expires_after_ten_minutes(self):
    state = {"phase": "IDLE", "draft": {"kind": "agenda", "updated_at": time.time() - 601,
             "items": []}, "clarification": None, "started_at": time.time(),
             "ledger": ConfirmationLedger()}
    result = ensure_agent_state(state)
    self.assertIsNone(result["draft"])
```

- [x] **Step 2: Run tests and confirm failure**

Run: `.venv\Scripts\python.exe -m unittest tests.test_agent_agenda_draft_flow -q`
Expected: FAIL because service ignores active drafts and state has no agenda TTL.

- [x] **Step 3: Add state TTL**

In `ensure_agent_state`, after the existing `plan` draft TTL block, clear drafts with `kind == "agenda"` when `time.time() - updated_at > 600`.

- [x] **Step 4: Route draft edits in the service**

Before Step 1 resolver, if `conversation_state["draft"]` has `kind == "agenda"`, call `apply_edit`. If a question is returned, set kind `clarification`, clear actions, and store the edited draft. Otherwise set `decision["draft"]`, replace actions with `to_actions(edited)`, set `kind`/`needs_confirmation` to proposal, and set response to `render_draft`. Skip the resolver and date step when the draft path handled the message.

- [x] **Step 5: Build drafts from LLM actions**

When no active draft exists and `decision["kind"] == "proposal"` with `activity.create` actions, call `build_draft` and store the result in `decision["draft"]`. When essential fields are missing, keep the LLM clarification or use a short fallback.

- [x] **Step 6: Expand conversation context**

In `_default_deps`, change `get_recent_conversations(uid, limit=3)` to `limit=6`; keep the 4000-character snapshot cap.

- [x] **Step 7: Run tests and commit**

Run: `.venv\Scripts\python.exe -m unittest tests.test_agent_agenda_draft_flow tests.test_agent_service -q`
Expected: OK.
Commit: `feat(agent): route tokenized draft edits before writes`.

---

## Task 5: Telegram Handler Lifecycle and Confirmation Reporting

**Files:**
- Modify: `bot/handlers/message_handler.py:300-337,345-412,498-510`
- Modify: `tests/test_agent_agenda_draft_flow.py`

- [x] **Step 1: Write the failing tests**

```python
async def test_draft_survives_proposal_and_is_cleared_on_confirm(self):
    import bot.handlers.message_handler as mh
    result = {"kind": "proposal", "response": "draft", "preview": "draft",
        "token": "t", "revision": 1,
        "draft": {"kind": "agenda", "items": []}, "actions": []}
    update = SimpleNamespace(message=SimpleNamespace(reply_text=AsyncMock()),
                             effective_user=SimpleNamespace(id=1),
                             effective_chat=SimpleNamespace(id=1), callback_query=None)
    context = SimpleNamespace(user_data={}, bot_data={})
    with patch("services.agent.service.AgentService.turn", AsyncMock(return_value=result)), \
         patch.object(mh, "_remember", AsyncMock()):
        await mh._try_agent_turn(update, context, 1, "besok ujian", AsyncMock())
    self.assertEqual(context.user_data[mh.STATE_KEY]["draft"]["kind"], "agenda")
```

- [x] **Step 2: Run tests and confirm failure**

Run: `.venv\Scripts\python.exe -m unittest tests.test_agent_agenda_draft_flow -q`
Expected: FAIL because proposal currently clears `state["draft"]`.

- [x] **Step 3: Preserve the draft on proposal**

In `_try_agent_turn`, when result contains a dict draft with `kind == "agenda"`, store it in `state["draft"]` regardless of `kind == "proposal"`. Only clear it when the turn produced no draft and kind is not `clarification`.

- [x] **Step 4: Clear the draft after confirm/cancel**

In both the text-confirmation branch and `handle_agent_confirm`, after a successful consume/execute or cancellation, set `state["draft"] = None` alongside the existing phase reset.

- [x] **Step 5: Report per-item confirmation results**

Ledger results already contain one string per action. Keep the existing `✅ berhasil: ...` line; when more than one item exists, join them with `; ` so every agenda is visible. Do not claim all items were saved if `result["failed"]` is non-empty.

- [x] **Step 6: Run tests and commit**

Run: `.venv\Scripts\python.exe -m unittest tests.test_agent_agenda_draft_flow tests.test_agent_state -q`
Expected: OK.
Commit: `feat(telegram): preserve and clear tokenized agenda drafts`.

---

## Task 6: Full Verification, E2E Simulation, Docs, and Push

**Files:**
- Modify: `docs/plans/2026-12-19-tokenized-agenda-draft.md`
- Create: `D:\src\tmp\opencode\e2e_agenda_draft.py` (temporary simulation, not committed)

- [x] **Step 1: Run the E2E simulation**

Simulate with mocked LLM/DB:
  - “Ginchiee bisa buatkan aku jadwal untuk besok?” → LLM question is shown verbatim;
  - “Aku besok mau jogging” + “Jam 6 pagi” + “Jogging Pagi” → one saved item after confirm;
  - “Besok aku mau Ujian dan Makan” + “A2 jam 12” → two items, only A2 time changes, both saved on one confirm.

- [x] **Step 2: Run the full suite**

Run: `.venv\Scripts\python.exe -m unittest discover -s tests -q`
Expected: all tests OK.

- [x] **Step 3: Compile check**

Run: `.venv\Scripts\python.exe -m compileall -q bot config database nutrition services main.py app.py`
Expected: exit 0.

- [x] **Step 4: Record execution**

Append an `Execution Record` section to the plan with final test count, commits, E2E outcome, and known limitation (draft is in-memory only).

- [x] **Step 5: Push**

Run `git push origin main` and `git push space main`. Confirm both refs match `git rev-parse HEAD`.

---

## Execution Record

Status: **completed** on 2026-12-20.

- Implemented directly on `main` with the user's explicit consent; no worktree was used.
- Commits:
  - `67af44c` — tokenized agenda draft module and 7 unit tests.
  - `8dd229e` — `ref`/`field_sources` schema validation and 14 tool tests.
  - `cbd5b1c` — LLM prompt rules, JSON/function-call merge, draft fields in decision.
  - `1c766a0` — service routing, state TTL, draft-aware flow tests.
  - `3cbaa12` — Telegram draft lifecycle and per-item confirmation reporting.
  - `20490fc` — relative dates and spoken times counted as user-sourced fields.
- Full verification: `python -m unittest discover -s tests -q` → **326 tests, OK**; `python -m compileall -q bot config database nutrition services main.py app.py` → exit 0.
- E2E simulation with mocked Gemini/DB:
  - natural LLM clarification is shown verbatim instead of the static template;
  - three-message jogging flow produces one draft item and exactly one DB write on confirm;
  - two-agenda request produces `A1`/`A2`, “A2 jam 13:00” changes only A2, and confirmation writes two rows.
- Known limitation: the draft lives in Telegram in-memory state and disappears if the Space restarts before confirmation. No database write happens before confirmation.
- Deviation from plan: `build_draft` treats a relative date (“besok”) and a spoken time (“jam 6 pagi”) as user-sourced, not suggested; this was added after the E2E check exposed the wrong label.
- Post-deploy fix: real Gemini answers this request in plain text and emits an empty function-call part. `agent_decide` now ignores empty function calls and promotes a plain-text question to `clarification.question`, so the static “Aku nangkep…” line is no longer shown. Verified again against the live Gemini API with the reported message; 327 tests OK.
- Second post-deploy fix: Gemini did not propose times because the prompt required an explicit hour. The prompt now requires suggestions when the activity and day are known, and `activity.create` preview shows `(saran: ...)`. Gemini function args also contain protobuf `MapComposite` values, so they are converted to plain dicts before validation. Verified against the live API: two `activity.create` calls with suggested `06:00`/`19:00` times now survive as a proposal draft; 330 tests OK.
- Third post-deploy fix: edits by title with Indonesian filler words (“Aku mau rubah jogging jadi jam 4 sore”) were treated as “which agenda?” because `rubah`/`merubah` and `aku/mau` were not stripped, and title matching only used the cleaned core. Direct title matching was added and a title used only to identify the target is no longer rewritten. “Boleh tuh” / “Buatkan jadwalnya” now reuse the active draft instead of asking again.
- Conflict-aware suggestions: for a new schedule request with a relative day, the service now reads that day's saved activities into `context.day_activities`; Gemini is instructed not to suggest colliding times. Live probe with saved 07:00 and 12:00 agendas produced suggestions at 09:00 and 14:00. Final verification: 334 tests OK, compileall exit 0.
- Availability confirmation: when a suggestion is based on a model-chosen time, Ginchiee now first shows the saved agenda for that day and asks about unrecorded commitments (class, meeting, appointment). “Tidak ada” produces the proposal; a mentioned commitment with a time shifts a colliding suggested slot forward and notes why. Explicit user times are still marked `user`, not `suggested`. Final verification: 335 tests OK, compileall exit 0.
- Fourth post-deploy fix: “Besok aku ada kegiatan jogging sama belajar nih” produced valid Gemini function calls, but `normalize_decision` dropped them as unrequested because the message has no explicit imperative and contains `nih`. A known activity title plus a date/time word and full date/time args now count as a schedule request, while bare mentions like “aku pengen jogging” are still rejected. Declared `suggested` source can no longer override a user-spoken “besok”. Verified with the live Gemini API: two `activity.create` calls now become a proposal. Final verification: 338 tests OK, compileall exit 0.
- Fifth fix: a class stated as “jam 14.30 sampai 15.00” is now captured as a full interval, not just 14:30, and suggested times inside that interval are shifted past its end. A time-of-day word alone (“sore”) now parses to 16:00 and no longer rewrites the agenda title; “Jadwal jogging sore deh” keeps title `Jogging` and sets 16:00. When a field is named but its value is unclear (“ubah jam jogging jadi setelah kelas”), Ginchiee asks only for the time and remembers the target ref, so the next answer applies to that agenda. Final verification: 341 tests OK, compileall exit 0.
