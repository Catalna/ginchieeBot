# Context-Aware Planning Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let Ginchiee draft and revise grounded multi-day meal/activity plans, resolve dates deterministically from tomorrow, and save only the explicitly confirmed latest draft.

**Architecture:** Extend the existing `PLAN_WEEK` flow rather than replace the bot. Keep date resolution, validation, revision tokens, and execution safety deterministic; use the router/model for intent understanding and plan wording. Persist only through current services after explicit confirmation.

**Tech Stack:** Python 3.10, Gemini JSON mode, python-telegram-bot, unittest, existing async services.

---

## File Structure

- Modify `services/date_range.py` — duration detection, start date resolution, inclusive date expansion, and date labels.
- Modify `services/intent_service.py` — grounded plan prompt and normalized proposal metadata.
- Create `services/planning_service.py` — deterministic plan validation, assumptions, and date-range invariants.
- Modify `services/ai_service.py` — structured draft revision from user corrections, keeping schemas bounded.
- Modify `bot/handlers/plan_handler.py` — preview assumptions/date range, fill proposed low-risk details, versioned confirmation, safe execution reporting.
- Modify `bot/handlers/message_handler.py` — route ambiguous ranges to clarification and active-plan follow-ups as edits without swallowing unrelated user messages.
- Modify `tests/test_date_range.py`, `tests/test_intent_router.py`, `tests/test_plan_handler.py`, and `tests/test_plan_integration.py`; create `tests/test_planning_service.py`.

## Tasks

### Task 1: Deterministic relative-duration and date semantics

**Files:**
- Modify: `services/date_range.py`
- Modify: `bot/handlers/message_handler.py`
- Test: `tests/test_date_range.py`, `tests/test_plan_integration.py`

- [x] **Step 1: Add duration and tomorrow-inclusive date tests**

Add these cases to `DetectRepeatTests` and `ExpandTests`:

```python
def test_three_day_phrase_without_ke_still_starts_tomorrow(self):
    self.assertEqual(
        detect_repeat("buat rencana 3 hari kedepan"),
        {"days": 3, "start_text": "besok"},
    )

def test_seminggu_ke_depan_starts_tomorrow(self):
    self.assertEqual(
        detect_repeat("seminggu ke depan"),
        {"days": 7, "start_text": "besok"},
    )

def test_bare_minggu_depan_is_marked_ambiguous(self):
    result = detect_repeat("buat jadwal minggu depan")
    self.assertEqual(result["ambiguity"], "calendar_week_or_next_seven_days")

def test_three_day_expansion_is_inclusive_from_tomorrow(self):
    self.assertEqual(
        expand_dates("2026-12-10", 3),
        ["2026-12-10", "2026-12-11", "2026-12-12"],
    )
```

Use `2026-12-09` as the supplied local “today” in the caller-level test, so the first included date is `2026-12-10`.

- [x] **Step 2: Run focused date tests and confirm the new cases fail**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_date_range -v`
Expected: the “kedepan” and ambiguity tests fail against the current detector; existing tests remain green.

- [x] **Step 3: Implement bounded duration detection**

Update `_DAYS_PATTERN` to accept optional whitespace in “ke depan” (`\s*`) while keeping the existing 2–30 day clamp. Detect exact bare “minggu depan” separately from “seminggu ke depan”; return `{"days": 7, "start_text": "besok", "ambiguity": "calendar_week_or_next_seven_days"}` only for the ambiguous phrase. Keep `detect_repeat()` output unchanged for unambiguous phrases.

- [x] **Step 4: Keep date expansion inclusive and verify**

Do not alter `expand_dates()` semantics; add the caller-level assertion that a repeat resolved from `today=date(2026, 12, 9)` with default start `besok` expands to `2026-12-10` through `2026-12-12`. When `detect_repeat()` returns the ambiguity marker, `message_handler.py` must ask whether the user means the next calendar week or seven consecutive days and must not stage a plan until clarified. Test that neither interpretation is silently executed. Run: `.\.venv\Scripts\python.exe -m unittest tests.test_date_range tests.test_plan_integration -v`
Expected: all date tests pass.

- [x] **Step 5: Commit the date behavior**

Run: `git add services/date_range.py bot/handlers/message_handler.py tests/test_date_range.py tests/test_plan_integration.py; git commit -m "feat: resolve planning durations from tomorrow"`

### Task 2: Grounded structured planning intent

**Files:**
- Modify: `services/intent_service.py`
- Test: `tests/test_intent_router.py`

- [x] **Step 1: Add planner prompt and metadata regression tests**

Add tests asserting `build_route_prompt()` for a multi-day request includes instructions to prioritize the current request, use supplied preferences only when relevant, mark generated defaults as proposals, and never claim an unknown habit as user history. Add `parse_intent()` tests proving PLAN_WEEK preserves `"proposed_fields": ["time"]`, removes unsupported proposal names, and records whether the user asked to create persisted schedules/reminders (`save_schedule: true|false`). A written-plan request must normalize to `save_schedule=False`; a request to “masukkan jadwal dan ingatkan” must normalize to `True`.

- [x] **Step 2: Run the intent tests and confirm they fail**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_intent_router -v`
Expected: new prompt/metadata assertions fail; existing action routing tests pass.

- [x] **Step 3: Extend only the PLAN_WEEK prompt and item normalizer**

In the PLAN_WEEK prompt, instruct the model to:
1. Use request details first and supplied profile/preferences/history only when relevant.
2. Offer sensible defaults for non-critical missing times/plan details when they help produce a useful draft.
3. Include `"proposed_fields": ["time"]` for every model-proposed field; use an empty list for user-specified values.
4. Never claim an inferred preference or habit is known.
5. Keep dates in the requested range and leave dates blank for repeated activities where application code expands the range.
6. Set `save_schedule` to true only when the user explicitly requests schedule/reminder creation; otherwise prepare a written plan only.

In `_normalise_items()`, preserve only allowed proposal names (`date`, `time`, `notes`) from a list-valued `proposed_fields`, and default to `[]`. Do not modify food, deletion, preference, or other router action rules.

- [x] **Step 4: Run focused intent tests and commit**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_intent_router -v`
Expected: all router tests pass.
Commit: `git add services/intent_service.py tests/test_intent_router.py; git commit -m "feat: ground multi-day planning intent"`

### Task 3: Plan validation and preview with proposed defaults

**Files:**
- Create: `services/planning_service.py`
- Modify: `bot/handlers/plan_handler.py`
- Modify: `services/intent_service.py`
- Test: `tests/test_planning_service.py`, `tests/test_plan_handler.py`

- [x] **Step 1: Add pure validation tests**

Create `tests/test_planning_service.py` with tests for `validate_plan_items(items, dates)`:

```python
def test_validates_item_time_and_range(self):
    items = [{
        "title": "jogging", "kind": "activity", "date": "2026-12-10",
        "time": "07:00", "notes": "", "proposed_fields": ["time"],
    }]
    cleaned, errors = validate_plan_items(items, ["2026-12-10", "2026-12-11"])
    self.assertEqual(errors, [])
    self.assertEqual(cleaned[0]["proposed_fields"], ["time"])

def test_rejects_date_outside_requested_range(self):
    items = [{"title": "jogging", "kind": "activity", "date": "2026-12-12", "time": "07:00"}]
    _, errors = validate_plan_items(items, ["2026-12-10", "2026-12-11"])
    self.assertIn("date_out_of_range", errors)

def test_rejects_invalid_time_and_unknown_proposal_field(self):
    items = [{
        "title": "jogging", "kind": "activity", "date": "2026-12-10",
        "time": "25:90", "proposed_fields": ["time", "user_history"],
    }]
    cleaned, errors = validate_plan_items(items, ["2026-12-10"])
    self.assertIn("invalid_time", errors)
    self.assertNotIn("user_history", cleaned[0]["proposed_fields"])
```

Add preview assertions that a repeated plan shows the absolute first/last dates and each proposed field is visibly labeled “usulan”, not described as a known user preference.

- [x] **Step 2: Run planning/preview tests and confirm the new tests fail**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_planning_service tests.test_plan_handler -v`
Expected: import fails because `services.planning_service` and proposal labels do not exist yet.

- [x] **Step 3: Implement deterministic plan validation**

Create `services/planning_service.py` with:

```python
from datetime import date
import re

ALLOWED_KINDS = {"meal", "activity", "note"}
ALLOWED_PROPOSED_FIELDS = {"date", "time", "notes"}

def validate_plan_items(items: list[dict], dates: list[str]) -> tuple[list[dict], list[str]]:
    """Return normalized plan items and stable error codes; never infer facts."""
```

Normalize kind/title/proposed_fields; validate ISO dates, 24-hour `HH:MM`, and dates against `dates` when a bounded range is supplied. Return `invalid_item`, `invalid_date`, `invalid_time`, or `date_out_of_range` codes. Preserve the original plan item data only for allowed fields and never treat `proposed_fields` as user profile facts.

- [x] **Step 4: Add source-aware preview rendering**

In `plan_handler.py`, render each item’s proposal markers from `proposed_fields` (for example, `jam 07:00 (usulan Ginchiee)`). For repeated plans, always show the inclusive absolute date range generated by `expand_dates()`. Keep existing item titles, dates, times, and explicit confirmation button. Call `validate_plan_items()` before showing a preview; on errors, ask a focused clarification instead of presenting an invalid plan.

Add `save_schedule` to the staged plan state. For written-only requests, show the completed plan without a persistence button and do not run schedule/activity services; for requests to create schedule/reminder entries, show the explicit confirmation button and exact persisted actions.

- [x] **Step 5: Run focused planning and handler tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_planning_service tests.test_plan_handler tests.test_plan_integration -v`
Expected: all tests pass; existing confirmation and plan rendering behavior remains intact.

- [x] **Step 6: Commit validated previews**

Run: `git add services/planning_service.py bot/handlers/plan_handler.py services/intent_service.py tests/test_planning_service.py tests/test_plan_handler.py; git commit -m "feat: validate and explain proposed plan details"`

### Task 4: Natural-language draft revisions and latest-version approval

**Files:**
- Modify: `services/ai_service.py`
- Modify: `bot/handlers/message_handler.py`
- Modify: `bot/handlers/plan_handler.py`
- Test: `tests/test_plan_integration.py`, `tests/test_plan_handler.py`

- [x] **Step 1: Add revision-state regression tests**

Test that an active plan accepts a natural-language edit (“ubah jogging ke sore”), updates only the intended item, generates a new confirmation token, and no longer accepts the old callback token. Test that an ambiguous correction asks which item/field, and that an unrelated food-log message escapes to the normal router rather than being consumed as a plan slot answer.

- [x] **Step 2: Run focused tests and confirm failures**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_plan_integration tests.test_plan_handler -v`
Expected: correction and stale-token cases fail against the current slot-only plan handler.

- [x] **Step 3: Add a bounded JSON plan-revision operation**

Add `AIService.revise_plan(message, plan, context) -> dict` using the existing JSON model. The prompt must return exactly `{"status":"updated|ambiguous|unrelated","items":[...],"question":""}`; include the current structured draft and relevant supplied context; instruct the model to change only details requested by the user, preserve unrelated items, never invent user history, and label any newly proposed field in `proposed_fields`. Validate the response with `validate_plan_items()` before returning it. Do not change the food/image extraction schemas or generation config.

- [x] **Step 4: Route active-plan follow-ups through revision**

In `message_handler.py`, revise the active `KEY_PLAN` follow-up path so the AI revision operation runs before slot filling when a complete plan preview already exists. Apply `updated` results to the draft, increment `revision`, rotate `token`, rerender and resend the preview; answer `ambiguous` with the supplied focused question; let `unrelated` continue through ordinary intent routing. Keep existing slot-filling behavior while required user-provided details are still missing.

- [x] **Step 5: Bind approval to latest revision**

Store `revision` with the active plan and confirmation token. Encode both in callback data as `plan:{token}:{revision}:yes|no`; parse the four fields in `handle_plan_callback()` and compare both to the current plan before any action. Reject old three-field callbacks, stale revisions, and consumed tokens without executing. Ensure an edit always creates a fresh token and does not call any persistence service.

- [x] **Step 6: Run revision integration tests and commit**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_plan_integration tests.test_plan_handler -v`
Expected: edits update previews, stale approvals do not persist, ambiguous edits ask, and unrelated messages still route normally.
Commit: `git add services/ai_service.py bot/handlers/message_handler.py bot/handlers/plan_handler.py tests/test_plan_integration.py tests/test_plan_handler.py; git commit -m "feat: revise active plans before confirmation"`

### Task 5: Confirmed execution and regression verification

**Files:**
- Modify: `bot/handlers/plan_handler.py`
- Test: `tests/test_plan_handler.py`, `tests/test_plan_integration.py`

- [x] **Step 1: Add execution boundary tests**

Add tests proving: written-only plans never call `set_meal_schedule` or `add_activity`; a schedule-request plan does not call them before callback confirmation; the latest valid callback calls only the expected service(s); invalid/out-of-range plan items and stale/duplicate callback tokens call no persistence service.

- [x] **Step 2: Run focused tests and verify the new cases fail**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_plan_handler tests.test_plan_integration -v`
Expected: the written-only and latest-version execution tests fail before the execution boundary is implemented.

- [x] **Step 3: Revalidate and execute only the confirmed plan**

In `handle_plan_callback()`, before the first service call, re-run `validate_plan_items()` with the plan’s resolved dates and verify `save_schedule is True`. Use the existing `set_meal_schedule()` and `add_activity()` functions only for validated items included in the active plan. For written-only drafts, never expose a save callback. Keep cancellation side-effect free.

- [x] **Step 4: Keep written-only plans side-effect free**

When `save_schedule` is false, return the written plan without a persistence callback or service calls. Keep the short-lived draft available for natural-language corrections, then expire it using the existing plan TTL; no correction should create or imply a save request.

- [x] **Step 5: Report actual partial success**

Wrap each confirmed item write so a failure is recorded with that item; continue only where safe. Return a truthful summary listing successful and failed items separately. Do not show “saved” for a failed item. Consume the callback token before execution so repeated callbacks cannot duplicate schedule/activity entries.

- [x] **Step 6: Run focused and full regression suites**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_date_range tests.test_intent_router tests.test_planning_service tests.test_plan_handler tests.test_plan_integration -v`
Then run: `.\.venv\Scripts\python.exe -m unittest discover -s tests`
Expected: focused tests and the full suite report `OK`.

- [ ] **Step 7: Compile, import, review, and commit**

Run: `.\.venv\Scripts\python.exe -m py_compile main.py services/date_range.py services/intent_service.py services/planning_service.py services/ai_service.py bot/handlers/message_handler.py bot/handlers/plan_handler.py`
Run: `.\.venv\Scripts\python.exe -c "import main; print('main import OK')"`
Run: `git diff --check`
Expected: no compile/diff errors and `main import OK`. Confirm ordinary one-item food/activity behavior is unchanged and JSON extraction schemas are unchanged.
Commit remaining work with a descriptive `feat:` or `test:` message. Do not push or deploy without a separate request.
