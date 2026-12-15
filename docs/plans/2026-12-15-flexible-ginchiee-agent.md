# Flexible Ginchiee Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement the approved design in `docs/specs/2026-12-14-flexible-ginchiee-agent-design.md` so Ginchiee classifies meaning generically via Gemini + context, edits any stored activity by name, resolves Indonesian dates with rollover, logs food immediately with estimates and undo, and renders the 3-part agenda bubble.

**Architecture:** Keep the bounded-agent pipeline (one snapshot, one agent LLM call). Add three small deterministic modules (`date_parser`, `resolver`, `agenda_report`) around it; move food logging to an immediate-execution path with Gemini estimation and DB cross-check; keep confirmation for every other mutation.

**Tech Stack:** Python 3.11, python-telegram-bot, `google.generativeai` (function calling + JSON mode), asyncpg, APScheduler, `unittest` (`.venv\Scripts\python.exe -m unittest discover -s tests`).

---

## File Structure

| File | Responsibility |
|---|---|
| `services/agent/date_parser.py` (new) | Indonesian date expressions + past-time rollover |
| `services/agent/resolver.py` (new) | Activity target by name/vague reference → owned ID |
| `services/agent/agenda_report.py` (new) | Agenda-list detection, line rendering, 3-part bubble |
| `services/agent/decision.py` | Meaning-first classification guardrails (Gemini label + generic heuristics) |
| `services/agent/tools.py` | Tool schemas: `executes_immediate`, makro fields, `date_hint` |
| `services/agent/validators.py` | Validate new fields |
| `services/agent/confirmation.py` | `ai_service` plumbing, food detail result, cross-check |
| `services/agent/service.py` | Orchestrate resolver/date/immediate/bubble |
| `services/ai_service.py` | New agent prompt + `generate_agenda_framing` |
| `services/nutrition_service.py` | `log_food_with_estimates`, `get_food_logs_by_ids` |
| `nutrition/parser.py` | Generic portion/estimate prompt + `estimate_confidence` |
| `nutrition/food_database.py` | Fallback-only entries |
| `bot/handlers/message_handler.py` | Food keyboard + `fooddel:`/`foodcorrect:` callbacks |
| `main.py` | Register new callbacks |
| `tests/test_agent_*.py` | 7 new test files |

---

### Task 1: `date_parser.py`

- [x] **Step 1: Create module skeleton**

Create `services/agent/date_parser.py` with `DateParse` dataclass, `DAY_NAMES_ID`, `MONTHS_ID`, and signatures: `resolve_date_expression(text, today, now)`, `resolve_activity_datetime(text, time_value, today, now)`, `format_id_date(d)`, `time_has_passed(time_value, now)`.

- [x] **Step 2: Implement parsing & rollover**

Implement: explicit `DD MMM YYYY`/`DD-MM`/`DD/MM`; `hari ini|sekarang`; `besok`; `lusa`; `minggu depan` → `ambiguous`; weekday via `(weekday - today.weekday()) % 7`, `delta==0` + past time → `+7`; no date → today, past time → tomorrow with `source="assumption"`.

- [x] **Step 3: Test**

`tests/test_agent_date_parser.py`: besok, lusa, weekday future, weekday same-day past → +7, bare past time → tomorrow assumption, explicit date, `minggu depan` ambiguous.

- [x] **Step 4: Run & commit**

`pytest tests/test_agent_date_parser.py -v`; `git add services/agent/date_parser.py tests/test_agent_date_parser.py && git commit -m "feat(agent): deterministic Indonesian date parser with rollover"`.

---

### Task 2: `resolver.py`

- [x] **Step 1: Create module** with `async resolve_activity_targets(user_id, actions, deps, snapshot) -> tuple[list, dict|None]`.

- [x] **Step 2: Implement** vague-reference step (keyword "yang tadi|itu|jadwalnya"), numeric ID verification, name lookup via `find_activity_by_reference` over `deps["activities_all"](user_id)`, 1/0/many match handling, `display_target`/`resolved_by`.

- [x] **Step 3: Test** `tests/test_agent_resolver.py`: name 1 match, 2 matches → clarification, 0 → offer create, numeric ID still works, vague "yang tadi" resolves from conversation.

- [x] **Step 4: Run & commit.**

---

### Task 3: `agenda_report.py` + `generate_agenda_framing`

- [x] **Step 1: Create module** with `is_agenda_list_question`, `collect_agenda_items`, `render_agenda_lines`, `build_agenda_bubble`.

- [x] **Step 2: Implement** detection (question markers vs edit verbs), day filtering, grouping/rendering with Indonesian day/month names, `✅` for done, cap 20 items, empty state, bubble composition with deterministic fallback.

- [x] **Step 3: Add `AIService.generate_agenda_framing(question, preview, count)`** using `generate_json(prompt, retry=False)`, `build_persona_guard_prompt()`, returns `{"opening","closing"}` or `None`.

- [x] **Step 4: Test** `tests/test_agent_agenda_bubble.py`: question vs "ubah jadwal", grouped lines, done marker, empty, bubble parts, Gemini failure fallback.

- [x] **Step 5: Run & commit.**

---

### Task 4: Meaning-first classification in `decision.py`

- [x] **Step 1: Add constants** `EXPLICIT_REQUEST_RE`, seed `CONVERSATIONAL_MARKERS`, `NARRATIVE_RE`, `TIME_NEAR_WINDOW`.

- [x] **Step 2: Add step 0** in `normalize_decision`: read `intent_kind`/`understanding`/`reason` from payload; drop `activity.create` for chit_chat/question/correction; assign `has_request`; reject title echoing assistant messages in `context.conversation` (similarity >0.82); reject narrative structure; keep existing title/target safety nets; narrow keyword fallback.

- [x] **Step 3: Test** `tests/test_agent_schedule_classification.py`: "Serius belum ada agenda?" no create; "eh ampun…" no create; "aku pengen jogging" offer; "buatin jadwal X jam 6" create; echoed assistant line rejected; times not swapped.

- [x] **Step 4: Run & commit.**

---

### Task 5: Tool schemas & validators

- [x] **Step 1:** In `tools.py`, set `food.log`: `requires_confirmation=False`, `executes_immediate=True`, item schema gains `calories/protein_g/carbs_g/fat_g`. Add `date_hint` to `activity.update/delete/ask_done`.

- [x] **Step 2:** In `validators.py`, validate `date_hint`, optional macros ≥0, generic gram fallback via `UNIT_TO_GRAM`.

- [x] **Step 3: Test** `tests/test_agent_tools.py` additions: schema flags, `date_hint` invalid rejected, macro negative rejected.

- [x] **Step 4: Run & commit.**

---

### Task 6: Nutrition estimation & cross-check

- [x] **Step 1:** `nutrition/parser.py`: extend prompt generically (no fixed food names), add `estimate_confidence` field to `ParsedFoodItem` with default `"medium"`.

- [x] **Step 2:** `nutrition/food_database.py`: add fallback entries for pizza/bakpia/nasi goreng shainghai + aliases, marked "estimasi".

- [x] **Step 3:** `services/nutrition_service.py`: add `get_food_logs_by_ids()` and `log_food_with_estimates()` (estimate ALL items when Gemini available, infer meal, write, verify IDs).

- [x] **Step 4: Test** `tests/test_agent_food_direct.py` part A: estimator called for arbitrary names, fallback works, cross-check failure raises.

- [x] **Step 5: Run & commit.**

---

### Task 7: Immediate execution & orchestration

- [x] **Step 1:** `confirmation.py`: `execute_action(user_id, tool, args, ai_service=None)`; food.log uses `log_food_with_estimates` and returns dict with detail/ids; activity create/update cross-check via `get_activity_by_id`; `execute/execute_latest` forward `ai_service`.

- [x] **Step 2:** `service.py`: add deps `activities_all`, `food_by_ids`; call resolver, date parser, immediate actions, agenda bubble; compose food reply; keep confirmation for remaining actions.

- [x] **Step 3: Test** `tests/test_agent_food_direct.py` part B + `tests/test_agent_wiring_extension.py`: no ledger entry for food.log, detail in reply, keyboard ids, failed execution reported, prompt has new rules.

- [x] **Step 4: Run & commit.**

---

### Task 8: Telegram keyboard & callbacks

- [x] **Step 1:** `message_handler.py`: render `food_action_keyboard`; add `handle_food_delete` and `handle_food_correct`; handle pending correction text in `handle_message`.

- [x] **Step 2:** `main.py`: register `^fooddel:` and `^foodcorrect:` callbacks.

- [x] **Step 3: Test** `tests/test_agent_food_direct.py` part C: keyboard rendered; delete callback removes log; correction replaces log.

- [x] **Step 4: Run & commit.**

---

### Task 9: Generalization tests & full verification

- [x] **Step 1:** `tests/test_agent_generalization.py`: names outside spec examples for classification, calorie estimation, resolver; assistant echo rejected; no hardcoded branches.

- [x] **Step 2:** Run `python -m unittest discover -s tests` (full suite) and `python -m compileall -q bot config database nutrition services main.py app.py`.

- [x] **Step 3:** Fix any regressions; re-run until green. Commit.

---

## Self-Review (before execution)

- Spec §1–§13 mapped to Tasks 1–9: yes (T1→4, T2→4/7, T3→1/7, T4→4/7, T5→6/7/8, T6→3/7, T7→9, T8→2/3/4/9).
- No placeholders: each task names files, functions, and tests.
- Type consistency: `DateParse.status/value/label/source`, `resolve_activity_targets(...) -> tuple[list, dict|None]`, `build_agenda_bubble(...) -> tuple[str, bool]`, food result `{detail, items, ids}` used consistently in Tasks 1,2,3,6,7,8.
---

## Execution Record

Status: **completed** on 2026-12-15.

- All 9 tasks implemented and committed (`5fa6073` … `6de81f5`).
- Final verification: `python -m unittest discover -s tests` → **304 tests, OK**
  (baseline was 227), `python -m compileall -q bot config database nutrition services main.py app.py` → exit 0.
- Consistency pass afterwards: `unit` is now part of the `food.log`/`food.correct`
  schema, the validator turns a known unit into grams, and the spoken portion is
  persisted by migration `0007_food_log_unit.sql` and shown in replies; `date_hint`
  is no longer resolved with the server clock (the resolver uses the user's day);
  the agenda report lives in one module (`agenda_report.py`) instead of two
  formats and lists all upcoming rows, not just the five in the LLM snapshot; a
  verified immediate food write is no longer rewritten by the "belum menyimpan"
  guard; low-confidence/uncovered estimates point to the koreksi button; a
  correction without replacement items asks instead of failing silently; unused
  imports, an unbound `datetime` in the default deps and dead helpers were
  removed.
- End-to-end simulation of the six reported scenarios (question vs agenda,
  conversational sentence, multi-schedule creation, edit by name, calorie
  logging with undo/correct, 3-part agenda bubble) passes with mocked LLM/DB.
- Extra bugs found and fixed during the simulation: name targets were dropped
  before the resolver ran, and editing only the time moved the stored date.
