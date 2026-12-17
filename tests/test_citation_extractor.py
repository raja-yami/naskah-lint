"""CitationExtractor tests: APA, Harvard, IEEE, narrative, and bibliography parsing."""

from __future__ import annotations

import pytest

from naskah_lint.parsers.citation_extractor import (
    CitationExtractor,
    is_bibliography_title,
    make_key,
)

EX = CitationExtractor()


def keys(text: str) -> list[str | None]:
    return [c.citation_key for _o, c in EX.find_citations(text)]


def test_apa_parenthetical_multiple_and_suffix() -> None:
    assert keys("Lihat (Putra & Lee, 2019; Sari et al., 2020a, hlm. 4).") == [
        "putra2019",
        "sari2020a",
    ]


def test_harvard_and_indonesian_connectors() -> None:
    assert keys("Hal ini diuji (Sari 2020) dan (Putra dan Lee, 2019).") == ["sari2020", "putra2019"]


def test_narrative_forms() -> None:
    assert keys("Menurut Sari dkk. (2020) serta Putra dan Lee (2019) hasilnya beda.") == [
        "sari2020",
        "putra2019",
    ]


def test_ieee_numeric_with_list_and_range() -> None:
    assert keys("Lihat [1], [2, 4] dan [6-8].") == ["1", "2", "4", "6", "7", "8"]


def test_false_positives_are_ignored() -> None:
    assert keys("Pada (tahun 2020) dan (Gambar 2020) serta Tabel (2020) tidak relevan.") == []
    assert keys("Sejak (2020) saja tanpa penulis.") == []


def test_particle_surname_key() -> None:
    assert keys("Seperti ditunjukkan (van der Berg, 2018).") == ["berg2018"]
    assert make_key("Kementerian Kesehatan RI", "2020") == "ri2020"


@pytest.mark.parametrize(
    ("entry", "key", "year"),
    [
        ("Sari, D. (2020). Judul. Jurnal, 1(1), 1-2.", "sari2020", 2020),
        ("Putra, A., & Lee, C. (2019a). Judul lain. Jurnal.", "putra2019a", 2019),
        ("Sari, D. and Putra, A. 2020. Judul Harvard. Penerbit.", "sari2020", 2020),
        ('[3] A. B. Sari, C. Putra, "Judul IEEE," J. Kimia, 2021.', "3", 2021),
        ('12. B. Wijaya, "Judul bernomor," Penerbit, 2015.', "12", 2015),
        ("3. Sari, D. (2020). Judul APA dalam daftar bernomor.", "sari2020", 2020),
        ("Kementerian Kesehatan RI. (2020). Pedoman. Jakarta.", "ri2020", 2020),
    ],
)
def test_parse_reference(entry: str, key: str, year: int) -> None:
    parsed = EX.parse_reference(entry)
    assert parsed.citation_key == key
    assert parsed.year == year
    assert parsed.is_bibliography_entry


def test_parse_reference_unreadable_has_no_key() -> None:
    assert EX.parse_reference("Catatan kuliah minggu ketiga tanpa pola").citation_key is None


def test_ieee_title_and_doi() -> None:
    parsed = EX.parse_reference('[1] A. Sari, "Judul IEEE," 2020. doi:10.5555/abc.123.')
    assert parsed.title == "Judul IEEE"
    assert parsed.doi == "10.5555/abc.123"


def test_bibliography_title_matching() -> None:
    for title in (
        "Daftar Pustaka",
        "DAFTAR PUSTAKA",
        "References",
        "Bab 6 Daftar Pustaka",
        "7. Referensi",
    ):
        assert is_bibliography_title(title), title
    assert not is_bibliography_title("Referensi silang antarbagian dibahas nanti")


def test_rejects_glued_alphanumeric_code_as_citation() -> None:
    extractor = CitationExtractor()
    assert extractor.find_citations("Kode sistem (WI2006) dan (ISO2022) bukan sitasi.") == []
    assert [c.citation_key for _o, c in extractor.find_citations("Lihat (Sari, 2020).")] == ["sari2020"]


def test_parses_old_style_author_year_and_ditto_dash_entries() -> None:
    from pathlib import Path

    from naskah_lint.models.schemas import Document, DocumentFormat, Paragraph

    extractor = CitationExtractor()
    e1 = extractor.parse_reference("A. Gunawan Setiardja. 1993. Hak-hak Asasi Manusia. Yogyakarta: Kanisius.")
    assert e1.citation_key == "setiardja1993"
    assert e1.year == 1993

    e2 = extractor.parse_reference("Darji Darmodihardjo dan Sidharta.1996. Penjabaran Nilai-nilai Pancasila. Jakarta: Raja.")
    assert e2.citation_key == "darmodihardjo1996"
    assert e2.year == 1996

    doc = Document(
        path=Path("x.pdf"),
        format=DocumentFormat.PDF,
        paragraphs=[
            Paragraph(index=0, text="Daftar Pustaka", is_heading=True),
            Paragraph(index=1, text="Bismar Siregar. 1983. Berbagai Segi Hukum. Bandung: Alumni."),
            Paragraph(index=2, text="------------------1998. Hukum Acara Pidana Dalam Praktik. Jakarta: Djambatan."),
        ],
        metadata={"bibliography_paragraph_indices": [1, 2]},
    )
    entries = extractor.extract_bibliography(doc)
    assert [e.citation_key for e in entries] == ["siregar1983", "siregar1998"]
    assert entries[1].authors == ["Bismar Siregar"]
    assert entries[1].year == 1998
