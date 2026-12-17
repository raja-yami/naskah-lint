# Keterbatasan Sistem (`naskah-lint`)

Transparansi adalah bagian utama dari proyek ini. Berikut hal-hal yang secara mendasar berada di luar cakupan `naskah-lint`:

1. **Bukan Pengganti Turnitin / iThenticate:** Pemeriksaan kemiripan bersifat lokal terhadap koleksi PDF di folder `./refs/` milik mahasiswa sendiri, bukan terhadap miliaran halaman web atau repositori skripsi kampus seluruh dunia.
2. **Tidak Menjamin Skor AI Detector 0%:** Alat detektor AI komersial bekerja secara probabilistik dan sering memberi *false positive* pada tulisan akademik formal manusia. Tujuan `naskah-lint` adalah meningkatkan kejernihan dan ketepatan sitasi, bukan mengakali detektor.
3. **Bergantung pada Ketersediaan PDF di `./refs/`:** Kutipan dari buku cetak fisik, arsip non-digital, atau jurnal berbayar yang PDF-nya tidak diletakkan di `./refs/` tidak dapat diverifikasi isinya oleh modul `source_grounding` maupun `similarity`.
4. **Bukan Penilai Kebakuan Ilmiah Mutlak:** Alat ini tidak dapat menggantikan bimbingan dosen pembimbing dalam menilai kebaruan riset, validitas rancangan eksperimen, atau ketepatan interpretasi statistik.
5. **Status Implementasi Awal (`v0.1-alpha`):** Saat ini repositori berada pada tahap kerangka awal (scaffolding). Modul parser dan analyzer lengkap masih dalam tahap pengembangan sesuai roadmap di `README.md`.
