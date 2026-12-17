"""CitationSyncAnalyzer tests on parsed documents and hand-built citations."""

from __future__ import annotations

from pathlib import Path

from naskah_lint.analyzers.citation_sync import CitationSyncAnalyzer
from naskah_lint.models.schemas import Citation, Document
from naskah_lint.parsers.markdown_parser import MarkdownParser


def parse(source: str) -> Document:
    return MarkdownParser().parse_text(source, Path("t.md"))


def rule_ids(doc: Document) -> list[str]:
    return sorted(i.rule_id for i in CitationSyncAnalyzer().analyze(doc))


def test_sample_has_one_orphan_and_one_uncited(sample_md: Path) -> None:
    issues = CitationSyncAnalyzer().analyze(MarkdownParser().parse(sample_md))
    by_id = {i.rule_id: i for i in issues}
    assert sorted(by_id) == ["CITE-001", "CITE-002"]
    assert by_id["CITE-001"].evidence["key"] == "hidayat2021"
    assert by_id["CITE-001"].location is not None
    assert by_id["CITE-001"].location.line_number == 9
    assert "Wijaya" in (by_id["CITE-002"].excerpt or "")


def test_fully_synced_document_is_clean() -> None:
    doc = parse(
        "# T\n\nIsi (Sari, 2020).\n\n## Daftar Pustaka\n\nSari, D. (2020). Judul. Jurnal.\n"
    )
    assert rule_ids(doc) == []


def test_missing_bibliography_section() -> None:
    doc = parse("# T\n\nIsi (Sari, 2020) dan (Putra, 2019).\n")
    assert rule_ids(doc) == ["CITE-004"]


def test_year_suffix_matching() -> None:
    doc = parse(
        "# T\n\nIsi (Sari, 2020) dan (Putra, 2019a).\n\n## Daftar Pustaka\n\n"
        "Sari, D. (2020a). A. J.\nSari, D. (2020b). B. J.\nPutra, A. (2019). C. J.\n"
    )
    ids = rule_ids(doc)
    assert "CITE-001" in ids  # putra2019a tidak ada, entri hanya putra2019
    assert "CITE-003" not in ids
    assert "CITE-002" in ids  # putra2019 tidak terkait ke 2019a


def test_duplicate_author_year_is_ambiguous() -> None:
    doc = parse(
        "# T\n\nIsi (Sari, 2020).\n\n## Daftar Pustaka\n\nSari, D. (2020). A. J.\nSari, D. (2020). B. J.\n"
    )
    assert "CITE-003" in rule_ids(doc)


def test_ieee_numeric_sync() -> None:
    doc = parse(
        "# T\n\nIsi [1], [3].\n\n## References\n\n"
        '[1] A. Sari, "Satu," 2020.\n[2] B. Putra, "Dua," 2019.\n'
    )
    issues = CitationSyncAnalyzer().analyze(doc)
    assert sorted((i.rule_id, i.evidence["key"]) for i in issues) == [
        ("CITE-001", "3"),
        ("CITE-002", "2"),
    ]


def test_style_mismatch_skips_matching() -> None:
    doc = parse("# T\n\nIsi [1].\n\n## Daftar Pustaka\n\nSari, D. (2020). A. J.\n")
    assert rule_ids(doc) == ["CITE-006"]


def test_unparseable_entry_is_info() -> None:
    doc = parse(
        "# T\n\nIsi (Sari, 2020).\n\n## Daftar Pustaka\n\nSari, D. (2020). A. J.\nCatatan bebas tanpa pola\n"
    )
    ids = rule_ids(doc)
    assert ids == ["CITE-005"]


def test_no_citations_no_issues_for_empty_document() -> None:
    doc = Document(path=Path("x.md"))
    assert CitationSyncAnalyzer().analyze(doc) == []
    doc.bibliography_entries = [
        Citation(raw_text="x", citation_key="a2020", is_bibliography_entry=True)
    ]
    assert rule_ids(doc) == ["CITE-002"]


def test_cite_002_wording_mentions_formal_in_text_citation() -> None:
    doc = parse(
        "# T\n\nIsi (Sari, 2020).\n\n## Daftar Pustaka\n\nSari, D. (2020). A. J.\n"
        "Wijaya, B. (2018). Dasar kinetika. Penerbit.\n"
    )
    issue = next(i for i in CitationSyncAnalyzer().analyze(doc) if i.rule_id == "CITE-002")
    assert "sitasi in-text formal" in issue.message
    assert issue.severity.value == "warning"
    assert issue.evidence["footnotes_present"] is False
    assert "catatan kaki" not in issue.message


def test_cite_002_drops_to_info_only_when_footnote_content_is_unreadable() -> None:
    # v0.2b: penanda tanpa isi terbaca (mis. footnotes.xml rusak) tetap menurunkan ke INFO.
    from naskah_lint.models.schemas import DocumentFormat
    from naskah_lint.parsers.base import Block, assemble_document

    blocks = [
        Block("T", "heading"),
        Block("Isi (Sari, 2020) dan klaim lain.", footnote_refs=1),
        Block("Daftar Pustaka", "heading"),
        Block("Sari, D. (2020). A. J."),
        Block("Wijaya, B. (2018). Dasar kinetika. Penerbit."),
    ]
    doc = assemble_document(Path("t.docx"), DocumentFormat.DOCX, "id", blocks)
    assert doc.metadata["footnote_paragraphs"]
    assert doc.metadata["footnote_content_readable"] is False
    issue = next(i for i in CitationSyncAnalyzer().analyze(doc) if i.rule_id == "CITE-002")
    assert issue.severity.value == "info"
    assert "sitasi in-text formal" in issue.message
    assert "catatan kaki" in issue.message
    assert issue.evidence["footnotes_present"] is True


def test_readable_footnote_content_is_matched_instead_of_softening_cite_002() -> None:
    # v0.2b: isi [^n] dibaca; sitasi di dalamnya mencocokkan entri, entri lain tetap WARNING.
    doc = parse(
        "# T\n\nIsi (Sari, 2020) dan klaim lain[^1].\n\n[^1]: Wijaya, 2018.\n\n"
        "## Daftar Pustaka\n\nSari, D. (2020). A. J.\nWijaya, B. (2018). Dasar kinetika. Penerbit.\n"
        "Putra, C. (2019). Tidak dikutip. Penerbit.\n"
    )
    assert doc.metadata["footnote_content_readable"] is True
    cite002 = [i for i in CitationSyncAnalyzer().analyze(doc) if i.rule_id == "CITE-002"]
    assert [i.evidence["key"] for i in cite002] == ["putra2019"]
    assert cite002[0].severity.value == "warning"
    assert cite002[0].evidence["footnotes_present"] is False


# ---- v0.2a.1 Tahap 2: alias singkatan eksplisit dan pengecualian regulasi ---------------


def test_explicit_bracket_abbreviation_matches_in_text_citation_of_same_year() -> None:
    doc = parse(
        "# T\n\nData tercatat (BPS, 2017).\n\n## Daftar Pustaka\n\n"
        "[BPS] Badan Pusat Statistik. 2017. Kedatangan Wisatawan. Jakarta.\n"
    )
    assert rule_ids(doc) == []


def test_alias_still_requires_the_same_year() -> None:
    doc = parse(
        "# T\n\nData tercatat (BPS, 2015).\n\n## Daftar Pustaka\n\n"
        "[BPS] Badan Pusat Statistik. 2017. Kedatangan Wisatawan. Jakarta.\n"
    )
    assert rule_ids(doc) == ["CITE-001", "CITE-002"]


def test_abbreviation_is_not_guessed_without_explicit_form() -> None:
    doc = parse(
        "# T\n\nMenurut FAO (2022) pangan penting.\n\n## Daftar Pustaka\n\n"
        "Food and Agriculture Organization. (2022). The state of food. Roma.\n"
    )
    assert rule_ids(doc) == ["CITE-001", "CITE-002"]


def test_regulation_entries_do_not_raise_cite_005_but_unreadable_entries_do() -> None:
    doc = parse(
        "# T\n\nIsi (Sari, 2020).\n\n## Daftar Pustaka\n\n"
        "Sari, D. (2020). Judul. Jurnal.\n\n"
        "Undang-Undang Nomor 18 Tahun 2008 tentang Pengelolaan Sampah.\n\n"
        "Catatan kuliah minggu ketiga tanpa pola.\n"
    )
    issues = CitationSyncAnalyzer().analyze(doc)
    assert [i.rule_id for i in issues] == ["CITE-005"]
    assert "Catatan kuliah" in (issues[0].excerpt or "")


def test_alias_keys_field_defaults_to_empty() -> None:
    assert Citation(raw_text="x").alias_keys == []
