"""SIM-001 tests: internal duplication, grouping per paragraph pair, and false-positive guards."""

from __future__ import annotations

from pathlib import Path

from naskah_lint.analyzers.internal_similarity import InternalDuplicationAnalyzer
from naskah_lint.config import load_grounding_patterns, load_profile
from naskah_lint.models.schemas import Issue, IssueCategory, Severity
from naskah_lint.parsers.markdown_parser import MarkdownParser

THREE_SENTENCES = (
    "Pengelolaan sampah rumah tangga di wilayah perkotaan masih menghadapi kendala "
    "pemilahan sejak dari sumbernya. "
    "Sebagian besar warga belum memiliki kebiasaan memisahkan sampah organik dan anorganik "
    "secara konsisten setiap hari. "
    "Petugas kebersihan akhirnya mencampur kembali seluruh sampah tersebut ketika proses "
    "pengangkutan menuju tempat pembuangan akhir."
)
TEMPLATE_SENTENCE = (
    "Berdasarkan pengamatan lapangan selama kegiatan berlangsung, kondisi responden tampak "
    "stabil dan kooperatif sepanjang waktu."
)


def analyze(
    source: str,
    rules_dir: Path,
    profile: str = "skripsi",
    *,
    tweak: dict[str, object] | None = None,
) -> tuple[list[Issue], InternalDuplicationAnalyzer]:
    doc = MarkdownParser().parse_text(source, Path("t.md"))
    config = load_profile(profile, rules_dir)
    if tweak:
        config.thresholds.update(tweak)
    analyzer = InternalDuplicationAnalyzer(load_grounding_patterns(config, rules_dir))
    return analyzer.analyze(doc, config), analyzer


def sim(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.rule_id == "SIM-001"]


def test_duplicate_paragraphs_across_sections_give_one_issue_per_pair(rules_dir: Path) -> None:
    source = (
        f"# Pendahuluan\n\n{THREE_SENTENCES}\n\n# Pembahasan\n\n"
        f"Paragraf lain yang berbeda isinya sama sekali dan tidak berkaitan dengan hal tadi.\n\n"
        f"{THREE_SENTENCES}\n"
    )
    issues, _ = analyze(source, rules_dir)
    assert len(sim(issues)) == 1
    issue = issues[0]
    assert issue.category == IssueCategory.SIMILARITY
    assert issue.severity == Severity.WARNING  # overlap 100% dan 3 kalimat
    assert issue.evidence["matched_sentences"] == 3
    assert issue.evidence["shared_words"] >= 24
    assert issue.evidence["paragraph_a"] == 1 and issue.evidence["paragraph_b"] == 4
    assert issue.location is not None and issue.location.paragraph_index == 4
    assert "(Pendahuluan)" in issue.message
    assert "Abaikan bila pengulangan ini disengaja" in issue.message
    assert issue.suggestion


def test_near_identical_paraphrase_is_still_detected(rules_dir: Path) -> None:
    variant = THREE_SENTENCES.replace("masih menghadapi", "masih menghadapi berbagai")
    source = f"# A\n\n{THREE_SENTENCES}\n\n# B\n\n{variant}\n"
    assert len(sim(analyze(source, rules_dir)[0])) == 1


def test_unrelated_paragraphs_produce_nothing(rules_dir: Path) -> None:
    other = (
        "Kualitas udara di kawasan industri sangat dipengaruhi oleh emisi kendaraan bermotor "
        "dan aktivitas pabrik di sekitarnya. Pemerintah daerah menetapkan baku mutu yang "
        "wajib dipatuhi oleh seluruh pelaku usaha di wilayah tersebut."
    )
    source = f"# A\n\n{THREE_SENTENCES}\n\n# B\n\n{other}\n"
    assert analyze(source, rules_dir)[0] == []


def test_abstract_and_conclusion_are_exempt(rules_dir: Path) -> None:
    source = (
        f"# Abstrak\n\n{THREE_SENTENCES}\n\n# Pendahuluan\n\n{THREE_SENTENCES}\n\n"
        f"# Kesimpulan\n\n{THREE_SENTENCES}\n"
    )
    assert analyze(source, rules_dir)[0] == []


def test_procedure_is_exempt_for_laporan_praktikum_but_not_skripsi(rules_dir: Path) -> None:
    source = (
        f"# Percobaan 1\n\n## Prosedur\n\n{THREE_SENTENCES}\n\n"
        f"# Percobaan 2\n\n## Prosedur\n\n{THREE_SENTENCES}\n"
    )
    assert analyze(source, rules_dir, "laporan_praktikum")[0] == []
    assert len(sim(analyze(source, rules_dir, "skripsi")[0])) == 1


def test_parallel_hypotheses_are_dropped_by_yaml_ignore_patterns(rules_dir: Path) -> None:
    # Kalimat hipotesis panjang (> 24 kata) yang hanya beda label: tanpa pola abaikan YAML,
    # ketiganya lolos n-gram 8 + fuzz.ratio >= 92 + ambang kata. Pola YAML yang menahannya.
    h1 = (
        "H1: Terdapat pengaruh positif yang signifikan dari kepuasan kerja terhadap kinerja "
        "karyawan pada perusahaan manufaktur di Jawa Barat selama periode pengamatan "
        "penelitian ini berlangsung."
    )
    source = f"# Hipotesis\n\n{h1}\n\n{h1.replace('H1', 'H2')}\n\n{h1.replace('H1', 'Ho')}\n"
    doc = MarkdownParser().parse_text(source, Path("t.md"))
    config = load_profile("skripsi", rules_dir)

    without_ignore = InternalDuplicationAnalyzer([]).analyze(doc, config)
    assert len(without_ignore) == 3
    with_ignore = InternalDuplicationAnalyzer(load_grounding_patterns(config, rules_dir))
    assert with_ignore.analyze(doc, config) == []


def test_hypothesis_without_label_still_needs_minimum_shared_words(rules_dir: Path) -> None:
    sentence = (
        "Terdapat pengaruh positif yang signifikan dari kepuasan kerja terhadap kinerja "
        "karyawan pada perusahaan manufaktur."
    )
    source = f"# Hipotesis\n\n{sentence}\n\n{sentence}\n"
    assert analyze(source, rules_dir)[0] == []  # 16 kata < ambang 24


def test_single_template_sentence_is_below_minimum_shared_words(rules_dir: Path) -> None:
    source = f"# A\n\n{TEMPLATE_SENTENCE}\n\n# B\n\n{TEMPLATE_SENTENCE}\n"
    issues, _ = analyze(source, rules_dir)
    assert issues == []
    # Dengan ambang diturunkan, pasangan yang sama terdeteksi: ambang itulah yang menahannya.
    lowered, _ = analyze(source, rules_dir, tweak={"internal_dup_min_shared_words": 10})
    assert len(sim(lowered)) == 1


def test_short_sentences_are_ignored(rules_dir: Path) -> None:
    short = "Data diambil pagi hari. Alat dikalibrasi ulang. Hasil dicatat teliti."
    source = f"# A\n\n{short}\n\n# B\n\n{short}\n"
    assert analyze(source, rules_dir)[0] == []


def test_partial_overlap_is_info(rules_dir: Path) -> None:
    extra = (
        "Kebijakan insentif bagi bank sampah komunitas dinilai belum cukup menjangkau "
        "kelompok rumah tangga berpenghasilan rendah di pinggiran kota."
    )
    first, second = THREE_SENTENCES.split(". ")[:2]
    mixed = f"{extra} {first}. {second}."
    source = f"# A\n\n{THREE_SENTENCES}\n\n# B\n\n{mixed}\n"
    found = sim(analyze(source, rules_dir)[0])
    assert len(found) == 1
    # 2 kalimat sama (29 kata), tumpang tindih n-gram 65% < ambang WARNING 80%.
    assert found[0].severity == Severity.INFO
    assert found[0].evidence["matched_sentences"] == 2
    assert 0.5 <= found[0].evidence["ngram_overlap"] < 0.8


def test_captions_and_headings_are_skipped(rules_dir: Path) -> None:
    caption = (
        "Gambar 3. Skema pengolahan sampah organik menjadi kompos pada fasilitas komunal "
        "yang dikelola oleh warga setempat dengan pendampingan dinas terkait."
    )
    source = f"# A\n\n{caption}\n\n# B\n\n{caption}\n"
    assert analyze(source, rules_dir)[0] == []


def test_issue_cap_and_note(rules_dir: Path) -> None:
    blocks = []
    for n in range(4):
        # Setiap pasangan memakai kalimat unik agar membentuk 4 pasangan terpisah.
        unique = (
            f"Penelitian nomor{n} mencatat bahwa kelompok{n} peserta{n} mengalami perubahan{n} "
            f"perilaku{n} yang konsisten selama masa{n} pengamatan{n} berlangsung. "
            f"Selain itu kelompok{n} pembanding{n} tidak menunjukkan variasi{n} berarti{n} "
            f"pada ukuran{n} hasil{n} akhir{n} yang diamati oleh tim{n} peneliti{n}."
        )
        blocks.append(f"# Bagian A{n}\n\n{unique}\n\n# Bagian B{n}\n\n{unique}\n")
    issues, analyzer = analyze("\n".join(blocks), rules_dir, tweak={"internal_max_issues": 2})
    assert len(sim(issues)) == 2
    assert any("2 pasangan paragraf lain" in n for n in analyzer.last_notes)


def test_bibliography_and_quotes_are_skipped(rules_dir: Path) -> None:
    quote = "> " + THREE_SENTENCES.replace("\n", " ")
    source = f"# A\n\n{quote}\n\n# B\n\n{quote}\n"
    assert analyze(source, rules_dir)[0] == []
    bib_entry = (
        "Sari, D. (2020). Pengelolaan sampah rumah tangga di wilayah perkotaan masih menghadapi "
        "kendala pemilahan sejak dari sumbernya. Jurnal Lingkungan."
    )
    source_bib = f"# Daftar Pustaka\n\n{bib_entry}\n\n{bib_entry}\n"
    assert analyze(source_bib, rules_dir)[0] == []


# ---- v0.2a.1 Tahap 2 / Langkah 3: legenda tabel dan lampiran -----------------------------

LEGEND = (
    "Keterangan: Nilai rata-rata dari tiga kali ulangan pengukuran pada suhu ruang dengan "
    "simpangan baku yang dicantumkan dalam kurung di setiap kolom pengamatan tabel ini."
)


def test_repeated_legend_blocks_are_not_flagged(rules_dir: Path) -> None:
    source = (
        "# Hasil\n\nParagraf pembuka yang berbeda isinya untuk tabel pertama.\n\n"
        f"{LEGEND}\n\n# Pembahasan\n\nParagraf lain yang berbeda untuk tabel kedua.\n\n{LEGEND}\n"
    )
    issues, _ = analyze(source, rules_dir)
    assert sim(issues) == []


def test_legend_after_label_in_same_paragraph_is_cut_but_prose_before_it_still_counts(
    rules_dir: Path,
) -> None:
    source = (
        f"# Pendahuluan\n\n{THREE_SENTENCES} {LEGEND}\n\n# Pembahasan\n\n"
        f"Paragraf lain yang berbeda isinya sama sekali.\n\n{THREE_SENTENCES} Sumber: {LEGEND}\n"
    )
    issues, _ = analyze(source, rules_dir)
    found = sim(issues)
    # Duplikasi isi sungguhan tetap terdeteksi; legendanya tidak ikut dihitung.
    assert len(found) == 1
    assert found[0].evidence["matched_sentences"] == 3


def test_legend_label_inside_a_sentence_is_not_cut(rules_dir: Path) -> None:
    source = (
        f"# A\n\nSebagai catatan: {THREE_SENTENCES}\n\n# B\n\nParagraf berbeda sama sekali.\n\n"
        f"Sebagai catatan: {THREE_SENTENCES}\n"
    )
    issues, _ = analyze(source, rules_dir)
    assert len(sim(issues)) == 1


def test_lampiran_is_exempt_in_laporan_praktikum_but_not_in_skripsi(rules_dir: Path) -> None:
    source = (
        f"# Pembahasan\n\n{THREE_SENTENCES}\n\n# Lampiran\n\n{THREE_SENTENCES}\n\n"
        f"## Lampiran 1\n\n{THREE_SENTENCES}\n"
    )
    lap, _ = analyze(source, rules_dir, "laporan_praktikum")
    assert sim(lap) == []
    skripsi, _ = analyze(source, rules_dir, "skripsi")
    assert len(sim(skripsi)) >= 1
