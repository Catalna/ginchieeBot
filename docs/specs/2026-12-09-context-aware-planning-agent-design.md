# Context-Aware Planning Agent — Phase 1 Design

## Goal

Help Ginchiee turn a user's natural-language request into a useful, context-aware plan for upcoming meals, exercise, and other supported activities. Ginchiee should take initiative within the requested task, make uncertainty visible, accept natural-language corrections, and never save or execute a proposed plan before the user explicitly confirms its latest version.

This is the first vertical slice toward a more capable personal assistant. It is not a rewrite of the nutrition engine or every existing bot flow.

## Current Context

- Free-form messages are routed through `services/intent_service.py`.
- `PLAN_WEEK` and multi-item planning already exist, with staged plan previews and confirmation in `bot/handlers/plan_handler.py`.
- `bot/handlers/message_handler.py` supports pending drafts, slot filling, and confirmation for selected actions.
- Existing services handle nutrition, activity, reminders, user preferences, and targets.
- Nutrition and activity calculations are considered acceptable for the current phase; this work focuses on planning, grounding, date handling, and the correction-to-confirmation loop.

## User Experience

1. The user asks for a future plan, such as “buat jadwal makan dan jogging 3 hari ke depan”.
2. Ginchiee identifies the requested goal, duration/date range, plan types, constraints, and whether the user wants written suggestions only or also wants schedule/reminder entries prepared.
3. Ginchiee creates a draft using the current request and relevant available context. Reasonable non-critical defaults may be proposed, but are presented as suggestions—not as facts about the user.
4. Ginchiee shows the concrete plan, date range, which parts are proposals/assumptions, and exactly which changes would be saved if confirmed.
5. The user may correct any part in natural language. Ginchiee updates the active draft and shows the revised version. A correction never executes a change.
6. Only explicit confirmation of the current draft version may trigger the validated actions the user requested.
7. Ginchiee reports actual success or partial failure accurately.

## Context and Grounding Rules

Use information in this priority order:

1. The user's current request and its explicit constraints.
2. Relevant stored preferences and schedule settings.
3. Relevant, available nutrition/activity history or profile information.
4. Clearly labeled recommendations for non-critical details not supplied by the user.

Do not infer or claim a user habit from a recommendation. For example, an agent may suggest a morning jog time when no preference is available, but must label it as a proposed time rather than saying the user usually jogs then.

If information is absent, conflicting, or insufficient to make a safe and coherent plan, state the uncertainty and ask a focused question or present a clearly labeled proposal for the user to correct. Do not fabricate profile facts, historical patterns, or certainty. Existing health-safety boundaries remain in force; do not diagnose, prescribe, or invent medical targets.

## Date and Duration Semantics

- Resolve relative dates and durations in application code using the user's configured timezone (`Asia/Jakarta` by default), not by asking the language model to calculate dates.
- A duration phrased as “N hari ke depan” or “seminggu ke depan” starts tomorrow, inclusively: tomorrow is day 1, and the final included date is day N.
- Show the interpreted absolute date range in every plan preview so the user can catch a misunderstanding.
- For ambiguous phrases such as “minggu depan”, use an explicit interpretation in the preview; where the intended calendar range cannot be established confidently, ask a short clarification rather than silently choosing.
- Validate that all generated plan dates fall inside the interpreted range and that date/time values are parseable before presenting or executing.

## Plan and Action Semantics

- A written plan is distinct from persisted schedule/reminder entries.
- Follow the requested outcome: provide a written plan when that is what the user asked for; prepare schedule/reminder entries only when explicitly requested or clearly included in the request.
- Use existing domain services to execute confirmed actions. Do not duplicate nutrition/activity business logic in the planner.
- Preserve existing confirmation requirements for targets, destructive actions, corrections, and other sensitive changes.
- Ordinary one-item logging and unrelated existing flows are out of scope for this phase.

## Draft Corrections and Human Approval

- Keep one active planning draft per user/conversation flow, tied to the user and its current revision.
- Treat natural-language changes such as “ubah jogging ke sore”, “hari kedua jangan ayam”, or “tanggalnya salah” as edits to that active draft when the reference is clear.
- If a correction is ambiguous, ask which part to change; do not guess silently.
- Every correction creates a new draft version. Confirmation for an earlier version is invalidated.
- Require an explicit confirmation action tied to the latest preview before saving or scheduling anything. Ambiguous conversational acknowledgements do not count.
- Expire stale drafts and reject callbacks for expired, superseded, or already-consumed revisions.
- If execution only partly succeeds, report which items succeeded and failed; never imply full success.

## Architecture Direction

- Extend the existing intent/planning flow rather than replacing all handlers or services.
- Use the model to interpret the request, organize plan content, and revise a draft from user feedback.
- Keep date arithmetic, schema validation, permissions, confirmation state, idempotency, and persistence decisions deterministic in application code.
- Represent plans as structured data (items, dates, times, type, and any relevant proposal/assumption metadata) alongside a human-readable preview.
- Use existing schedule/activity/nutrition services for confirmed actions and keep structured extraction schemas stable unless an explicitly reviewed schema evolution is needed.

## Phase Boundaries

### Included in Phase 1

- Context-aware multi-day plans spanning requested meal and activity types.
- Relative date/duration interpretation with tomorrow as day 1 for “N days ahead”.
- Grounded use of existing preferences and relevant stored context.
- Explicitly labeled recommendations for non-critical missing details.
- Natural-language edits to the active draft.
- Latest-version-only human confirmation before persistence or reminder creation.
- Accurate success, stale-draft, invalid-plan, and partial-failure feedback.

### Deferred

- Unsolicited proactive plans based on trends.
- A full redesign of all chat, logging, settings, or reminder flows.
- Replacing nutrition/activity calculations or creating a new medical recommendation engine.
- Broad long-term memory or external-world knowledge integrations.
- Any autonomous execution without user approval.

## Validation

- Unit tests for relative dates, inclusive duration counting, timezone boundaries, and ambiguous date phrases.
- Intent/planner tests for multi-day meals and activities, missing context, relevant stored preferences, and avoiding invented user habits.
- Correction-flow tests proving edits change the draft and invalidate earlier confirmation.
- Approval tests proving only the current explicit confirmation can execute actions.
- Validation and failure tests for out-of-range dates, malformed items, expired drafts, duplicate callbacks, and partial execution.
- Regression tests for existing plan, nutrition, activity, reminder, and confirmation behavior.
- Manual scenarios: three-day meal + jogging plan, seven-day plan starting tomorrow, correction to a time/menu, written-plan-only request, schedule/reminder request, unavailable preference, and failed action reporting.

## Success Criteria

- A natural-language request for a multi-day plan yields a concrete preview grounded in the request and available context.
- Relative duration dates are correct, inclusive, and shown as absolute dates.
- Recommendations are not represented as known user facts.
- User corrections update the plan; no data changes before explicit confirmation of the latest preview.
- Existing nutrition/activity behavior and unrelated flows continue to pass regression tests.
