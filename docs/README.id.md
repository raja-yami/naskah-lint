> **English:** ringkasan proyek berbahasa Inggris (untuk ForgeHacks) ada di [README.md](../README.md) di root repositori. Dokumen ini adalah README berbahasa Indonesia lengkap; path relatif sudah disesuaikan dari folder `docs/`.

# `naskah-lint`

**Linter kualitas tulisan akademik & alat verifikasi referensi lokal (*local-first*, open-source) untuk mahasiswa Indonesia (dukungan Bahasa Indonesia & Inggris).**

> **Status Proyek Saat Ini (`v0.3`, paket `0.3.0`):** `v0.3` selesai dan dirilis; `v0.4` (`claim_auditor`, `--semantic`, `--report-lang`) aktif sebagai opt-in pada branch `forgehacks-v0.4` (sprint ForgeHacks Desember 2026); lihat [README.md](../README.md) dan [docs/limitations.md](limitations.md).
> Pipeline audit **offline** maupun **verifikasi bibliografi online (`--online`)** sudah berjalan untuk berkas **`.md`**, **`.docx`**, dan **`.pdf`** berbasis teks: ekstraksi struktur & sitasi dasar (APA, Harvard, IEEE), **Anti-AI Slop Linter**, **sinkronisasi sitasi** dua arah, **verifikasi metadata daftar pustaka (`BibVerifier`)** ke Crossref & OpenAlex dengan **`LocalCache` SQLite** (`.naskah-lint/cache.sqlite3`), perintah `verify-refs --manuscript`, serta laporan **Terminal (`Rich`)**, **HTML mandiri**, dan **JSON**.
>
> **Baru di `v0.2a`: Audit Draf Mandiri.** Cukup satu file draf, **tanpa `./refs/` dan 100% offline**: `GROUND-001` menandai paragraf yang memuat klaim empiris atau rujukan studi tanpa sitasi in-text formal, dan `SIM-001` menandai paragraf yang hampir identik antar bagian. Keduanya berupa **petunjuk untuk ditinjau (bukan tuduhan)** dan umumnya berseverity `INFO`.
>
> **Baru di `v0.2b`:** batas entri pustaka PDF yang lebih andal, heading `.docx` tanpa style, isi catatan kaki/akhir `.docx` dan `[^n]` Markdown ikut dibaca untuk sinkronisasi sitasi, cache berversi (`schema_meta`), serta **`GROUND-002`** (opt-in, semua `INFO`): kalimat bersitasi dibandingkan dengan abstrak sumbernya dari OpenAlex/Crossref, dengan *language guardrail*. Yang dikirim ke jaringan hanya DOI/OpenAlex ID, bukan teks naskah.
>
> **Baru di `v0.3` (paket `0.3.0`, dirilis): indeks korpus lokal `./refs/`, `source_grounding`, dan `similarity` lokal.** `naskah-lint index-refs` mengindeks teks PDF di `./refs/` ke `.naskah-lint/refs.sqlite` (100% lokal, inkremental, tanpa OCR) dan `naskah-lint refs-status` menampilkan isinya serta memetakan daftar pustaka naskah ke PDF yang sesuai. **Sejak langkah 6 dan 7, `check --refs-dir <folder>` aktif untuk `source_grounding` dan `similarity`:** indeks disinkronkan otomatis (berkas yang tidak berubah dilewati), lalu kutipan langsung (`GROUND-003`, maksimal `WARNING`) dan angka (`GROUND-004`, `INFO`) pada kalimat bersitasi dicocokkan ke PDF sumbernya. Sitasi yang sumbernya tidak bisa dipetakan atau dibaca (`ambiguous`, `unmatched`, `no_text`, `error`) tidak pernah menjadi temuan; jumlahnya dirangkum sebagai catatan. Sejak langkah 7, `SIM-002` (maksimal `WARNING`) menandai bagian naskah yang teksnya sangat dekat dengan PDF di `./refs/`, termasuk PDF yang tidak disitir. **Belum aktif:** pemeriksaan rumus dan `--refs-dir` pada `verify-refs`. Ketiganya (`GROUND-003`, `GROUND-004`, `SIM-002`) sudah dikalibrasi pada tiga PDF jurnal nyata (9 skenario positif, semua lulus; ambang tidak diubah). Kalimat berbahasa Indonesia yang mengutip PDF berbahasa Inggris bisa menunjuk halaman terdekat yang kurang tepat karena irisan kata lintas bahasa sedikit (lihat `docs/limitations.md`).
>
> Masih berupa stub/roadmap: parser `.tex`, OCR untuk PDF scan, pemeriksaan rumus terhadap PDF di `./refs/`, (audit semantik `--semantic` kini tersedia sebagai opt-in; lihat Langkah 5 dan [docs/limitations.md](limitations.md)).

---

## Daftar Isi

1. [Ringkasan Singkat & Filosofi Proyek](#1-ringkasan-singkat--filosofi-proyek)
2. [Apa yang Dibutuhkan (Prasyarat & Kebutuhan Sistem)](#2-apa-yang-dibutuhkan-prasyarat--kebutuhan-sistem)
3. [Apa yang Bisa Dilakukan vs Apa yang Tidak Bisa Dilakukan](#3-apa-yang-bisa-dilakukan-vs-apa-yang-tidak-bisa-dilakukan)
4. [Saran & Disclaimer Penggunaan AI (Sangat Penting!)](#4-saran--disclaimer-penggunaan-ai-sangat-penting)
5. [Panduan Langkah demi Langkah (Step-by-Step)](#5-panduan-langkah-demi-langkah-step-by-step)
6. [Do's and Don'ts](#6-dos-and-donts)
7. [Saran Penggunaan Berdasarkan Jenis Dokumen](#7-saran-penggunaan-berdasarkan-jenis-dokumen)
8. [Roadmap Pengembangan & Cara Berkontribusi](#8-roadmap-pengembangan--cara-berkontribusi)

---

## 1. Ringkasan Singkat & Filosofi Proyek

Banyak mahasiswa kini memakai AI saat menyusun laporan praktikum, tugas kuliah, makalah, hingga skripsi. Masalah nyata yang paling sering muncul di lapangan bukan sekadar tata bahasa yang kaku, melainkan tiga hal berikut:

1. **AI Slop:** Frasa klise terjemahan (*"di era digital yang berkembang pesat"*, *"memainkan peran penting"*, *"menggarisbawahi pentingnya"*), kata sambung mekanis yang berulang, tanda pisah panjang (`—`) berlebihan, dan ritme kalimat yang terlalu seragam.
2. **Sitasi Fiktif:** AI mengarang nama penulis, tahun terbit, nama jurnal, atau nomor DOI yang sebenarnya tidak pernah ada.
3. **Sitasi Asli tetapi Isinya Karangan:** Penulis dan judul jurnalnya memang nyata, tetapi **kutipan langsung, angka hasil ukur, rumus matematis, atau rangkuman temuan** yang ditulis AI tidak pernah muncul di dalam jurnal aslinya.

**Posisi `naskah-lint`:**
`naskah-lint` adalah **linter kualitas tulisan dan alat verifikasi referensi berbasis *local-first***. Alat ini **BUKAN** alat untuk mengelabui atau mem-bypass detektor AI komersial, dan **BUKAN** alat untuk mempermudah plagiarisme atau memoles tulisan hasil salin-tempel tanpa memahami sumbernya. Seluruh pemrosesan naskah dan PDF rujukan dijalankan secara lokal di komputer Anda sendiri demi menjaga kerahasiaan draf skripsi/penelitian.

---

## 2. Apa yang Dibutuhkan (Prasyarat & Kebutuhan Sistem)

### A. Kebutuhan Wajib (Offline / Dasar)

| Kebutuhan | Keterangan |
| --- | --- |
| **Python 3.11 atau lebih baru** | Dapat dijalankan di Windows, macOS, maupun Linux. |
| **Terminal / Command Line dasar** | PowerShell / Command Prompt (Windows) atau Terminal (macOS/Linux). |
| **File naskah** | Format yang didukung: `.docx` (Word), `.pdf` berbasis teks, dan `.md` (Markdown). `.tex` (LaTeX) masih roadmap. Satu file draf sudah cukup untuk audit v0.2a. |
| **Folder referensi lokal (`./refs/`)** | **Tidak dibutuhkan untuk `check`/`verify-refs`.** Pemeriksaan kutipan, angka, dan kemiripan terhadap PDF asli aktif hanya bila `check --refs-dir <folder>` diberikan (`v0.3`); `index-refs`/`refs-status` membangun dan menampilkan indeks teks lokalnya. Siapkan lebih awal bila Anda memang menyimpan PDF jurnal/e-book yang Anda rujuk. |

Dependensi inti proyek (berlisensi permisif, bebas dependensi AGPL seperti PyMuPDF/`fitz`):
`python-docx`, `pypdf`, `pdfplumber`, `typer`, `rich`, `pydantic`, `PyYAML`, `httpx`, `truststore`, `rapidfuzz`, `rank-bm25`, dan `scikit-learn`.

### B. Kebutuhan Opsional (Hanya untuk Fitur Tambahan)

| Fitur Opsional | Kapan Dibutuhkan | Catatan Privasi |
| --- | --- | --- |
| **Koneksi Internet (`--online`)** | Hanya saat menjalankan verifikasi eksistensi DOI, judul, penulis, dan tahun ke database akademik terbuka (**Crossref** & **OpenAlex**). | Hanya metadata bibliografi (DOI/judul) yang dikirim untuk dicocokkan; **isi naskah Anda tidak pernah diunggah**. |
| **LLM Lokal (misalnya Ollama) atau endpoint OpenAI-compatible (`--semantic`)** | Hanya untuk audit klaim semantik pada tahap v0.4 (`ClaimAuditor`). **Aktif sebagai opt-in** (`check --refs-dir <dir> --semantic`). Tidak butuh paket tambahan (memakai `httpx` inti). | Jika memakai **Ollama** di komputer sendiri, seluruh proses tetap 100% offline. Endpoint selain `localhost` ditolak kecuali dengan flag eksplisit (`--semantic-allow-remote`). |
| **Local Web UI (`[ui]`)** | Opsional jika ingin antarmuka web lokal (roadmap v0.3 via `fastapi`, `uvicorn`, `jinja2`). | Berjalan di `localhost` komputer Anda sendiri. |

---

## 3. Apa yang Bisa Dilakukan vs Apa yang Tidak Bisa Dilakukan

Agar ekspektasi tetap realistis dan jujur secara akademik, berikut batas kemampuan `naskah-lint` (mencakup rancangan penuh v0.1–v0.3):

| Aspek | Yang BISA Dilakukan (`naskah-lint`) | Yang TIDAK BISA Dilakukan (Disclaimer Keterbatasan) |
| --- | --- | --- |
| **Gaya Bahasa & Pola AI** | Mendeteksi frasa klise terjemahan AI, transisi kaku beruntun, sinyal format (*em dash* berlebih, daftar poin berlabel tebal), dan pola panjang kalimat seragam pada naskah Bahasa Indonesia & Inggris lewat aturan YAML bawaan di `src/naskah_lint/rules/`. | **Tidak bisa menjamin skor 0% pada detektor AI komersial** (seperti Turnitin AI Writing atau GPTZero), karena detektor tersebut bersifat probabilistik dan sering memicu *false positive* pada tulisan formal manusia. |
| **Sinkronisasi Sitasi** | Mengecek kesesuaian antara **sitasi in-text formal** (penulis-tahun atau nomor) dan daftar pustaka: sitasi menggantung (`CITE-001`), entri daftar pustaka yang tidak ditemukan sebagai sitasi in-text formal (`CITE-002`), dan lainnya. Isi catatan kaki/akhir `.docx` dan definisi `[^n]` Markdown dibaca (sejak v0.2b); sitasi di dalamnya (APA, gaya hukum "Nama, Judul, Penerbit, Kota, Tahun, hlm. N", `Ibid.`, `Op. cit.`/`Loc. cit.`) dihitung di paragraf perujuk. `CITE-002` turun ke `INFO` hanya bila naskah punya penanda catatan kaki yang isinya tidak terbaca. | Tidak mengoreksi secara otomatis gaya selingkung khusus tiap prodi/kampus. Isi catatan kaki PDF tidak terbaca. Catatan yang hanya berisi URL atau tidak memuat penulis dan tahun tidak menghasilkan sitasi. |
| **Audit Draf Mandiri (`v0.2a`, offline, tanpa `./refs/`)** | `GROUND-001`: menandai paragraf dengan klaim empiris/rujukan studi ("penelitian menunjukkan...", persentase, angka besar) tanpa sitasi in-text formal. `SIM-001`: menandai paragraf yang hampir identik antar bagian, satu temuan per pasangan paragraf. Data/hasil sendiri, rujukan silang (Tabel/Gambar), rujukan hukum (Pasal/Putusan), serta bagian yang dikecualikan profil (misalnya Abstrak, Kesimpulan, Metode, Prosedur) tidak ditandai. | **Heuristik, bukan bukti.** Hanya mengecek ada/tidaknya sitasi, bukan apakah sumbernya benar mendukung klaim. Paragraf yang punya satu sitasi dianggap tercakup; catatan kaki hanya menahan temuan bila isinya memuat sitasi (catatan penjelasan saja tidak menahan). Pada PDF, penanda catatan kaki tidak terdeteksi sehingga temuan dibatasi `INFO`. Naskah tanpa sitasi yang terbaca hanya menghasilkan satu catatan tingkat dokumen. |
| **Keabsahan Referensi Online** | Memverifikasi keaslian judul, penulis, tahun, dan DOI ke database akademik terbuka (**Crossref** & **OpenAlex**) dengan cache SQLite lokal. | Tidak bisa memverifikasi naskah lokal internal kampus, laporan kerja praktik tak terindeks, atau artikel yang tidak memiliki metadata terbuka. |
| **Anti-Fiktif Isi Referensi** *(`v0.3`, sebagian aktif lewat `--refs-dir`)* | `GROUND-003`: kutipan langsung bersitasi yang tidak ditemukan (atau hanya mirip) di PDF sumbernya di `./refs/` (maksimal `WARNING`). `GROUND-004`: angka pada kalimat bersitasi yang tidak ada di teks PDF sumbernya (`INFO`). Pemeriksaan rumus belum ada. | **Tidak bisa memverifikasi buku cetak fisik atau jurnal berbayar jika file PDF aslinya tidak Anda sediakan di `./refs/`.** Sumber yang tidak terpetakan ke tepat satu PDF bisa dibaca dilewati dan dirangkum sebagai "tidak bisa diverifikasi", bukan temuan salah. |
| **Kemiripan Teks (Plagiarisme)** | **Aktif (`v0.2a`):** duplikasi internal antar paragraf dalam satu naskah (`SIM-001`). **Aktif dengan `check --refs-dir` (`v0.3`, `SIM-002`):** kemiripan lokal (*patchwriting* / salin-tempel mentah) terhadap koleksi PDF di `./refs/`. | **Tidak bisa menggantikan pengecekan plagiarisme global** berbasis indeks miliaran halaman web dan repositori universitas seperti **Turnitin** atau **iThenticate**. `SIM-002` hanya membandingkan dengan PDF yang Anda taruh sendiri di `./refs/`. |
| **Penilaian Ilmiah** | Memberi bukti objektif baris/paragraf bermasalah agar penulis melakukan peninjauan ulang. | **Tidak bisa menilai kedalaman orisinalitas ilmiah, kebaruan riset, atau validitas metodologi penelitian.** Keputusan akhir tetap pada penulis dan dosen pembimbing. |

> Baca rincian lengkap keterbatasan teknis di [docs/limitations.md](limitations.md).

---

## 4. Saran & Disclaimer Penggunaan AI (Sangat Penting!)

### A. Saran Pemilihan AI: Prioritaskan AI dengan Fitur *Folder / Workspace Access*

Jika Anda menggunakan AI sebagai asisten pendamping menulis atau menyunting naskah, **sangat disarankan memakai AI agent atau IDE yang memiliki akses langsung ke folder lokal (*workspace / filesystem access*)**—seperti **Google Antigravity**, **Kiro**, **Claude Code**, atau tool agentic serupa—dibandingkan sekadar memakai antarmuka chat web biasa.

Mengapa demikian? Karena ada tiga kemampuan teknis yang dibutuhkan agar AI aman dipakai dalam konteks akademik:

1. **Folder / File Accessing:**
   AI dapat membaca langsung file PDF jurnal asli di dalam folder `./refs/`, membaca draf naskah lokal Anda, dan membaca daftar aturan di `src/naskah_lint/rules/`. AI tidak perlu "mengira-ngira" isi jurnal dari ingatannya.
2. **Terminal / CLI Execution:**
   AI dapat menjalankan perintah `naskah-lint` langsung di terminal workspace, membaca hasil audit terstruktur (terminal/JSON), lalu menunjukkan bagian mana yang keliru berdasarkan bukti nyata dari laporan audit.
3. **Context Grounding:**
   Dengan membaca file PDF lokal di `./refs/` secara langsung, Anda dapat memaksa AI untuk mengutip, meringkas, dan menurunkan rumus **hanya dari file sumber yang benar-benar ada di workspace lokal**, disertai nomor halaman dan kutipan asli—bukan dari parameter/memori model yang rawan halusinasi.

### B. Hal yang AI Boleh vs Tidak Boleh Lakukan Saat Membantu Menulis

| Boleh Dilakukan AI (Pendampingan Sehat) | TIDAK Boleh Dilakukan AI (Berisiko Pelanggaran Akademik) |
| --- | --- |
| Membaca PDF di `./refs/` untuk membantu Anda menemukan halaman yang memuat definisi, angka, atau rumus tertentu. | Mengarang sitasi, DOI, angka pengukuran laboratorium, data responden, atau rumus tanpa bukti file sumber asli. |
| Menjalankan `naskah-lint` untuk menandai kalimat klise, transisi kaku, atau sitasi yang belum sinkron. | Menulis seluruh Bab I–V, analisis data, atau kesimpulan penelitian tanpa proses berpikir dan verifikasi Anda sendiri. |
| Membantu memperbaiki ejaan EYD V, kejelasan struktur paragraf, dan variasi kalimat dari draf yang sudah Anda tulis. | Menyalin-tempel hasil parafrase mentah dari PDF sumber tanpa mencantumkan sitasi atau tanpa memahami maknanya. |

### C. Disclaimer Akademik

- **Patuhi selalu pedoman etika penggunaan AI di perguruan tinggi, fakultas, atau program studi Anda masing-masing.** Beberapa mata kuliah atau pembimbing melarang penggunaan AI generatif untuk penyusunan draf; gunakan hanya sesuai batas yang diizinkan (misalnya sebatas penyuntingan ejaan atau pengecekan kelengkapan sitasi).
- Semua hasil audit `naskah-lint` maupun saran perbaikan dari AI **bersifat alat bantu pendukung**. Penulis tetap bertanggung jawab penuh atas keabsahan data penelitian, penurunan rumus, ketepatan kutipan, dan isi karya ilmiah yang dikumpulkan atau dipublikasikan.

---

## 5. Panduan Langkah demi Langkah (Step-by-Step)

> **Catatan Status Saat Ini:** Perintah `naskah-lint check` (untuk `.md`, `.docx`, dan `.pdf` berbasis teks, termasuk `--online` dengan cache SQLite lokal), `naskah-lint verify-refs --manuscript <file>`, `naskah-lint init`, `naskah-lint index-refs` dan `naskah-lint refs-status` (indeks teks PDF `./refs/`, v0.3 langkah 5), `check --refs-dir` (`source_grounding` dan `similarity`, v0.3 langkah 6 dan 7), `--help`, dan `--version` sudah berjalan. Audit draf mandiri (`GROUND-001`, `SIM-001`) sudah berjalan otomatis pada `check` sesuai profil. `GROUND-002` bawaannya mati dan bisa dicoba per run dengan `--abstract-grounding` (tahap kalibrasi, semua `INFO`). Pemeriksaan rumus, parser `.tex`, OCR untuk PDF scan, serta flag `--semantic` (`claim_auditor`, `v0.4`) masih berupa stub/roadmap; `--refs-dir` pada `verify-refs` masih diabaikan (folder tidak dibaca). Lihat [Roadmap](#8-roadmap-pengembangan--cara-berkontribusi).

### Langkah 1: Persiapan & Instalasi

Pastikan Python 3.11+ sudah terpasang (`python --version`), lalu clone repositori dan buat *virtual environment*:

```bash
git clone https://github.com/raja-yami/naskah-lint.git
cd naskah-lint

# Buat dan aktifkan virtual environment
python -m venv .venv
```

Aktifkan `.venv`:
- **Windows (PowerShell):** `.venv\Scripts\Activate.ps1`
- **macOS / Linux:** `source .venv/bin/activate`

Pasang paket dalam mode editable:

```bash
pip install -e .
```

*(Opsional jika memakai `uv`: `uv pip install -e .`. Untuk kontributor pengembang tambahkan `.[dev]`. Extra `.[semantic]` kini kosong dan hanya dipertahankan agar perintah lama tetap jalan; audit semantik v0.4 tidak butuh paket tambahan.)*

Cek apakah CLI sudah terbaca:

```bash
naskah-lint --help
```

### Langkah 2: Menyiapkan Struktur Kerja Naskah

Di folder proyek tulisan Anda, jalankan inisialisasi awal:

```bash
naskah-lint init
```

Perintah tersebut menyiapkan folder `./refs/` dan file konfigurasi awal `.naskah-lint.yaml`. Setelah itu:
1. Simpan file draf Anda (misalnya `skripsi_bab1.docx`, `makalah.tex`, atau `laporan.md`) di folder kerja lokal Anda.
2. Kumpulkan seluruh file PDF jurnal atau buku asli yang benar-benar Anda rujuk ke dalam folder `./refs/`.
3. Pastikan folder draf dan `./refs/` tidak terunggah ke GitHub publik (sudah dilindungi oleh `.gitignore` bawaan repositori ini).

### Langkah 3: Menjalankan Pemeriksaan Cepat (Offline — Aktif di v0.1 dan v0.2a)

Untuk pemeriksaan lokal tanpa koneksi internet dan tanpa folder `./refs/` (Anti-AI Slop, Sinkronisasi Sitasi, dan **Audit Draf Mandiri** `GROUND-001`/`SIM-001`) pada file `.md`, `.docx`, atau `.pdf` berbasis teks:

```bash
naskah-lint check draf_anda.docx --profile skripsi --lang auto
```

Pada `--lang auto` (bawaan), bahasa naskah dideteksi otomatis secara offline; bila terdeteksi Indonesia atau Inggris, hanya aturan bahasa itu yang dijalankan (bila ragu, semua aturan dijalankan). Anda dapat menambahkan `--lang id` atau `--lang en` untuk memaksa satu bahasa, serta `--html laporan_audit.html` atau `--json laporan_audit.json` untuk menyimpan hasil laporan:

```bash
naskah-lint check draf_anda.docx --profile skripsi --html laporan_audit.html --json laporan_audit.json
```

### Langkah 4: Audit dengan Verifikasi Referensi Online (`--online`) & `./refs/` *(Tahap B aktif; `./refs/` di v0.3)*

*(Catatan: Flag `--online` dan `verify-refs --manuscript` sudah aktif di **Tahap B** dengan cache SQLite lokal di `.naskah-lint/cache.sqlite3`. `--online` hanya mengirim metadata daftar pustaka (DOI/judul/penulis/tahun), tidak pernah isi naskah. Pencocokan kutipan/angka ke PDF di `./refs/` aktif lewat `check --refs-dir` (**v0.3 langkah 6**, lihat bagian `./refs/` di bawah).)*

**Identitas dan kredensial jaringan (opsional, dari variabel lingkungan):**

| Variabel | Fungsi | Bila tidak diatur |
| :--- | :--- | :--- |
| `NASKAH_LINT_MAILTO` | Alamat email Anda; ditambahkan sebagai `mailto:<alamat>` di User-Agent dan parameter `mailto` ke Crossref/OpenAlex (antrean *polite pool*). | User-Agent hanya `naskah-lint/<versi> (<URL repo>)`, tanpa email. |
| `OPENALEX_API_KEY` | Kunci API OpenAlex; dikirim sebagai parameter `api_key` **hanya ke OpenAlex**. Tidak pernah ditulis ke log, laporan, cache, atau pesan error. | Tetap jalan tanpa kunci (kuota anonim). |

Yang dikirim ke jaringan: DOI entri daftar pustaka (verifikasi `BibVerifier`); judul, nama penulis, dan tahun **hanya** untuk entri tanpa DOI dan **hanya bila Anda menambahkan `--title-search`**, serta DOI/OpenAlex ID untuk pengambilan abstrak (`AbstractFetcher`, dipakai `GROUND-002`). Yang **tidak pernah** dikirim: teks paragraf, kalimat, atau berkas naskah Anda.

**Entri tanpa DOI dan `--title-search` (v0.3, opt-in).** *Perubahan perilaku dibanding v0.2:* di v0.2 `--online` otomatis mencari judul entri tanpa DOI; sejak v0.3 `--online` **tidak lagi** mengirim entri tanpa DOI ke jaringan. Entri itu dilewati sepenuhnya, termasuk di mode offline: tanpa `--title-search`, hasil pencarian judul yang pernah tersimpan di cache **tidak dibaca** (hanya cache berbasis DOI yang dipakai). Entri tanpa DOI yang dilewati dirangkum dalam **satu catatan** (`N entri tanpa DOI dilewati ...`), bukan satu temuan per entri. Tambahkan `--title-search` (di `check` dan `verify-refs`, butuh `--online`) untuk mencari judulnya pada run itu saja; profil YAML tidak diubah.

Aturan `--title-search`: maksimal 25 pencarian per run (anggaran terpisah dari anggaran 300 permintaan; ubah lewat `thresholds.title_search_max_searches` di profil); judul entri harus terbaca dan minimal 3 kata; kandidat harus punya kemiripan judul >= 90 **dan** bukti pendukung (tahun sama atau nama belakang penulis cocok), serta penulis tidak boleh bertentangan. Kandidat lemah, judul yang meleset jauh, atau nama jurnal ditolak tanpa memicu `BIB-002`/`BIB-003`/`BIB-004`, dan hasilnya dilaporkan sebagai `BIB-001` `WARNING` ("tidak ada kecocokan kuat"). Temuan dari jalur ini **tidak pernah `ERROR`** (paling tinggi `WARNING`). Hasil `not_found` di-cache hanya bila Crossref **dan** OpenAlex sama-sama menjawab tanpa galat, dengan TTL 1 hari (hasil DOI: 7 hari).

```bash
naskah-lint check draf_anda.docx --profile skripsi --online --title-search
```

Untuk audit lengkap beserta verifikasi metadata DOI/judul/tahun/penulis ke Crossref & OpenAlex dan penyimpanan laporan HTML:

```bash
naskah-lint check draf_anda.docx --profile skripsi --online --html laporan_audit.html
```

Untuk mencoba `GROUND-002` (relevansi kalimat bersitasi terhadap abstrak sumber) pada satu run tanpa mengubah YAML profil, tambahkan `--abstract-grounding`. Fitur ini masih tahap kalibrasi: semua temuan `INFO`, dan hanya entri pustaka ber-DOI yang punya abstrak, sehingga naskah dengan rujukan tanpa DOI (umum pada jurnal Indonesia) hampir tidak menghasilkan temuan. Tanpa `--online`, hanya abstrak yang sudah ada di cache lokal yang dipakai dan tidak ada permintaan jaringan.

```bash
naskah-lint check draf_anda.docx --profile skripsi --online --abstract-grounding
```

Untuk memeriksa daftar pustaka naskah secara terpisah (memakai cache lokal, atau tambahkan `--online` untuk kueri Crossref & OpenAlex):

```bash
naskah-lint verify-refs --manuscript draf_anda.docx --online
```

#### Mengindeks Folder `./refs/` (`index-refs`, `v0.3` langkah 5)

> **Status jujur:** perintah ini **membangun dan memeriksa indeks teks lokal**. Indeks dipakai oleh `check --refs-dir` (yang menyinkronkannya otomatis, sehingga `index-refs` manual hanya perlu untuk melihat hasilnya atau memakai `refs-status`), belum oleh `verify-refs`. Kemiripan lokal (`similarity`, langkah 7) memakai indeks ini juga; pemeriksaan rumus belum ada. Semua proses 100% lokal: tidak ada PDF atau teks yang dikirim ke jaringan, dan tidak ada OCR.

```bash
naskah-lint index-refs                       # indeks ./refs -> .naskah-lint/refs.sqlite
naskah-lint index-refs --refs-dir pdf_saya --index-db .naskah-lint/refs.sqlite
naskah-lint index-refs --force               # indeks ulang semua PDF
naskah-lint refs-status                      # status indeks + selisih dengan isi folder (hanya baca)
naskah-lint refs-status --manuscript draf_anda.docx   # + pemetaan daftar pustaka ke PDF
```

- **Inkremental.** Cek cepat memakai `size` + `mtime_ns`; `sha256` hanya dihitung untuk berkas yang berubah, dan berkas yang hanya berganti waktu ubah tidak diekstrak ulang. Berkas yang diganti nama dipindahkan di indeks tanpa ekstraksi ulang, berkas yang dihapus dari folder dibersihkan, dan semua PDF diindeks ulang bila versi ekstraktor/parameter chunking berubah (`extractor_version`) atau dengan `--force`. Dua PDF berisi sama hanya diindeks sekali (yang kedua dilaporkan sebagai `INFO`).
- **PDF pindai** (tanpa lapisan teks) dicatat `status='no_text'` dan dilaporkan sebagai ringkasan `INFO`; OCR belum didukung. PDF yang gagal dibuka dicatat `status='error'` tanpa menghentikan berkas lain.
- **Satu `--index-db` per `--refs-dir`.** Sinkronisasi (juga yang otomatis di `check --refs-dir`) menghapus entri indeks yang path-nya tidak ada di folder yang sedang diberikan. Jangan memakai `refs.sqlite` yang sama untuk dua folder berbeda: korpus pertama akan terhapus dari indeks (PDF aslinya aman), dan path relatif yang sama saling menimpa. Gunakan `--index-db` terpisah per folder, mis. `naskah-lint index-refs --refs-dir drafts/corpus_teman --index-db .naskah-lint/refs_teman.sqlite`, lalu pakai pasangan flag yang sama di `check`. Menggabungkan indeks belum didukung. Taruh PDF milik orang lain di folder yang di-ignore git (mis. `drafts/`) dan jangan bagikan laporan yang memuat `evidence` dari berkas itu. Lihat [`docs/limitations.md`](limitations.md).
- **Penyimpanan.** `.naskah-lint/refs.sqlite` terpisah dari `cache.sqlite3` (Crossref/OpenAlex) dan punya `schema_meta` sendiri: `source_docs`, `source_chunks` (paragraf ~800 karakter, overlap ~100, dengan rentang halaman dan posisi karakter), dan `source_chunks_fts` (FTS5, `unicode61 remove_diacritics 2`). Bila SQLite tidak punya FTS5, pencarian otomatis memakai BM25 di memori (`rank-bm25`) dengan kontrak hasil yang sama.
- **Pemetaan daftar pustaka ke PDF** (`refs-status --manuscript`), berurutan: (1) override eksplisit di `refs/index.yaml`; (2) DOI atau judul entri yang tertulis di dua halaman awal PDF; (3) konvensi nama berkas `penulis-tahun.pdf` (mis. `sari-2020.pdf`, `Dewan_Energi_Nasional_2023.pdf`). Bila lebih dari satu PDF cocok, hasilnya *ambigu* dan tidak ditebak.

  ```yaml
  # refs/index.yaml (opsional; kunci = kunci sitasi seperti di naskah, atau DOI)
  version: 1
  map:
    sari2020: sari-laju-reaksi.pdf
    10.1016/j.example.2020.01.001: jurnal/lain.pdf
  ```

#### Memeriksa Kutipan, Angka, dan Kemiripan terhadap PDF (`check --refs-dir`, `v0.3` langkah 6 dan 7)

```bash
naskah-lint check draf_anda.docx --profile skripsi --refs-dir ./refs
naskah-lint check draf_anda.docx --refs-dir pdf_saya --index-db .naskah-lint/refs.sqlite
```

- **Aktivasi.** Hanya bila `--refs-dir` diberikan secara eksplisit (folder tidak dibaca otomatis, dan tanpa flag ini perilaku `check` tidak berubah). `check` lebih dulu menyinkronkan indeks `refs.sqlite` secara inkremental (berkas yang tidak berubah dilewati tanpa ekstraksi ulang), lalu memetakan tiap sitasi ke PDF (`refs/index.yaml`, DOI/judul di halaman awal, nama berkas `penulis-tahun`) dan menjalankan `source_grounding` serta `similarity` (satu kali sinkronisasi untuk keduanya). Profil dapat menonaktifkan masing-masing dengan `checks.source_grounding: false` atau `checks.similarity: false`. Semua 100% lokal.
- **`GROUND-003` (`WARNING`, tidak pernah `ERROR`).** Kutipan langsung (`"..."`, `“...”`, atau blok kutipan Markdown/`.docx`) bersitasi yang tidak ditemukan di PDF sumber. Pencocokan memakai teks yang dinormalisasi (huruf kecil, tanpa aksen/tanda baca/spasi) sehingga pemenggalan kata lintas baris, variasi tanda kutip, dan spasi ganda tidak jadi masalah; potongan indeks yang tumpang-tindih digabung kembali berdasarkan posisi `char_start` sehingga kutipan yang melintasi batas potongan tetap ketemu tanpa menggandakan teks overlap. Elipsis (`...`, `…`) dan `[...]` memecah kutipan menjadi bagian yang dicocokkan **secara berurutan dan tidak tumpang-tindih di satu sumber** (fragmen berulang membutuhkan kemunculan terpisah). Hasilnya dibedakan: *mirip tetapi tidak identik* (kemiripan >= 85%, `evidence.match = approximate`) atau *tidak ditemukan* (`not_found`). `evidence` memuat kutipan, kunci sitasi, berkas PDF, kemiripan, serta halaman dan cuplikan potongan terdekat.
- **`GROUND-004` (`INFO`).** Angka kuantitatif (angka bertanda negatif, persen/satuan, desimal, ribuan, bilangan bulat >= 10) pada kalimat bersitasi yang tidak ada di teks PDF sumber. Format dinormalisasi lintas bahasa (`12,5%` cocok dengan `12.5%`; `1.500` cocok dengan `1,500`; tanda minus ASCII `-` dan Unicode `−` U+2212 disetarakan dan dibedakan dari nilai positif) dan angka dicari langsung di seluruh potongan dokumen (bukan lewat pencarian teks yang tidak lintas bahasa). Rentang seperti `10-12`, tahun, tanggal (termasuk format ISO `YYYY-MM-DD`), nomor halaman/bab/gambar/tabel, penanda sitasi, dan angka positif satu digit tanpa satuan dijaga agar tidak salah diperlakukan sebagai angka negatif/klaim. **Migrasi metrik:** kunci lama `source_grounding_number_verified` dihapus tanpa alias dan diganti `source_grounding_number_present_lexical`, yang **hanya menyatakan kemunculan leksikal token angka** (tidak menilai variabel, satuan, atau makna). Pada laporan Terminal dan HTML, metrik ini ditampilkan sebagai **"Angka ditemukan secara leksikal"**. Pesannya menyebut bahwa angka bisa berada di tabel/gambar atau merupakan hasil hitungan penulis.
- **Tidak bisa diverifikasi bukan temuan salah.** Sumber yang hasil pemetaannya `ambiguous` (lebih dari satu entri daftar pustaka berbagi kunci/alias yang sama, atau lebih dari satu PDF cocok), `unmatched`, `missing_file` (berkas di `index.yaml` tidak ada), `no_text` (PDF pindai), atau `error` tidak pernah memicu `GROUND-003`/`GROUND-004`; benturan kunci/alias tidak pernah diselesaikan dengan memilih entri pertama atau fallback nama berkas. Jumlah dan kategorinya dirangkum dalam satu catatan beserta saran menjalankan `naskah-lint refs-status --manuscript <naskah>` atau melengkapi `refs/index.yaml`. Kalimat yang mengutip beberapa sumber, dengan sebagian tidak bisa diverifikasi, juga dilewati.
- **Ekstraksi struktural tabel DOCX dan batas PDF.** Untuk `.docx`, tabel body diekstrak secara struktural ke `Document.metadata["tables"]` (mempertahankan urutan, posisi `after_paragraph`, isi sel termasuk baris baru dan `|`, membedakan sel kosong `""` dari slot gabung `null`, serta menandai tabel bersarang/gagal sebagai `partial`/`failed`) dan dirangkum secara aman (tanpa isi sel mentah) pada `metrics["docx_tables"]` di JSON, Terminal, dan HTML (*"Tabel DOCX: X dari Y terbaca lengkap, Z parsial, W gagal"*). Isi sel tidak dicampur ke teks prosa, penghitung kata, sitasi, daftar pustaka, maupun linter gaya bahasa, dan **tidak** berarti isi sel telah diverifikasi. Kotak teks serta header/footer DOCX tidak diekstrak. Untuk naskah PDF berbasis teks, `src/naskah_lint/parsers/pdf_parser.py::PdfParser.parse()` dipakai; untuk PDF sumber di `./refs/`, `extract_pdf_pages()` dipakai—keduanya memiliki risiko urutan kolom, lapisan teks rusak, tabel PDF tanpa struktur sel, dan PDF scan tanpa OCR (lihat [docs/limitations.md](limitations.md)).
- **`SIM-002` (`similarity`, maksimal `WARNING`, tidak pernah `ERROR`).** Menandai bagian naskah yang teksnya sangat dekat dengan PDF di `./refs/`, **termasuk PDF yang tidak disitir** (salah satu gunanya justru menemukan teks yang terlalu dekat dengan berkas sumber atau lupa disitir). Dua tahap dan 100% lokal: naskah dipecah menjadi segmen kalimat (~45 kata), kandidat potongan diambil dari seluruh PDF berstatus `ok` lewat `RefsIndex.search()` (FTS5 atau BM25, 8 kandidat per segmen), lalu tiap kandidat dinilai ulang pada jendela tiga potongan berurutan dengan skor yang sama di kedua mesin: `skor = 0,5 × containment + 0,5 × fuzzy`, dengan *containment* = porsi shingle 4 kata segmen yang ada di jendela dan *fuzzy* = `rapidfuzz.partial_ratio` pada teks ternormalisasi (dihitung hanya bila containment >= 0,1). Salinan utuh ~1,0, satu-dua kata diganti ~0,9, parafrase yang sungguh berbeda < 0,4. Ambang profil `skripsi`: `INFO` >= 0,55 (`local_similarity_info`), `WARNING` >= 0,72 (`local_similarity_warning`); bila PDF-nya sudah disitir pada paragraf yang sama (`evidence.cited = true`), `WARNING` baru mulai 0,90 (`local_similarity_cited_warning`) dan di bawahnya `INFO`. Profil `makalah`: 0,60 / 0,78 / 0,92; `laporan_praktikum`: 0,65 / 0,82 / 0,94. **Dilewati:** judul, daftar pustaka, blok kutipan, segmen di bawah 25 token (`similarity_min_words`) atau sebagian besar angka/simbol (rumus, tabel), dan kutipan langsung bertanda kutip (`"..."`, “...”) yang kalimatnya bersitasi (kutipan bertanda kutip TANPA sitasi tetap dibandingkan). PDF `no_text`/`error` tidak punya teks sehingga tidak mengganggu. `evidence` memuat `source_file`, `page_start`/`page_end`, `similarity`, `containment`, `fuzzy`, `cited`, `cited_keys`, `segments_matched`, dan `source_snippet`. Satu temuan per pasangan (paragraf, PDF) dengan segmen terbaik; batas `similarity_max_issues` (25). Pesannya faktual ("Kemiripan teks tinggi dengan berkas referensi lokal") dan ini **petunjuk untuk ditinjau, bukan penilaian plagiarisme**: istilah baku, definisi umum, atau teks yang memang Anda tulis untuk sumber itu juga bisa bernilai tinggi.
- **Dua korpus sekaligus (`scripts/audit_dua_pass.py`, skrip pembungkus, bukan bagian paket).** Satu `check` tetap hanya membaca satu `--refs-dir`/`--index-db`. Bila Anda punya korpus kedua (mis. PDF kiriman teman) yang hanya ingin dibandingkan lewat `SIM-002`, skrip ini menjalankan `check` dua kali dan menggabungkan JSON-nya, tanpa menyentuh kode inti dan tanpa menggabungkan indeks:
  ```bash
  python scripts/audit_dua_pass.py draf_anda.docx --profile skripsi --lang id
  python scripts/audit_dua_pass.py draf_anda.docx --online --title-search --out drafts/hasil.json
  # bawaan: --refs-dir drafts/corpus --index-db .naskah-lint/refs.sqlite
  #         --refs-dir-teman drafts/corpus_teman --index-db-teman .naskah-lint/refs_teman.sqlite
  ```
  - **Pass A (`ref_pool: "baseline"`).** `check` penuh pada korpus baseline dengan flag Anda (`--profile`, `--lang`, `--rules-dir`, `--online`, `--title-search`, `--abstract-grounding`, `--semantic`, `--cache-db`). Seluruh temuan dipertahankan.
  - **Pass B (`ref_pool: "teman"`).** Korpus tambahan, **selalu 100% lokal**: `--online`, `--title-search`, `--abstract-grounding`, `--semantic`, dan `--cache-db` tidak pernah diteruskan. Hanya temuan `SIM-*` yang diambil; temuan grounding, sitasi, dan lainnya dibuang karena PDF teman bukan sumber yang Anda sitasi. Skrip menolak jalan bila kedua folder atau kedua `--index-db` sama.
  - **Keluaran.** Satu JSON (bawaan `drafts/<naskah>-dua-pass.json`) berisi `passes`, `summary` (`by_pool`, `by_severity`, `by_rule`), dan `issues` yang masing-masing punya `ref_pool`, ditambah ringkasan terminal. Skor `SIM-002` tidak diperingkat lintas korpus. Temuan `teman` memuat cuplikan PDF orang lain di `evidence.source_snippet`, jadi **jangan bagikan berkasnya**. Tes: `tests/test_audit_dua_pass_script.py`.
- **Belum aktif:** pemeriksaan rumus. Batas jumlah temuan: `thresholds.source_grounding_max_issues` (30); kutipan di bawah `source_grounding_min_quote_words` (5 kata) dan kutipan berbahasa lain dari PDF sumber (terjemahan) dilewati. Keterbatasan lengkap ada di `docs/limitations.md`.

### Langkah 5: (Opsional) Audit Rangkuman/Klaim Semantik Lokal dengan Ollama

> **Status:** `--semantic` aktif sebagai opt-in (sprint ForgeHacks v0.4) dan butuh `--refs-dir`. Tanpa `--semantic` tidak ada panggilan LLM. Hasilnya berupa pertanyaan untuk memeriksa sumber sendiri, bukan vonis, dan belum ada evaluasi akurasi; baca [docs/limitations.md](limitations.md) sebelum mengandalkannya.

Bila Anda menjalankan server **Ollama** secara lokal di komputer Anda (misalnya model `llama3.1:8b`), flag `--semantic` mengaudit kalimat bersitasi terhadap potongan PDF di `./refs/` (tanpa paket tambahan; kalimat naskah dan potongan PDF hanya dikirim ke `localhost` secara bawaan). Endpoint remote yang kompatibel dengan OpenAI butuh `--semantic-provider openai --semantic-model <model> --semantic-base-url <url> --semantic-allow-remote`, dan kunci API dibaca hanya dari variabel lingkungan `NASKAH_LINT_LLM_API_KEY`; ingat bahwa kalimat klaim dan potongan PDF akan terkirim ke server itu. Opsi lain: `--max-claims` (bawaan 10), `--semantic-timeout` (bawaan 30 detik), `--semantic-db`, dan `--report-lang id|en`. Temuan: `CLAIM-001` (`contradicted`, `WARNING`), `CLAIM-002` (`unsupported`, `INFO`), `CLAIM-003` (`partially_supported`, `INFO`), dan `CLAIM-000` `ABSTAIN (Insufficient Evidence)` (`INFO`) bila bukti tidak cukup, sumber ambigu, atau model/endpoint gagal. Contoh dan hasil nyata ada di [README.md](../README.md) dan [demo/README.md](../demo/README.md):

```bash
naskah-lint check draf_anda.docx --profile skripsi --refs-dir ./refs --semantic
```

### Langkah 6: Membaca Hasil Laporan & Menindaklanjuti Temuan

1. Buka hasil laporan di terminal atau buka file `laporan_audit.html` di browser lokal Anda.
2. Fokus terlebih dahulu pada temuan tingkat `critical` / `error` (misalnya sitasi yang tidak ada di daftar pustaka, DOI tidak valid, atau kutipan/rumus yang tidak cocok dengan PDF di `./refs/`; catatan: `GROUND-003` maksimal `WARNING` karena artefak ekstraksi PDF bisa menyebabkan false alarm).
3. Untuk temuan `warning` / `info` dari *slop linter*, baca kembali kalimat yang ditandai dan perbaiki secara manual agar argumen lebih konkret, spesifik, dan sesuai suara tulisan Anda sendiri.
   - **`GROUND-001`** adalah **heuristik pola, bukan verifikasi sumber**: artinya "paragraf ini memuat klaim/angka yang tampak berasal dari sumber lain tetapi tidak ada sitasi in-text formal di paragraf yang sama". Pemeriksa tidak tahu apakah angka itu hasil Anda sendiri, apakah sitasinya ada di paragraf lain, atau apakah sumber yang dikutip benar mendukung klaim. Tambahkan sitasi bila klaim itu bukan milik Anda. **Abaikan bila itu data penelitian Anda sendiri.** Jika muncul satu catatan tingkat dokumen, artinya belum ada sitasi yang terbaca di naskah (belum ada sitasi, atau gaya sitasinya belum dikenali), dan itu **bukan tanda bahwa naskah aman**.
   - **`GROUND-003`** artinya "kutipan langsung ini tidak ditemukan (atau hanya mirip) di PDF sumbernya". Buka halaman yang ditunjuk `evidence`, lalu salin kutipan persis atau hilangkan tanda kutip bila itu parafrasa. **`GROUND-004`** artinya "angka ini tidak ada di teks PDF sumber"; cek tabel/gambar sumber, atau tulis bahwa angka itu hasil olahan Anda.
   - **`SIM-001`** artinya "paragraf ini hampir sama dengan paragraf lain". Gabungkan atau hapus salah satunya, kecuali pengulangan itu disengaja.
   - **`SIM-002`** artinya "bagian ini sangat mirip dengan PDF di `./refs/`" (cek `evidence.source_file`, halaman, dan `cited`). Bila Anda memang mengambil kata-kata sumber, beri tanda kutip, sitasi, dan halaman; bila parafrasa, tulis ulang lebih jauh dan sitasi. Ini bukan vonis plagiarisme dan tidak menggantikan Turnitin/iThenticate.
   - Batas jumlah temuan dan ambang dapat diatur lewat `thresholds` di profil (`internal_max_issues`, `internal_dup_min_overlap`, dst.).
4. Jika memakai AI agent dengan akses folder (seperti Google Antigravity, Kiro, atau Claude Code), minta AI membuka file PDF terkait di `./refs/` beserta nomor halamannya sebelum merevisi klaim atau rumus.

---

## 6. Do's and Don'ts

### Do's (Lakukan)

- **Simpan semua PDF sumber asli di `./refs/` sejak awal menulis.** Jangan menunda pengumpulan referensi hingga bab akhir.
- **Selalu verifikasi rumus, satuan, dan angka statistik langsung ke halaman PDF aslinya** apabila rumus atau ringkasan awal berasal dari AI.
- **Gunakan peringatan *slop linter* sebagai bahan refleksi substansi:** tanyakan pada diri sendiri *"Apakah kalimat ini sudah menyebut fakta/metode yang jelas, atau hanya pengisi kalimat?"*
- **Cek sinkronisasi sitasi secara berkala** setiap selesai menulis satu subbab agar tidak ada referensi tertinggal atau sitasi yatim.
- **Gunakan `.gitignore` saat menyimpan proyek di Git** agar naskah pribadi tidak terbuka ke publik.

### Don'ts (Jangan Lakukan)

- **Jangan pernah menerima rumus, angka eksperimen, atau kutipan langsung dari AI tanpa mencocokkan halaman sumbernya di `./refs/`.**
- **Jangan pernah meng-commit folder draf pribadi, file `.docx`/`.pdf` skripsi, atau file `.env` berisi API key ke repositori publik.**
- **Jangan memperbaiki temuan *slop linter* hanya dengan mengganti sinonim secara mekanis** (misalnya sekadar menukar *"penting"* menjadi *"krusial"*). Perbaiki struktur informasi dan bukti di dalam kalimatnya.
- **Jangan mengandalkan `naskah-lint` sebagai satu-satunya tolok ukur kelayakan naskah** atau sebagai pengganti pemeriksaan Turnitin dan arahan dosen pembimbing.

---

## 7. Saran Penggunaan Berdasarkan Jenis Dokumen

| Jenis Dokumen | Profil CLI (`--profile`) | Fokus Pemeriksaan yang Disarankan |
| --- | --- | --- |
| **Laporan Praktikum** | `laporan_praktikum` | Kewajaran bahasa (tidak terjemahan kaku) dan kecocokan sitasi dasar. Data pengamatan, prosedur, dan hasil ukur dianggap milik penulis (tidak ditandai `GROUND-001`), dan prosedur yang berulang antar percobaan tidak dianggap duplikasi (`SIM-001`). Pencocokan angka dan kemiripan terhadap modul di `./refs/` dengan `--refs-dir` (`v0.3`). |
| **Tugas Kuliah / Esai** | `makalah` | Deteksi frasa klise AI dan transisi mekanis yang berulang, sinkronisasi sitasi, klaim tanpa sitasi (`GROUND-001`), dan duplikasi internal (`SIM-001`). Pengecekan *patchwriting* terhadap bacaan wajib di `./refs/` tersedia dengan `--refs-dir` (`SIM-002`, `v0.3`). |
| **Makalah (Seminar / Jurnal)** | `makalah` | `slop_linter`, `citation_sync`, `bib_verifier` (`--online` untuk validasi DOI), serta audit draf mandiri. `source_grounding` dan `similarity` terhadap PDF rujukan aktif dengan `--refs-dir` (`v0.3`). |
| **Skripsi / Tugas Akhir** | `skripsi` | Profil paling ketat: ambang variasi kalimat (*burstiness*) lebih tinggi, rasio transisi kaku lebih ketat, verifikasi DOI/judul seluruh pustaka, dan audit draf mandiri. Pencocokan kutipan/angka dan audit *patchwriting* (`SIM-002`) terhadap PDF di `./refs/` dengan `--refs-dir` (`v0.3`); rumus belum. |

Contoh perintah per profil:

```bash
# Laporan praktikum (cepat & offline)
naskah-lint check laporan_modul3.docx --profile laporan_praktikum

# Makalah (termasuk cek DOI online — aktif di Tahap B)
naskah-lint check makalah_uas.docx --profile makalah --online

# Skripsi (audit ketat + laporan HTML mandiri)
naskah-lint check bab1_3_skripsi.docx --profile skripsi --html audit_skripsi.html
```

---

## 8. Roadmap Pengembangan & Cara Berkontribusi

### Roadmap Pengembangan

- **v0.0 — Pondasi & Dokumentasi Awal (`Selesai`)**
  - Struktur folder repositori, `AGENTS.md`, lisensi MIT, `.gitignore` ramah privasi, konfigurasi `pyproject.toml`.
  - Skema data inti Pydantic v2 (`Document`, `Citation`, `Issue`, `AuditReport`).
  - Loader profil YAML, `JsonReporter`, serta paket awal aturan YAML (`src/naskah_lint/rules/id/`, `en/`, `profiles/`).
- **v0.1 Tahap A — Core Pipeline Offline End-to-End (`Selesai`)**
  - Parser `MarkdownParser` (`markdown_parser.py`), `DocxParser` (*best-effort* via `python-docx`), dan `CitationExtractor` (heuristik APA, Harvard, IEEE) serta `assemble_document()`.
  - Analyzer offline: `SlopLinter` (frasa klise, transisi kaku, sinyal format, *burstiness*) dan `CitationSyncAnalyzer` (sitasi yatim dua arah, duplikat, ketidakcocokan gaya).
  - Reporter `TerminalReporter` (`Rich`), `HtmlReporter` (HTML mandiri satu file tanpa CDN), `JsonReporter`, orkestrator `pipeline.py`, dan CLI `naskah-lint check` (`--profile`, `--lang`, `--html`, `--json`, `--rules-dir`).
- **v0.1 Tahap B — Verifikasi Bibliografi Online, Cache Lokal, & `PdfParser` (`Selesai untuk .md/.docx/.pdf`)**
  - Implementasi `BibVerifier` (`BIB-000`–`BIB-004`: cek DOI/judul/tahun/penulis ke Crossref & fallback OpenAlex via `httpx`), `LocalCache` SQLite (`storage/cache.py` dengan TTL), serta integrasi `verify-refs --manuscript` dan flag `--online` di `check`.
  - Implementasi `PdfParser` (`pdfplumber`, non-AGPL): ekstraksi per halaman, urutan baca 2-kolom (*best-effort*), pembersihan *running header/footer* (termasuk header jurnal yang berganti genap/ganjil dan kop surat di bawah zona atas), pembuangan baris daftar isi bertitik-titik, pengabaian kata di luar area halaman (layer teks tersembunyi), toleransi spasi kata proporsional terhadap ukuran font (kalibrasi v0.2a.1), rekonstruksi paragraf + *de-hyphenation*, deteksi heading dasar (butir daftar bernomor dan nomor yang mundur tidak memutus rantai bagian induk), dan peringatan aman untuk PDF scan/tanpa layer teks (OCR belum didukung).
  - Penambahan parser `.tex` (`LatexParser`) masih dilanjutkan sebelum penutupan penuh `.tex`.
- **v0.2a — Audit Draf Mandiri, offline, tanpa `./refs/` (`Aktif`)**
  - `InternalGroundingAnalyzer` (`GROUND-001`): klaim empiris/rujukan studi tanpa sitasi in-text formal. Pola dimuat dari `rules/{id,en}/grounding_signals.yaml` lewat `grounding_rule_files` di profil. Severity `INFO` (`WARNING` hanya bila sinyal studi dan angka muncul bersamaan, bukan PDF), dengan pengecualian data sendiri, rujukan silang, rujukan hukum, dan bagian yang dikecualikan profil. Tanpa sitasi terbaca: satu catatan netral tingkat dokumen.
  - `InternalDuplicationAnalyzer` (`SIM-001`): paragraf hampir identik antar bagian (n-gram 8 kata + `rapidfuzz`), satu temuan per pasangan paragraf, minimal 24 kata cocok, pola hipotesis paralel (`H1:`, `Ho:`, ...) dan frasa baku dibuang, Abstrak/Kesimpulan dan Prosedur (profil `laporan_praktikum`) dikecualikan.
  - Penanda catatan kaki/akhir (`.docx` `w:footnoteReference`/`w:endnoteReference`, Markdown `[^n]`) dideteksi (isi catatan kaki belum dibaca). Redaksi `CITE-002` kini eksplisit menyebut "sitasi in-text formal" dan turun ke `INFO` bila naskah memiliki penanda catatan kaki.
  - Flag profil baru `checks.grounding_internal` dan `checks.duplication_internal`. Flag `source_grounding` dan `similarity` di profil saat itu `false` karena menunjuk ke `./refs/` (`v0.3`); sejak v0.3 langkah 6 `source_grounding` bernilai `true` tetapi hanya berjalan dengan `--refs-dir`. Tidak ada flag CLI baru dan tidak ada akses jaringan.
- **v0.2a.1 — Kalibrasi pasca-uji korpus nyata (`Tahap 1 dan Tahap 2 selesai`)**
  - **Tahap 1 (`PdfParser`, selesai):** toleransi spasi kata proporsional font (`x_tolerance_ratio` 0,20) sehingga jurnal font kecil (Elsevier) tidak lagi terbaca sebagai kata menyatu; header jurnal genap/ganjil dan kop surat berposisi konsisten dibuang; baris daftar isi bertitik-titik dibuang; kata di luar area halaman (layer teks tersembunyi) diabaikan; heading bernomor sadar-konteks dan butir skala bernomor tidak lagi memutus rantai bagian induk. Semua dicatat sebagai `parse_warnings` bila terjadi. Pada 27 dokumen korpus uji pribadi, total temuan turun dari 628 menjadi 329 tanpa crash.
  - **Tahap 2, Langkah 1 (ekstraktor sitasi, selesai):** in-text mengenali multi-tahun/sufiks (`2018a,b`, `1999, 2000`), posesif (`Hansen's (1999)`), naratif berkoma (`Radise et al., (2023)`, `Nama, et al. (tahun)`, `Nama, dkk. (tahun)`), serta `n.d.`/`t.t.` disetarakan; label tabel/gambar (`Sumber: Data Diolah (2025)`, `Peneliti (2025)`) dan nama tempat/peristiwa (`TPA Leuwigajah (2005)`) tidak lagi dibaca sebagai sitasi; kata berkapital di awal kalimat sebelum koma masih dapat terbaca sebagai penulis. Pustaka mengenali gaya hukum Indonesia (`Penulis, Judul, Penerbit, Kota, Tahun`), gaya IPB (`Ardiansyah HI. 2017.`), `Youd T.L., dan Idriss, I.M, 2001` (kunci dari penulis pertama), `Nama, NamaDepan.` (nama depan lengkap) dan inisial dua huruf `Nama, Ab. C.` (kunci dari `Nama`, segmen koma pertama), mononim, tahun web `(2026, 4 Juni)`, serta singkatan yang **tertulis eksplisit** di entri (`[BPS] Badan Pusat Statistik`, `Nama Lengkap (FAO)`) sebagai `Citation.alias_keys`. Singkatan tidak pernah ditebak. Sub-judul (`Literatur:`, `Peraturan Perundang-Undangan`) bukan entri, dan regulasi (UU/PP/Permen) tidak memicu `CITE-005`. Pada 27 dokumen korpus uji pribadi, total `CITE-001` turun 89 → 62, `CITE-002` 83 → 66, `CITE-005` 70 → 41 (temuan sah tetap ada).
  - **Tahap 2, Langkah 2 (deteksi bahasa dan burstiness, selesai):** modul `langdetect.py` (offline, hitungan kata fungsi Indonesia/Inggris) mengisi `Document.language` bila `--lang auto`; naskah Inggris tidak lagi dikenai aturan `ID-*` (dan sebaliknya), dan laporan mencatat bahasa yang terdeteksi. Bila detektor ragu (teks pendek atau dwibahasa seimbang) perilaku lama dipertahankan (semua aturan bahasa). `--lang id|en` eksplisit selalu menang. Statistik burstiness (`ID-FMT-003`) kini membuang butir daftar, rumus/simbol, `(cid:...)`, kalimat < 4 kata, dan teks sampul sebelum heading pertama.
  - **Tahap 2, Langkah 3 (`SIM-001`, selesai):** blok legenda berulang (`Keterangan:`, `Sumber:`, `Catatan:`) dibuang dari label sampai akhir paragraf sebelum perbandingan, dan `lampiran` ditambahkan ke `duplication_exempt_sections` profil `laporan_praktikum` (profil `skripsi`/`makalah` tetap memeriksa lampiran).
  - **Tahap 2, Langkah 4 (`GROUND-001`, selesai):** pemicu kembar `GRD-ID-NUM-001`/`GRD-EN-NUM-001` pada teks yang sama dilebur menjadi satu; jenis pola baru `numeric_ignore` mengecualikan "taraf signifikansi 5%" dan nama perlakuan seperti "100% tepung terigu" tanpa menggugurkan angka lain di paragraf yang sama; kalimat berderau simbol (teks rumus PDF korup) dilewati.
  - **Hasil Tahap 2 pada 27 dokumen korpus uji pribadi (tanpa crash, mode folder-bahasa seperti baseline Tahap 1):** total temuan 323 → 235 (`CITE` 249 → 176, `SIM-001` 12 → 6, `ID-FMT-003` 11 → 3, `GROUND-001` 47 → 46). Temuan sah yang dijaga (sitasi tanpa entri pustaka, selisih tahun, salah ketik nama) tetap muncul. `GROUND-001` nyaris tidak turun karena sisanya adalah persentase tanpa sitasi yang tidak termasuk pengecualian Langkah 4.
- **v0.2b — Kalibrasi parser lanjutan & Abstract Grounding opt-in (`Selesai`, rilis paket `0.2.0`)**
  - **Langkah 1 (batas entri pustaka PDF, selesai):** batas entri ditentukan dari bentuk awal baris (`Nama, I.`, `Nama INISIAL. 2017.`, `[BPS] ...`, `[12]`); URL, `[diunduh ...]`, `Tersedia pada`, baris berhuruf kecil, dan label `[n]` terpisah digabung ke entri yang tepat; dua entri yang menyatu di sumber PDF dipecah; baris tabel padat angka di bagian pustaka dibuang; `Appendix`/`Lampiran` mengakhiri bagian pustaka. `di` dan `ke` tidak lagi dianggap penanda tempat pada sitasi naratif. Lihat `docs/limitations.md`.
  - **Langkah 2 (heading `.docx` tanpa style dan isi catatan kaki, selesai):** modul bersama `parsers/headings.py` (pola heading bernomor PDF/DOCX). Heading `.docx` tanpa style dikenali dari `w:outlineLvl`, atau bila sekaligus pendek, tanpa titik akhir, seluruhnya tebal/berfont lebih besar dari isi, dan berpola `BAB I` / `1.2 Judul` / judul bagian baku. Isi `footnotes.xml`/`endnotes.xml` dan definisi `[^n]` Markdown dibaca dan dipetakan ke paragraf perujuk.
  - **Langkah 3 (`schema_meta` dan penyimpanan abstrak, selesai):** `LocalCache` berversi lewat tabel `schema_meta` dengan migrasi bertahap dan idempoten (v1 `metadata_cache`, v2 `work_abstracts`: kunci DOI ternormalisasi atau OpenAlex ID, judul, abstrak, bahasa, topics, `oa_url`, sumber, TTL 30 hari yang bisa diatur). Berkas cache lama dinaikkan tanpa kehilangan data.
  - **Langkah 4 (pengambilan abstrak, selesai):** `analyzers/abstract_fetcher.py` mengambil abstrak/`topics`/bahasa/`oa_url` dari OpenAlex `/works/doi:{doi}` (dengan `select=` minimal; abstrak disusun ulang dari `abstract_inverted_index`), fallback abstrak JATS Crossref, cache `work_abstracts` lebih dulu, deduplikasi, batas permintaan per run, backoff HTTP 429, dan 401/403/kuota habis sebagai catatan. Entri tanpa DOI hanya diproses bila verifikasi pustaka sebelumnya menyimpan kandidat berkeyakinan tinggi. Konfigurasi klien bersama (`net.py`): User-Agent tanpa email bawaan (alamat `maintainers@naskah-lint.org` yang tidak aktif dihapus), `NASKAH_LINT_MAILTO`, `OPENALEX_API_KEY`. Dipanggil oleh `GROUND-002` bila `checks.abstract_grounding` aktif.
  - **Langkah 5 (`GROUND-002`, selesai, semua `INFO`):** `GROUND-002` (opt-in `checks.abstract_grounding`, bawaan `false`): kalimat yang memuat sitasi dibandingkan dengan judul/abstrak/`topics` sumbernya (abstrak dari cache lokal; diambil dari OpenAlex/Crossref hanya dengan `--online`). Bila bahasa kalimat sama dengan bahasa abstrak, dipakai kemiripan leksikal TF-IDF; bila berbeda atau ragu, hanya penanda netral (angka, akronim, nama diri), dan tanpa penanda tidak ada temuan. **Semua temuan `INFO` di v0.2b**; kontradiksi angka (satuan sama, minimal dua istilah acuan sama, nilai berbeda, bahasa sama) hanya ditandai `evidence.numeric_conflict = true`. Teks abstrak tidak pernah masuk laporan. Dikalibrasi pada 12 jurnal korpus uji: temuan "kurang terkait" hanya untuk kalimat bersumber tunggal dengan skor < `abstract_grounding_min_score` (0,02) dan paling banyak `abstract_grounding_max_shared_terms` (1) istilah konten yang sama; batas `abstract_grounding_max_issues` (15) temuan per dokumen.
  - **Hasil pada 27 dokumen korpus uji pribadi (`--lang auto`):** total temuan offline 237 → 217 (`CITE-005` 41 → 16, `CITE-001` 62 → 65 karena sitasi di catatan kaki kini terbaca, `CITE-002` 66 → 68, `CITE-006` 2 → 1, `GROUND-001` 46 → 47); seluruh temuan sah yang dijaga tetap muncul dan tidak ada entri pustaka asli yang hilang. Dogfooding `GROUND-002` online pada 12 jurnal: 114 permintaan (hanya DOI), 80 abstrak didapat, 6 temuan `INFO` dari 115 kalimat bersitasi.
- **v0.2.1 — Rilis perbaikan kecil (`Selesai`, paket `0.2.1`)**
  - Flag CLI `check --abstract-grounding`: mengaktifkan `checks.abstract_grounding` (`GROUND-002`) untuk satu run tanpa mengubah YAML profil. Tanpa `--online` hanya memakai abstrak di cache lokal; laporan mencatat bahwa flag aktif dan apakah jaringan dipakai.
  - URL repositori di `pyproject.toml` diperbaiki ke `github.com/raja-yami/naskah-lint`.
  - Batasan `GROUND-002` dicatat lebih rinci di `docs/limitations.md`.
- **v0.3 — `./refs/` Full-Text & Similarity Lokal (`Selesai`, rilis paket `0.3.0`)**
  - Indeks PDF `./refs/*.pdf` (SQLite FTS5, dengan *fallback* bila FTS5 tidak tersedia; **indeks sudah ada sejak langkah 5**), `SourceGroundingAnalyzer` (kutipan langsung dan angka **selesai di langkah 6**; rumus belum) dan `LocalSimilarityAnalyzer` (kandidat FTS5/BM25 lalu skor shingle + fuzzy; **selesai di langkah 7**), serta opsi unduh PDF Open Access legal dengan persetujuan eksplisit.
  - `ClaimAuditor` dipindah ke `v0.4` (lihat di bawah).
  - Antarmuka web lokal opsional (`[ui]`) belum dikerjakan dan tidak masuk `v0.3`; belum dijadwalkan.
  - Tabel `source_docs`/`source_chunks` (+ FTS5) untuk indeks `./refs/` di berkas SQLite terpisah `refs.sqlite` dengan `schema_meta` sendiri, agar reindex korpus terpisah dari cache Crossref/OpenAlex (ditunda dari v0.2b; **diimplementasikan di langkah 5**, lihat di bawah).
  - **Status v0.3 (dirilis sebagai paket `0.3.0`):** langkah 1–7 (termasuk 4.5) selesai; seluruh cakupan `v0.3` yang direncanakan kini ada kecuali pemeriksaan rumus (tidak termasuk dan tetap belum tersedia). (1) commit `ruff format` dengan `.git-blame-ignore-revs`; (2) helper bersama `net.HttpGateway`/`HttpPolicy` (backoff, throttle, anggaran, circuit breaker); (3) `BibVerifier` memakai gateway itu (retry 429/502/503/504, anggaran 300 permintaan per run, breaker per layanan) dan normalisasi DOI baru di `doi.py` (membuang artefak ujung seperti `ï`, titik/koma/titik koma, kurung tutup yatim; DOI sah ber-kurung tetap utuh). Perubahan perilaku yang terlihat pengguna: entri yang terhenti oleh batas laju/anggaran muncul sebagai `BIB-000` `INFO` ("Tidak terverifikasi", tidak di-cache); `BIB-001` untuk DOI hanya muncul bila Crossref **dan** OpenAlex sama-sama menjawab tidak ada, dan pesannya menyarankan pemeriksaan manual lewat `https://doi.org/<doi>` (DOI bisa terdaftar di agensi lain seperti DataCite). (4) pencarian judul non-DOI opt-in `--title-search` (bawaan mati; anggaran 25 pencarian/run; kandidat ketat dengan bukti tahun/penulis; maksimal `WARNING`; cache negatif 1 hari; `--online` tanpa flag ini tidak lagi mengirim entri tanpa DOI ke jaringan, perubahan perilaku dari v0.2). (4.5) kalibrasi parser dan pelaporan: `PdfParser` tidak lagi memecah baris halaman satu kolom yang kebetulan punya celah kata di tengah halaman (sitasi seperti `Handoyo et al., (2024)` tidak terpotong lagi, sehingga false `CITE-002` hilang); judul `DAFTAR PUSTAKA`/`REFERENSI`/`REFERENCES` di `.docx` tanpa style Heading kini dikenali sebagai heading (entri pustaka tidak lagi menjadi isi bagian Kesimpulan); kunci sitasi penulis lembaga memakai seluruh nama (`Dewan Energi Nasional` -> `dewanenerginasional2023`, bukan token terakhir `nasional2023`; **kunci lembaga berubah dibanding v0.2**, singkatan tetap hanya dari yang tertulis eksplisit); `GROUND-002` menyaring nama penulis semua sitasi di kalimat dari penanda netral; teks `GROUND-001` kini menyatakan terang bahwa ini heuristik pola, bukan verifikasi sumber; `--refs-dir` diberi label **belum aktif, folder tidak dibaca** di bantuan CLI dan di catatan laporan; `CITE-001` memberi saran "Mungkin maksud Anda: ..." untuk salah ketik ringan nama penulis (hanya saran, severity tetap). (5) **indeks korpus lokal `./refs/` selesai (belum dipakai oleh analyzer mana pun):** perintah baru `index-refs` dan `refs-status`; `.naskah-lint/refs.sqlite` terpisah dari cache Crossref/OpenAlex dengan `schema_meta` sendiri (`source_docs`, `source_chunks`, `source_chunks_fts` FTS5 dengan trigger sinkronisasi, dan jalur BM25 memori `rank-bm25` bila FTS5 tidak tersedia); ingest inkremental lewat `size`/`mtime_ns`/`sha256`/`extractor_version` dengan pembersihan berkas yang dihapus dan penanganan ganti nama; chunking paragraf ~800 karakter (overlap ~100) yang menjaga halaman (`page_start`/`page_end`) dan posisi karakter; PDF pindai dicatat `no_text` dan dilaporkan sebagai `INFO` (tanpa OCR); pemetaan bertingkat entri pustaka ke PDF (override `refs/index.yaml`, DOI/judul di dua halaman awal, lalu nama berkas `penulis-tahun`); fungsi `extract_pdf_pages` baru di `parsers/pdf_parser.py` memakai alur pembersihan `PdfParser` yang sama. Tidak ada dependensi baru dan tidak ada akses jaringan. `check`/`verify-refs --refs-dir` tetap berlabel belum aktif (folder tidak dibaca) pada langkah 5. (6) **`source_grounding` selesai dan `check --refs-dir` aktif:** sinkronisasi indeks inkremental otomatis (`--index-db`), pemetaan sitasi lewat `RefsResolver`, `GROUND-003` (kutipan langsung; normalisasi ringan, penggabungan potongan tumpang-tindih, elipsis/`[...]`, pencocokan fuzzy `rapidfuzz` untuk membedakan *mirip* dan *tidak ditemukan*; maksimal `WARNING`) dan `GROUND-004` (angka lintas format `12,5%`/`12.5%`, `1.500`/`1,500`, tanpa tahun/label/sitasi; `INFO`), serta catatan level run untuk sumber yang tidak bisa diverifikasi (`ambiguous`/`unmatched`/`missing_file`/`no_text`/`error`). Perubahan perilaku: `--refs-dir` pada `check` kini default `None` (sebelumnya `refs`, dan folder `./refs` yang kebetulan ada tidak dibaca), flag `--index-db` ditambahkan, dan flag profil `checks.source_grounding` bernilai `true` (hanya berjalan bila `--refs-dir` diberikan). Tidak ada dependensi baru dan tidak ada akses jaringan. (7) **`similarity` lokal selesai (`SIM-002`):** `LocalSimilarityAnalyzer` membandingkan segmen naskah (~45 kata; tanpa judul, daftar pustaka, blok kutipan, segmen pendek/numerik, dan kutipan bertanda kutip yang bersitasi) dengan semua PDF berstatus `ok` di `refs.sqlite`, disitir atau tidak. Dua tahap: kandidat dari `RefsIndex.search()` (FTS5 atau BM25), lalu skor ulang `0,5 × containment shingle 4 kata + 0,5 × rapidfuzz.partial_ratio` pada jendela tiga potongan (`RefsIndex.chunk_window`, hanya potongan itu yang dibaca sehingga memori tetap rendah) agar skor sama di kedua mesin. Maksimal `WARNING`; ambang per profil `local_similarity_info`/`local_similarity_warning`/`local_similarity_cited_warning` (`skripsi` 0,55/0,72/0,90); `checks.similarity` bernilai `true` di semua profil tetapi hanya berjalan dengan `--refs-dir`; sinkronisasi indeks dilakukan sekali untuk `source_grounding` dan `similarity`. Kunci `local_similarity_error` yang dicadangkan dihapus dari profil karena tidak ada `ERROR`. Tanpa `--refs-dir` perilaku `check` dan `SIM-001` tidak berubah. **Kalibrasi penutup:** setelah patch `0d0fe5b` (`title_search=False` dihormati sebelum membaca cache non-DOI), `GROUND-003`, `GROUND-004`, dan `SIM-002` diuji pada tiga PDF jurnal nyata (9 skenario positif) dan semuanya lulus; ambang v0.3 tidak diubah. Temuan yang dibawa ke v0.4: pada `GROUND-004`, kalimat Indonesia yang mengutip PDF Inggris sempat memilih `nearest_page` ke halaman akhir (pernyataan kontribusi penulis/CRediT) karena minim irisan kata. Pemeriksaan rumus tetap belum ada.
- **v0.4 — Audit Semantik `claim_auditor` / `--semantic` (aktif sebagai opt-in, sprint ForgeHacks Desember 2026)**
  - **Pembaruan:** `ClaimAuditor`, flag `--semantic*`, `--max-claims`, `--report-lang`, varian prompt `cjv3-en`, dan fixture `demo/` sudah tersedia. Catatan Fase 2a sampai 3a dan status jalur LLM lokal di bawah ditulis sebelum penyambungan dan dipertahankan sebagai riwayat; frasa "belum terhubung" atau "belum diimplementasikan" di dalamnya sudah tidak berlaku.
  - Opt-in (bawaan mati); tanpa `--semantic` perilaku identik dengan v0.3 (nol panggilan LLM, nol dependensi baru). Hanya menilai klaim bersitasi yang sumbernya terpetakan ke PDF `ok` di `refs.sqlite` ("tanpa bukti, tanpa vonis").
  - Rencana: LLM lokal (Ollama `/api/chat`, adapter OpenAI-compatible; hanya `localhost` kecuali `--semantic-allow-remote`), retrieval lintas bahasa ID↔EN tanpa PyTorch, keluaran JSON ketat dengan verifikasi kutipan, konfirmasi dua suara untuk vonis non-`supported`, cache `.naskah-lint/semantic.sqlite`, kode `CLAIM-001` (`contradicted`, `WARNING`), `CLAIM-002` (`unsupported`, `INFO`), `CLAIM-003` (`partially_supported`, `INFO`). Fase: 1 klien LLM & cache, 2 ekstraksi klaim & retriever, 3 evaluator + CLI + laporan, 4 pengujian & kalibrasi. Fase 3 (evaluator, flag CLI, laporan) selesai pada sprint ForgeHacks lewat jalur remote opt-in; Fase 4 (kalibrasi pada gold nyata) belum. Rincian di [docs/architecture.md](architecture.md).
  - **Status Fase 2a:** ekstraksi & triase klaim ada sebagai blok bangun internal (nalyzers/claim_triage.py dan cited_sentences di nalyzers/_common.py), belum terhubung ke CLI/pipeline; tidak ada retrieval, LLM, maupun vonis. --semantic tetap belum diimplementasikan.
  - **Fase 2b:** retriever leksikal (blok bangun internal, belum terhubung; tanpa LLM; terjemahan kueri LLM belum ada).
  - **Fase 2c:** penerjemah kueri LLM (`analyzers/claim_translate.py`) tersedia sebagai blok bangun internal; belum terhubung ke CLI atau pipeline, dan `--semantic` tetap belum diimplementasikan.
  - **Fase 3a:** inti penilai vonis klaim (`claim_judge`, kontrak `cjv3` (skema keluaran dengan batas panjang `reason` dan `evidence_quote`), vonis `unsupported` boleh tanpa kutipan) tersedia sebagai blok bangun internal; belum terhubung ke CLI, dan `--semantic` tetap belum diimplementasikan.
  - **Alat pengembang:** `scripts/eval_retrieval.py` mengukur recall@k retriever pada gold buatan Anda (termasuk diagnostik `--diagnose`, saran `anchor_nearest`, dan `--emit-translation-template`; lihat `scripts/eval_retrieval.example.yaml`; tanpa LLM/jaringan; ambang `--check` masih sementara). `scripts/measure_claim_markers.py` mengukur proporsi klaim bersitasi lintas bahasa tanpa penanda netral berdasarkan bahasa entri daftar pustaka (alat pengembang tanpa LLM/jaringan; belum terhubung ke CLI/pipeline dan `--semantic` tetap belum diimplementasikan). Skrip evaluasi penerjemah kueri LLM lokal (`scripts/eval_translator.py`) tersedia sebagai alat pengembang untuk menilai kualitas terjemahan terhadap gold; belum terhubung ke CLI, dan `--semantic` tetap belum diimplementasikan. Blok bangun v0.4 tetap belum terhubung ke CLI/pipeline dan `--semantic` tetap belum diimplementasikan.
  - **Alat pengembang penilai vonis:** `scripts/eval_verdict.py` mengevaluasi vonis penilai (`claim_judge`) terhadap himpunan proxy, sintetis, pasangan, dan nyata, mencatat durasi/hasil tiap panggilan LLM, menyediakan opsi `--llm-timeout`, `--schedule two-stage` (penerjemah dan penilai di model berbeda dengan unload di antara tahap), `--judge-think`, dan pencatatan `load_duration`, serta memisahkan kegagalan mode diagnostik dari kriteria end-to-end; hanya dijalankan manual dengan Ollama lokal, bukan bagian dari CLI, dan `--semantic` belum tersedia.
  - **Keputusan kriteria J5 (kriteria revisi pasca-hasil):** pada alat evaluasi `scripts/eval_verdict.py`, kriteria J5 (median durasi per pasangan V-proxy) kini **informasional** dan tidak menentukan syarat sambung ke CLI. Ambang lama (LULUS <= 20 detik, TIPIS <= 30 detik) tetap dihitung dan dicatat sebagai status lama. Syarat sambung: J1p, J2, J4, J7 berstatus LULUS dan J3s minimal TIPIS; J1p, J2, J3s, J4, J7 tidak berubah. Alasan: durasi di CPU laptop adalah batas perangkat keras, bukan kinerja model. Alat menghitung syarat ini di `info.cli_gate` (alat pengembang, bukan fitur CLI).
  - **[TERUKUR]** pada `granite4.2:3b`, run 10c2, CPU laptop: prefill sekitar 90-95 token/detik dan generasi sekitar 13-15 token/detik (regresi atas durasi per panggilan); median 36,26 detik per pasangan V-proxy, sehingga 20 pasangan ~ 12,1 menit (ekstrapolasi linear).
  - **[EKSTRAPOLASI dari pilot, bukan pengukuran 20 klaim]** pada `qwen3:4b-instruct-2507-q4_K_M`: sekitar 28-29 menit untuk 20 klaim (20 pasangan x rata-rata sekitar 84 detik per pasangan; pilot 22 pasangan V-synth dev + V-real: median pasangan 87,8 detik, rata-rata sekitar 1,7 panggilan per pasangan dengan dua suara dominan, median panggilan tunggal e2e 45,3 detik; wall pilot 38,9 menit untuk 22 pasangan e2e + 12 pasangan gold). Angka ini bergantung pada model, tokenizer, dan perangkat.
  - Angka di atas hanya hasil alat pengembang pada pilot lokal (sebelum sprint ForgeHacks), bukan evaluasi `--semantic` yang kini aktif. Kutipan hasil run 10c2: "J5 = 36,26 s (GAGAL menurut kriteria lama; informasional menurut kriteria revisi pasca-hasil)".
  - **Guard RAM dan progres (alat pengembang):** `scripts/eval_verdict.py` memeriksa RAM fisik yang tersedia sebelum setiap panggilan LLM. `--min-free-ram-mb` (bawaan 768; 0 mematikan guard) menghentikan run dengan rapi (`invalid_run` true, alasan `ram_low`, kode keluar 3, JSON tetap ditulis) hanya bila 3 pengukuran berturut-turut (jeda 5 detik) berada di bawah ambang; `--ram-warn-mb` (bawaan 1024) hanya mencetak peringatan. Guard aktif di Windows (`GlobalMemoryStatusEx`); di platform lain dicatat peringatan `ram_guard_unavailable` dan guard mati. Keterbatasan: guard tidak dapat memotong satu panggilan LLM yang sedang berjalan (maksimum `--llm-timeout`, bawaan 120 detik). Progres numerik (tahap, nomor, id, vonis, durasi, RAM bebas) dicetak ke stderr dan ditulis per pasangan ke `<out>.progress.jsonl`.
  - **Rekomendasi run panjang dengan Ollama:** batasi cache prompt `llama-server` dengan variabel lingkungan `LLAMA_ARG_CACHE_RAM=512` sebelum menyalakan Ollama. Tanpa pembatas, bawaan 8192 MiB menghabiskan RAM (pada satu run yang dimatikan, cache mencapai 6320 MiB pada 31 prompt). `--semantic` tetap belum diimplementasikan.
  - **Pemilihan set, mode dev-only, dan diagnostik kutipan (alat pengembang):** `--sets` memilih set yang dijalankan (`proxy,synth,pair,real`; bawaan semuanya); run dengan set tidak lengkap diberi `run.partial_run` dan, bila diberi `--run-label`, label di terminal dan JSON; `info.cli_gate` bernilai `null` (set yang tidak dijalankan berstatus N/A). `--synth-subset dev-only` menjalankan hanya butir V-synth dev dan tidak menjalankan butir uji sama sekali (berbeda dari `dev`, yang menambah butir uji sebagai baris tambahan agar J3s_test terhitung). `quote_diag` merekam angka diagnostik kutipan per panggilan penilai (tanpa teks kutipan, klaim, atau bukti) untuk menjelaskan kegagalan `quote_not_in_chunk`; kelas turunan bersifat deskriptif dan ambangnya tercatat di `run.quote_diag_thresholds`. `--semantic` tetap belum diimplementasikan.
  - **Status jalur LLM lokal (keputusan penutup fase ini; angka qwen3 berasal dari PILOT, bukan vonis kriteria resmi):** jalur penilai LLM lokal DIHENTIKAN pada fase pilot itu (pembaruan: `--semantic` kemudian diaktifkan lewat jalur remote opt-in; hasil pilot di bawah tidak berubah). Dasar keputusan (CPU laptop): `llama3.2:3b` gagal sebagai penilai (run 10c); `granite4.2:3b` (run penuh 10c2, 86 menit, kriteria J pra-penyetelan): J2 0,518 GAGAL, J3s 2/24 GAGAL, J4 0,70 (42/60) GAGAL, 36 dari 110 panggilan penilai terpotong di 300 token; `qwen3:4b-instruct-2507-q4_K_M` (hanya PILOT, bukan run penuh) pada kontrak `cjv2`: 62 dari 70 panggilan terpotong (porsi keluaran valid e2e 4,5%, gold 15,4%). Penyebab pemotongan pada qwen3 adalah format (grammar Ollama menulis kunci alfabetis sehingga `verdict` terakhir; diperbaiki pada kontrak `cjv3`), tetapi pilot ulang `cjv3` (qwen3, V-synth dev 12 + V-real 10, 34 pasangan, 60 panggilan penilai, wall 38,9 menit) memperlihatkan kelemahan kualitas vonis: length_cut 0/60 dan invalid_json 0/60, namun `outputs_invalid` 11 dari 60 (valid 81,7%; 10 `quote_not_in_chunk`, 9 di antaranya kutipan tepat 480 karakter), `exact_cited` e2e 26/32 dan gold 14/18, hanya 2 dari 60 keluaran mentah `supported` (38 `partially_supported`), V-real 0 dari 10 vonis cocok label, dan deteksi `contradicted` pada V-synth dev 0/6 (e2e) dan 1/6 (gold). Karena pilot qwen3 hanya memakai V-synth dev dan V-real (V-proxy dan butir V-synth uji tidak dijalankan), J1p dan J3s tidak dinilai resmi untuk qwen3. Keputusan dapat dibuka kembali bila tersedia model yang lebih besar, mode think yang memadai, atau jalur BYOK/remote opt-in dengan izin eksplisit per run/endpoint (dibuka kembali pada sprint ForgeHacks lewat `--semantic-allow-remote`).
  - Kalibrasi `GROUND-002` pada korpus lebih besar (termasuk jalur lintas bahasa yang belum teruji pada data nyata); kontradiksi angka baru dipertimbangkan naik ke `WARNING` setelah presisinya terbukti.

### Cara Berkontribusi (Termasuk Mahasiswa Non-Programmer)

Anda tidak harus bisa memrogram Python untuk ikut membantu menyempurnakan `naskah-lint`:

1. **Menambah Daftar Frasa Klise AI (Paling Mudah):**
   - Buka [src/naskah_lint/rules/id/ai_slop_phrases.yaml](../src/naskah_lint/rules/id/ai_slop_phrases.yaml) atau [src/naskah_lint/rules/en/ai_slop_phrases.yaml](../src/naskah_lint/rules/en/ai_slop_phrases.yaml).
   - Tambahkan frasa terjemahan AI atau pola transisi kaku yang sering Anda temui, lengkapi dengan alasan dan saran perbaikannya, lalu ajukan **Pull Request** atau buka Issue lewat template [Usulan Aturan Anti-Slop Baru](../.github/ISSUE_TEMPLATE/new_slop_rule.md).
2. **Kontribusi Kode & Pengujian:**
   - Baca [AGENTS.md](../AGENTS.md) dan [CONTRIBUTING.md](../CONTRIBUTING.md) sebelum mengirim Pull Request.
   - Seluruh kontribusi fitur wajib menjaga kepatuhan lisensi permisif (MIT, tanpa AGPL) dan menyertakan pembaruan `README.md` bila memengaruhi fitur, CLI, skema, atau batasan sistem.

---

## Struktur Direktori Proyek

Detail arsitektur 4-layer dapat dilihat di [docs/architecture.md](architecture.md) dan panduan skema aturan di [docs/writing-rules.md](writing-rules.md).

```text
naskah-lint/
├── .github/                  # Template issue & workflow CI
├── docs/                     # Dokumentasi arsitektur, aturan YAML, & keterbatasan
├── src/naskah_lint/rules/    # Aturan YAML bawaan (id/, en/ termasuk grounding_signals.yaml) dan profil (profiles/)
├── src/naskah_lint/
│   ├── cli.py                # Antarmuka CLI Typer
│   ├── config.py             # Loader profil & validator aturan YAML (slop & grounding_signals)
│   ├── pipeline.py           # Orkestrator alur offline parser -> analyzer -> reporter
│   ├── textutils.py          # Pemisah kalimat, penghitung kata, & statistik burstiness
│   ├── models/               # Skema data Pydantic v2 (schemas.py)
│   ├── parsers/              # Layer 1: Ekstraksi dokumen (.md, .docx, .pdf, stub .tex) & sitasi
│   ├── analyzers/            # Layer 2: Linter, sinkronisasi sitasi, BibVerifier, audit draf mandiri (internal_grounding/internal_similarity), source_grounding & similarity (v0.3, aktif dengan `--refs-dir`), & claim_auditor (v0.4, opt-in `--semantic`)
│   ├── llm/                  # Fondasi v0.4 (Fase 1, belum terhubung ke CLI): klien LLM Ollama/OpenAI-compatible, hanya localhost secara bawaan
│   ├── storage/              # Layer 3: Cache SQLite lokal (LocalCache, schema_meta, TTL) + indeks korpus ./refs/ (refs_index, refs_indexer, refs_resolver)
│   └── reporters/            # Layer 4: Output Terminal, HTML mandiri, dan JSON
├── scripts/                  # Skrip bantu di luar paket (audit_dua_pass.py: gabungan hasil dua korpus; eval_retrieval.py: evaluasi retrieval pada gold)
├── tests/                    # Unit test & fixtures lokal (fixtures/corpus/: korpus mini berlabel untuk uji false positive)
├── AGENTS.md                 # Aturan permanen repository & standar pengembangan
├── CONTRIBUTING.md           # Panduan kontribusi komunitas
├── LICENSE                   # MIT License
└── pyproject.toml            # Konfigurasi paket Python 3.11+ & CLI naskah-lint
```
