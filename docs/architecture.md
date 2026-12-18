# Arsitektur `naskah-lint`

`naskah-lint` memakai arsitektur **4-layer pipeline** agar setiap tahap pemrosesan naskah terpisah, mudah diuji, dan 100% lokal secara bawaan (*local-first*).

```text
Naskah (.md / .docx / .pdf) + rules/*.yaml    (.tex dan ./refs/*.pdf: roadmap)
                        |
                        v
        [ Layer 1: Parsers (parsers/) ]
        -> Block -> assemble_document() -> Document (models/schemas.py)
                        |
                        v
        [ Layer 2: Analyzers (analyzers/) ]
        -> slop_linter, citation_sync            (aktif, offline)
        -> internal_grounding (GROUND-001),
           internal_similarity (SIM-001)         (aktif, offline, v0.2a)
        -> bib_verifier                          (aktif; jaringan hanya dengan --online)
        -> source_grounding (GROUND-003/004)     (aktif, 100% lokal, hanya dengan --refs-dir, v0.3 langkah 6)
        -> similarity (SIM-002)                  (aktif, 100% lokal, hanya dengan --refs-dir, v0.3 langkah 7)
        -> claim_auditor                         (stub, v0.4)
        -> menghasilkan daftar Issue
                        |
                        v
        [ Layer 3: Storage (storage/) ]          (aktif: LocalCache, schema_meta v2: metadata_cache + work_abstracts;
                                                   indeks korpus ./refs/ di refs.sqlite, v0.3 langkah 5; disinkronkan otomatis oleh check --refs-dir)
                        |
                        v
        [ Layer 4: Reporters (reporters/) ]
        -> Terminal (Rich), HTML mandiri, JSON
```

`pipeline.py` menyambungkan layer 1, 2, dan 4: `run_check(path, profile, rules_dir, language, online=..., cache_db=..., abstract_grounding=...)` memilih parser dari ekstensi, menjalankan analyzer yang diaktifkan profil (`checks:`), lalu mengembalikan `(Document, AuditReport)`. `cli.py` hanya memvalidasi argumen, memanggil `run_check`, dan memanggil reporter. Jalur indeks (v0.3 langkah 5): `run_index_refs(refs_dir, index_db, force=...)` dan `run_refs_status(refs_dir, index_db, manuscript=...)` membangun/membaca indeks korpus `./refs/` lewat `storage/refs_*.py`. Sejak langkah 6, `run_check(..., refs_dir=..., refs_index_db=..., on_refs_progress=...)` memakai indeks yang sama **hanya bila `refs_dir` diberikan**: `RefsIndexer.sync` (inkremental; berkas yang `size`/`mtime_ns`/`extractor_version`-nya tidak berubah dilewati tanpa hash atau ekstraksi), lalu `RefsResolver` dan `SourceGroundingAnalyzer`. Tanpa `refs_dir` tidak ada berkas indeks yang dibuat atau dibaca. Kegagalan indeks (`sqlite3.Error`/`OSError`) menjadi catatan laporan dan `source_grounding` dilewati; analyzer lain tetap berjalan.

## Status modul (v0.3, paket 0.3.0)

| Modul | Status | Catatan |
| --- | --- | --- |
| `models/schemas.py` | Aktif | `Document`, `Citation`, `Issue`, `AuditReport` (+ `metrics`, `sorted_issues()`). |
| `config.py` | Aktif | `ProfileConfig` (termasuk `grounding_rule_files`, `grounding_exempt_*`, `duplication_exempt_sections`), `RuntimeConfig`, `SlopRule`/`RuleFile`, `GroundingPattern`/`GroundingRuleFile` (validasi ketat: `extra="forbid"`, regex diuji saat dimuat, `id` unik, pemicu wajib punya `suggestion`), `load_grounding_patterns`, `resolve_rules_dir`. |
| `textutils.py` | Aktif | Pemisah kalimat (paham singkatan `dkk.`, `hlm.`), statistik panjang kalimat, `make_excerpt`. |
| `pipeline.py` | Aktif | Orkestrasi parser, analyzer, dan laporan. |
| `parsers/base.py` | Aktif | `BaseParser`, `Block` (termasuk `footnote_refs` dan `footnote_notes`), dan `assemble_document()` (bagian, pemisahan daftar pustaka, ekstraksi sitasi, metadata catatan kaki). |
| `parsers/markdown_parser.py` | Aktif | `.md`: heading, paragraf, daftar, blockquote, persamaan `$$`, penanda catatan kaki `[^n]` (isi definisinya dibaca dan dipetakan ke paragraf perujuk, tidak menjadi paragraf), front matter/kode/tabel dilewati. |
| `parsers/docx_parser.py` | Aktif (best-effort) | Heading dari style, lalu `w:outlineLvl`, lalu heuristik ketat untuk paragraf tanpa style (pendek, tanpa titik akhir, seluruhnya tebal atau font > median isi, DAN berpola `BAB I`/`1.2 Judul`/judul baku; >= 3 butir bernomor berurutan dianggap daftar). Kutipan blok dari style `Quote`, persamaan OMML dicatat, isi `footnotes.xml`/`endnotes.xml` dibaca lewat part python-docx dan dipetakan ke paragraf perujuk; tabel dilewati. |
| `parsers/headings.py` | Aktif (v0.2b) | Pola heading bernomor/baku bersama PDF dan DOCX, penurunan butir daftar bernomor, penataan level heading bernomor. Sejak v0.3 (4.5): judul daftar pustaka yang berdiri sendiri (`DAFTAR PUSTAKA`, `REFERENSI`, `References`, ...) dikenali sebagai heading DOCX walau tidak tebal/berstyle (pola ada di `parsers/bibtitle.py`, bebas siklus impor). |
| `langdetect.py` | Aktif (v0.2a.1) | Deteksi bahasa offline (Indonesia/Inggris) dari hitungan kata fungsi; hasil `"id"`, `"en"`, atau `"auto"` bila ragu. Dipanggil `assemble_document()` saat `--lang auto`. |
| `parsers/citation_extractor.py` | Aktif (heuristik) | In-text APA/Harvard/IEEE dan entri daftar pustaka. Sejak v0.3 (4.5): penulis lembaga berawalan kata baku (`Dewan`, `Kementerian`, `Bank`, `World`, `International`, ...) dibentuk kuncinya dari seluruh kata bermakna (`org_slug`), tidak dipecah di `dan`/`&`, dan sufiks `Republik Indonesia`/`RI` dibuang; narasi `Dewan Energi Nasional (2023)` ditangkap utuh. Singkatan tidak ditebak. |
| `parsers/pdf_parser.py` | Aktif (best-effort) | Ekstraksi per halaman via `pdfplumber` (MIT), urutan baca 2-kolom *best-effort*, pembersihan *running header/footer* (zona atas/bawah, paritas genap/ganjil, kop surat dengan posisi konsisten), pembuangan baris daftar isi bertitik-titik dan kata di luar area halaman (keduanya dicatat di parse_warnings), toleransi celah kata proporsional ukuran font (x_tolerance_ratio 0,20), heading bernomor sadar-konteks (nomor mundur menjadi anak; >= 3 butir bernomor berurutan tanpa isi digabung jadi paragraf), *de-hyphenation*, batas entri pustaka dari bentuk awal baris (penggabungan baris lanjutan, label `[n]`, pembuangan baris tabel padat angka, `Appendix`/`Lampiran` mengakhiri pustaka; v0.2b), dan peringatan aman untuk PDF scan (tanpa OCR). Penanda catatan kaki tidak dapat dideteksi. |
| `parsers/latex_parser.py` | Stub | Memunculkan `NotImplementedError`; CLI memberi pesan jujur. |
| `analyzers/slop_linter.py` | Aktif | Frasa, regex, klaster transisi, burstiness, metrik per bagian. |
| `analyzers/citation_sync.py` | Aktif | Sitasi yatim dua arah (`CITE-001`, dengan saran "Mungkin maksud Anda" bila nama penulis mirip >= 85 pada entri bertahun sama; hanya saran), entri tidak ditemukan sebagai sitasi in-text formal (`CITE-002`, turun ke `INFO` hanya bila ada penanda catatan kaki yang isinya tidak terbaca), duplikat, gaya tidak cocok. |
| `analyzers/internal_grounding.py` | Aktif (v0.2a) | `GROUND-001`: klaim empiris/rujukan studi tanpa sitasi in-text formal. Heuristik, offline. |
| `analyzers/internal_similarity.py` | Aktif (v0.2a) | `SIM-001`: duplikasi internal antar paragraf (n-gram 8 kata + `rapidfuzz`), satu temuan per pasangan paragraf. |
| `analyzers/_common.py` | Aktif (v0.2a) | Pembantu bersama: rantai judul bagian (pewarisan pengecualian ke subbab), paragraf prosa, lokasi. |
| `analyzers/bib_verifier.py` | Aktif | `BIB-000`–`BIB-004`. Crossref lebih dulu, OpenAlex hanya sebagai fallback. Yang disimpan hanya `title`, `authors`, `year`, `doi`, `openalex_id`. Jaringan hanya dengan `--online`, lewat klien bersama `net.py`. Sejak v0.3 (langkah 3) seluruh panggilan HTTP lewat `net.HttpGateway`: retry `429/502/503/504` (maks. 2, `Retry-After` dihormati, jitter), throttle 0,25 dtk per layanan, anggaran 300 permintaan per run, dan circuit breaker per layanan (Crossref berhenti, OpenAlex tetap jalan). Entri yang terhenti breaker/anggaran dilaporkan `BIB-000` (`INFO`, "Tidak terverifikasi") dan tidak di-cache. `not_found` (dan `BIB-001`) hanya muncul bila **kedua** layanan menjawab tidak ada; bila salah satu gagal hasilnya "tidak terverifikasi". Pesan `BIB-001` untuk DOI mengarahkan ke pemeriksaan manual `https://doi.org/<doi>` karena DOI bisa terdaftar di agensi lain (mis. DataCite). Langkah 4: entri tanpa DOI tidak pernah dikirim ke jaringan kecuali `--title-search` (bawaan mati); tanpa flag hanya cache (ruang kunci `ref2:`, hasil v0.2 `ref:` tidak terbaca) dan satu catatan level run. Dengan flag: anggaran sendiri `max_title_searches=25`, `select_title_candidate` (judul >= 3 kata, `token_sort_ratio >= 90`, bukti tahun/penulis, penulis tidak bertentangan; yang ditolak menjadi `not_found` dengan `best_rejected` di evidence), `not_found` di-cache 24 jam hanya bila kedua layanan menjawab tanpa galat, dan severity temuan non-DOI dibatasi `WARNING`. |
| `doi.py` | Aktif (v0.3) | `clean_doi`/`normalize_doi`: membuang di ujung saja (spasi, karakter tak terlihat, huruf non-ASCII seperti `ï`, `. , ; :` penutup, kurung tutup yatim) dan menjaga simbol/kurung seimbang di tengah (`10.1016/S0140-6736(20)30183-5`). Dipakai parser sitasi, cache, `BibVerifier`, dan `AbstractFetcher`. |
| `analyzers/abstract_fetcher.py` | Aktif (v0.2b, opt-in online) | Abstrak/`topics`/bahasa/`oa_url` dari OpenAlex `/works/doi:{doi}` (`select=` minimal), fallback abstrak JATS Crossref (tag dibuang). Permintaan hanya berisi DOI/OpenAlex ID; entri tanpa DOI hanya bila cache BibVerifier punya kandidat berkeyakinan tinggi (judul >= 90, tahun dan penulis cocok). Cache `work_abstracts` lebih dulu (termasuk "tidak tersedia"), deduplikasi per karya, batas permintaan per run, backoff 429, 401/403 menghentikan permintaan berikutnya sebagai catatan. |
| `analyzers/abstract_grounding.py` | Aktif (v0.2b, opt-in) | `GROUND-002`, semua `INFO`. Unit: kalimat yang memuat sitasi in-text (bukan dari catatan kaki) yang kuncinya cocok dengan entri pustaka ber-abstrak. Bahasa kalimat (`detect_language`, minimal 4 kata fungsi, jatuh ke bahasa paragraf lalu dokumen) == bahasa abstrak: kosinus TF-IDF terhadap judul + abstrak + topics. Beda/ragu: hanya penanda netral (angka bukan tahun, akronim/rumus kimia, nama diri); minimal 2 penanda dan tak satu pun muncul di sumber -> temuan; tanpa penanda tidak ada temuan. Kontradiksi angka: bahasa sama, satuan sama, >= 2 istilah acuan sama dalam jendela 6 token, nilai berbeda -> `evidence.numeric_conflict = true`. Evidence: skor, ambang, istilah cocok, DOI/OpenAlex ID, sumber abstrak; teks abstrak tidak pernah masuk `Issue`. |
| `net.py` | Aktif (v0.2b) | Konfigurasi klien httpx bersama: SSL OS via `truststore`, timeout, User-Agent `naskah-lint/<versi> (<repo>)` tanpa email bawaan; `NASKAH_LINT_MAILTO` menambah `mailto:`; `OPENALEX_API_KEY` hanya ke OpenAlex dan disamarkan dari pesan error (`redact`). Sejak v0.3 (langkah 2) juga memuat `HttpPolicy` + `HttpGateway`: GET JSON dengan backoff (`Retry-After` detik/tanggal HTTP, eksponensial berbatas, jitter opsional), throttle `min_interval` per layanan, anggaran `max_requests`, dan circuit breaker per layanan (`ServiceStopped`); `sleep`/`clock`/`rng` bisa disuntik untuk tes. `AbstractFetcher` memakainya dengan kebijakan v0.2 (retry hanya 429, tanpa jitter/throttle); `BibVerifier` memakai kebijakan sendiri (`default_policy`). Gateway juga mencatat `last_error` dan melempar `BudgetExhausted` (bukan kesalahan layanan, breaker tidak dipasang). |
| `analyzers/source_grounding.py` | Aktif (v0.3, langkah 6, hanya dengan `--refs-dir`) | `GROUND-003` (kutipan langsung, maksimal `WARNING`) dan `GROUND-004` (angka, `INFO`) terhadap PDF di `./refs/`. Unit: kutipan (inline `"..."`/`“...”` dengan isi bertopeng agar titik di dalam kutipan bukan batas kalimat, atau paragraf blok kutipan) dan kalimat bersitasi. Sitasi dipetakan oleh `RefsResolver` ke tepat satu `doc_id` berstatus `ok`; `ambiguous`/`unmatched`/`missing_file`/`no_text`/`error` tidak pernah menjadi temuan dan dirangkum dalam satu catatan level run. Kutipan dicocokkan pada bentuk `squash` (token alfanumerik tanpa pemisah) atas teks dokumen yang digabung kembali dari potongan lewat `char_start`/`char_end` (menghapus overlap), dengan `rapidfuzz.partial_ratio` hanya untuk membedakan *mirip* (>= 0,85) dari *tidak ditemukan*; halaman terdekat dari `RefsIndex.search` (FTS5 atau BM25) dibatasi ke `doc_id` target. Angka: nilai kanonik lintas format (`12,5` = `12.5`; `1.500`/`1,500` = 1500 atau 1,5) dicari di himpunan angka tiap potongan dokumen target (bukan lewat FTS5), lalu BM25 memilih halaman pendukung. Maksimal 6 dokumen di cache memori; satu dokumen dimuat sekali per run. Kalimat/kutipan dengan sebagian sumber tidak terverifikasi dilewati. |
| `analyzers/similarity.py` | Aktif (v0.3, langkah 7, hanya dengan `--refs-dir`) | `SIM-002` (`LocalSimilarityAnalyzer`, maksimal `WARNING`): kemiripan teks naskah terhadap SEMUA PDF berstatus `ok` di `refs.sqlite`, disitir atau tidak. Alur di bagian "Alur `SIM-002`" di bawah. Memori: hanya potongan kandidat (3 per kandidat) yang dibaca; cache jendela 256 entri. |
| `storage/refs_index.py` | Aktif (v0.3, langkah 5) | `RefsIndex` untuk `.naskah-lint/refs.sqlite`, **terpisah** dari `cache.sqlite3` dan dengan `schema_meta` sendiri (versi 1). Tabel `source_docs` (`doc_id`, `path`, `sha256` UNIQUE, `size`, `mtime_ns`, `page_count`, `extractor`, `extractor_version`, `status` `ok`/`no_text`/`error`, `error`, `indexed_at`), `source_chunks` (`doc_id` FK `ON DELETE CASCADE`, `ord`, `page_start`, `page_end`, `char_start`, `char_end`, `text`, `text_norm`, `token_count`), dan `source_chunks_fts` (FTS5 *external content* pada `text_norm`, `tokenize='unicode61 remove_diacritics 2'`, trigger `source_chunks_ai/ad/au`). FTS5 dicek saat runtime; bila tidak ada, `search()` memakai BM25 di memori (`rank-bm25`) dengan kontrak sama (`ChunkHit`, hanya potongan yang cocok, skor menurun lalu `chunk_id`; nilai skor dua mesin tidak sebanding, hanya urutannya). Objek FTS dipasang/dilepas otomatis dan diisi ulang (`rebuild`) bila FTS5 diaktifkan kembali. |
| `storage/refs_indexer.py` | Aktif (v0.3, langkah 5) | `RefsIndexer.sync`: pindai `*.pdf` rekursif; cek cepat `size`+`mtime_ns`+`extractor_version`, `sha256` hanya untuk berkas yang berubah (isi sama: hanya cap waktu diperbarui), ganti nama dipindah tanpa ekstraksi ulang, berkas hilang dibersihkan, isi kembar tidak diindeks ganda, `--force` mengindeks ulang semua. Satu transaksi per PDF. Chunking: paragraf (paragraf lintas halaman digabung) menjadi ~800 karakter, overlap ~100, tidak lebih dari 1000; `char_start`/`char_end` menunjuk ke teks kanonik dokumen (paragraf digabung `\n\n`) dan `page_start`/`page_end` adalah rentang halaman paragraf yang bersinggungan. `text` asli disimpan untuk pencocokan kutipan langsung (langkah 6), `text_norm` (huruf kecil, tanpa aksen, angka desimal utuh) untuk pencarian. PDF tanpa teks: `no_text` (INFO, tanpa OCR); PDF gagal: `error`. |
| `storage/refs_resolver.py` | Aktif (v0.3, langkah 5) | `RefsResolver`: memetakan entri pustaka/kunci sitasi ke `source_docs` secara deterministik: (1) `refs/index.yaml` (`map:` kunci sitasi atau DOI -> berkas); (2) DOI lalu judul entri yang tertulis di potongan yang seluruhnya berada di dua halaman awal (`normalize_doi` dari `doi.py`); (3) nama berkas `penulis-tahun`. Lebih dari satu kecocokan di satu tingkat = `ambiguous` (tidak ditebak, tidak turun ke tingkat berikutnya); override ke berkas yang tidak ada = `missing_file`. |
| `parsers/pdf_parser.py` (`extract_pdf_pages`) | Aktif (v0.3, langkah 5) | Ekstraksi teks per halaman untuk PDF sumber memakai alur pembersihan yang sama dengan `PdfParser` (urutan kolom, header/footer berulang, daftar isi), tanpa merakit `Document`; halaman diproses satu per satu dan cache pdfplumber dibuang agar memori hemat. |
| `reporters/refs_terminal.py` | Aktif (v0.3, langkah 5) | Tampilan Rich untuk `index-refs` dan `refs-status`. |
| `analyzers/claim_auditor.py` | Stub | Roadmap v0.4 (Fase 3). |
| `llm/` (`client.py`, `gateway.py`, `ollama.py`, `openai_compat.py`, `factory.py`) | Fondasi v0.4 Fase 1 (belum dipanggil `check`) | `LlmClient` (Protocol), `LlmGateway` (POST, loopback-only, tanpa redirect, `trust_env=False` untuk lokal, breaker), adapter Ollama dan OpenAI-compatible, `build_client`. Tidak diimpor tanpa `--semantic` (dijaga tes). |
| `storage/semantic_cache.py` | Fondasi v0.4 Fase 1 (belum dipakai analyzer) | `SemanticCache` untuk `.naskah-lint/semantic.sqlite`: vonis mentah dan terjemahan kueri, kunci `(claim_hash, source_sha256, evidence_hash, model_id, prompt_version)`, tanpa teks klaim. |
| `storage/cache.py` | Aktif | `LocalCache` SQLite berversi lewat `schema_meta` dengan migrasi bertahap dan idempoten (berkas lama tanpa `schema_meta` dinaikkan tanpa menyentuh datanya; versi lebih baru tidak pernah diturunkan). v1: `metadata_cache` (TTL 7 hari). v2: `work_abstracts` (kunci DOI ternormalisasi atau OpenAlex ID; judul, abstrak, bahasa, topics JSON, `oa_url`, sumber, `fetched_at`, `expires_at`; TTL bawaan 30 hari, bisa diatur; abstrak boleh kosong untuk mencatat "tidak tersedia"). Tabel `source_docs`/`source_chunks` dan FTS5 untuk `./refs/` belum ada (v0.3). |
| `reporters/terminal.py`, `html_report.py`, `json_report.py` | Aktif | HTML satu file, CSS inline, tanpa CDN dan tanpa JavaScript. |

## Alur data dan kontrak lokasi

- Parser menghasilkan `Block` (heading, paragraf, quote, equation). `assemble_document()` membentuk `Section`, `Paragraph`, dan mengisi `Document.metadata`:
  - `paragraph_lines`: nomor baris awal tiap paragraf.
  - `line_numbers_are_source`: `True` untuk Markdown. Untuk `.docx` dan `.pdf` nilainya `False`, sehingga laporan memakai "paragraf N" (dan `hlm. N` untuk PDF) dan bukan nomor baris palsu.
  - `bibliography_paragraph_indices`, `bibliography_heading_index`, `equations`, `parse_warnings`.
  - `footnote_paragraphs`: indeks paragraf yang memuat penanda catatan kaki/akhir.
  - `footnote_notes`: `{indeks paragraf: [isi catatan]}` menurut urutan rujukan (DOCX, Markdown).
  - `footnote_content_readable`: `True` bila isi catatan terbaca. Sitasi dari isi catatan masuk `in_text_citations` dengan `from_footnote=True` di paragraf perujuk; `Ibid.` merujuk catatan bersitasi sebelumnya, `Op. cit.`/`Loc. cit.` merujuk penulis yang sama sebelumnya.
  - `footnote_citation_paragraphs`: paragraf yang punya sitasi dari isi catatan.
  - `footnote_detection`: `"reliable"` (Markdown, `.docx`) atau `"unavailable"` (PDF dan format tak dikenal). Bila `"unavailable"`, analisis klaim bersikap lebih konservatif.
- Bagian daftar pustaka dikenali dari heading `Daftar Pustaka` / `Referensi` / `References` / `Bibliography` (atau baris pendek berjudul sama bila file tidak memakai style heading). Bagian ini dikecualikan dari pemeriksaan prosa dan sitasi in-text.
- Kunci pencocokan sitasi: nama belakang penulis pertama + tahun (`sari2020`) atau nomor untuk IEEE (`3`). Tahun `n.d.` dan `t.t.` memakai kunci yang sama (`rrind`). Sitasi multi-tahun (`Hansen 2018a,b`) menghasilkan satu `Citation` per tahun.
- Pustaka dibaca dengan urutan: tahun dalam kurung (termasuk tanggal web, `(2026, 4 Juni)`), lalu pola koma (`Penulis, [Inisial,] Tahun, Judul` dan `Penulis, Judul, Penerbit, Kota, Tahun`), lalu tahun bertitik (`Nama. 2017.`). Kunci selalu dari penulis pertama (gaya IPB `Garrett JJ.` dan `Youd T.L., dan Idriss` ikut aturan ini). Entri yang kehilangan penulis pertama (terpotong) tidak berkunci dan tidak pernah meminjam kunci entri lain; penanda ditto (`-----`) hanya mewarisi penulis dari entri sebelumnya yang berkunci.
- `Citation.alias_keys` berisi kunci alternatif dari singkatan yang **tertulis eksplisit** di entri pustaka (`[BPS] Badan Pusat Statistik`, `Nama Lengkap (FAO)`, `JRA (Japan Rail Association)`). `CitationSyncAnalyzer` mencocokkan sitasi terhadap kunci utama maupun alias (tahun harus sama), sehingga `CITE-001`/`CITE-002` memakainya. Singkatan tidak ditebak dari huruf awal kata.
- Sub-judul daftar pustaka (`Literatur:`, `Peraturan Perundang-Undangan`) tidak dihitung sebagai entri. Entri regulasi (UU/PP/Permen) tanpa penulis-tahun tidak memicu `CITE-005`.

## Cara aturan YAML dibaca

`SlopLinter.load_rules()` memuat `enabled_rule_files` dari profil. Bila `--lang id|en` diberikan, hanya file berbahasa itu yang dipakai. Pada `auto`, `run_check()` memakai `Document.language` hasil `langdetect` (`id` atau `en`) bila yakin, sehingga aturan `ID-*` tidak jalan pada naskah Inggris; bila detektor ragu (`auto`), semua file bahasa dipakai. Ambang profil menimpa nilai bawaan aturan untuk `min_sentence_burstiness_std` dan `max_rigid_transition_ratio`.

Audit draf mandiri memakai daftar terpisah, `grounding_rule_files`, yang dimuat oleh `load_grounding_patterns()` dengan filter bahasa yang sama. Pemisahan ini mencegah `SlopLinter` memuat pola grounding sebagai aturan slop. Detail skema kedua jenis file ada di [writing-rules.md](writing-rules.md).

## Audit draf mandiri (v0.2a)

Dua analyzer ini hanya memerlukan satu file draf. Tidak ada akses `./refs/` dan tidak ada jaringan.

**`GROUND-001` (`InternalGroundingAnalyzer`)** bekerja per paragraf prosa:

1. Lewati heading, kutipan blok, daftar pustaka, paragraf pendek (`grounding_min_words`, default 12), dan paragraf yang memiliki sitasi in-text formal (termasuk sitasi dari isi catatan kaki). Penanda catatan kaki saja hanya menahan bila isi catatan tidak terbaca (catatan penjelasan tanpa sitasi tidak menahan).
2. Lewati paragraf di bagian yang dikecualikan profil (`grounding_exempt_sections`). Pencocokan memakai rantai judul dari bab induk sehingga subbab mewarisi pengecualian. `grounding_exempt_numeric_sections` hanya membebaskan pemicu angka.
3. Cari pemicu `external_study` dan `numeric_claim` per kalimat. Rujukan diri, rujukan silang, dan rujukan hukum pada kalimat yang sama membatalkan pemicu studi. Pemicu angka dibatalkan bila paragraf memuat rujukan diri atau silang (data sendiri, "Tabel 2"), atau kalimatnya memuat rujukan hukum.
   - Pemicu kembar bahasa (`GRD-ID-NUM-001` dan `GRD-EN-NUM-001` pada teks yang sama) dilebur menjadi satu pemicu. Angka yang cocok dengan pola `numeric_ignore` (taraf signifikansi, nama perlakuan) tidak dihitung.
   - Kalimat berisi derau simbol (>= 4 simbol dan simbol/huruf >= 0,4, khas teks rumus PDF yang korup) dilewati seluruhnya.
4. Severity `INFO`. `WARNING` hanya bila sinyal studi dan angka muncul bersamaan pada dokumen non-PDF.
5. Bila naskah tidak memiliki sitasi in-text dan tidak ada penanda catatan kaki yang isinya tak terbaca, hanya satu catatan `INFO` tingkat dokumen yang dikeluarkan (bukan per paragraf). Catatan itu menyebut dua kemungkinan: belum ada sitasi, atau gaya sitasi belum dikenali.
6. Jumlah temuan dibatasi `internal_max_issues` (default 25); sisanya dirangkum di `notes` laporan.

**`SIM-001` (`InternalDuplicationAnalyzer`)**:

1. Frasa dari pola `similarity_ignore` (hipotesis paralel `H1:`, `Ho:`, rumusan baku) dibuang dari teks sebelum dibandingkan.
2. Kalimat kurang dari `internal_dup_min_sentence_words` (default 12) diabaikan. Setiap paragraf diubah menjadi set n-gram kata (default n = 8) per kalimat.
3. Indeks terbalik n-gram menghasilkan pasangan kandidat dalam waktu linier. N-gram yang muncul di lebih dari 10 paragraf dianggap frasa baku.
4. Pasangan lolos bila tumpang tindih n-gram minimal `internal_dup_min_overlap` (default 0,5), ada kalimat berpasangan dengan `fuzz.ratio` >= 92, dan total kata pada kalimat yang cocok minimal `internal_dup_min_shared_words` (default 24).
5. Satu isu per pasangan paragraf. `INFO` sebagai dasar, `WARNING` bila tumpang tindih >= `internal_dup_warning` (default 0,8) dan minimal dua kalimat cocok.
6. Pasangan dilewati bila salah satu paragrafnya berada di bagian `duplication_exempt_sections` (profil `laporan_praktikum` kini juga mengecualikan `lampiran`).
7. Sebelum dibandingkan, teks dari label legenda (`Keterangan:`, `Sumber:`, `Catatan:`, `Note:`, `Source:`) di awal paragraf atau awal kalimat dibuang sampai akhir paragraf.

**Alur `SIM-002` (`LocalSimilarityAnalyzer`)**:

1. Unit: paragraf prosa (tanpa heading, blok kutipan, daftar pustaka). Kutipan langsung bertanda kutip (`"..."`, `“...”`) yang kalimatnya bersitasi dibuang dari teks (offset sitasi dipetakan lewat `mask_quotes` + `sentence_spans`); penanda sitasi `(Penulis, tahun)`/`[n]` juga dibuang. Kutipan bertanda kutip tanpa sitasi tetap dibandingkan.
2. Paragraf dipecah menjadi segmen kalimat berurutan (~`similarity_segment_words` = 45 token; maksimal 80). Segmen dengan token < `similarity_min_words` (25), huruf < 25, atau rasio token huruf < 0,6 (rumus/tabel) dilewati.
3. Tahap 1: `RefsIndex.search(segmen, limit=similarity_candidates (8), doc_ids=<dokumen ok>)` (FTS5, atau BM25 memori bila FTS5 tidak ada).
4. Tahap 2: untuk tiap kandidat, `RefsIndex.chunk_window(doc_id, ord, 1)` membaca potongan sebelum/sesudah. Skor `0,5 × containment + 0,5 × fuzzy`: containment = |shingle 4 kata segmen ∩ shingle jendela| / |shingle segmen|; fuzzy = `rapidfuzz.partial_ratio` pada token ternormalisasi, hanya bila containment >= 0,1. Skor tidak memakai nilai mesin pencari sehingga sama di FTS5 dan BM25.
5. Per (paragraf, PDF) dipertahankan segmen dengan skor tertinggi. `cited` benar bila PDF itu adalah hasil `RefsResolver` untuk salah satu kunci sitasi paragraf (termasuk catatan kaki).
6. Severity: skor >= `local_similarity_warning` -> `WARNING` (bila `cited`, ambangnya `local_similarity_cited_warning`); skor >= `local_similarity_info` -> `INFO`; selain itu tidak ada temuan. Batas `similarity_max_issues` (25); sisanya dirangkum di `notes`. Metrik: `similarity_*` (segmen diperiksa/dilewati, kutipan dikecualikan, temuan, mesin).

## Prinsip Desain

1. **Kontrak data terpusat (`models/schemas.py`):** seluruh komunikasi antar-layer memakai model Pydantic v2.
2. **Privasi local-first:** naskah diproses di komputer lokal. Tidak ada telemetri. Koneksi internet hanya dipakai bila pengguna mengaktifkan `--online`, dan yang dikirim hanya metadata daftar pustaka (DOI/judul/penulis/tahun untuk verifikasi; DOI/OpenAlex ID untuk abstrak), bukan isi naskah. Email (`NASKAH_LINT_MAILTO`) dan kunci OpenAlex (`OPENALEX_API_KEY`) opsional dari env; kunci tidak pernah ditulis ke log, laporan, cache, atau pesan error.
3. **Dependensi permisif:** MIT, tanpa AGPL (tidak memakai PyMuPDF/`fitz`). Parser Markdown memakai pustaka standar saja. Audit draf mandiri hanya memakai `rapidfuzz` dan pustaka standar.
4. **Temuan sebagai petunjuk, bukan tuduhan:** analyzer heuristik (`GROUND-001`, `GROUND-002`, `SIM-001`) memakai severity `INFO` secara bawaan (`GROUND-002` dan `GROUND-004` selalu `INFO`; `GROUND-003` dan `SIM-002` maksimal `WARNING` karena artefak ekstraksi PDF dan istilah baku bisa menyebabkan false alarm; tidak ada aturan yang berseverity `ERROR` terhadap isi PDF) dan pesan yang menyebut kapan temuan boleh diabaikan.

## Rencana berikutnya

- **v0.2b (selesai, paket 0.2.0):** abstrak/`topics` OpenAlex (fallback Crossref) untuk `GROUND-002` (opt-in `checks.abstract_grounding` atau flag CLI `--abstract-grounding` sejak 0.2.1; jaringan hanya dengan `--online`), `schema_meta` dan tabel `work_abstracts` di `cache.py`, *language guardrail*, semua temuan `INFO`.
- **v0.3 (selesai, paket 0.3.0; kalibrasi penutup 9 skenario pada 3 PDF nyata lulus, ambang tidak diubah):** indeks PDF `./refs/` dengan SQLite FTS5 (dan *fallback* BM25) beserta tabel `source_docs`/`source_chunks`, perintah `index-refs`/`refs-status`, dan pemetaan entri pustaka ke PDF **selesai (langkah 5)**. `source_grounding` untuk kutipan langsung dan angka dengan `check --refs-dir` **selesai (langkah 6)**. `similarity` lokal (`SIM-002`) terhadap indeks yang sama **selesai (langkah 7)**; keduanya memakai satu kali sinkronisasi indeks. Pemeriksaan rumus ditunda tanpa jadwal. Berikutnya: v0.4 `claim_auditor` (bagian di bawah).

## Rancangan v0.4: `claim_auditor` / `--semantic` (tahap desain, belum diimplementasikan)
Status: desain disetujui. **Fase 1 selesai** (`llm/`, `storage/semantic_cache.py`, `RuntimeConfig.llm_*`, extra `[semantic]` dikosongkan; dicakup `tests/test_llm_client.py` dan `tests/test_semantic_cache.py`). Fase 2 sampai 4 masih rencana, dan flag `--semantic` tetap berstatus belum aktif.

**Fase 2a (ekstraksi & triase klaim, blok bangun internal).** `analyzers/_common.py` kini punya `CitedSentence`/`cited_sentences` (kalimat prosa bersitasi dengan kunci sitasinya; pola pemecahan sama dengan `source_grounding`), dan `analyzers/claim_triage.py` memilih klaim yang layak diperiksa di Layer 2: `build_source_map` (status PDF per kunci lewat `RefsResolver`), `extract_claims` (membuang kalimat dominan kutipan, hanya nama penulis, dan definisi murni; skor leksikal ID+EN), `triage` (jatah per bagian lalu skor global, maksimal `claim_auditor_max_claims`, bawaan 40) dan `analyze_claims`. Modul ini belum terhubung ke pipeline atau CLI, tidak memakai LLM, tidak mengimpor `llm/` atau `storage/semantic_cache.py` (dijaga tes), dan tidak menghasilkan vonis semantik.

**Fase 2b (retriever leksikal, blok bangun internal).** `analyzers/claim_retrieval.py` berisi `LexicalRetriever`, yang mengambil bukti dari `RefsIndex` untuk satu klaim tanpa LLM dan tanpa vonis (status hanya `ok`/`empty`/`error`). Kueri disusun dari penanda netral bahasa (angka dengan varian desimal/ribuan, akronim, nama diri) dan istilah konten; peringkat per kueri digabung dengan RRF. Potongan back matter ditandai lewat jangkar judul (References, Daftar Pustaka, dan sejenisnya) atau, tanpa jangkar, lewat kerapatan pola referensi; bendera itu hanya menurunkan skor lewat pengali penalti, tidak membuang bukti. Gerbang relevansi menolak kandidat tanpa penanda netral dan dengan istilah konten bersama kurang dari ambang. Modul ini belum terhubung ke pipeline atau CLI, tidak mengimpor `llm/` atau `storage/semantic_cache.py` (dijaga tes), dan parameter bawaannya belum dikalibrasi.

**Prinsip.** (1) Opt-in, bawaan mati; tanpa `--semantic` perilaku identik dengan v0.3 (nol panggilan LLM, tidak ada berkas `semantic.sqlite`, tidak ada impor LLM). (2) Tanpa bukti, tanpa vonis: klaim hanya dinilai bila sitasinya terpetakan ke PDF `ok` di `refs.sqlite` dan ada potongan bukti; selain itu `insufficient_evidence` atau dilewati. (3) Local-first: endpoint bawaan `localhost`; endpoint non-loopback butuh `--semantic-allow-remote` dan dicatat permanen di laporan, karena kalimat naskah dan potongan PDF ikut terkirim. (4) Gagal-aman: kegagalan LLM tidak pernah menggagalkan audit lain.

**Komponen (rencana).**
| Modul | Peran |
| --- | --- |
| `llm/` (`client.py`, `ollama.py`, `openai_compat.py`) | `LlmClient` (Protocol), `LlmError`, adapter Ollama native `/api/chat` (bawaan, `num_ctx` eksplisit; endpoint `/v1` Ollama tidak menerima `num_ctx` per permintaan) dan adapter OpenAI-compatible. Memakai `httpx` inti; tidak ada dependensi baru, extra `[semantic]` (`ollama`) dihapus. |
| `LlmGateway` | `POST` dengan timeout panjang, cek kesehatan, breaker setelah 2 kegagalan koneksi berturut-turut. `net.HttpGateway.get_json` tidak diubah. |
| `analyzers/claim_retrieval.py` | Query builder dan reranker lintas bahasa di balik `Retriever` Protocol (embedding multibahasa ditunda ke v0.4.x). |
| `analyzers/claim_auditor.py` | Triage klaim, evaluasi, pasca-verifikasi, agregasi per sumber. |
| `storage/semantic_cache.py` | `.naskah-lint/semantic.sqlite` terpisah dari `refs.sqlite` (dapat dibangun ulang) dan `cache.sqlite3`; `schema_meta` sendiri. |

**Retrieval lintas bahasa.** Kueri = token asli + kata kunci Inggris hasil terjemahan LLM lokal (di-cache; dilewati bila bahasa klaim dan PDF sama) + penanda netral bahasa (angka, akronim, nama diri, satuan). Kandidat dari `RefsIndex.search(doc_ids=...)`, ditambah jangkar (abstrak/halaman awal dan Kesimpulan) dan penalti *back matter* (CRediT, acknowledgements, funding, data availability, references, potongan padat sitasi). Top-k = 4 potongan. Gerbang retrieval: tanpa irisan sama sekali, hasilnya `insufficient_evidence` tanpa memanggil LLM, karena kegagalan retrieval tidak boleh menjadi vonis `unsupported`. Harness `recall@k` (Fase 2) mengukur retrieval terpisah dari LLM.

**Kontrak keluaran LLM** (Pydantic `extra="forbid"`, JSON schema lewat `format`): `verdict` (`supported`, `partially_supported`, `unsupported`, `contradicted`, `insufficient_evidence`), `evidence_id` (`C1`..`C4`), `evidence_quote`, `issue_type` (`overgeneralization`, `causal_vs_correlation`, `direction`, `scope_or_magnitude`, `off_topic`, `none`), `reason` (maks. 200 karakter). Temperature 0, seed tetap.

**Pasca-verifikasi (semuanya turun ke `insufficient_evidence`).** JSON tidak valid (satu retry), `evidence_id` tak dikenal, atau `evidence_quote` bukan substring ternormalisasi dari potongan itu (>= 6 kata, bukan salinan klaim). Halaman dan kutipan yang ditampilkan berasal dari potongan, bukan dari model. Vonis non-`supported` butuh konfirmasi dua suara (urutan potongan berbeda). Kalimat multi-sitasi: nilai tiap pasangan klaim-sumber; `supported` bila salah satu mendukung; `unsupported` tidak dilaporkan bila ada sumber yang tidak terpetakan. Bila lebih dari 30% keluaran tidak valid, run dihentikan dengan catatan model terlalu kecil.

**Aturan dan severity.** `CLAIM-001` `contradicted` (`WARNING`), `CLAIM-002` `unsupported` (`INFO`), `CLAIM-003` `partially_supported` (`INFO`). `supported` dan `insufficient_evidence` hanya masuk metrik cakupan (`semantic_claims_found/selected/judged/flagged/insufficient/no_source/invalid_output/cache_hits`, `model_id`). Tidak ada `ERROR` di v0.4.0.

**Cache.** Kunci `(claim_hash, source_sha256, evidence_hash, model_id, prompt_version)`; yang disimpan adalah JSON mentah model agar validator dapat dijalankan ulang tanpa memanggil LLM; galat transport tidak di-cache. Terjemahan kueri di tabel terpisah.

**Triage.** Hanya kalimat bersitasi terpetakan, panjang minimum, bukan kutipan langsung (sudah dicakup `GROUND-003`), bukan definisi trivial; kalimat bernada kausal/universal/angka diprioritaskan; urutan deterministik dan merata antar bagian; `max_claims` bawaan 15 sampai 20.

**Fase.** 1 klien LLM dan cache; 2 ekstraksi klaim dan retriever (+ harness `recall@k`); 3 evaluator, flag CLI, dan laporan (flag `--semantic` tetap berstatus belum aktif sampai fase ini selesai); 4 pengujian dan kalibrasi (nol temuan pada parafrasa setia sebagai target utama).
