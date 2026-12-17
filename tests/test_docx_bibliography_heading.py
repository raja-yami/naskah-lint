"""Langkah 4.5: judul daftar pustaka DOCX tanpa style Heading tetap dikenali sebagai heading.

Tanpa ini entri pustaka ikut menjadi isi bagian sebelumnya (mis. Kesimpulan) dan memengaruhi
statistik bagian tersebut. Teks sintetis pendek.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document as new_docx

from naskah_lint.parsers.docx_parser import DocxParser
from naskah_lint.parsers.headings import classify_unstyled_heading, is_bibliography_title

_BODY = "Ini adalah paragraf isi yang cukup panjang untuk menjadi pembanding ukuran font."
_ENTRY = "Sari, D. (2020). Judul artikel yang diacu. Jurnal Contoh, 5(1), 1-10."


def _build(tmp_path: Path, title: str) -> Path:
    doc = new_docx()
    doc.add_heading("Kesimpulan", level=1)
    doc.add_paragraph(_BODY + " Menurut Sari (2020) hal ini benar.")
    doc.add_paragraph(title)  # gaya Normal, tidak tebal
    doc.add_paragraph(_ENTRY)
    path = tmp_path / "naskah.docx"
    doc.save(str(path))
    return path


@pytest.mark.parametrize(
    "title",
    [
        "DAFTAR PUSTAKA",
        "Daftar Pustaka",
        "REFERENSI",
        "REFERENCES",
        "References",
        "Daftar Referensi",
        "DAFTAR RUJUKAN",
        "6. Daftar Pustaka",
        "BAB V DAFTAR PUSTAKA",
        "Daftar Pustaka:",
        "Bibliography",
    ],
)
def test_unstyled_bibliography_title_becomes_heading_and_owns_its_entries(
    tmp_path: Path, title: str
) -> None:
    doc = DocxParser().parse(_build(tmp_path, title))
    by_text = {p.text: p for p in doc.paragraphs}
    assert by_text[title].is_heading
    entry = by_text[_ENTRY]
    assert entry.section is not None and entry.section.startswith(title.rstrip(":"))
    body = next(p for p in doc.paragraphs if p.text.startswith("Ini adalah"))
    assert body.section == "Kesimpulan"  # entri pustaka tidak mencemari Kesimpulan
    assert len(doc.bibliography_entries) == 1


def test_sentences_and_toc_lines_mentioning_the_phrase_are_not_headings() -> None:
    for text in (
        "Daftar pustaka disusun menurut gaya APA edisi ketujuh.",
        "Daftar Pustaka ........ 12",
        "Daftar Pustaka\t12",
        "Daftar Pustaka 12",
        "Lihat daftar pustaka di bagian akhir",
        "Referensi.",
    ):
        assert classify_unstyled_heading(text, all_bold=False, larger_than_body=False)[0] is False


def test_is_bibliography_title_shared_pattern() -> None:
    assert is_bibliography_title("  DAFTAR PUSTAKA  ")
    assert is_bibliography_title("Daftar Acuan")
    assert not is_bibliography_title("Daftar pustaka dipakai dalam kajian ini")
