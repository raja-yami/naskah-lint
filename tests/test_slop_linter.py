"""SlopLinter tests: rule files, profile loading, detections, and false-positive guards."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from naskah_lint.analyzers.slop_linter import SlopLinter
from naskah_lint.config import list_profiles, load_profile, load_rule_file
from naskah_lint.models.schemas import (
    AuditReport,
    Document,
    DocumentFormat,
    Issue,
    IssueCategory,
    Severity,
)
from naskah_lint.parsers.docx_parser import DocxParser
from naskah_lint.parsers.markdown_parser import MarkdownParser


def lint(
    source: str, rules_dir: Path, profile: str = "skripsi", language: str = "auto"
) -> list[Issue]:
    doc = MarkdownParser().parse_text(source, Path("t.md"))
    return SlopLinter(rules_dir).analyze(doc, profile, language)


def test_all_yaml_rule_files_load_and_validate(rules_dir: Path) -> None:
    files = list(rules_dir.rglob("*.yaml"))
    assert len(files) >= 7
    ids: list[str] = []
    for path in files:
        assert isinstance(yaml.safe_load(path.read_text(encoding="utf-8")), dict)
        if path.parent.name != "profiles":
            ids.extend(rule.id for rule in load_rule_file(path).rules)
    assert len(ids) == len(set(ids)), "ID aturan harus unik"


def test_every_rule_has_suggestion(rules_dir: Path) -> None:
    for path in rules_dir.rglob("*.yaml"):
        if path.parent.name == "profiles":
            continue
        for rule in load_rule_file(path).rules:
            assert rule.suggestion, f"{rule.id} tanpa suggestion"


def test_profiles(rules_dir: Path) -> None:
    assert list_profiles(rules_dir) == ["laporan_praktikum", "makalah", "skripsi"]
    profile = load_profile("skripsi", rules_dir)
    assert profile.name == "skripsi"
    assert profile.checks["slop_linter"] is True
    assert "id/ai_slop_phrases.yaml" in profile.enabled_rule_files
    with pytest.raises(FileNotFoundError):
        load_profile("tidak_ada", rules_dir)


def test_invalid_rule_file_is_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        "language: id\nrules:\n  - id: X-1\n    match_type: regex\n    pattern: '('\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="regex tidak valid"):
        load_rule_file(bad)


def test_sample_detections(sample_md: Path, rules_dir: Path) -> None:
    doc = MarkdownParser().parse(sample_md)
    issues = SlopLinter(rules_dir).analyze(doc, "skripsi")
    ids = {i.rule_id for i in issues}
    assert {"ID-SLOP-001", "ID-SLOP-002", "ID-SLOP-003", "ID-FMT-001", "ID-FMT-002"} <= ids
    assert "ID-TRANS-001" in ids
    burst = [i for i in issues if i.rule_id == "ID-FMT-003"]
    assert any(i.evidence["scope"] == "Pembahasan" and i.evidence["std_words"] == 0 for i in burst)


def test_quotes_and_quoted_phrases_are_not_flagged(sample_md: Path, rules_dir: Path) -> None:
    doc = MarkdownParser().parse(sample_md)
    issues = SlopLinter(rules_dir).analyze(doc, "skripsi")
    slop = [i for i in issues if i.rule_id.startswith("ID-SLOP")]
    assert len(slop) == 3, "hanya 3 frasa asli; blockquote dan frasa bertanda petik dilewati"
    assert all("kutipan blok" not in (i.excerpt or "") for i in slop)
    assert not any(
        i.evidence.get("matched", "").lower() == "di tengah pesatnya perkembangan teknologi"
        for i in slop
    )


def test_issue_locations_have_lines_and_sections(sample_md: Path, rules_dir: Path) -> None:
    doc = MarkdownParser().parse(sample_md)
    issues = SlopLinter(rules_dir).analyze(doc, "skripsi")
    first = next(i for i in issues if i.rule_id == "ID-SLOP-001")
    assert first.location is not None
    assert first.location.line_number == 7
    assert first.location.section == "Pendahuluan"
    assert first.suggestion
    fmt = next(i for i in issues if i.rule_id == "ID-FMT-002")
    assert fmt.location is not None and fmt.location.line_number == 16


def test_clean_prose_has_no_findings(rules_dir: Path) -> None:
    text = (
        "# Metode\n\nKami mengukur laju reaksi pada 30, 40, dan 50 derajat Celsius. "
        "Setiap pengukuran diulang tiga kali. Hasilnya menunjukkan bahwa laju reaksi naik "
        "hampir dua kali lipat pada setiap kenaikan sepuluh derajat. Ketidakpastian terbesar "
        "datang dari pembacaan volume gas.\n"
    )
    assert lint(text, rules_dir) == []


def test_single_em_dash_is_tolerated_but_three_are_not(rules_dir: Path) -> None:
    one = "# A\n\nSatu kalimat biasa \u2014 dengan satu tanda pisah panjang saja di sini.\n"
    three = "# A\n\n" + " ".join(f"Kalimat nomor {n} \u2014 ada jeda." for n in range(3)) + "\n"
    assert not [i for i in lint(one, rules_dir) if i.rule_id == "ID-FMT-001"]
    flagged = [i for i in lint(three, rules_dir) if i.rule_id == "ID-FMT-001"]
    assert len(flagged) == 1 and flagged[0].evidence["count"] == 3


def test_english_rules_and_language_filter(rules_dir: Path) -> None:
    text = "# Intro\n\nIn this paper we delve into the ever-evolving landscape of chemistry.\n"
    assert {i.rule_id for i in lint(text, rules_dir)} >= {"EN-SLOP-001"}
    assert lint(text, rules_dir, language="id") == []
    assert lint(text, rules_dir, language="en")


def test_phrase_is_not_matched_inside_longer_words(rules_dir: Path) -> None:
    text = "# A\n\nKami membahas delve-intolerance dan undelve intoxication.\n"
    assert not [i for i in lint(text, rules_dir) if i.rule_id == "EN-SLOP-001"]


def test_profile_threshold_changes_burstiness(rules_dir: Path) -> None:
    body = " ".join(
        f"Kalimat {w} punya panjang {n} kata saja ya." for n, w in enumerate("abcdefghij")
    )
    text = f"# B\n\n{body}\n"
    strict = [i for i in lint(text, rules_dir, "skripsi") if i.rule_id == "ID-FMT-003"]
    assert strict


def test_metrics(sample_md: Path, rules_dir: Path) -> None:
    doc = MarkdownParser().parse(sample_md)
    metrics = SlopLinter(rules_dir).compute_metrics(doc)["sentence_length"]
    assert metrics["document"]["sentences"] > 20
    pembahasan = next(s for s in metrics["sections"] if s["title"] == "Pembahasan")
    assert pembahasan["sentences"] == 10 and pembahasan["std_words"] == 0


def test_docx_findings_use_paragraph_locations(sample_docx: Path, rules_dir: Path) -> None:
    doc = DocxParser().parse(sample_docx)
    issues = SlopLinter(rules_dir).analyze(doc, "skripsi")
    slop = [i for i in issues if i.rule_id.startswith("ID-SLOP")]
    assert [i.rule_id for i in slop] == ["ID-SLOP-001"], "kutipan blok (style Quote) dilewati"
    assert slop[0].location is not None
    assert slop[0].location.line_number is None
    assert slop[0].location.paragraph_index == 1


def test_audit_report_recompute_summary() -> None:
    doc = Document(
        path=Path("c.md"), format=DocumentFormat.MARKDOWN, raw_text="Satu dua tiga empat lima."
    )
    report = AuditReport(
        document_path=doc.path,
        issues=[
            Issue(
                rule_id="ID-SLOP-001",
                category=IssueCategory.SLOP,
                severity=Severity.WARNING,
                message="Terdeteksi.",
            )
        ],
    )
    summary = report.recompute_summary(doc)
    assert summary.total_issues == 1
    assert summary.by_severity["warning"] == 1
    assert summary.word_count == 5


def test_indonesian_ai_slop_phrases_and_consecutive_enumeration(rules_dir: Path) -> None:
    text = (
        "# Pembahasan\n\n"
        "Teknologi ini mengubah lanskap pendidikan dan memiliki peran strategis dalam "
        "pendekatan komprehensif yang tidak dapat diabaikan serta tidak dapat dianggap remeh.\n\n"
        "Pertama, faktor anonimitas memicu perilaku negatif. Hal ini terjadi setiap hari.\n\n"
        "Kedua, literasi digital masih rendah. Banyak pengguna belum memahaminya.\n\n"
        "Ketiga, normalisasi ujaran kasar memperburuk situasi. Pengawasan perlu ditingkatkan.\n"
    )
    issues = lint(text, rules_dir, profile="makalah")
    rule_ids = {i.rule_id for i in issues}
    assert {"ID-SLOP-001", "ID-SLOP-002", "ID-SLOP-003", "ID-SLOP-004", "ID-TRANS-002"} <= rule_ids
    assert any(
        i.rule_id == "ID-TRANS-002" and i.evidence.get("kind") == "consecutive_paragraphs"
        for i in issues
    )


# ---- v0.2a.1 Tahap 2 / Langkah 2: penyaringan statistik burstiness -----------------------


def _doc(items: list[tuple[str, str]], headings: bool = True) -> Document:
    from naskah_lint.models.schemas import Paragraph

    paragraphs = []
    for i, (section, text) in enumerate(items):
        paragraphs.append(Paragraph(index=i, text=text, section=section))
    if headings:
        paragraphs.insert(0, Paragraph(index=0, text="Bab", section="Bab", is_heading=True))
        paragraphs = [p.model_copy(update={"index": n}) for n, p in enumerate(paragraphs)]
    return Document(path=Path("x.md"), format=DocumentFormat.MARKDOWN, paragraphs=paragraphs)


def _sentence_total(doc: Document, rules_dir: Path) -> int:
    metrics = SlopLinter(rules_dir).compute_metrics(doc)["sentence_length"]
    return int(metrics["document"]["sentences"])


GOOD = "Kalimat ini cukup panjang untuk dihitung dalam statistik."


def test_burstiness_ignores_cover_preamble_when_headings_exist(rules_dir: Path) -> None:
    doc = _doc([("(Pembuka)", GOOD), ("Bab", GOOD)])
    assert _sentence_total(doc, rules_dir) == 1


def test_burstiness_keeps_preamble_when_document_has_no_headings(rules_dir: Path) -> None:
    doc = _doc([("(Pembuka)", GOOD), ("(Pembuka)", GOOD)], headings=False)
    assert _sentence_total(doc, rules_dir) == 2


def test_burstiness_ignores_list_items(rules_dir: Path) -> None:
    doc = _doc(
        [
            ("Bab", "- Butir daftar bullet yang cukup panjang untuk dihitung."),
            ("Bab", "1. Butir daftar bernomor yang cukup panjang untuk dihitung."),
            ("Bab", "(a) Butir daftar huruf yang cukup panjang untuk dihitung."),
            ("Bab", GOOD),
        ]
    )
    assert _sentence_total(doc, rules_dir) == 1


def test_burstiness_ignores_short_fragments_equations_and_cid(rules_dir: Path) -> None:
    doc = _doc(
        [
            ("Bab", "Ya. Tidak. Baik sekali."),
            ("Bab", "P = k [A]^2 [B] / (1 + K [C]) + 0.5 * 12.3 = 4.5 (cid:12)(cid:3)"),
            ("Bab", "Nilai y = 2x^2 + 3x - 5 = 0 dengan x1 = 1.5 dan x2 = -2.5"),
            ("Bab", GOOD),
        ]
    )
    assert _sentence_total(doc, rules_dir) == 1


def test_cover_text_no_longer_triggers_id_fmt_003(rules_dir: Path) -> None:
    uniform_cover = " ".join(f"Baris sampul nomor {w} dengan panjang sama." for w in "abcdefghij")
    text = f"{uniform_cover}\n\n# Pendahuluan\n\nKalimat pendek ini cukup. {GOOD} Sudah.\n"
    issues = lint(text, rules_dir)
    assert not [i for i in issues if i.rule_id == "ID-FMT-003"]
