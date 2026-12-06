# Spesifikasi: Ginchiee Lebih Adaptif, Sopan, dan Personal

## Tujuan
Ginchiee harus mampu:
1. Memahami permintaan banyak agenda, merangkum ulang, menyusun rencana di chat, menanyakan detail per agenda, lalu mengonfirmasi sebelum menyimpan.
2. Berperilaku sebagai "bestie ceria" yang hangat tetapi tidak pernah mengejek, merendahkan, menyalahkan, atau memarahi pengguna.
3. Mengingat **preferensi eksplisit** pengguna lintas chat, dengan cara melihat dan menghapusnya.

## Keputusan desain (disetujui pengguna)
- Alur jadwal: **per agenda**, konfirmasi sekali di akhir, lalu simpan.
- Gaya: **bestie ceria + etika tegas**.
- Memori: **preferensi eksplisit** saja; tidak menyimpulkan emosi/perilaku tanpa pernyataan pengguna.
- Arsitektur: **alur terstruktur di kode + AI untuk memahami permintaan** (bukan prompt saja).

## Komponen

### A. Rencana multi-item (`PLAN_WEEK`)
- Intent baru di `services/intent_service.py`: `PLAN_WEEK` dengan slots `items` dan `plan_text`.
- Handler baru `bot/handlers/plan_handler.py`:
  - Menyimpan draft rencana di `context.user_data` (key `ginchiee_plan`).
  - Menanyakan detail satu per satu (per agenda) memakai helper ekstraksi tanggal/jam yang sudah ada.
  - Menampilkan ringkasan lengkap (rencana tulis + daftar agenda) dan meminta konfirmasi via tombol `plan:<token>:yes|no`.
  - Setelah konfirmasi: menyimpan `user_activities` untuk agenda ber-tanggal, `meal_schedules` untuk item makan berulang, dan melaporkan hasil yang sebenarnya.
  - Item bertipe `note` hanya masuk rencana tulis, tidak disimpan sebagai jadwal.
- `message_handler.handle_message` mengecek draft rencana lebih dulu (sebelum draft lama).
- Larangan perilaku: tidak menjanjikan "nanti aku kirim", tidak mengaku sudah menyimpan sebelum konfirmasi.

### B. Etika & gaya bahasa
- `services/personality.py`:
  - `ETHICS_SYSTEM_INSTRUCTION` ditambahkan ke persona: dilarang mengejek, menyalahkan, memanggil "bawel/komandan/sayang", menyuruh tidur sebagai penolakan, atau shutter menggurui.
  - Contoh anti (SALAH) baru untuk balasan merendahkan.
  - `ETHICS_REPLACEMENTS` di `sanitize_reply`: pengganti deterministik untuk kata-kata yang masih lolos.
  - `build_persona_guard_prompt()` ikut membawa aturan etika (untuk reminder).

### C. Preferensi eksplisit
- Migrasi `0003_user_preferences.sql`: tabel `user_preferences(user_id, key, value)` UNIQUE `(user_id, key)`.
- `services/preference_service.py`: `set_preference`, `get_preferences`, `delete_preference`, `format_preferences_block`.
- Intent baru `SET_PREFERENCE` (slots `key`, `value`), dijalankan langsung (tanpa konfirmasi) karena user secara eksplisit meminta diingat.
- `bot/handlers/preference_handler.py`: perintah `/preferensi` untuk melihat + tombol hapus `pref_del:<key>`.
- Preferensi disuntikkan ke prompt router dan prompt chat agar Ginchiee benar-benar memakainya.

## Batasan
- Tidak menyimpan interpretasi emosi/sifat pengguna tanpa pernyataan eksplisit.
- Tidak mengubah skema lama (checksum migrasi 0001/0002 harus tetap utuh).
- Semua perubahan harus bisa diuji dengan `python -m unittest` tanpa LLM.
