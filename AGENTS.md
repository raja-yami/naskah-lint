# AGENTS.md — Panduan & Aturan Permanen Repositori `naskah-lint`

Dokumen ini menjadi panduan wajib bagi seluruh pengembang dan AI coding agent yang bekerja di repositori `naskah-lint`.

---

## 1. Aturan Permanen Sinkronisasi Dokumentasi (WAJIB)

> **ATURAN KERAS:** **SETIAP KALI** ada perubahan penting di masa sekarang maupun di masa mendatang—termasuk penambahan atau perubahan fitur, flag CLI, struktur folder, skema YAML, dependensi, format dokumen yang didukung, roadmap, atau keterbatasan sistem—**`README.md` WAJIB ikut diperbarui di sesi atau commit yang sama** agar dokumentasi tidak pernah usang atau tidak sinkron dengan kode.

Selain `README.md`, periksa juga apakah dokumen pendukung di `docs/` (`docs/architecture.md`, `docs/writing-rules.md`, `docs/limitations.md`) perlu ikut diperbarui.

---

## 2. Alur Kerja Sebelum Modifikasi Besar

1. **Paparkan Rencana Singkat Terlebih Dahulu:** Sebelum melakukan modifikasi besar pada kode atau struktur modul, tulis rencana singkat (daftar file yang disentuh, tujuan perubahan, dan rencana verifikasi).
2. **Jangan Klaim Fitur Belum Jadi Sebagai Sudah Berjalan:** Jika suatu modul masih berupa stub atau bagian dari roadmap (misalnya v0.2/v0.3), nyatakan secara eksplisit statusnya di kode, pesan CLI, dan `README.md`.
3. **Hormati Privasi & Filosofi Local-First:** Jangan pernah menambahkan telemetri, analitik jarak jauh, atau pengunggahan isi naskah/PDF pengguna ke server eksternal tanpa izin eksplisit pengguna.

---

## 3. Kebijakan Lisensi & Dependensi

- Repositori ini menggunakan **MIT License** (`LICENSE`).
- **DILARANG keras** menambahkan dependensi berlisensi **AGPL** atau copyleft ketat (misalnya **PyMuPDF / `fitz`**).
- Gunakan stack dependensi permisif yang telah disetujui di `pyproject.toml`:
  - Dokumen & PDF: `python-docx`, `pypdf`, `pdfplumber`
  - CLI & Output: `typer`, `rich`
  - Validasi & Konfigurasi: `pydantic`, `PyYAML`
  - Jaringan & API Akademik: `httpx`
  - Pencocokan Teks & Kemiripan Lokal: `rapidfuzz`, `rank-bm25`, `scikit-learn`

---

## 4. Arsitektur 4-Layer Pipeline

`naskah-lint` dirancang sebagai pipeline 4 lapis yang modular dan dapat diuji secara terpisah:

1. **Layer 1 — Parsers (`src/naskah_lint/parsers/`)**
   - Bertanggung jawab mengekstrak teks, struktur bagian (heading/paragraf/halaman), sitasi in-text, dan daftar pustaka dari dokumen (`.docx`, `.pdf`, `.tex`, `.md`) menjadi model `Document` terstandarisasi (`src/naskah_lint/models/schemas.py`).
2. **Layer 2 — Analyzers (`src/naskah_lint/analyzers/`)**
   - Memproses `Document` (dan koleksi PDF lokal di `./refs/` bila relevan) untuk menghasilkan daftar `Issue`:
     - `slop_linter`: mendeteksi frasa klise AI, transisi kaku, sinyal pemformatan, dan variasi panjang kalimat (burstiness) berdasarkan aturan YAML bawaan di `src/naskah_lint/rules/` (dikemas sebagai package data dan dibaca lewat `importlib.resources`).
     - `citation_sync`: memeriksa sinkronisasi sitasi in-text dengan daftar pustaka.
     - `bib_verifier`: memverifikasi eksistensi DOI/judul/penulis ke API terbuka Crossref & OpenAlex (opsional online, dengan cache lokal).
     - `source_grounding`: memverifikasi kutipan langsung, angka, dan rumus terhadap file PDF asli di folder `./refs/`.
     - `similarity`: menghitung kemiripan lokal / potensi *patchwriting* terhadap PDF di `./refs/` menggunakan pendekatan BM25/TF-IDF/fuzzy 100% lokal.
     - `claim_auditor`: (opsional, lanjutan) memeriksa keselarasan rangkuman/klaim semantik menggunakan LLM lokal (misalnya Ollama) atau BYOK.
3. **Layer 3 — Storage (`src/naskah_lint/storage/`)**
   - Cache SQLite lokal (`cache.py`) untuk menyimpan hasil verifikasi Crossref/OpenAlex serta indeks teks PDF referensi lokal agar audit ulang cepat dan hemat kuota jaringan.
4. **Layer 4 — Reporters (`src/naskah_lint/reporters/`)**
   - Mengubah `AuditReport` menjadi keluaran ramah manusia dan mesin: terminal (`Rich`), laporan HTML mandiri (`html_report.py`), dan JSON (`json_report.py`).

---

## 5. Standar Koding Python

- Target versi minimum: **Python 3.11+**.
- Gunakan type hints lengkap pada seluruh fungsi publik, metode kelas, dan model data (`from __future__ import annotations` bila diperlukan).
- Gunakan **Pydantic v2** (`BaseModel`, `Field`, `ConfigDict`) untuk seluruh skema inti di `models/schemas.py` dan konfigurasi di `config.py`.
- Pisahkan logika bisnis dari lapisan CLI (`cli.py` hanya memvalidasi argumen, memanggil konfigurasi/pipeline, dan memanggil reporter).
- Tulis docstring singkat dan jelas pada setiap modul, kelas, dan fungsi publik.
- Pastikan seluruh aturan YAML di `src/naskah_lint/rules/` tervalidasi menggunakan `yaml.safe_load` dan memiliki `id` unik serta contoh perbaikan (`suggestion`) yang konstruktif.
- Tambahkan atau perbarui unit test di `tests/` setiap kali menambah atau mengubah parser, analyzer, atau skema data.
