# Panduan Penulisan & Aturan YAML (`src/naskah_lint/rules/`)

Aturan deteksi kualitas tulisan di `naskah-lint` disimpan dalam file YAML di folder `src/naskah_lint/rules/` (dikemas ke dalam wheel; dibaca lewat `importlib.resources`) agar mudah dibaca dan dikontribusikan oleh mahasiswa maupun dosen tanpa perlu menyentuh kode Python.

## Struktur Direktori Aturan

- `src/naskah_lint/rules/id/`: Aturan khusus Bahasa Indonesia (`ai_slop_phrases.yaml`, `rigid_transitions.yaml`, `formatting_signals.yaml`) dan `grounding_signals.yaml` (audit draf mandiri).
- `src/naskah_lint/rules/en/`: Aturan untuk abstrak atau naskah Bahasa Inggris (`ai_slop_phrases.yaml`, `grounding_signals.yaml`).
- `src/naskah_lint/rules/profiles/`: Profil bawaan menurut jenis karya ilmiah (`laporan_praktikum.yaml`, `makalah.yaml`, `skripsi.yaml`).

## Skema Entri Aturan

Setiap entri dalam daftar `rules:` umumnya memiliki field berikut:

```yaml
- id: ID-SLOP-001
  severity: warning        # info | warning | error | critical
  match_type: phrase       # phrase | regex | sentence_start_cluster | burstiness
  case_sensitive: false
  patterns:
    - "frasa klise yang dideteksi"
  description: "Alasan mengapa pola ini bermasalah dalam tulisan akademik."
  suggestion: "Saran perbaikan konkret agar tulisan lebih spesifik."
  exceptions:
    - "Kondisi pengecualian yang sah."
```

## Aturan Audit Draf Mandiri (`grounding_signals.yaml`, v0.2a)

File `rules/id/grounding_signals.yaml` dan `rules/en/grounding_signals.yaml` (di bawah `src/naskah_lint/`) bukan aturan slop. File ini dimuat lewat `grounding_rule_files` di profil (bukan `enabled_rule_files`) dan memakai skema sendiri (`GroundingRuleFile`):

```yaml
version: "1.0"
language: id            # id | en; --lang memfilter file berdasarkan nilai ini
description: "..."
patterns:
  - id: GRD-ID-STUDY-001          # unik di seluruh file yang dimuat
    kind: external_study          # lihat tabel di bawah
    pattern: '\b(?:penelitian|studi)(?:\s+\w+){0,4}?\s+(?:menunjukkan|membuktikan)\b'
    description: Rujukan ke studi yang menyatakan temuan.
    suggestion: Tambahkan sitasi in-text formal pada studi yang dirujuk.   # wajib untuk pemicu
```

| `kind` | Fungsi | `suggestion` |
| --- | --- | --- |
| `external_study` | Pemicu `GROUND-001`: rujukan studi/klaim dari sumber lain. | Wajib |
| `numeric_claim` | Pemicu `GROUND-001`: persentase, besaran besar, jumlah populasi. | Wajib |
| `self_reference` | Pengecualian: data/penelitian milik penulis ("penelitian ini", "responden", "hasil pengujian"). | Tidak perlu |
| `cross_reference` | Pengecualian: rujukan ke Gambar/Tabel/Bab/Persamaan di naskah sendiri. | Tidak perlu |
| `legal_reference` | Pengecualian: Pasal, nomor undang-undang, nomor putusan. | Tidak perlu |
| `similarity_ignore` | Frasa baku/hipotesis paralel yang dibuang sebelum `SIM-001` membandingkan paragraf. | Tidak perlu |
| `numeric_ignore` | Pengecualian tingkat potongan: angka yang cocok dengan pola ini tidak dihitung sebagai `numeric_claim` (taraf signifikansi "5%", nama perlakuan "100% tepung terigu"). Paragraf lain tetap diperiksa. | Tidak perlu |

Ketentuan:

- `pattern` adalah regex Python, tidak peka huruf besar/kecil, dan dievaluasi per kalimat. Regex diuji saat dimuat; regex rusak, `kind` tak dikenal, kunci tak dikenal, `id` ganda, dan pemicu tanpa `suggestion` ditolak.
- Pola kembar bahasa diberi id yang hanya berbeda di segmen bahasa (`GRD-ID-NUM-001` dan `GRD-EN-NUM-001`). Bila keduanya mengenali potongan teks yang sama (mode `auto`), temuan dilebur menjadi satu pemicu.
- Gunakan tanda kutip tunggal untuk regex di YAML agar `\b` dan `\s` tidak ditafsirkan sebagai escape.
- Pola `external_study`/`numeric_claim` sebaiknya spesifik. Pola yang terlalu longgar akan memperbanyak temuan palsu pada bagian hasil dan data sendiri.
- `GROUND-002` (v0.2b) tidak memakai file pola YAML. Pengaturannya di profil: `checks.abstract_grounding` (bawaan `false`), `thresholds.abstract_grounding_min_score` (0,02), `thresholds.abstract_grounding_max_shared_terms` (1), `thresholds.abstract_grounding_max_issues` (15), dan `thresholds.abstract_max_requests` (60 permintaan jaringan per run).
- `GROUND-003` dan `GROUND-004` (v0.3 langkah 6, `source_grounding`) juga tidak memakai file pola YAML dan hanya berjalan dengan `check --refs-dir`. Pengaturannya di profil: `checks.source_grounding` (bawaan `true`; `false` menonaktifkannya walau `--refs-dir` diberikan), `thresholds.source_grounding_max_issues` (30), `thresholds.source_grounding_min_quote_words` (5), dan `thresholds.source_grounding_fuzzy_ratio` (0,85; batas antara "mirip tetapi tidak identik" dan "tidak ditemukan"). Severity tetap: `GROUND-003` `WARNING`, `GROUND-004` `INFO`.
- `SIM-002` (v0.3 langkah 7, `similarity`) juga tidak memakai file pola YAML dan hanya berjalan dengan `check --refs-dir`. Pengaturannya di profil: `checks.similarity` (bawaan `true`; `false` menonaktifkannya walau `--refs-dir` diberikan), `thresholds.local_similarity_info` (skripsi 0,55), `thresholds.local_similarity_warning` (0,72), `thresholds.local_similarity_cited_warning` (0,90; ambang `WARNING` bila PDF itu sudah disitir pada paragraf yang sama), `thresholds.similarity_min_words` (25), `thresholds.similarity_segment_words` (45), `thresholds.similarity_candidates` (8), `thresholds.similarity_shingle` (4), dan `thresholds.similarity_max_issues` (25). Severity paling tinggi `WARNING`. Pola `similarity_ignore` hanya untuk `SIM-001`, bukan `SIM-002`.
- Pengecualian bagian naskah diatur di profil, bukan di file pola: `grounding_exempt_sections`, `grounding_exempt_numeric_sections` (hanya pemicu angka), dan `duplication_exempt_sections`. Isinya regex judul bagian (tidak peka huruf besar/kecil) dan berlaku juga untuk subbab di bawahnya. Ambang ada di `thresholds` (lihat [architecture.md](architecture.md)).

## Prinsip Pembuatan Aturan

- **Jangan menghukum gaya formal yang sah:** Kata sambung seperti *"Oleh karena itu,"* hanya bermasalah jika muncul beruntun secara mekanis (gunakan `sentence_start_cluster` atau ambang rasio, bukan larangan mutlak).
- **Sertakan saran konstruktif:** Setiap peringatan harus membantu penulis memperbaiki substansi kalimat, bukan sekadar mengganti sinonim.
