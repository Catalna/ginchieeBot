# Energetic, Non-Toxic Ginchiee Persona Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make all user-facing Ginchiee responses consistently lively and friend-like, permit occasional useful long replies, and prevent toxic or insulting language.

**Architecture:** Keep persona instructions and deterministic sanitization centralized in `services/personality.py`, with response-size limits in `config/settings.py`. Update fixed user-facing copy at its existing handler boundaries; preserve JSON schemas and factual extraction while allowing user-facing comment fields to use the approved voice.

**Tech Stack:** Python 3.11, Gemini SDK, python-telegram-bot, unittest.

---

## File Structure

- Modify `config/settings.py` — persona reply limits.
- Modify `services/personality.py` — voice rules, examples, anti-toxic sanitizer, short guard prompt.
- Modify `services/ai_service.py` — generation budget for useful long-form replies, without changing JSON extraction.
- Modify `bot/handlers/{message,food,photo,checkin,schedule,activity,plan,profile,preference,today,help}_handler.py` and `bot/conversations/onboarding.py` — fixed user-facing copy.
- Modify reminder, food-reaction, and image-comment prompts in `services/ai_service.py` — generated user-facing tone and safety.
- Modify `tests/test_personality.py` and add `tests/test_persona_templates.py` — behavior and copy regression coverage.

## Tasks

### Task 1: Voice limits and sanitizer tests

**Files:**
- Modify: `config/settings.py`
- Modify: `services/personality.py`
- Test: `tests/test_personality.py`

- [ ] **Step 1: Add failing cap tests**

Add these tests to `SanitizerTests`:

```python
def test_allows_three_emojis(self):
    self.assertEqual(
        sanitize_reply("yeay, berhasil nih 😆✨💖"),
        "yeay, berhasil nih 😆✨💖",
    )

def test_keeps_useful_long_reply_within_expanded_limit(self):
    reply = " ".join(
        f"Bagian {index} ini menjelaskan langkahnya dengan jelas."
        for index in range(1, 7)
    )
    out = sanitize_reply(reply)
    self.assertEqual(out, reply)
```

- [ ] **Step 2: Run focused tests and confirm they fail**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_personality.SanitizerTests -v`
Expected: the three-emoji test fails under the old cap; the six-sentence reply is truncated under the old cap.

- [ ] **Step 3: Update the persona settings**

Set `MAX_REPLY_SENTENCES = 8`, `MAX_REPLY_EMOJI = 3`, and `MAX_REPLY_CHARS = 1200` in `config/settings.py`. Change the comments to say ordinary replies should stay short while expanded limits are for useful explanations.

- [ ] **Step 4: Expand insulting-language regression coverage**

Add sanitizer assertions that `"ih bawel, kamu bodoh banget"` contains neither `"bawel"` nor `"bodoh"` afterward, and that `"wkwk, lucu banget nih"` is returned unchanged. Add narrowly scoped regex replacements in `ETHICS_REPLACEMENTS`; do not blanket-remove negative words that can be part of ordinary discussion.

- [ ] **Step 5: Run focused tests and commit**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_personality -v`
Expected: all tests pass.
Commit: `git add config/settings.py services/personality.py tests/test_personality.py; git commit -m "feat: allow expressive and useful long-form replies"`

### Task 2: AI persona, examples, and long-form guidance

**Files:**
- Modify: `services/personality.py`
- Modify: `services/ai_service.py`
- Modify: `config/settings.py`
- Test: `tests/test_personality.py`

- [ ] **Step 1: Add failing instruction tests**

Assert `PERSONA_SYSTEM_INSTRUCTION` contains guidance for “ceria”, casual Indonesian, occasional longer replies, and no insulting/teasing the user. Assert `build_persona_guard_prompt()` does not require a three-sentence maximum and contains the expanded eight-sentence/1,200-character boundaries.

- [ ] **Step 2: Run the prompt tests and confirm failure**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_personality.PersonaStructureTests tests.test_personality.EthicsTests -v`
Expected: new assertions fail against the current restrained persona.

- [ ] **Step 3: Rewrite persona rules and examples**

Replace the “never start with Halo/Hai/Oke” rule with “casual openers such as ‘hai’, ‘oke’, and ‘yess’ are allowed; avoid formal boilerplate.” Tell the model: default to concise, energetic chat; give up to eight sentences only when the user asks for detail or the task benefits from it; use no more than three emojis; never direct jokes at the user's body, intelligence, feelings, or mistakes.

Add one positive short example (`"Yess, udah aku catat yaa! Wah, kedengarannya enak banget 😋"`) and one positive longer example with a short empathetic story response. Keep the existing anti-toxic example clearly labeled as wrong.

- [ ] **Step 4: Align non-chat guard and output budget**

Update `build_persona_guard_prompt()` with the same rules. Set conversational `AI_MAX_OUTPUT_TOKENS` default to `420` so a requested explanation can fit. Do not change `_json_generation_config`, `JSON_SYSTEM_INSTRUCTION`, or structured extraction.

- [ ] **Step 5: Run focused tests and commit**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_personality -v`
Expected: all persona and sanitizer tests pass.
Commit: `git add config/settings.py services/personality.py services/ai_service.py tests/test_personality.py; git commit -m "feat: give Ginchiee a lively kind bestie voice"`

### Task 3: Fixed handler and reminder copy

**Files:**
- Modify: `bot/handlers/checkin_handler.py`, `services/scheduler_service.py`
- Modify: `bot/handlers/food_handler.py`, `bot/handlers/photo_handler.py`
- Modify: `bot/handlers/schedule_handler.py`, `bot/handlers/activity_handler.py`, `bot/handlers/plan_handler.py`
- Modify: `bot/handlers/profile_handler.py`, `bot/handlers/preference_handler.py`, `bot/handlers/today_handler.py`, `bot/handlers/message_handler.py`, `bot/handlers/help_handler.py`, `bot/conversations/onboarding.py`, `main.py`
- Modify: `services/ai_service.py`
- Test: `tests/test_checkin_handler.py`, `tests/test_inactivity_scheduler.py`, `tests/test_persona_templates.py`

- [ ] **Step 1: Add check-in copy regression assertions**

In `tests/test_checkin_handler.py`, assert the “baik-baik saja” callback remains warm and contains no diet/target language; assert the “butuh bantuan” response invites the user to explain what they need without diagnosing. Add `CHECKIN_MESSAGE` as a named constant in `services/scheduler_service.py` and assert it checks in kindly without diet wording.

- [ ] **Step 2: Verify the tests fail for the new constant**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_checkin_handler tests.test_inactivity_scheduler -v`
Expected: the check-in message constant import fails until added; existing behavior assertions continue to pass.

- [ ] **Step 3: Refresh check-in, food, and photo copy**

In `services/scheduler_service.py`, use `CHECKIN_MESSAGE = "Haii, aku cuma mau cek kamu baik-baik ajaa 💛 Kalau sempat, kabarin aku yaa!"`. Keep the admin notification factual and status-only. In `food_handler.py`, define `FOOD_SUCCESS_OPENING = "Yess, udah aku catat yaa!"` and use it in the successful logging summary. Preserve every logged amount, calorie/macro number, and success/error distinction in food/photo replies.

- [ ] **Step 4: Refresh schedule, activity, and plan copy**

In `schedule_handler.py`, define `SCHEDULE_PROMPT = "Mau atur jadwal makan yang mana nih? ⏰"` and use it in `schedule_command`. Change the time prompt to `"Jam berapa enaknya? Contoh 07:30 atau 12:00 yaa."` Keep HH:MM validation and saved time unchanged. In `activity_handler.py`, use `"hari apa enaknya?"` and `"jam berapa nih?"` for missing details. In `plan_handler.py`, ask `"bagian *{title}* — jam berapa nih?"` for a missing time, and use a lively but explicit save/cancel confirmation. Retain dates, times, titles, and the explicit save/cancel choice.

- [ ] **Step 5: Refresh profile, preference, today, chat, help, onboarding, and access copy**

Update user-facing strings in `profile_handler.py`, `preference_handler.py`, `today_handler.py`, `message_handler.py`, `help_handler.py`, `onboarding.py`, and `main.py` to use “aku/kamu”, casual reactions, and friendly error/empty states. Preserve numeric report values and command names verbatim. Leave the admin status message and machine-oriented output neutral.

- [ ] **Step 6: Align generated reminder copy and add copy smoke tests**

Update the food-reaction, meal/activity reminder, and user-facing image-comment instructions in `services/ai_service.py` to permit the approved casual excited voice and prohibit shaming or jokes at the user's expense. Keep JSON keys, schemas, and factual extraction rules unchanged. Add `tests/test_persona_templates.py` with these exact checks: `CHECKIN_MESSAGE` contains `"baik-baik ajaa"` and not `"diet"`; `SCHEDULE_PROMPT` contains `"nih"`; `FOOD_SUCCESS_OPENING` contains `"Yess"`; and `build_plan_preview({"plan_text": "kontrol dokter", "items": [{"kind": "activity", "title": "kontrol dokter", "date": "2026-12-09", "time": "09:00"}]})` contains both `"kontrol dokter"` and `"09:00"`.

- [ ] **Step 7: Run handler tests and commit**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_checkin_handler tests.test_inactivity_scheduler tests.test_persona_templates -v`
Expected: all handler and copy tests pass.
Commit: `git add bot/handlers services/scheduler_service.py services/ai_service.py tests/test_checkin_handler.py tests/test_inactivity_scheduler.py tests/test_persona_templates.py; git commit -m "feat: make fixed Ginchiee replies lively and friendly"`

### Task 4: Full verification and handoff

**Files:** all files changed in Tasks 1–3.

- [ ] **Step 1: Run the full suite**

Run: `.\.venv\Scripts\python.exe -m unittest discover -s tests`
Expected: unittest reports `OK` and zero failures.

- [ ] **Step 2: Compile and import**

Run: `.\.venv\Scripts\python.exe -m py_compile main.py services/personality.py services/ai_service.py services/scheduler_service.py bot/conversations/onboarding.py bot/handlers/checkin_handler.py bot/handlers/food_handler.py bot/handlers/photo_handler.py bot/handlers/schedule_handler.py bot/handlers/activity_handler.py bot/handlers/plan_handler.py bot/handlers/profile_handler.py bot/handlers/preference_handler.py bot/handlers/today_handler.py bot/handlers/message_handler.py bot/handlers/help_handler.py`
Then run: `.\.venv\Scripts\python.exe -c "import main; print('main import OK')"`
Expected: no compile errors and `main import OK`.

- [ ] **Step 3: Review requirement coverage and diff**

Run: `git diff --check; git status --short; git diff --stat`
Confirm the diff only changes voice instructions, output limits, and user-facing wording; confirm JSON schemas, factual extraction, and business logic are unchanged.

- [ ] **Step 4: Commit the implementation plan**

Run: `git add docs/plans/2026-12-08-energetic-non-toxic-persona.md; git commit -m "docs: plan energetic non-toxic persona implementation"`
