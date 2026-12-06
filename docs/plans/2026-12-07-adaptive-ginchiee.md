# Ginchiee Adaptif Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use executing-plans. Steps use checkbox (`- [ ]`).

**Goal:** Ginchiee memahami rencana multi-item, bersikap sopan, dan mengingat preferensi eksplisit.

**Architecture:** AI tetap memahami niat (router), kode mengelola state/konfirmasi/penulisan DB. Persona diperkuat dengan aturan etika + sanitizer deterministik. Preferensi disimpan di tabel baru dan disuntikkan ke prompt.

**Tech Stack:** Python 3.11, python-telegram-bot 21, asyncpg, Gemini, unittest.

---

## File map
- Modify `services/intent_service.py` — action `PLAN_WEEK`, `SET_PREFERENCE`, normalisasi slots, prompt.
- Create `bot/handlers/plan_handler.py` — alur rencana + konfirmasi + simpan.
- Modify `bot/handlers/message_handler.py` — intersep draft rencana & preferensi, sunting prompt context.
- Modify `services/personality.py` — etika + anti-example + sanitizer.
- Create `database/migrations/0003_user_preferences.sql`.
- Create `services/preference_service.py`.
- Create `bot/handlers/preference_handler.py`.
- Modify `main.py` — daftarkan handler preferensi & rencana.
- Tests: `tests/test_personality.py`, `tests/test_intent_router.py`, `tests/test_preference_service.py`, `tests/test_plan_handler.py`.

---

## Task 1: Etika (TDD)
- [ ] Tambah test di `tests/test_personality.py`: `sanitize_reply("ihh bawel banget komandan, ampun deh si sayang")` tidak mengandung `bawel`, `komandan`, `ampun`, `sayang`; `ETHICS_SYSTEM_INSTRUCTION` mengandung "DILARANG mengejek"; `anti_examples_block()` memuat contoh kasar.
- [ ] Jalankan `python -m unittest tests.test_personality -v` → FAIL.
- [ ] Implementasi di `services/personality.py`: `ETHICS_REPLACEMENTS`, fungsi `_apply_ethics`, `ETHICS_SYSTEM_INSTRUCTION`, anti-example, dan panggil `_apply_ethics` di `sanitize_reply` setelah `_normalize_pronouns`.
- [ ] Jalankan test → PASS. Commit.

## Task 2: Migrasi & service preferensi (TDD)
- [ ] Buat `tests/test_preference_service.py` (unit murni): `format_preferences_block({...})` memuat key & value; `normalize_key("Nama Panggilan")` → `nama_panggilan`; `PREFERENCE_KEYS` memuat `nama_panggilan`.
- [ ] Jalankan → FAIL (modul belum ada).
- [ ] Buat `database/migrations/0003_user_preferences.sql` (id identity by default, UNIQUE user_id+key).
- [ ] Buat `services/preference_service.py` dengan `PREFERENCE_KEYS`, `normalize_key`, `format_preferences_block`, `set_preference`, `get_preferences`, `delete_preference`.
- [ ] Jalankan → PASS. Commit.

## Task 3: Intent baru (TDD)
- [ ] Tambah test di `tests/test_intent_router.py`: payload `PLAN_WEEK` dengan `items` 2 entri diparse menjadi `Intent(action="PLAN_WEEK", slots["items"]` panjang 2); payload `SET_PREFERENCE` dengan key `nama_panggilan` diparse; `build_route_prompt(...)` memuat "PLAN_WEEK" dan "SET_PREFERENCE".
- [ ] Jalankan → FAIL.
- [ ] Di `services/intent_service.py`: tambah konstanta `ACTION_PLAN_WEEK`, `ACTION_SET_PREFERENCE`; masukkan ke `ALL_ACTIONS`; tambah `_normalise_items`; normalisasi slots di `parse_intent`; tambah bagian prompt untuk keduanya; tambah `preferences` opsional di `route_message` dan `build_route_prompt`.
- [ ] Jalankan → PASS. Commit.

## Task 4: Alur rencana multi-item (TDD)
- [ ] Buat `tests/test_plan_handler.py` (unit murni): `detail_needed(item)` → `("time",)` untuk meal, `("date","time")` untuk activity, `()` untuk note; `plan_summary_text(plan)` memuat semua judul & tidak mengandung "sudah dikirim"; `build_plan_preview(plan)` menyertakan instruksi konfirmasi.
- [ ] Jalankan → FAIL.
- [ ] Buat `bot/handlers/plan_handler.py` dengan: `detail_needed`, `plan_summary_text`, `build_plan_preview`, `start_plan`, `handle_plan_answer`, `handle_plan_callback`, `build_plan_handlers`.
- [ ] Di `message_handler.py`: sebelum blok draft lama, cek `KEY_PLAN`; jika ada dan pesan bukan konfirmasi, teruskan ke `handle_plan_answer`. Tambah import `get_preferences` untuk prompt context.
- [ ] Di `main.py`: daftarkan `build_plan_handlers()`.
- [ ] Jalankan → PASS. Commit.

## Task 5: Handler preferensi & integrasi (TDD)
- [ ] Tambah test: `/preferensi` menampilkan daftar & tombol hapus (bisa diuji lewat helper `build_preference_keyboard`).
- [ ] Buat `bot/handlers/preference_handler.py`: `preference_command`, `handle_preference_delete`, `build_preference_keyboard`, `build_preference_handlers`.
- [ ] Di `message_handler.py`: eksekusi `SET_PREFERENCE` langsung via `set_preference` + balasan singkat; suntik `format_preferences_block` ke `_build_chat_context`.
- [ ] Di `main.py`: daftarkan handler preferensi.
- [ ] Jalankan semua test → PASS. Commit.

## Task 6: Verifikasi akhir
- [ ] `python -m unittest discover -s tests -v` → semua PASS.
- [ ] `git diff --check` bersih, `git status` bersih setelah commit.
- [ ] Ringkas perubahan untuk user.
