"""Langkah 4.5: saran "mungkin maksud Anda" pada CITE-001 untuk salah ketik ringan nama penulis."""

from __future__ import annotations

from pathlib import Path

from naskah_lint.analyzers.citation_sync import CitationSyncAnalyzer
from naskah_lint.models.schemas import Issue, Severity
from naskah_lint.parsers.markdown_parser import MarkdownParser

BIB = (
    "## Daftar Pustaka\n\n"
    "Okotori, T. W., & Ayunku, P. (2020). Trilemma Mundell-Fleming. Jurnal Ekonomi.\n\n"
    "Aprilinafiah, M., & Basalamah, Z. (2021). Analisis kurs dan inflasi. Jurnal Bisnis.\n\n"
    "Lee, K. (2020). Judul pendek. Jurnal Lain.\n"
)


def _cite001(body: str, tmp_path: Path) -> list[Issue]:
    path = tmp_path / "n.md"
    path.write_text(f"# Pembahasan\n\n{body}\n\n{BIB}", encoding="utf-8")
    doc = MarkdownParser().parse(path)
    return [i for i in CitationSyncAnalyzer().analyze(doc) if i.rule_id == "CITE-001"]


def test_light_typo_in_first_author_gets_did_you_mean(tmp_path: Path) -> None:
    [issue] = _cite001("Penelitian Oktori & Ayunku (2020) membuktikan hal ini.", tmp_path)
    assert issue.severity == Severity.ERROR  # tetap ketidakcocokan; hanya saran tambahan
    assert issue.suggestion is not None and "Mungkin maksud Anda: Okotori & Ayunku (2020)" in (
        issue.suggestion
    )
    [guess] = issue.evidence["did_you_mean"]
    assert guess["key"] == "okotori2020" and guess["similarity"] >= 85


def test_typo_in_second_example_matches_same_year_entry(tmp_path: Path) -> None:
    [issue] = _cite001("Sejalan dengan Aprilinafian & Basalamah (2021) hasilnya sama.", tmp_path)
    assert issue.suggestion is not None and "Aprilinafiah & Basalamah (2021)" in issue.suggestion


def test_no_suggestion_for_different_year_dissimilar_name_or_short_name(tmp_path: Path) -> None:
    # tahun berbeda
    [a] = _cite001("Menurut Okotori (2019) hal ini terjadi.", tmp_path)
    # nama berbeda jauh
    [b] = _cite001("Menurut Zulkarnain (2020) hal ini terjadi.", tmp_path)
    # nama terlalu pendek untuk ditebak ("Lea" ~ "Lee")
    [c] = _cite001("Menurut Lea (2020) hal ini terjadi.", tmp_path)
    for issue in (a, b, c):
        assert "did_you_mean" not in issue.evidence
        assert "Mungkin maksud Anda" not in (issue.suggestion or "")
        assert "Tambahkan sumbernya" in (issue.suggestion or "")


def test_exact_match_produces_no_cite_001(tmp_path: Path) -> None:
    assert _cite001("Penelitian Okotori & Ayunku (2020) membuktikan hal ini.", tmp_path) == []
