# Panduan Penulisan & Aturan YAML (`rules/`)

Aturan deteksi kualitas tulisan di `naskah-lint` disimpan dalam file YAML di folder `rules/` agar mudah dibaca dan dikontribusikan oleh mahasiswa maupun dosen tanpa perlu menyentuh kode Python.

## Struktur Direktori Aturan

- `rules/id/`: Aturan khusus Bahasa Indonesia (`ai_slop_phrases.yaml`, `rigid_transitions.yaml`, `formatting_signals.yaml`).
- `rules/en/`: Aturan untuk abstrak atau naskah Bahasa Inggris (`ai_slop_phrases.yaml`).
- `rules/profiles/`: Profil bawaan menurut jenis karya ilmiah (`laporan_praktikum.yaml`, `makalah.yaml`, `skripsi.yaml`).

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

## Prinsip Pembuatan Aturan

- **Jangan menghukum gaya formal yang sah:** Kata sambung seperti *"Oleh karena itu,"* hanya bermasalah jika muncul beruntun secara mekanis (gunakan `sentence_start_cluster` atau ambang rasio, bukan larangan mutlak).
- **Sertakan saran konstruktif:** Setiap peringatan harus membantu penulis memperbaiki substansi kalimat, bukan sekadar mengganti sinonim.
