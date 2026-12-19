# Spesifikasi Desain: Draft Agenda Terstruktur & Tokenisasi

Tanggal: 2026-12-20
Status: diimplementasi pada 2026-12-20; lihat `docs/plans/2026-12-19-tokenized-agenda-draft.md` untuk execution record.

## 1. Konteks dan Masalah yang Diamati

Berdasarkan screenshot percakapan yang diberikan pengguna, ada tiga kejadian yang menjadi dasar spesifikasi ini:

1. Pengguna mengatakan ingin membuat jadwal untuk besok. Ginchiee menjawab dengan kalimat tetap: “Aku nangkep kamu ingin mengatur agenda. Detail kegiatan atau waktunya yang perlu aku pastikan apa ya?” Kalimat itu benar secara makna, tetapi terasa kaku dan tidak terdengar seperti percakapan alami.
2. Setelah pengguna menyebut “Aku besok mau jogging” dan “Jam 6 pagi”, Ginchiee masih bertanya “Kegiatannya mau aku sebut apa? Tulis judul singkatnya ya.” Padahal aktivitasnya sudah disebut, sehingga pertanyaan itu terasa mengulang info yang sudah ada.
3. Saat pengguna menyebut dua agenda sekaligus—“besok aku mau Ujian dan Makan”—Ginchiee belum menunjukkan bahwa ia memahami ada dua item berbeda. Pengguna ingin Ginchiee mengenali kedua agenda, memberi saran judul/waktu untuk masing-masing, dan menyimpan semuanya hanya setelah konfirmasi.

Permintaan pengguna secara eksplisit:

- Kalimat klarifikasi sebaiknya dihasilkan LLM agar tidak statis, tetapi tetap menjadi indikasi bahwa permintaan itu adalah permintaan pembuatan agenda.
- Ginchiee boleh menyarankan waktu dan nama agenda. Saran itu disimpan sementara agar Ginchiee mengingatnya, tetapi pengguna boleh menggantinya.
- Semua bagian yang bisa diubah perlu “di-tokenize”: mana yang judul, mana yang waktu, dan mana yang tanggal, supaya perubahan berikutnya mudah diarahkan.
- Jika ada dua agenda atau lebih, Ginchiee langsung memahami jumlah item dan bisa menyarankan judul serta waktu untuk masing-masing.
- Saat pengguna setuju, semua item harus tersimpan ke database.
- Kemampuan memahami percakapan sebelumnya masuk ke ruang lingkup spesifikasi ini dalam bentuk ringan, bukan sebagai sistem memori penuh.

## 2. Tujuan

- Satu pesan pengguna dapat menghasilkan beberapa agenda dalam satu draf.
- Setiap agenda diberi referensi unik dan stabil (`A1`, `A2`, dan seterusnya) oleh aplikasi.
- Setiap field penting—`title`, `date`, `time`—dikenali secara terpisah dan memiliki penanda sumber: berasal dari pengguna atau dari saran Ginchiee.
- Ginchiee dapat menyarankan nilai untuk field yang kosong, menampilkannya sebagai saran, dan tidak menulisnya ke database sebelum konfirmasi.
- Pengguna dapat mengubah satu item atau satu field tanpa mengubah item lain atau field lain.
- Kalimat klarifikasi ditulis oleh LLM dengan gaya percakapan yang natural. Kalimat template aplikasi hanya dipakai sebagai fallback terakhir.
- Ginchiee menggunakan konteks percakapan terakhir dan draf aktif agar tidak bertanya ulang informasi yang sudah diberikan pengguna.
- Satu konfirmasi eksplisit menyimpan seluruh item ke database.

## 3. Non-Tujuan

- Tidak membuat tabel database baru.
- Tidak membangun memori jangka panjang lintas-topik pengguna. Itu adalah sub-proyek terpisah yang akan dibahas setelah spesifikasi ini selesai.
- Tidak mengubah alur pencatatan makanan (`food.log`, `food.correct`, tombol koreksi/hapus makanan).
- Tidak menulis data ke database sebelum pengguna memberikan konfirmasi eksplisit melalui tombol konfirmasi.
- Tidak menganggap saran Ginchiee sebagai fakta yang berasal dari pengguna.
- Tidak mengarang aktivitas jika pengguna belum menyebut kegiatan apa pun.

## 4. Arsitektur Umum

Fitur ini mengikuti prinsip arsitektur agent yang sudah ada: satu snapshot, satu pemanggilan LLM per giliran, satu keputusan ternormalisasi, dan satu ledger konfirmasi.

Perubahan utama adalah menambahkan satu lapisan draf agenda yang hidup di state percakapan Telegram, bukan di database. Draf tersebut menjadi sumber kebenaran sementara selama pengguna masih menyusun atau mengubah agenda. Ledger konfirmasi tetap menjadi satu-satunya jalan menulis ke database.

Komponen yang terlibat:

- `services/agent/state.py` menyimpan dan kedaluwarsakan draf agenda.
- `services/agent/agenda_draft.py` dibuat sebagai modul baru dan menjadi satu-satunya tempat pengolahan struktur draf.
- `services/ai_service.py` meminta LLM menghasilkan saran dan kalimat klarifikasi alami.
- `services/agent/decision.py` meneruskan data draf dan pertanyaan LLM ke keputusan agent.
- `services/agent/validators.py` dan `services/agent/tools.py` menerima field tambahan yang diperlukan.
- `services/agent/service.py` mengorkestrasi pembuatan draf, edit draf, dan konversi ke aksi final.
- `bot/handlers/message_handler.py` mengelola siklus hidup draf pada pesan dan tombol konfirmasi.

## 5. Kontrak Data Draf

Draf agenda disimpan di `state["draft"]` dengan bentuk:

```json
{
  "kind": "agenda",
  "original_request": "besok aku mau Ujian dan Makan",
  "updated_at": 1766170000.0,
  "items": [
    {
      "ref": "A1",
      "title": "Ujian",
      "date": "2026-12-21",
      "time": "09:00",
      "field_sources": {
        "title": "user",
        "date": "user",
        "time": "suggested"
      },
      "assumption_note": "jam 09:00 disarankan karena biasanya ujian dimulai pagi"
    },
    {
      "ref": "A2",
      "title": "Makan",
      "date": "2026-12-21",
      "time": "12:00",
      "field_sources": {
        "title": "user",
        "date": "user",
        "time": "suggested"
      },
      "assumption_note": "jam 12:00 disarankan sebagai waktu makan siang"
    }
  ]
}
```

Penjelasan tiap field:

- `kind`: nilai tetap `agenda`, membedakan draf ini dari draf rencana lama yang memiliki `kind = "plan"`.
- `original_request`: kalimat pertama kali pengguna meminta agenda. Dipakai LLM agar konteks awal tidak hilang saat pengguna hanya menjawab “jam 6 pagi”.
- `updated_at`: waktu terakhir draf disentuh. Dipakai untuk kedaluwarsa 10 menit.
- `items`: daftar agenda. Satu item adalah satu agenda yang nantinya menjadi satu `activity.create`.
- `ref`: penanda item, dibuat aplikasi, bukan LLM. Pola tetap `A[1-9][0-9]*`. Urutan mengikuti urutan penyebutan pengguna.
- `title`, `date`, `time`: nilai field yang siap dipakai. `date` berformat ISO `YYYY-MM-DD`, `time` berformat `HH:MM` 24 jam.
- `field_sources`: peta sumber untuk setiap field. Nilainya hanya `user` atau `suggested`.
- `assumption_note`: alasan ringkas untuk nilai yang disarankan. Boleh kosong.

Aturan kontrak:

1. `ref` unik di dalam satu draf dan tidak pernah diubah setelah dibuat.
2. `field_sources` harus memiliki tiga kunci: `title`, `date`, `time`.
3. Nilai `suggested` wajib ditampilkan dengan penanda saran di preview dan pesan klarifikasi.
4. Mengubah satu field hanya boleh mengubah field itu pada item yang dipilih.
5. Ref dan field yang tidak disebut pengguna tidak boleh berubah.
6. Draf kedaluwarsa setelah 10 menit tidak aktif. Penyimpanan state tetap mengikuti mekanisme `context.user_data` yang sudah ada.
7. Draf tidak boleh ditulis ke database. Yang ditulis ke database hanyalah aksi hasil konversi draf pada saat konfirmasi.

## 6. Komponen Baru: `services/agent/agenda_draft.py`

Modul ini menjadi tempat tunggal untuk seluruh logika draf. Fungsi yang direncanakan:

### 6.1 `build_draft(actions, message, snapshot) -> dict`

- Input: aksi `activity.create` yang sudah tervalidasi, pesan asli pengguna, dan snapshot.
- Keluaran: draf agenda dengan ref `A1`, `A2`, dan seterusnya.
- Menentukan sumber field dengan membandingkan nilai field dengan teks pesan. Jika nilai memang disebut pengguna, sumbernya `user`. Jika diisi model sebagai saran, sumbernya `suggested`.
- Menolak judul yang merupakan kalimat narasi atau kalimat yang diambil dari balasan Ginchiee sebelumnya.
- Jika judul tidak ada sama sekali, draf tidak dibuat; agent harus bertanya.

### 6.2 `apply_edit(draft, message, snapshot) -> tuple[dict, dict | None, str]`

- Input: draf aktif, pesan pengguna, snapshot.
- Keluaran: draf yang sudah diperbarui, pertanyaan klarifikasi bila perlu, dan ringkasan perubahan.
- Mencari item berdasarkan:
  1. ref eksplisit seperti `A2`;
  2. kata tunjuk seperti “yang pertama”, “agenda kedua”;
  3. kemiripan nama judul.
- Jika lebih dari satu item cocok, tidak ada perubahan; dikembalikan pertanyaan yang menyebut kandidatnya.
- Mendeteksi field yang diubah dari kata kunci:
  - waktu: `jam`, `pukul`, atau pola jam;
  - tanggal: `tanggal`, `besok`, `hari ini`, atau pola tanggal ISO;
  - judul: `nama`, `judul`, `disebut`, atau teks setelah kata ganti nama.
- Mem-parse waktu dengan `services/agent/time_parser.py` dan tanggal dengan `services/agent/date_parser.py`.
- Mengubah `updated_at` hanya jika ada perubahan nyata.

### 6.3 `render_draft(draft, tz_name) -> str`

- Menampilkan daftar item:
  - ref, judul, tanggal, jam;
  - penanda `(saran)` untuk field bersumber `suggested`;
  - catatan asumsi bila ada.
- Dipakai untuk preview proposal dan untuk kalimat klarifikasi LLM.
- Tidak pernah mengklaim bahwa data sudah tersimpan.

### 6.4 `to_actions(draft) -> list[dict]`

- Mengubah setiap item menjadi `{"tool": "activity.create", "args": {...}}`.
- Menyertakan `ref`, `field_sources`, dan `assumption_note` pada args agar ledger dan preview mengetahui asal field.
- Semua item dikembalikan sekaligus, sehingga satu proposal ledger berisi seluruh agenda.

### 6.5 `resolve_ref(draft, phrase) -> int | None | list[int]`

- Mengembalikan satu indeks jika acuan unik.
- Mengembalikan `None` jika tidak ada yang cocok.
- Mengembalikan daftar indeks jika ambigu.
- Membedakan “A1” sebagai ref eksplisit dari teks biasa.

Modul lain dilarang mengakses `draft["items"]` secara langsung. Semua pembacaan dan perubahan harus lewat fungsi di atas.

## 7. Perubahan pada Komponen yang Sudah Ada

### 7.1 `services/agent/tools.py`

- `activity.create` diberi field opsional `ref`, `field_sources`, dan `assumption_note`.
- Field opsional tidak mengubah required field yang sudah ada.
- Tidak menambah tool baru untuk mengedit draf, karena edit draf bukan aksi database.

### 7.2 `services/agent/validators.py`

- Menerima `ref` hanya jika cocok dengan `A[1-9][0-9]*`.
- Menerima `field_sources` hanya jika berupa objek dengan kunci `title`, `date`, `time` dan nilai `user` atau `suggested`.
- Menolak nilai sumber lain, misalnya `auto` atau `guess`.
- Membuang field draf dari aksi jika formatnya tidak valid, bukan menyimpan format rusak ke ledger.

### 7.3 `services/ai_service.py`

Prompt agent diperbarui dengan aturan:

- Saat membuat agenda, field yang belum disebut boleh disarankan, tetapi wajib ditandai `field_sources.field = "suggested"`.
- Judul tidak boleh dikarang jika pengguna belum menyebut aktivitasnya.
- Jika perlu melengkapi data, isi `clarification.question` dengan kalimat sendiri yang menyebut item dan field yang masih kurang.
- Jangan memakai kalimat baku aplikasi seperti “Aku nangkep kamu ingin mengatur agenda.”
- Jangan mengklaim tersimpan sebelum konfirmasi.
- Jika ada beberapa agenda, berikan satu `activity.create` per agenda dengan pasangan judul dan jam yang benar.

`agent_decide` juga akan:

- Saat ada function call sekaligus teks JSON, mengambil `response`, `clarification`, dan `draft` dari teks JSON lalu menggabungkannya dengan function call.
- Meneruskan `draft` dari respons JSON ke `normalize_decision`.

### 7.4 `services/agent/decision.py`

- `normalize_decision` meneruskan `draft` dari payload ke hasil akhir.
- Pertanyaan `clarification.question` dari LLM diprioritaskan.
- Template statis “Aku nangkep kamu ingin mengatur agenda…” tetap ada hanya jika LLM tidak menghasilkan pertanyaan.
- `field_sources`, `ref`, dan `assumption_note` pada args tidak dibuang saat normalisasi.

### 7.5 `services/agent/service.py`

- Jika draf agenda aktif, pesan yang memanfaatkan draf diproses lebih dulu oleh `agenda_draft.apply_edit`.
- Jika tidak ada draf dan niat pengguna adalah `schedule_request`, draf dibuat dari aksi `activity.create`.
- Draf aktif mencegah aplikasi menulis ke database sebelum konfirmasi.
- Saat proposal dibuat, ledger berisi hasil `to_actions(draft)`.
- `context.agent_state.draft` dikirim ke LLM bersama konteks lain.
- `context.conversation` diperluas dari 3 menjadi 6 pesan terakhir, dengan batas panjang snapshot 4000 karakter tetap berlaku.

### 7.6 `bot/handlers/message_handler.py`

- Draf agenda bertahan saat agent berada di fase `PROPOSED`.
- Draf dihapus setelah konfirmasi berhasil, pembatalan, atau kedaluwarsa.
- Preview proposal ditampilkan apa adanya dari ledger, yang sudah berisi daftar item ter-tokenisasi.
- Tombol konfirmasi tetap satu untuk seluruh draf.
- Balasan setelah konfirmasi merangkum hasil per item, bukan hanya satu kalimat umum.

### 7.7 `services/agent/state.py`

- Menambah aturan kedaluwarsa 10 menit khusus draf `kind = "agenda"`.
- Draf `kind = "plan"` tetap memakai aturan lama 24 jam.
- Saat kedaluwarsa, state kembali ke `IDLE`, `draft = None`, dan `clarification = None`.

## 8. Alur Data Lengkap

### 8.1 Pembuatan draf pertama

1. Pengguna menulis pesan permintaan agenda.
2. Snapshot dibuat, termasuk profil, preferensi, agenda terdekat, 6 pesan terakhir, dan state agent.
3. LLM mengembalikan satu keputusan: bisa function call `activity.create`, bisa JSON, bisa keduanya.
4. `normalize_decision` menghasilkan daftar aksi tervalidasi, pertanyaan LLM bila ada, dan draf bila dikirim LLM.
5. Jika field wajib belum lengkap dan LLM tidak memberi pertanyaan, aplikasi memakai fallback ringkas yang menyebut field mana yang kurang.
6. `build_draft` membuat item dengan ref dan sumber field.
7. Preview menampilkan semua item. Belum ada database write.

### 8.2 Melanjutkan percakapan

1. Pengguna menjawab dengan kalimat pendek, misalnya “jam 6 pagi”.
2. Karena draf agenda masih aktif, `apply_edit` memakai `original_request`, draf, dan conversation history untuk memahami maksud.
3. Field yang sesuai diperbarui; field lain dibiarkan.
4. Jika jawaban hanya “Jogging Pagi”, field judul diperbarui pada item yang sedang disusun.
5. Jika ada lebih dari satu kandidat item, agent bertanya sebelum mengubah.
6. Proses berulang sampai semua field lengkap atau pengguna meminta konfirmasi.

### 8.3 Multi-agenda

1. Pesan “besok aku mau Ujian dan Makan” menghasilkan dua aksi `activity.create`.
2. `build_draft` membuat `A1` untuk Ujian dan `A2` untuk Makan.
3. Saran jam untuk tiap item dihitung LLM dan ditandai `suggested`.
4. Pengguna mengubah “A2 jam 12”: hanya `time` pada `A2` yang berubah.
5. Preview akhir menampilkan `A1` dan `A2` dengan sumber masing-masing.
6. Konfirmasi menyimpan dua agenda sekaligus.

### 8.4 Konfirmasi dan pembatalan

1. Tombol ✅ memanggil `ConfirmationLedger.execute`.
2. Ledger menjalankan setiap `activity.create`, lalu melakukan cross-check ke database.
3. Balasan merangkum item yang berhasil dan yang gagal.
4. Draf dihapus dari state.
5. Tombol ❌ atau kedaluwarsa juga menghapus draf tanpa eksekusi.

## 9. Penanganan Kesalahan

- **Acuan item ambigu:** agent bertanya dengan daftar kandidat ref dan judul. Tidak ada perubahan draf.
- **Field tidak dikenali:** agent bertanya field mana yang dimaksud. Tidak ada perubahan draf.
- **Waktu atau tanggal gagal diparse:** agent bertanya ulang format yang diinginkan. Nilai lama tidak ditimpa diam-diam.
- **LLM gagal merespons:** agent tetap memakai aksi yang sudah tervalidasi. Jika field wajib kosong, dipakai pertanyaan fallback ringkas.
- **Sebagian aksi gagal saat konfirmasi:** balasan menyebut item yang berhasil dan gagal secara terpisah. Tidak ada klaim “semua tersimpan”.
- **Draf kedaluwarsa:** state direset tanpa peringatan panjang; pengguna bisa mengulang permintaan.
- **Space restart:** draf hilang karena hanya ada di memori. Tidak ada data yang tertulis atau hilang di database.

## 10. Pengujian

### 10.1 Unit test `agenda_draft.py`

- `build_draft` menghasilkan ref berurutan dari beberapa aksi.
- Sumber field `user` dan `suggested` terbentuk sesuai pesan.
- `apply_edit` mengubah hanya satu field pada satu item.
- Edit ref `A2` tidak menyentuh `A1`.
- Acuan nama ambigu menghasilkan pertanyaan dan tidak mengubah draf.
- `render_draft` menampilkan penanda saran.
- `to_actions` menghasilkan satu `activity.create` per item.

### 10.2 Unit test validator dan decision

- `ref` valid diterima; `ref` dengan format salah ditolak.
- `field_sources` diterima hanya untuk nilai `user`/`suggested`.
- Pertanyaan LLM dipertahankan oleh `normalize_decision`.
- Fallback statis hanya dipakai jika pertanyaan LLM kosong.
- `draft` dari payload LLM ikut ke hasil keputusan.

### 10.3 Unit test service dan handler

- Saat draf aktif, pesan berikutnya tidak memicu eksekusi database.
- Saat proposal dibuat, ledger berisi semua item draf.
- Konfirmasi menulis semua item ke database.
- Batal dan kedaluwarsa tidak menulis apa pun.
- State draft bertahan saat fase `PROPOSED` dan dibersihkan setelah konfirmasi/batal.

### 10.4 Simulasi end-to-end

Simulasi dengan LLM dan database tiruan untuk:

1. Permintaan agenda tanpa detail → pertanyaan natural dari LLM.
2. Alur jogging tiga pesan → satu agenda tersimpan setelah konfirmasi.
3. Permintaan Ujian dan Makan → dua item, edit `A2`, satu konfirmasi menyimpan keduanya.
4. Acuan ambigu → agent bertanya, tidak mengubah data.

### 10.5 Verifikasi penutup

- `.venv\Scripts\python.exe -m unittest discover -s tests -q`
- `.venv\Scripts\python.exe -m compileall -q bot config database nutrition services main.py app.py`

## 11. Kriteria Penerimaan

- Pesan “Aku nangkep kamu ingin mengatur agenda…” tidak lagi muncul saat LLM memberikan pertanyaan sendiri.
- Judul tidak ditanya ulang jika sudah disebut dalam pesan atau draf.
- Dua agenda dalam satu pesan ditampilkan sebagai dua item terpisah.
- Setiap item memiliki ref dan field yang dikenali.
- Perubahan pengguna hanya memengaruhi item dan field yang dituju.
- Saran ditandai jelas dan tidak diklaim sebagai informasi pengguna.
- Tidak ada agenda tersimpan sebelum konfirmasi.
- Setelah konfirmasi, semua item tersimpan ke database dan balasan merangkum hasilnya.

## 12. Status Implementasi

Belum dimulai. Implementasi hanya dilakukan setelah spesifikasi ini ditinjau dan rencana implementasi disetujui.
