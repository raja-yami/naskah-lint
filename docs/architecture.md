# Arsitektur `naskah-lint`

`naskah-lint` memakai arsitektur **4-layer pipeline** agar setiap tahap pemrosesan naskah terpisah, mudah diuji, dan 100% lokal secara bawaan (*local-first*).

```text
Naskah (.md / .docx / .pdf) + rules/*.yaml    (.tex, ./refs/*.pdf: roadmap)
                        |
                        v
        [ Layer 1: Parsers (parsers/) ]
        -> Block -> assemble_document() -> Document (models/schemas.py)
                        |
                        v
        [ Layer 2: Analyzers (analyzers/) ]
        -> slop_linter, citation_sync            (aktif, offline)
        -> bib_verifier, source_grounding,
           similarity, claim_auditor             (stub)
        -> menghasilkan daftar Issue
                        |
                        v
        [ Layer 3: Storage (storage/) ]          (stub, dipakai mulai Tahap B)
                        |
                        v
        [ Layer 4: Reporters (reporters/) ]
        -> Terminal (Rich), HTML mandiri, JSON
```

`pipeline.py` menyambungkan layer 1, 2, dan 4: `run_check(path, profile, rules_dir, language)` memilih parser dari ekstensi, menjalankan analyzer yang diaktifkan profil, lalu mengembalikan `(Document, AuditReport)`. `cli.py` hanya memvalidasi argumen, memanggil `run_check`, dan memanggil reporter.

## Status modul (v0.1 Tahap A)

| Modul | Status | Catatan |
| --- | --- | --- |
| `models/schemas.py` | Aktif | `Document`, `Citation`, `Issue`, `AuditReport` (+ `metrics`, `sorted_issues()`). |
| `config.py` | Aktif | `ProfileConfig`, `RuntimeConfig`, `SlopRule`/`RuleFile` (validasi ketat: `extra="forbid"`, regex diuji saat dimuat), `resolve_rules_dir`. |
| `textutils.py` | Aktif | Pemisah kalimat (paham singkatan `dkk.`, `hlm.`), statistik panjang kalimat, `make_excerpt`. |
| `pipeline.py` | Aktif | Orkestrasi parser, analyzer, dan laporan. |
| `parsers/base.py` | Aktif | `BaseParser`, `Block`, dan `assemble_document()` (bagian, pemisahan daftar pustaka, ekstraksi sitasi). |
| `parsers/markdown_parser.py` | Aktif | `.md`: heading, paragraf, daftar, blockquote, persamaan `$$`, front matter/kode/tabel dilewati. |
| `parsers/docx_parser.py` | Aktif (best-effort) | Heading dari style, kutipan blok dari style `Quote`, persamaan OMML dicatat; tabel dilewati. |
| `parsers/citation_extractor.py` | Aktif (heuristik) | In-text APA/Harvard/IEEE dan entri daftar pustaka. |
| `parsers/pdf_parser.py` | Aktif (best-effort) | Ekstraksi per halaman via `pdfplumber` (MIT), urutan baca 2-kolom *best-effort*, pembersihan *running header/footer*, *de-hyphenation*, dan peringatan aman untuk PDF scan (tanpa OCR). |
| `parsers/latex_parser.py` | Stub | Memunculkan `NotImplementedError`; CLI memberi pesan jujur. |
| `analyzers/slop_linter.py` | Aktif | Frasa, regex, klaster transisi, burstiness, metrik per bagian. |
| `analyzers/citation_sync.py` | Aktif | Sitasi yatim dua arah, duplikat, gaya tidak cocok. |
| `analyzers/bib_verifier.py`, `source_grounding.py`, `similarity.py`, `claim_auditor.py` | Stub | Tahap B (bib_verifier), v0.2, v0.3. |
| `storage/cache.py` | Stub | Dipakai bersama `bib_verifier` di Tahap B. |
| `reporters/terminal.py`, `html_report.py`, `json_report.py` | Aktif | HTML satu file, CSS inline, tanpa CDN dan tanpa JavaScript. |

## Alur data dan kontrak lokasi

- Parser menghasilkan `Block` (heading, paragraf, quote, equation). `assemble_document()` membentuk `Section`, `Paragraph`, dan mengisi `Document.metadata`:
  - `paragraph_lines`: nomor baris awal tiap paragraf.
  - `line_numbers_are_source`: `True` untuk Markdown. Untuk `.docx` dan `.pdf` nilainya `False`, sehingga laporan memakai "paragraf N" (dan `hlm. N` untuk PDF) dan bukan nomor baris palsu.
  - `bibliography_paragraph_indices`, `bibliography_heading_index`, `equations`, `parse_warnings`.
- Bagian daftar pustaka dikenali dari heading `Daftar Pustaka` / `Referensi` / `References` / `Bibliography` (atau baris pendek berjudul sama bila file tidak memakai style heading). Bagian ini dikecualikan dari pemeriksaan prosa dan sitasi in-text.
- Kunci pencocokan sitasi: nama belakang penulis pertama + tahun (`sari2020`) atau nomor untuk IEEE (`3`).

## Cara aturan YAML dibaca

`SlopLinter.load_rules()` memuat `enabled_rule_files` dari profil. Bila `--lang id|en` diberikan, hanya file berbahasa itu yang dipakai; `auto` memakai semuanya. Ambang profil menimpa nilai bawaan aturan untuk `min_sentence_burstiness_std` dan `max_rigid_transition_ratio`. Detail skema ada di [writing-rules.md](writing-rules.md).

## Prinsip Desain

1. **Kontrak data terpusat (`models/schemas.py`):** seluruh komunikasi antar-layer memakai model Pydantic v2.
2. **Privasi local-first:** naskah diproses di komputer lokal. Tidak ada telemetri. Koneksi internet hanya akan dipakai bila pengguna mengaktifkan `--online` (belum diimplementasikan).
3. **Dependensi permisif:** MIT, tanpa AGPL (tidak memakai PyMuPDF/`fitz`). Parser Markdown memakai pustaka standar saja.
