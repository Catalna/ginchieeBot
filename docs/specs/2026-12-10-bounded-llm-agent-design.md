# Bounded LLM Agent — Design Spec

## Goal

Turn Ginchiee from a keyword/intent router into a bounded AI agent: the language model understands the user, chooses from an explicit set of capabilities, and proposes structured actions; the application decides what may be read, validated, confirmed, and executed. The user experience should feel like an assistant that can notice actionable intent inside ordinary conversation, but no data changes without explicit confirmation of the latest proposal.

This is a full migration of the current free-message flow to an agent decision layer, built on top of the existing services. It is not a rewrite of the domain logic, nutrition math, or database layer.

## Current State and Problems

- Free text currently goes through `services/intent_service.py`: one LLM call for routing, then often a second LLM call for `CHAT` via `_handle_chat()` (`bot/handlers/message_handler.py:581`).
- Read work is repeated: `handle_message()` loads profile/activities/food/preferences/user, then `_handle_chat()` loads eight more context sources for chat.
- Multi-day planning exists but has observable gaps found in manual screenshots:
  - A follow-up range change ("seminggu ke depan") is handled as an item edit and does not update the already-open draft's date range.
  - "Buatkan saya agenda besok" can fall through to `CHAT` because the router prompt and local fallback do not explicitly catch that phrasing.
  - A fixed echo says "rencana mingguan" even when no week range was requested.
  - Direct time questions are answered by a conversational model call that may guess instead of stating the grounded local time.
- Confirmation tokens are duplicated across flows (`message_handler.py` generic confirm, `plan_handler.py` versioned plan confirm). `CONFIRM_TTL_MINUTES` is declared but not enforced for generic confirmations.
- Existing safety patterns are valuable and must be preserved: allow-list gate, opaque one-shot tokens, consume-before-write, plan revision binding, TTLs on drafts/plans, deterministic date/time handling, and validation before persistence.

## Architecture

```text
Telegram Update
   -> allow-list gate (unchanged)
   -> AgentService.turn()
       1. assemble ONE bounded snapshot (parallel DB reads)
       2. ONE Gemini call with native function declarations + persona system instruction
          -> text answer and/or structured function call(s)
       3. application validates tool names/arguments against ToolRegistry
       4. policy layer: confirmation_required?
          -> yes: build preview + ledger entry, return confirmation prompt
          -> no: execute read or low-risk tool with snapshot
   -> reply to user
   -> confirmation callback -> ConfirmationLedger latest-version check -> execute -> truthful report
```

The LLM never touches the database or a service directly. It emits tool calls; the application executes them.

## Key Decisions

- **Native function calling first.** `google-generativeai` 0.8.3 in this project exposes `GenerativeModel(tools=...)`, `types.FunctionDeclaration`, `types.Tool`, and `types.FunctionLibrary`. The configured model is `gemini-flash-lite-latest`. Use native function calling as the primary decision transport because it avoids long tool-schema text in the prompt and reduces parsing overhead.
- **JSON fallback.** Keep a JSON-mode path with the same decision schema for models that fail to call functions. `AIService.generate_json()` already provides parsing/retry patterns to reuse.
- **One LLM call per turn.** Response text, intent understanding, and tool calls all come from the same model response. No second "chat" call to polish wording. No planner-specific extra call for normal chat.
- **One bounded snapshot per turn.** Collect user, timezone/local time, preferences, recent activities, recent food, nutrition summary, and a short conversation slice once, in parallel. Tools reuse that snapshot instead of re-reading. Snapshot limits: 5 activities, 5 food logs, 3 conversation turns, preferences only relevant keys.
- **Language model decides meaning; application decides facts.** Date arithmetic, time resolution, validation, permissions, confirmation state, and idempotency stay deterministic in code. The model may propose values but must label assumptions.
- **Multi-action proposals allowed.** One turn can propose several tool calls (e.g. log food + create activity). Each appears in the preview; confirming the latest token confirms the whole batch atomically from the user's perspective.
- **All writes require confirmation.** The user approved "all actions with confirmation". Read tools do not. Low-risk conversational memory writes happen only after the reply, not as an offered action.

## Agent Decision Contract

Internal normalized decision (after function-call or JSON fallback parsing):

```json
{
  "understanding": "short paraphrase of what the user meant",
  "response": "Ginchiee-style reply in casual Indonesian",
  "actions": [
    {
      "tool": "activity.create",
      "args": {"title": "meeting", "date": "2026-12-11", "time": "10:00"},
      "source": "user_request",
      "reason": "diminta langsung"
    }
  ],
  "clarification": {
    "question": "Maksudmu ...?",
    "options": ["7 hari mulai besok", "pekan kalender"]
  },
  "kind": "answer | proposal | clarification",
  "confidence": 0.9
}
```

Rules:

- `actions` may only contain tool names registered in the ToolRegistry. Unknown tools are dropped and logged.
- `source` must be `user_request`, `stored_context`, or `assumption`. `assumption` values must be surfaced in the preview as "usulan Ginchiee".
- `kind: proposal` requires at least one confirmable action and produces a preview + ledger entry.
- `kind: clarification` asks one focused question and produces no side effects.
- `kind: answer` is a direct reply with no confirmable side effects.

## Tool Registry

Read tools (no confirmation):

- `context.who` — user profile,Preferences, timezone label.
- `context.nutrition` — today's consumed/target/history.
- `context.activities` — today/upcoming activities.
- `context.conversation` — last few turns.
- `time.local` — current local date/time from application clock.

Write tools (confirmation required):

- `food.log`, `food.correct`, `food.delete`
- `activity.create`, `activity.update`, `activity.delete`, `activity.ask_done`
- `meal_schedule.set`
- `preference.set`, `preference.delete`
- `target.propose`, `target.approve`, `target.decline`
- `plan.create`, `plan.revise`

Each tool definition contains: name, description, argument schema, required fields, validation function, executor function, `requires_confirmation`, and a preview renderer. The registry is the single source of truth shared by function declarations and the validator.

Out of scope for the first agent turn: image/photo analysis remains on its existing handler; scheduler proactive messages remain unchanged; external integrations remain out of scope.

## Confirmation Ledger

Replace duplicated pending-confirm state with one per-user ledger entry:

```json
{
  "token": "opaque",
  "revision": 3,
  "user_id": 123,
  "actions": [{"tool": "...", "args": {...}, "source": "..."}],
  "preview": "human readable",
  "created_at": 1234567890,
  "expires_at": 1234567890
}
```

- Only one active entry per user; creating a new proposal invalidates the old token/revision.
- Callback data: `agent:{token}:{revision}:yes|no`.
- On confirm: check token, revision, user_id, and TTL; consume before the first write; validate each action again; execute; report success/failure per action.
- "batal"/cancel and `no` are side-effect free.
- Written-only plans remain non-persistent drafts with a TTL; they must never create a confirmation ledger entry.

## Flow Details

### Actionable intent in ordinary conversation

If the user merely mentions something ("aku pengen lari pagi"), the agent may ask whether to make a plan/reminder. It must not create a proposal without a clear request. If the user directly requests an action ("buatkan agenda besok jam 10"), the agent assembles a proposal and asks confirmation before saving.

### Planning ranges

- "N hari ke depan" and "seminggu ke depan": tomorrow is day 1; show absolute inclusive dates.
- "minggu depan" is ambiguous: ask for "7 hari mulai besok" or "pekan kalender".
- A follow-up range change on an active draft updates `plan.repeat` and its derived dates, not just item times.
- Preview always states the concrete range and which values are assumptions.

### Time questions

Direct questions like "Kamu tahu sekarang jam berapa?" are answered from `time.local` in the snapshot. The agent must state the local time/label; it may add short warmth but must not invent a reason for the user's behavior.

## Latency Strategy

- One model response per turn (function call + text together where supported).
- Function declarations passed natively; no long prose schema in the prompt.
- Snapshot loaded once with `asyncio.gather`; small talk avoids deep context gathering beyond the base snapshot.
- Persona/ethics already live in the model's system instruction; do not call a second model for tone.
- Send typing indicator early; persist conversation history after the reply is sent.
- Keep prompt token budget bounded; cap snapshot fields and conversation history.

## Error and Safety Handling

- Invalid/unknown tool call: drop it, log it, and either ask a focused clarification or give a safe answer. Never guess.
- Invalid arguments: validate with the tool schema and application validators before any ledger entry or execution.
- Function calling unavailable: fall back to the existing JSON model path with the normalized decision schema.
- Partial execution: report each successful and failed action separately; never say "saved" for a failed item.
- Preserve ethics/persona constraints: no shaming, diagnosis, prescriptions, invented habits, or false certainty.
- Preserve allow-list gate and existing command handlers.

## Migration Plan

1. Add `services/agent/tools.py`: registry, schemas, validators, executors, preview renderers.
2. Add `services/agent/decision.py`: normalize function-call/JSON output into the decision contract.
3. Add `services/agent/service.py`: snapshot assembler + one-call agent turn + fallback.
4. Add `services/agent/confirmation.py`: ledger, TTL, token/revision binding, batch execution.
5. Extend `AIService` with a function-calling model configured from the same tool registry; keep JSON fallback.
6. Replace `route_message`/`_handle_chat` path in `handle_message()` with `AgentService.turn()`; keep command handlers unchanged.
7. Migrate generic and plan confirmations onto the ledger; keep the four-field plan callback temporarily as a compatibility adapter if needed.
8. Fix planning range mutations so an active draft's repeat range is updated by follow-ups.
9. Remove the fixed "rencana mingguan" echo for non-week requests.
10. Add time.local grounding for direct time questions.

## Testing

- Unit tests for each tool schema/validator and registry lookup.
- Decision normalization tests for native function calls and JSON fallback.
- Agent turn tests proving one LLM call and one snapshot per turn.
- Clarification tests for bare mentions, ambiguous weeks, and invalid arguments.
- Confirmation ledger tests for latest-version-only, TTL, user binding, cancellation, and duplicate callbacks.
- Multi-action tests: one preview, one confirmation, per-action success/failure reporting.
- Planning regression tests for range changes, "agenda besok", time grounding, and existing plan flows.
- Full suite and compile/import verification before claiming completion.

## Success Criteria

- A user can speak naturally and get either a useful answer, a focused clarification, or a clear proposal.
- Every data change requires confirmation of the latest proposal; no stale/old confirmation can execute.
- Common chat uses one LLM call, not two; response latency is no worse than the current implementation.
- Multi-action requests produce one structured preview and truthful per-action results.
- Existing 166-test suite and new agent tests pass.
