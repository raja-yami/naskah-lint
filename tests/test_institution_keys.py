"""Langkah 4.5: kunci sitasi penulis institusi memakai seluruh nama, bukan token terakhir."""

from __future__ import annotations

from pathlib import Path

from naskah_lint.analyzers.citation_sync import CitationSyncAnalyzer
from naskah_lint.parsers.citation_extractor import CitationExtractor, make_key, org_slug
from naskah_lint.parsers.markdown_parser import MarkdownParser

EX = CitationExtractor()


def _keys(text: str) -> list[str]:
    return [c.citation_key or "" for _o, c in EX.find_citations(text)]


def test_org_slug_uses_all_meaningful_words_and_drops_republic_tail() -> None:
    assert org_slug("Dewan Energi Nasional") == "dewanenerginasional"
    assert org_slug("World Energy Council") == "worldenergycouncil"
    assert org_slug("Kementerian Energi dan Sumber Daya Mineral") == (
        "kementerianenergisumberdayamineral"
    )
    assert org_slug("Kementerian Energi dan Sumber Daya Mineral Republik Indonesia") == (
        "kementerianenergisumberdayamineral"
    )
    assert org_slug("Kementerian Kesehatan RI") == "kementeriankesehatan"


def test_persons_and_single_words_are_not_treated_as_institutions() -> None:
    for phrase in ("Sari", "Bank & Lee", "Sari, D.", "Sari dan Putra", "OECD", "Bank"):
        assert org_slug(phrase) is None
    # penulis pertama tetap menjadi kunci, seperti sebelumnya
    assert _keys("Hasil ini terbukti (Bank & Lee, 2020).") == ["bank2020"]


def test_institutions_with_same_last_word_no_longer_collide() -> None:
    assert make_key("Bank Indonesia", "2020") != make_key(
        "Kementerian Keuangan Republik Indonesia", "2020"
    )
    assert make_key("Bank Indonesia", "2020") == "bankindonesia2020"


def test_in_text_forms_of_an_institution_share_one_key() -> None:
    assert _keys("Dewan Energi Nasional (2023) menyatakan ...") == ["dewanenerginasional2023"]
    assert _keys("Seperti dicatat (Dewan Energi Nasional, 2023).") == ["dewanenerginasional2023"]
    assert _keys("Menurut Kementerian Energi dan Sumber Daya Mineral (2022) ...") == [
        "kementerianenergisumberdayamineral2022"
    ]
    assert _keys("(Kementerian Energi dan Sumber Daya Mineral, 2022)") == [
        "kementerianenergisumberdayamineral2022"
    ]


def test_bibliography_entry_key_matches_in_text_key() -> None:
    bib = EX.parse_reference(
        "Kementerian Energi dan Sumber Daya Mineral Republik Indonesia. (2022). Rencana umum "
        "energi nasional. Jakarta: Kementerian ESDM."
    )
    assert bib.citation_key == "kementerianenergisumberdayamineral2022"
    assert bib.authors == ["Kementerian Energi dan Sumber Daya Mineral Republik Indonesia"]
    assert _keys("(Kementerian Energi dan Sumber Daya Mineral, 2022)") == [bib.citation_key]


def test_explicit_acronym_alias_still_works_and_is_not_guessed() -> None:
    explicit = EX.parse_reference("World Health Organization (WHO). (2021). Laporan. Jenewa.")
    assert explicit.alias_keys == ["who2021"]
    guessed = EX.parse_reference("World Energy Council. (2023). Trilemma index. London.")
    assert guessed.alias_keys == []


def test_institutional_cites_sync_without_false_cite_001_or_002(tmp_path: Path) -> None:
    path = tmp_path / "n.md"
    path.write_text(
        "# Pembahasan\n\n"
        "Dewan Energi Nasional (2023) memproyeksikan bauran energi. Hal serupa dilaporkan "
        "(International Energy Agency, 2023) dan (Kementerian Energi dan Sumber Daya Mineral, "
        "2022).\n\n"
        "## Daftar Pustaka\n\n"
        "Dewan Energi Nasional. (2023). Outlook energi Indonesia 2023. Jakarta: DEN.\n\n"
        "International Energy Agency. (2023). Southeast Asia energy outlook 2023. Paris: IEA.\n\n"
        "Kementerian Energi dan Sumber Daya Mineral Republik Indonesia. (2022). Rencana umum "
        "energi nasional. Jakarta: Kementerian ESDM.\n",
        encoding="utf-8",
    )
    doc = MarkdownParser().parse(path)
    issues = CitationSyncAnalyzer().analyze(doc)
    assert [i.rule_id for i in issues if i.rule_id in {"CITE-001", "CITE-002", "CITE-003"}] == []
