# Berkontribusi ke `naskah-lint`

Terima kasih sudah tertarik membantu membangun `naskah-lint`! Proyek ini terbuka bagi mahasiswa, dosen, penulis teknis, maupun pengembang Python.

## Jalur Kontribusi Paling Mudah (Non-Programmer)

Anda tidak harus mengerti Python untuk berkontribusi:

1. Buka folder `src/naskah_lint/rules/id/` atau `src/naskah_lint/rules/en/`.
2. Tambahkan frasa klise AI yang sering Anda temui di draf tugas/skripsi ke `ai_slop_phrases.yaml` dengan `id` baru yang berurutan, `description`, dan `suggestion` yang jelas.
3. Atau kirim usulan lewat GitHub Issue menggunakan template **Usulan Aturan Anti-Slop Baru** (`.github/ISSUE_TEMPLATE/new_slop_rule.md`).

## Kontribusi Kode (Python 3.11+)

1. Fork repositori ini dan buat branch baru (`git checkout -b feat/nama-fitur`).
2. Pasang mode pengembangan:
   ```bash
   python -m venv .venv
   # Aktifkan .venv, lalu:
   pip install -e ".[dev]"
   ```
3. Pastikan kode mematuhi aturan di `AGENTS.md`:
   - Gunakan type hints penuh dan Pydantic v2.
   - Jangan menambahkan dependensi berlisensi AGPL (seperti PyMuPDF/`fitz`).
   - **WAJIB** perbarui `README.md` dalam commit yang sama bila perubahan menyentuh fitur, flag CLI, struktur folder, skema YAML, dependensi, format dokumen, roadmap, atau keterbatasan.
4. Jalankan pengecekan sebelum membuat Pull Request:
   ```bash
   ruff check src tests
   mypy src
   pytest
   ```
