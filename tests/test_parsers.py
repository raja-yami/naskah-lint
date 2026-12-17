"""Parser tests: format routing, Markdown parsing, DOCX parsing, and stubs."""

from __future__ import annotations

from pathlib import Path

import pytest

from naskah_lint.models.schemas import DocumentFormat
from naskah_lint.parsers.docx_parser import DocxParser
from naskah_lint.parsers.latex_parser import LatexParser
from naskah_lint.parsers.markdown_parser import MarkdownParser, clean_inline
from naskah_lint.parsers.pdf_parser import PdfParser


def test_can_parse_extensions() -> None:
    assert DocxParser().can_parse(Path("bab1.docx"))
    assert not DocxParser().can_parse(Path("bab1.pdf"))
    assert MarkdownParser().can_parse(Path("a.md"))
    assert MarkdownParser().can_parse(Path("a.MARKDOWN"))
    assert PdfParser().can_parse(Path("referensi.pdf"))
    assert LatexParser().can_parse(Path("skripsi.tex"))
    assert MarkdownParser().supported_format == DocumentFormat.MARKDOWN


def test_pdf_and_latex_are_still_stubs() -> None:
    with pytest.raises(NotImplementedError):
        PdfParser().parse(Path("x.pdf"))
    with pytest.raises(NotImplementedError):
        LatexParser().parse(Path("x.tex"))


def test_clean_inline_strips_markdown() -> None:
    assert clean_inline("**tebal** dan *miring* dengan [tautan](http://x.y) `kode`") == (
        "tebal dan miring dengan tautan kode"
    )


def test_markdown_structure(sample_md: Path) -> None:
    doc = MarkdownParser().parse(sample_md)
    assert doc.format == DocumentFormat.MARKDOWN
    assert doc.title == "Pengaruh Suhu terhadap Laju Reaksi: Draf Uji"
    headings = [p.text for p in doc.paragraphs if p.is_heading]
    assert headings == [
        "Pengaruh Suhu terhadap Laju Reaksi: Draf Uji",
        "Pendahuluan",
        "Landasan Teori",
        "Pembahasan",
        "Daftar Pustaka",
    ]
    assert [s.title for s in doc.sections][1] == "Pendahuluan"
    assert doc.word_count > 200


def test_markdown_quote_equation_and_lines(sample_md: Path) -> None:
    doc = MarkdownParser().parse(sample_md)
    quotes = [p for p in doc.paragraphs if p.is_quote]
    assert len(quotes) == 1
    assert quotes[0].text.startswith("Penting untuk dicatat bahwa kutipan blok")
    assert [e["text"] for e in doc.metadata["equations"]] == ["k = A e^{-E_a / RT}"]
    assert all("$$" not in p.text for p in doc.paragraphs)
    intro = next(p for p in doc.paragraphs if p.text.startswith("Di era digital"))
    assert doc.paragraph_line(intro.index) == 7
    assert doc.metadata["line_numbers_are_source"] is True


def test_markdown_bibliography_split(sample_md: Path) -> None:
    doc = MarkdownParser().parse(sample_md)
    assert len(doc.bibliography_entries) == 3
    assert {e.citation_key for e in doc.bibliography_entries} == {
        "sari2020",
        "putra2019",
        "wijaya2018",
    }
    assert len(doc.bibliography_paragraph_indices()) == 3
    doi_entry = next(e for e in doc.bibliography_entries if e.citation_key == "sari2020")
    assert doi_entry.doi == "10.1234/jkt.2020.5"
    assert doi_entry.title == "Uji laju reaksi pada berbagai suhu"
    assert doi_entry.year == 2020


def test_markdown_in_text_citations_exclude_bibliography(sample_md: Path) -> None:
    doc = MarkdownParser().parse(sample_md)
    keys = [c.citation_key for c in doc.in_text_citations]
    assert keys == ["sari2020", "putra2019", "hidayat2021", "sari2020"]
    first = doc.in_text_citations[0]
    assert first.location is not None and first.location.section == "Pendahuluan"
    assert first.location.line_number == 7


def test_markdown_skips_code_tables_and_front_matter() -> None:
    source = (
        "---\ntitle: x\n---\n# Judul\n\nTeks biasa.\n\n```\n(Palsu, 2020)\n```\n\n"
        "| a | b |\n|---|---|\n| 1 | 2 |\n\nAkhir.\n"
    )
    doc = MarkdownParser().parse_text(source, Path("x.md"))
    assert [p.text for p in doc.paragraphs] == ["Judul", "Teks biasa.", "Akhir."]
    assert doc.in_text_citations == []


def test_docx_parser(sample_docx: Path) -> None:
    doc = DocxParser().parse(sample_docx)
    assert doc.format == DocumentFormat.DOCX
    assert doc.title == "Draf Uji Docx"
    headings = [p.text for p in doc.paragraphs if p.is_heading]
    assert headings == ["Pendahuluan", "Daftar Pustaka"]
    assert [p.text for p in doc.paragraphs if p.is_quote] == [
        "Penting untuk dicatat bahwa kutipan blok tidak diperiksa."
    ]
    assert [e["text"] for e in doc.metadata["equations"]] == ["E=mc^2"]
    assert doc.metadata["line_numbers_are_source"] is False
    assert {e.citation_key for e in doc.bibliography_entries} == {"sari2020", "wijaya2018"}
    assert [c.citation_key for c in doc.in_text_citations] == ["sari2020", "hidayat2021"]


def test_docx_parser_rejects_corrupt_file(tmp_path: Path) -> None:
    bad = tmp_path / "rusak.docx"
    bad.write_bytes(b"bukan zip")
    with pytest.raises(ValueError, match="Gagal membuka"):
        DocxParser().parse(bad)
