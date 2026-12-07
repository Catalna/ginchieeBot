# Inactive Check-in and Confirmed Targets Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add one polite 3-day inactivity check-in from Ginchiee to the monitored user, notify a configured admin if there is still no response, and allow nutrition targets to change only after explicit user confirmation.

**Architecture:** Add durable state for inactivity sends and pending target proposals. A daily scheduler job evaluates inactivity using the latest user interaction recorded from any incoming update and food/activity writes. A callback handler applies a proposed target only after the user presses an explicit approval button.

**Tech Stack:** Python 3.11, python-telegram-bot, APScheduler, PostgreSQL via asyncpg, versioned SQL migrations, unittest.

---

## Scope

- Monitored user: Telegram ID `6668307937` (`incess gyn gyn`).
- Admin/notification recipient: Telegram ID `8531988372` (`ayyi`, @bagzye).
- Both values are configured through environment variables, never hardcoded in handlers.
- Check-in asks whether the user is okay. It does not lead with diet or weight commentary.
- Only one check-in is sent until the user responds again.
- If there is still no response when the next daily check runs, notify the admin once and stop repeating until a response arrives.
- A weekly nutrition review is a separate message, sent Monday at 09:00 local time only if the user is active and has enough logged data.
- Target proposals based on eating patterns require one explicit button confirmation before being stored.
- The “butuh bantuan” check-in button resolves the inactivity episode and immediately sends the admin a status-only alert.

## File Structure

- `database/migrations/0004_inactivity_and_targets.sql` — tables for interaction tracking, check-in state, and confirmed targets.
- `database/migrations/0006_nutrition_target_proposals.sql` — durable one-pending-proposal state for weekly review callbacks.
- `services/inactivity_service.py` — read/write inactivity state and decide whether to check in or notify.
- `services/target_service.py` — calculate weekly proposals, persist pending/approved/declined states, and resolve the active target.
- `bot/handlers/checkin_handler.py` — callback handlers for check-in acknowledgment and target approval/rejection.
- `services/scheduler_service.py` — add a daily inactivity job.
- `main.py` — register check-in callbacks and mark incoming updates as activity.
- `config/settings.py` — config for monitored/admin IDs and inactivity days.
- `tests/test_inactivity_service.py`, `tests/test_target_service.py`, `tests/test_checkin_handler.py` — unit tests.

## Task Outline

### Task 1: Config and migration

- Add `MONITORED_USER_ID`, `ADMIN_USER_ID`, `INACTIVITY_DAYS=3`, `INACTIVITY_CHECKIN_HOUR=9`.
- Create tables:
  - `user_interactions(user_id, last_interaction_at, updated_at)`
  - `inactivity_notices(user_id, episode_started_at, checkin_sent_at, admin_notified_at, resolved_at)`
  - `confirmed_nutrition_targets(user_id, calories, protein_g, carbs_g, fat_g, proposed_from, confirmed_at, created_at)`
- Use `ON CONFLICT` for idempotent writes and one row per user per inactivity episode.
- Update database test expectation to include the new tables.

### Task 2: Inactivity service

- Record an interaction on every incoming update and on food/activity writes.
- If no interaction row exists for a monitored user, initialize it at onboarding so a new account is not treated as inactive from the Unix epoch.
- Choose users for a check-in when the latest interaction is at least 3 local days old and no unresolved notice exists for that episode.
- If an unresolved notice already has a check-in and the user is still inactive on a later daily tick, mark it for one admin notification.
- Resolve the notice on user response.

### Task 3: Scheduler and message flow

- Add a daily job at 09:00 user-local time using the user's timezone.
- Send one warm check-in: "Hai, aku cuma mau mastiin kamu baik-baik saja..."
- If still inactive, send admin: "Aku sudah cek-in ... tapi belum ada respons."
- Register ack buttons: "iya, aku baik-baik saja" / "butuh bantuan".
- The help button alerts admin immediately and asks the user what help they need.
- Never send more than one check-in or admin notification per episode.

### Task 4: Weekly nutrition review and confirmed target proposals

- Send a weekly nutrition review separately from the wellness check-in, Monday at 09:00 local time.
- Skip the weekly review if the user is in an unresolved inactivity episode.
- Build a proposal from 3 recent logged eating days, requiring at least 2 meaningful days before proposing.
- Show old target, proposed target, and reason.
- Buttons: approve / decline.
- Store target only on approve; decline changes nothing.
- Ensure `/today` and log summaries read the confirmed target when present.
- Correct `/today` progress percentages to use the same active target shown in the message.

### Task 5: Verification

- Run focused tests, then full suite.
- Verify migration idempotency.
- Verify no production data is changed during tests.
- Commit each task separately before deployment.

## Locked Decisions

- Admin notification contains only the no-response status, not a food or activity summary.
- Daily inactivity check runs at 09:00 in the monitored user's timezone.
- Monitored user ID and admin user ID come from environment variables, with `6668307937` and `8531988372` documented as the current deployment values.
