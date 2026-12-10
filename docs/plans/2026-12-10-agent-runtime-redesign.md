# Agent Runtime Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Route every free-text user turn through one agent runtime with safe clarification, proposal, confirmation, and data-backed reporting across existing domains.

**Architecture:** Keep Telegram commands and non-text handlers intact, but make `AgentService` the sole owner of ordinary text turns. Store conversation and proposal state per user, normalize time and tool arguments before proposal creation, and share one confirmation service between affirmative text and callback buttons. Domain writes continue through existing services; unsupported mutations must clarify rather than claim success.

**Tech Stack:** Python 3.10, python-telegram-bot, Gemini function calling/JSON fallback, existing async domain services, unittest.

---

## File map

- Modify `services/agent/service.py`, `decision.py`, `confirmation.py`, `tools.py`, `validators.py`: snapshots, normalized decisions, validated actions, and shared confirm/execute lifecycle.
- Add `services/agent/state.py`: one per-user phase/proposal/draft state with a migration path from the old ledger key.
- Add `services/agent/time_parser.py`: deterministic Indonesian time parsing and normalization.
- Modify `bot/handlers/message_handler.py`: route all free text to agent; remove legacy draft/router execution from this handler; callbacks use the same state lifecycle.
- Modify `services/ai_service.py`: align function/JSON output instructions with the runtime contract and avoid data-backed report hallucinations.
- Add focused regression tests under `tests/test_agent_*.py`; update legacy wiring assumptions where needed.
- Keep `docs/specs/2026-12-10-agent-runtime-redesign.md` as the acceptance contract.

## Task 1: Establish baseline and test contracts

- [x] Run `python -m unittest discover -s tests`; baseline was 201 tests, all passing.
- [x] Add regression coverage for preview claim handling, affirmative/cancel behavior, stale tokens, and legacy-router exclusion.
- [x] Confirm new regressions failed before their fixes and pass after implementation.
- [x] Included these tests in the runtime implementation commit.

## Task 2: Centralize time parsing and reject fabricated schedule fields

- [x] Add tests for numeric/spoken Indonesian times, invalid times, and ambiguous expressions.
- [x] Implement `services/agent/time_parser.py` with explicit status results.
- [x] Validate required activity/meal schedule fields; reject prose-like or model-invented activity titles and unknown record targets.
- [x] Remove the arbitrary title/time safety net; actionable text without a valid tool call is clarified.
- [x] Focused parser/decision/tool tests pass.

## Task 3: Implement per-user conversation state and confirmation semantics

- [x] Add tests for state migration, phase, expiry, revision replacement, affirmative/negative vocabulary, and stale/wrong-user tokens.
- [x] Store one state object at `ginchiee_agent_state` with a 10-minute proposal/clarification expiry and one-day plan-draft expiry.
- [x] Button and text confirmations use the same token/revision/user/TTL ledger; entries are consumed before writes.
- [x] A bare affirmative in `IDLE` reaches the model; stale cancellation cannot remove the latest proposal.
- [x] Focused state/confirmation tests pass.

## Task 4: Complete validated tool execution for supported domains

- [x] Implement existing-service adapters for food log/correction/deletion, activity create/update/delete/complete, meal schedules, preference set/delete, nutrition-target workflows, and plan create/revise state.
- [x] Resolve record IDs from the user's bounded snapshot and clarify when targets are absent or ambiguous.
- [x] Require explicit confirmation for all mutating tools and report missing records/write failures rather than claiming success.
- [x] Report partial schedule-creation failures; backing domain services do not provide a cross-action transaction.
- [x] Focused executor/state tests pass.

## Task 5: Make the agent the only free-text owner

- [x] Add wiring tests for chat, text confirmation, callback confirmation, and disabled-agent behavior.
- [x] Route ordinary text through the agent after user/allow-list checks; agent failures now return a safe error instead of falling through to legacy writes.
- [x] Legacy draft/router code is unreachable from the text handler; slash commands and non-text handlers remain unchanged.
- [x] Callback confirmation uses the shared per-user state and ledger.
- [x] Message, command, photo, and legacy regression suites pass.

## Task 6: Align model contract and data-backed reporting

- [x] Test proposal preview isolation, success-claim variants, normalized times, and stored agenda reporting.
- [x] Update Gemini instructions and normalize both native function and JSON outputs with the user message/snapshot.
- [x] Render agenda reports from persisted activity datetimes using the existing formatter.
- [x] Verify one LLM call per turn in service tests.
- [x] Focused AI/reporting tests pass.

## Task 7: Full verification and acceptance review

- [x] Run the complete unittest suite after final review: 226 tests passed.
- [x] Run `py_compile` on changed Python modules, `import main`, and `git diff --check`.
- [x] Review the spec success criteria; unsupported mutations fail safely and multi-row writes are reported honestly rather than claimed atomic.
- [x] Confirm changes are limited to agent runtime, its tests, and the implementation plan; do not push or deploy unless explicitly requested.

## Constraints and known design boundaries

- Existing service inventory is the source of truth. If a requested mutation has no safe service/ownership semantics, ask for clarification or report unsupported; never fake completion.
- Sequential multi-action execution can partially fail. Report each outcome; no blanket success and no claim of database atomicity.
- “No bugs at all” cannot be guaranteed; completion claims must be limited to executed verification evidence.
