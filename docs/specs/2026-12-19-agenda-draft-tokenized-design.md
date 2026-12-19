# Spesifikasi Desain: Draft Agenda Terstruktur & Tokenisasi

Tanggal: 2026-12-19
Status: menunggu tinjauan pengguna sebelum rencana implementasi.

## Konteks

Screenshot percakapan menunjukkan tiga masalah: detail yang sudah disebut tidak terbawa konsisten, pertanyaan judul muncul walau aktivitas sudah jelas, dan kalimat klarifikasi bersifat template sehingga terasa kaku. Permintaan pengguna:

1. Klarifikasi agenda harus diucapkan LLM, tetap menandakan bahwa ini permintaan pembuatan agenda.
2. Ginchiee boleh menyarankan judul dan waktu, disimpan sementara, dan user bisa menggantinya.
3. Permintaan multi-agenda harus dipahami sebagai beberapa item sekaligus, masing-masing ter-tokenisasi sehingga perubahan dapat diarahkan ke item dan field tertentu.

## Tujuan

- Satu pesan dapat menghasilkan beberapa agenda dalam satu draf.
- Setiap agenda memiliki referensi stabil (`A1`, `A2`, ...) dan field yang dikenali (`title`, `date`, `time`).
- Saran LLM ditandai jelas sebagai saran, bukan fakta user.
- User dapat mengubah item/field tertentu tanpa mengubah yang lain.
- Kalimat klarifikasi berasal dari LLM, dengan fallback deterministik hanya jika model gagal.
- Konteks percakapan terakhir dipakai agar Ginchiee tidak bertanya ulang hal yang sudah disebut.

## Non-Tujuan

- Tidak membuat tabel DB baru.
- Tidak membangun memori jangka panjang/lintas-topik pengguna (sub-proyek 2 terpisah).
- Tidak mengubah alur makanan (`food.log`, `food.correct`).
- Tidak menulis ke DB sebelum konfirmasi eksplisit.

## Arsitektur & Kontrak Data

State percakapan (`services/agent/state.py`) diperluas dengan draf bertipe `agenda`:

```json
{
  "kind": "agenda",
  "original_request": "besok aku mau Ujian dan Makan",
  "updated_at": 1766123456.0,
  "items": [
    {
      "ref": "A1",
      "title": "Ujian",
      "date": "2026-12-20",
      "time": "09:00",
      "field_sources": {"title": "user", "date": "user", "time": "suggested"},
      "assumption_note": "jam 09:00 sesuai kebiasaan belajar"
    }
  ]
}
```

Aturan kontrak:

- `ref` unik dalam draf, pola `A[1-9][0-9]*`, diberikan oleh aplikasi, bukan LLM.
- `field_sources` wajib untuk `title`, `date`, `time`; nilainya hanya `user` atau `suggested`.
- Field bernilai `suggested` harus ditampilkan dengan penanda saran di preview.
- Perubahan field tidak boleh mengubah field lain pada item yang sama atau item lain.
- Draf kedaluwarsa setelah 10 menit tidak aktif; setelah itu state direset ke `IDLE`.

Komponen baru `services/agent/agenda_draft.py` menjadi satu-satunya tempat untuk:

- `build_draft(actions, message, snapshot) -> dict`: membuat draf dari `activity.create` yang tervalidasi, memberi ref, dan menentukan sumber field.
- `apply_edit(draft, message, snapshot) -> tuple[dict, dict | None]`: mengubah satu field berdasarkan ref/nama; mengembalikan pertanyaan jika acuan ambigu.
- `render_draft(draft, tz_name) -> str`: daftar item untuk preview dan pesan klarifikasi.
- `to_actions(draft) -> list[dict]`: mengubah draf menjadi `activity.create` untuk confirmation ledger.
- `resolve_ref(draft, phrase) -> int | None | list[int]`: mencocokkan `A1`, “yang pertama”, atau nama judul.

Modul lain tidak boleh mengolah struktur draf secara langsung.

## Alur Data

1. Snapshot dibuat seperti biasa. Jika draf agenda aktif, snapshot memuat `context.agent_state.draft` dan `context.conversation` dari 6 pesan terakhir (batas ukuran snapshot 4000 karakter tetap berlaku).
2. `agent_decide` menerima satu prompt dengan aturan baru: boleh mengisi field kosong sebagai saran, wajib menandai sumber melalui `field_sources`, dan jika perlu bertanya harus mengisi `clarification.question` dengan kalimatnya sendiri.
3. Jika model mengembalikan function call (`activity.create`) beserta teks JSON, `agent_decide` menggabungkan field `response`, `clarification`, dan `draft` dari teks ke hasil normalisasi. Jalur JSON murni juga harus meneruskan `draft` ke hasil normalisasi.
4. `normalize_decision` mempertahankan `field_sources`, `ref`, dan `clarification.question` dari model. Pertanyaan statis hanya dipakai bila model tidak memberikan pertanyaan.
5. Jika draf agenda aktif dan pesan bukan konfirmasi/batal, `AgentService.turn` meneruskan pesan ke `agenda_draft.apply_edit` sebelum aksi DB apa pun. Perubahan diterapkan pada item/field yang teridentifikasi; sisanya tidak berubah.
6. Jika tidak ada draf aktif dan niatnya `schedule_request`, `build_draft` membuat draf dari aksi `activity.create`. Field yang belum ada boleh menjadi saran LLM, tetapi judul tidak boleh dikarang jika aktivitasnya belum disebut sama sekali.
7. Preview menampilkan semua item dengan ref, nilai, dan penanda saran. Ledger menyimpan `to_actions(draft)` sebagai satu proposal.
8. Tombol ✅ menjalankan semua `activity.create` melalui `ConfirmationLedger.execute`; setiap item ditulis dan diverifikasi ke DB. Balasan melaporkan hasil per item. Tombol ❌ atau kedaluwarsa membuang draf tanpa menulis data.

## Penanganan Kesalahan

- Acuan item ambigu (misalnya dua judul mirip) → satu pertanyaan yang menyebut kandidat; tidak ada perubahan draf sampai user memilih.
- Field tidak dikenali → tanya field mana yang dimaksud; jangan mengubah seluruh item.
- Waktu/tanggal tidak dapat diparse → pertanyaan spesifik; jangan memakai nilai lama secara diam-diam.
- Gemini gagal → tetap pakai draf/aksi yang sudah tervalidasi; jika field wajib kosong, gunakan pertanyaan fallback ringkas.
- Sebagian `activity.create` gagal saat konfirmasi → laporkan item yang berhasil dan gagal; jangan mengklaim semua tersimpan.
- Draf hanya berada di memori proses Telegram; restart Space menghilangkannya tanpa efek DB.

## Pengujian

- Unit test: `build_draft`, `apply_edit` per field, ref/nama ambigu, `render_draft`, `to_actions`.
- Unit test: validator menerima `ref` dan `field_sources`, menolak nilai sumber selain `user`/`suggested`.
- Unit test: `normalize_decision` mempertahankan pertanyaan LLM dan tidak menggantinya dengan template.
- Unit test: `AgentService.turn` tidak menulis DB saat masih Clarifying/Proposed, dan menulis semua item hanya setelah eksekusi ledger.
- Test handler: state draft bertahan saat proposal tampil, dibersihkan setelah konfirmasi/batal/kedaluwarsa.
- Simulasi E2E dengan LLM/DB tiruan untuk tiga skenario penerimaan di atas.
- Verifikasi penutup: `python -m unittest discover -s tests -q` dan `python -m compileall -q bot config database nutrition services main.py app.py`.

## Status Implementasi

Belum dimulai. Implementasi hanya dilakukan setelah spesifikasi ini ditinjau dan rencana implementasi disetujui.

## Lampiran: Skenario Penerimaan

- “Ginchiee bisa buatkan aku jadwal untuk besok?” → Ginchiee menanyakan detail yang belum ada dengan kalimat natural, bukan template.
- “Aku besok mau jogging” + “Jam 6 pagi” + “Jogging Pagi” → satu agenda tersimpan hanya setelah konfirmasi.
- “Besok aku mau Ujian dan Makan” → dua item `A1`/`A2` dalam satu draf; user mengubah “A2 jam 12” hanya mengubah waktu `A2`; satu konfirmasi menyimpan keduanya.
- Jika Space restart sebelum konfirmasi, draf hilang dan pengguna harus mengulang; tidak ada DB yang berubah.
