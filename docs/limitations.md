# Keterbatasan Sistem (`naskah-lint`)

Transparansi adalah bagian utama dari proyek ini. Berikut hal-hal yang secara mendasar berada di luar cakupan `naskah-lint`:

1. **Bukan Pengganti Turnitin / iThenticate:** Kemiripan yang diperiksa hanya antar paragraf di dalam naskah itu sendiri (`SIM-001`, aktif di v0.2a) dan, mulai v0.3, terhadap koleksi PDF di folder `./refs/` milik mahasiswa sendiri. Alat ini tidak membandingkan dengan miliaran halaman web atau repositori skripsi kampus seluruh dunia.
2. **Tidak Menjamin Skor AI Detector 0%:** Alat detektor AI komersial bekerja secara probabilistik dan sering memberi *false positive* pada tulisan akademik formal manusia. Tujuan `naskah-lint` adalah meningkatkan kejernihan dan ketepatan sitasi, bukan mengakali detektor.
3. **Bergantung pada Ketersediaan PDF di `./refs/` (untuk pemeriksaan isi sumber):** Kutipan dari buku cetak fisik, arsip non-digital, atau jurnal berbayar yang PDF-nya tidak diletakkan di `./refs/` tidak dapat diverifikasi isinya oleh modul `source_grounding` maupun `similarity` terhadap PDF. Kedua modul itu masih stub (roadmap v0.3). Audit draf mandiri (v0.2a) tidak membutuhkan `./refs/`.
4. **Bukan Penilai Kebakuan Ilmiah Mutlak:** Alat ini tidak dapat menggantikan bimbingan dosen pembimbing dalam menilai kebaruan riset, validitas rancangan eksperimen, atau ketepatan interpretasi statistik.
5. **Status Implementasi (`v0.2a`, paket berversi `0.1.x`):** Parser `.md`, `.docx`, dan `.pdf` berbasis teks, `SlopLinter`, `CitationSyncAnalyzer`, `BibVerifier`, dan audit draf mandiri sudah aktif. Parser `.tex`, OCR PDF scan, pemeriksaan terhadap PDF di `./refs/`, abstract grounding online (v0.2b), dan `ClaimAuditor` belum tersedia.

## Keterbatasan Audit Draf Mandiri (`GROUND-001`, `SIM-001`)

Kedua pemeriksaan bersifat heuristik. Temuannya adalah petunjuk untuk ditinjau, bukan bukti kesalahan.

- **`GROUND-001` hanya mengecek ada atau tidaknya sitasi, bukan apakah sumbernya benar mendukung klaim.** Paragraf yang memiliki satu sitasi in-text formal dianggap tercakup, sehingga klaim tanpa sitasi di tengah paragraf yang sudah bersitasi tidak terdeteksi (sengaja longgar demi menekan salah tuduh).
- **Sitasi yang tidak dikenali tampak sebagai "tanpa sitasi".** Ekstraktor mengenali APA, Harvard, dan IEEE secara heuristik. Gaya lain (misalnya nama-tahun tanpa tanda kurung pada beberapa gaya selingkung kampus) tidak terbaca. Bila tidak ada satu pun sitasi yang terbaca, hanya satu catatan tingkat dokumen yang dikeluarkan.
- **Isi catatan kaki/akhir belum dibaca.** Hanya penanda (`w:footnoteReference`/`w:endnoteReference` di `.docx`, `[^n]` di Markdown) yang dipakai untuk menahan peringatan klaim. Karena itu `CITE-002` turun ke `INFO` pada naskah ber-catatan kaki, dan sumber yang hanya dikutip di catatan kaki bisa tampak "tidak dikutip". Catatan kaki di tabel atau kotak teks `.docx` tidak terdeteksi.
- **PDF tidak mendukung deteksi catatan kaki.** Angka superskrip pada PDF tidak dapat dibedakan dari angka biasa, sehingga seluruh temuan `GROUND-001` pada PDF dibatasi `INFO`. Heuristik paragraf PDF juga kurang andal dibanding `.docx`/`.md`, dan sitasi di PDF dengan gaya tertentu bisa tidak terbaca.
- **Pembeda data sendiri dan sumber lain bersifat kata kunci.** Kalimat seperti "diperoleh 45 persen" dianggap data sendiri; angka dari literatur yang ditulis dengan pola serupa bisa lolos. Sebaliknya, angka dari sumber lain di bagian yang dikecualikan (Hasil, Metode, Abstrak, Kesimpulan; atau Pembahasan untuk angka) tidak ditandai.
- **Fakta umum dan definisi tidak dikecualikan secara khusus.** Daftar fakta umum tidak mungkin lengkap, jadi klaim umum berangka bisa tertandai.
- **`SIM-001` membandingkan teks yang hampir identik, bukan parafrase.** Pengulangan makna dengan susunan kata berbeda tidak terdeteksi. Pengulangan yang sah, misalnya prosedur antar percobaan di luar profil `laporan_praktikum`, kalimat templat panjang, atau rumusan masalah yang dikutip ulang di Kesimpulan, dapat tertandai atau, bila berada di bagian yang dikecualikan, terlewat.
- **Pola hanya mencakup frasa umum.** Pola di `grounding_signals.yaml` tidak lengkap untuk setiap bidang ilmu dan gaya penulisan; kontribusi pola baru disambut (lihat [writing-rules.md](writing-rules.md)).
