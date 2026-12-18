"""GROUND-001 tests: claims without formal in-text citation, plus false-positive guards."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document as new_docx
from docx.oxml import parse_xml

from naskah_lint.analyzers.internal_grounding import InternalGroundingAnalyzer
from naskah_lint.config import (
    GroundingPattern,
    GroundingRuleFile,
    ProfileConfig,
    load_grounding_file,
    load_grounding_patterns,
    load_profile,
)
from naskah_lint.models.schemas import Document, DocumentFormat, Issue, Severity
from naskah_lint.parsers.docx_parser import DocxParser
from naskah_lint.parsers.markdown_parser import MarkdownParser

BIB = "\n## Daftar Pustaka\n\nSari, D. (2020). Uji laju reaksi. Jurnal Kimia.\n"
CITED = "Teori dasar tentang laju reaksi dijelaskan secara rinci dalam literatur (Sari, 2020).\n\n"
STUDY_NUM = (
    "Berbagai penelitian menunjukkan bahwa penggunaan media sosial meningkatkan keterlibatan "
    "siswa sebesar 45 persen di banyak sekolah menengah."
)
STUDY_ONLY = (
    "Berbagai penelitian menunjukkan bahwa penggunaan media sosial memengaruhi cara siswa "
    "membangun pertemanan di sekolah menengah."
)
NUM_ONLY = (
    "Pengguna layanan tersebut tumbuh pesat sehingga mencapai 45 persen dari seluruh populasi "
    "remaja di kota besar pada tahun terakhir."
)


def analyze(
    source: str,
    rules_dir: Path,
    profile: str = "makalah",
    language: str = "auto",
    *,
    tweak: dict[str, object] | None = None,
) -> list[Issue]:
    doc = MarkdownParser().parse_text(source, Path("t.md"))
    return run(doc, rules_dir, profile, language, tweak=tweak)


def run(
    doc: Document,
    rules_dir: Path,
    profile: str = "makalah",
    language: str = "auto",
    *,
    tweak: dict[str, object] | None = None,
) -> list[Issue]:
    config = load_profile(profile, rules_dir)
    if tweak:
        config.thresholds.update(tweak)
    patterns = load_grounding_patterns(config, rules_dir, language)
    return InternalGroundingAnalyzer(patterns).analyze(doc, config)


def ground(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.rule_id == "GROUND-001"]


def test_study_plus_number_without_citation_is_warning(rules_dir: Path) -> None:
    source = f"# Pendahuluan\n\n{CITED}{STUDY_NUM}\n{BIB}"
    issues = ground(analyze(source, rules_dir))
    assert len(issues) == 1
    issue = issues[0]
    assert issue.severity == Severity.WARNING
    assert "sitasi in-text formal" in issue.message
    assert "hasil penelitian Anda sendiri" in issue.message
    assert issue.location is not None and issue.location.paragraph_index == 2
    assert issue.suggestion
    assert {"GRD-ID-STUDY-002", "GRD-ID-NUM-001"} <= set(issue.evidence["triggers"])


def test_single_signal_is_info(rules_dir: Path) -> None:
    for text in (STUDY_ONLY, NUM_ONLY):
        issues = ground(analyze(f"# Pendahuluan\n\n{CITED}{text}\n{BIB}", rules_dir))
        assert [i.severity for i in issues] == [Severity.INFO], text


def test_paragraph_with_in_text_citation_is_covered(rules_dir: Path) -> None:
    text = STUDY_NUM.rstrip(".") + " (Sari, 2020)."
    assert ground(analyze(f"# Pendahuluan\n\n{CITED}{text}\n{BIB}", rules_dir)) == []


def test_own_data_and_cross_references_are_not_flagged(rules_dir: Path) -> None:
    own = (
        "Hasil pengujian menunjukkan nilai rata-rata sebesar 87,3 persen pada seluruh kelompok "
        "sampel yang diuji dalam percobaan ini."
    )
    xref = (
        "Seperti terlihat pada Tabel 2, peningkatan mencapai 45 persen dibandingkan dengan "
        "kondisi awal sebelum perlakuan diberikan kepada peserta."
    )
    numeric_after_self = (
        "Penelitian ini melibatkan 120 responden dari tiga sekolah yang berbeda di kota ini. "
        "Sebanyak 45 persen di antaranya menggunakan gawai lebih dari lima jam setiap hari."
    )
    source = f"# Pendahuluan\n\n{CITED}{own}\n\n{xref}\n\n{numeric_after_self}\n{BIB}"
    assert ground(analyze(source, rules_dir)) == []


def test_legal_references_cancel_triggers(rules_dir: Path) -> None:
    legal = (
        "Menurut para ahli hukum, ketentuan dalam Pasal 28D ayat 1 UUD 1945 menjamin kepastian "
        "hukum yang adil bagi seluruh warga negara Indonesia."
    )
    putusan = (
        "Berbagai penelitian menunjukkan arah yang sama dengan Putusan Mahkamah Konstitusi Nomor "
        "91/PUU-XVIII/2020 yang diucapkan pada akhir tahun itu."
    )
    source = f"# Pendahuluan\n\n{CITED}{legal}\n\n{putusan}\n{BIB}"
    assert ground(analyze(source, rules_dir)) == []


def test_footnote_marker_holds_back_flag(rules_dir: Path) -> None:
    source = (
        f"# Pendahuluan\n\n{CITED}{STUDY_NUM.rstrip('.')}[^1].\n\n[^1]: Sari (2020), hlm. 4.\n{BIB}"
    )
    assert ground(analyze(source, rules_dir)) == []


def test_exempt_sections_and_inheritance(rules_dir: Path) -> None:
    source = (
        f"# Pendahuluan\n\n{CITED}"
        f"# Kesimpulan\n\n{STUDY_NUM}\n\n"
        f"# Metode\n\n## Teknik Analisis Data\n\n{STUDY_NUM}\n{BIB}"
    )
    assert ground(analyze(source, rules_dir, "skripsi")) == []


def test_pembahasan_exempts_numbers_but_not_external_studies(rules_dir: Path) -> None:
    source = f"# Pendahuluan\n\n{CITED}# Hasil dan Pembahasan\n\n{NUM_ONLY}\n\n{STUDY_ONLY}\n{BIB}"
    issues = ground(analyze(source, rules_dir, "skripsi"))
    assert len(issues) == 1
    assert issues[0].evidence["has_study_signal"] is True
    assert issues[0].evidence["has_numeric_signal"] is False


def test_makalah_treats_hasil_as_numeric_exempt(rules_dir: Path) -> None:
    source = f"# Pendahuluan\n\n{CITED}# Hasil\n\n{NUM_ONLY}\n{BIB}"
    assert ground(analyze(source, rules_dir, "makalah")) == []


def test_laporan_praktikum_exempts_procedure_and_observation(rules_dir: Path) -> None:
    source = (
        f"# Pendahuluan\n\n{CITED}# Prosedur\n\n{NUM_ONLY}\n\n"
        f"# Data Pengamatan\n\n{STUDY_NUM}\n{BIB}"
    )
    assert ground(analyze(source, rules_dir, "laporan_praktikum")) == []


def test_short_paragraphs_are_ignored(rules_dir: Path) -> None:
    source = f"# Pendahuluan\n\n{CITED}Naik 45 persen saja.\n{BIB}"
    assert ground(analyze(source, rules_dir)) == []


def test_no_citations_gives_single_neutral_document_level_info(rules_dir: Path) -> None:
    source = f"# Pendahuluan\n\n{STUDY_NUM}\n\n{STUDY_ONLY}\n\n{NUM_ONLY}\n"
    issues = ground(analyze(source, rules_dir))
    assert len(issues) == 1
    issue = issues[0]
    assert issue.severity == Severity.INFO
    assert issue.evidence["scope"] == "document"
    assert issue.evidence["candidate_paragraphs"] == 3
    assert "belum ada sitasi/daftar pustaka di naskah" in issue.message
    assert "gaya sitasi belum dikenali pemeriksa" in issue.message
    assert "bukan tanda bahwa naskah aman" in issue.message


def test_bibliography_without_recognised_in_text_citations_is_document_level(
    rules_dir: Path,
) -> None:
    source = f"# Pendahuluan\n\n{STUDY_NUM}\n\n{STUDY_ONLY}\n{BIB}"
    issues = ground(analyze(source, rules_dir))
    assert len(issues) == 1 and issues[0].evidence["scope"] == "document"
    assert "Daftar pustaka terdeteksi (1 entri)" in issues[0].message


def test_document_without_claims_produces_nothing(rules_dir: Path) -> None:
    text = (
        "Kajian ini membahas pengaturan hak atas tanah ulayat dalam hukum agraria nasional "
        "secara deskriptif dan sistematis."
    )
    assert ground(analyze(f"# Pendahuluan\n\n{text}\n", rules_dir)) == []


def test_max_issues_cap_prefers_warnings_and_adds_note(rules_dir: Path) -> None:
    body = f"{STUDY_ONLY}\n\n{NUM_ONLY}\n\n{STUDY_ONLY}\n\n{STUDY_NUM}\n\n{NUM_ONLY}\n\n"
    source = f"# Pendahuluan\n\n{CITED}{body}{BIB}"
    config = load_profile("makalah", rules_dir)
    config.thresholds["internal_max_issues"] = 2
    analyzer = InternalGroundingAnalyzer(load_grounding_patterns(config, rules_dir))
    doc = MarkdownParser().parse_text(source, Path("t.md"))
    issues = analyzer.analyze(doc, config)
    assert len(issues) == 2
    assert Severity.WARNING in {i.severity for i in issues}
    assert len(analyzer.last_notes) == 1 and "3 paragraf lain" in analyzer.last_notes[0]


def test_pdf_findings_are_info_only_with_explanatory_note(rules_dir: Path) -> None:
    source = f"# Pendahuluan\n\n{CITED}{STUDY_NUM}\n{BIB}"
    doc = MarkdownParser().parse_text(source, Path("t.md"))
    doc.format = DocumentFormat.PDF
    config = load_profile("makalah", rules_dir)
    analyzer = InternalGroundingAnalyzer(load_grounding_patterns(config, rules_dir))
    issues = analyzer.analyze(doc, config)
    assert [i.severity for i in issues] == [Severity.INFO]
    assert any("PDF" in n for n in analyzer.last_notes)


def test_english_patterns_and_language_filter(rules_dir: Path) -> None:
    text = (
        "Several studies have shown that remote work increases productivity by about 30% "
        "across many technology companies worldwide."
    )
    cited = "Productivity has been studied widely in organisational research (Sari, 2020).\n\n"
    source = f"# Introduction\n\n{cited}{text}\n{BIB}"
    english = ground(analyze(source, rules_dir, language="en"))
    assert len(english) == 1
    assert english[0].evidence["has_study_signal"] is True
    assert english[0].severity == Severity.WARNING
    # Pola Indonesia tidak mengenali frasa studi Inggris; hanya angka "30%" yang lintas bahasa.
    indonesian = ground(analyze(source, rules_dir, language="id"))
    assert len(indonesian) == 1
    assert indonesian[0].evidence["has_study_signal"] is False
    assert indonesian[0].severity == Severity.INFO


def test_docx_footnote_reference_prevents_flag(rules_dir: Path, tmp_path: Path) -> None:
    docx = new_docx()
    docx.add_heading("Pendahuluan", level=1)
    docx.add_paragraph(CITED.strip())
    note = docx.add_paragraph(STUDY_NUM)
    note._p.append(
        parse_xml(
            '<w:r xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:footnoteReference w:id="2"/></w:r>'
        )
    )
    docx.add_paragraph(STUDY_ONLY)
    path = tmp_path / "fn.docx"
    docx.save(str(path))
    doc = DocxParser().parse(path)
    issues = ground(run(doc, rules_dir))
    # Paragraf berfootnote tidak ditandai; paragraf tanpa catatan kaki tetap ditandai.
    assert [i.location.paragraph_index for i in issues if i.location] == [3]


def test_grounding_files_validate(rules_dir: Path) -> None:
    seen: set[str] = set()
    for relative in ("id/grounding_signals.yaml", "en/grounding_signals.yaml"):
        rule_file = load_grounding_file(rules_dir / relative)
        assert rule_file.patterns
        for pattern in rule_file.patterns:
            assert pattern.id not in seen, f"id ganda: {pattern.id}"
            seen.add(pattern.id)
            if pattern.kind in {"external_study", "numeric_claim"}:
                assert pattern.suggestion, f"{pattern.id} tanpa suggestion"


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "X-1", "kind": "numeric_claim", "pattern": "(", "suggestion": "s"},
        {"id": "X-2", "kind": "numeric_claim", "pattern": "\\d+"},
        {"id": "X-3", "kind": "tidak_ada", "pattern": "x"},
        {"id": "X-4", "kind": "self_reference", "pattern": "x", "ekstra": 1},
    ],
)
def test_invalid_grounding_patterns_are_rejected(bad: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        GroundingPattern.model_validate(bad)


def test_duplicate_grounding_ids_are_rejected() -> None:
    entry = {"id": "X-1", "kind": "self_reference", "pattern": "x"}
    with pytest.raises(ValueError):
        GroundingRuleFile.model_validate({"language": "id", "patterns": [entry, entry]})


def test_profile_rejects_invalid_section_regex() -> None:
    with pytest.raises(ValueError):
        ProfileConfig.model_validate({"grounding_exempt_sections": ["("]})


def test_all_profiles_declare_v02a_checks_and_refs_flags_on(rules_dir: Path) -> None:
    for name in ("skripsi", "makalah", "laporan_praktikum"):
        profile = load_profile(name, rules_dir)
        assert profile.checks["grounding_internal"] is True
        assert profile.checks["duplication_internal"] is True
        assert profile.checks["source_grounding"] is True  # hanya berjalan dengan --refs-dir
        assert profile.checks["similarity"] is True  # hanya berjalan dengan --refs-dir
        assert profile.grounding_rule_files


# ---- v0.2a.1 Tahap 2 / Langkah 4: pemicu ganda, parameter uji, nama perlakuan, rumus korup ---

CORRUPT = 'P%[$*"#2^ Q%{}|~ 45% R%[$*# S^~@& 12% T%<>|{ U%[$*" V#2^~ W%{}| X@&_ Y%[$*# 30% Z%.'


def test_percentage_matched_by_id_and_en_patterns_counts_once_in_auto_mode(
    rules_dir: Path,
) -> None:
    percent = (
        "Pengguna layanan tersebut tumbuh pesat sehingga mencapai 45% dari seluruh populasi "
        "remaja di kota besar pada tahun terakhir."
    )
    source = f"# Pendahuluan\n\n{CITED}{percent}\n{BIB}"
    auto = ground(analyze(source, rules_dir, language="auto"))
    assert len(auto) == 1
    triggers = auto[0].evidence["triggers"]
    assert triggers.count("GRD-ID-NUM-001") == 1
    assert "GRD-EN-NUM-001" not in triggers  # kembaran EN dilebur ke pemicu ID yang sama
    only_id = ground(analyze(source, rules_dir, language="id"))
    assert only_id[0].evidence["triggers"] == triggers


def test_distinct_study_patterns_are_not_merged(rules_dir: Path) -> None:
    source = f"# Pendahuluan\n\n{CITED}{STUDY_NUM}\n{BIB}"
    triggers = ground(analyze(source, rules_dir))[0].evidence["triggers"]
    assert {"GRD-ID-STUDY-001", "GRD-ID-STUDY-002", "GRD-ID-NUM-001"} <= set(triggers)


@pytest.mark.parametrize(
    "sentence",
    [
        "Analisis varians dilakukan pada taraf signifikansi 5% untuk seluruh perlakuan yang diuji.",
        "Seluruh uji lanjut memakai tingkat kepercayaan 95% pada semua kelompok perlakuan yang ada.",
        "Perbedaan dianggap nyata bila nilai p lebih kecil dari taraf nyata 5 persen pada uji ini.",
        "Roti kontrol dibuat dari 100% tepung terigu tanpa tambahan bahan lain apa pun di dalamnya.",
        "Formulasi roti dengan substitusi 20% pati singkong dibandingkan dengan roti kontrol saja.",
    ],
)
def test_significance_level_and_treatment_names_are_not_numeric_claims(
    sentence: str, rules_dir: Path
) -> None:
    source = f"# Pendahuluan\n\n{CITED}{sentence}\n{BIB}"
    assert ground(analyze(source, rules_dir)) == []


def test_real_percentage_next_to_significance_level_is_still_flagged(rules_dir: Path) -> None:
    sentence = (
        "Uji dilakukan pada taraf signifikansi 5% sedangkan pengguna layanan tersebut tumbuh "
        "hingga 45 persen dari seluruh populasi remaja di kota besar."
    )
    found = ground(analyze(f"# Pendahuluan\n\n{CITED}{sentence}\n{BIB}", rules_dir))
    assert len(found) == 1
    assert found[0].evidence["matches"] == ["45 persen"]


def test_other_percentage_with_treatment_word_nearby_is_not_overexempted(rules_dir: Path) -> None:
    sentence = (
        "Pengguna layanan tersebut tumbuh pesat sehingga 45 persen dari seluruh populasi "
        "remaja di kota besar memakainya pada tahun terakhir."
    )
    assert len(ground(analyze(f"# Pendahuluan\n\n{CITED}{sentence}\n{BIB}", rules_dir))) == 1


def test_corrupt_pdf_formula_text_is_skipped(rules_dir: Path) -> None:
    source = f"# Pendahuluan\n\n{CITED}{CORRUPT}\n{BIB}"
    assert ground(analyze(source, rules_dir)) == []


def test_symbols_in_ordinary_prose_do_not_trigger_corrupt_filter(rules_dir: Path) -> None:
    prose = (
        "Pengguna layanan tersebut (n = 20) tumbuh pesat sehingga mencapai 45% dari seluruh "
        "populasi remaja di kota besar [lihat Gambar 2] pada tahun terakhir."
    )
    found = ground(analyze(f"# Pendahuluan\n\n{CITED}{prose}\n{BIB}", rules_dir))
    assert found == []  # dibatalkan rujukan diri/silang, bukan oleh filter derau
    plain = NUM_ONLY.replace("persen", "%")
    assert len(ground(analyze(f"# Pendahuluan\n\n{CITED}{plain}\n{BIB}", rules_dir))) == 1
