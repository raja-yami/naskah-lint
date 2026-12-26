"""Parser tests: format routing, Markdown parsing, DOCX parsing, and stubs."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from pypdf import PdfWriter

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


def test_latex_is_still_stub() -> None:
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


def _fake_pdf_page(
    words: list[dict[str, object]], width: float = 595.0, height: float = 842.0
) -> MagicMock:
    page = MagicMock()
    page.width = width
    page.height = height
    page.extract_words.return_value = words
    return page


def _mock_pdfplumber(pages: list[MagicMock]) -> MagicMock:
    cm = MagicMock()
    pdf_obj = MagicMock()
    pdf_obj.pages = pages
    cm.__enter__.return_value = pdf_obj
    cm.__exit__.return_value = False
    return cm


def _word(
    text: str, x0: float, x1: float, top: float, bottom: float | None = None
) -> dict[str, object]:
    return {
        "text": text,
        "x0": x0,
        "x1": x1,
        "top": top,
        "bottom": bottom if bottom is not None else top + 10.0,
    }


def test_pdf_parser_single_column_and_dehyphenation(tmp_path: Path) -> None:
    words = [
        _word("1.", 72, 85, 100),
        _word("Pendahuluan", 90, 175, 100),
        _word("Penelitian", 72, 130, 125),
        _word("pengem-", 135, 185, 125),
        _word("bangan", 72, 120, 139),
        _word("sistem", 125, 170, 139),
        _word("(Sari,", 175, 210, 139),
        _word("2020).", 215, 250, 139),
        _word("Daftar", 72, 115, 180),
        _word("Pustaka", 120, 175, 180),
        _word("Sari,", 72, 100, 205),
        _word("A.", 105, 120, 205),
        _word("(2020).", 125, 165, 205),
        _word("Uji", 170, 190, 205),
        _word("sistem.", 195, 240, 205),
    ]
    pdf_path = tmp_path / "dummy.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    with patch(
        "naskah_lint.parsers.pdf_parser.pdfplumber.open",
        return_value=_mock_pdfplumber([_fake_pdf_page(words)]),
    ):
        doc = PdfParser().parse(pdf_path)

    assert doc.format == DocumentFormat.PDF
    assert [p.text for p in doc.paragraphs if p.is_heading] == ["1. Pendahuluan", "Daftar Pustaka"]
    body = next(p for p in doc.paragraphs if not p.is_heading and p.section == "1. Pendahuluan")
    assert "pengembangan sistem (Sari, 2020)." in body.text
    assert [c.citation_key for c in doc.in_text_citations] == ["sari2020"]
    assert [e.citation_key for e in doc.bibliography_entries] == ["sari2020"]


def test_pdf_parser_two_column_reading_order(tmp_path: Path) -> None:
    words = [
        # Full-width title crossing center (mid_x = 297.5)
        _word("Judul", 180, 230, 80),
        _word("Artikel", 235, 310, 80),
        _word("Dua", 315, 350, 80),
        _word("Kolom", 355, 410, 80),
        # Left column rows
        _word("Kalimat", 60, 110, 120),
        _word("kolom", 115, 155, 120),
        _word("kiri", 160, 190, 120),
        _word("pertama.", 195, 250, 120),
        _word("Kalimat", 60, 110, 134),
        _word("kolom", 115, 155, 134),
        _word("kiri", 160, 190, 134),
        _word("kedua.", 195, 245, 134),
        _word("Kalimat", 60, 110, 148),
        _word("kolom", 115, 155, 148),
        _word("kiri", 160, 190, 148),
        _word("ketiga.", 195, 245, 148),
        # Right column rows at same y-coordinates
        _word("Kalimat", 320, 370, 120),
        _word("kolom", 375, 415, 120),
        _word("kanan", 420, 460, 120),
        _word("pertama.", 465, 520, 120),
        _word("Kalimat", 320, 370, 134),
        _word("kolom", 375, 415, 134),
        _word("kanan", 420, 460, 134),
        _word("kedua.", 465, 515, 134),
        _word("Kalimat", 320, 370, 148),
        _word("kolom", 375, 415, 148),
        _word("kanan", 420, 460, 148),
        _word("ketiga.", 465, 515, 148),
    ]
    pdf_path = tmp_path / "twocol.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    with patch(
        "naskah_lint.parsers.pdf_parser.pdfplumber.open",
        return_value=_mock_pdfplumber([_fake_pdf_page(words)]),
    ):
        doc = PdfParser().parse(pdf_path)

    full = doc.raw_text
    assert full.index("Judul Artikel Dua Kolom") < full.index("kolom kiri pertama")
    assert full.index("kolom kiri ketiga") < full.index("kolom kanan pertama")


def test_pdf_parser_strips_running_headers_and_footers(tmp_path: Path) -> None:
    pages = []
    for pno in range(1, 4):
        pages.append(
            _fake_pdf_page(
                [
                    _word("Jurnal", 72, 110, 30, 40),
                    _word("Nusantara", 115, 180, 30, 40),
                    _word(f"Isi halaman {pno} yang cukup panjang untuk diuji.", 72, 400, 150, 160),
                    _word("Halaman", 250, 300, 800, 810),
                    _word(str(pno), 305, 320, 800, 810),
                ]
            )
        )
    pdf_path = tmp_path / "headers.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    with patch(
        "naskah_lint.parsers.pdf_parser.pdfplumber.open", return_value=_mock_pdfplumber(pages)
    ):
        doc = PdfParser().parse(pdf_path)

    assert "Jurnal Nusantara" not in doc.raw_text
    assert "Halaman 1" not in doc.raw_text
    assert "Isi halaman 2" in doc.raw_text


def test_pdf_parser_scanned_or_empty_pdf(tmp_path: Path) -> None:
    blank_pdf = tmp_path / "scan.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    with blank_pdf.open("wb") as handle:
        writer.write(handle)

    doc = PdfParser().parse(blank_pdf)
    assert doc.metadata["is_scanned_pdf"] is True
    assert doc.paragraphs == []
    assert any("scan" in w.lower() or "ocr" in w.lower() for w in doc.metadata["parse_warnings"])


def test_pdf_parser_rejects_corrupt_file(tmp_path: Path) -> None:
    bad = tmp_path / "rusak.pdf"
    bad.write_bytes(b"bukan pdf")
    with pytest.raises(ValueError, match="Gagal membuka"):
        PdfParser().parse(bad)


def test_pdf_parser_rejects_alpha_author_and_colon_list_headings(tmp_path: Path) -> None:
    words = [
        _word("1.", 72, 85, 100),
        _word("Integrasi", 90, 145, 100),
        _word("Etika:", 150, 190, 100),
        _word("Lembaga", 195, 245, 100),
        _word("pendidikan", 250, 315, 100),
        _word("harus", 320, 355, 100),
        _word("konsisten", 360, 420, 100),
        _word("Daftar", 72, 115, 140),
        _word("Pustaka", 120, 175, 140),
        _word("A.", 72, 86, 170),
        _word("Gunawan", 90, 145, 170),
        _word("Setiardja.", 150, 210, 170),
        _word("1993.", 215, 250, 170),
        _word("Hak-hak", 255, 305, 170),
    ]
    pdf_path = tmp_path / "headings_edge.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    with patch(
        "naskah_lint.parsers.pdf_parser.pdfplumber.open",
        return_value=_mock_pdfplumber([_fake_pdf_page(words)]),
    ):
        doc = PdfParser().parse(pdf_path)

    headings = [p.text for p in doc.paragraphs if p.is_heading]
    assert headings == ["Daftar Pustaka"]
    assert any(
        "A. Gunawan Setiardja. 1993. Hak-hak" in e.raw_text for e in doc.bibliography_entries
    )


def test_pdf_parser_bibliography_page_range_url_and_next_entry_split(tmp_path: Path) -> None:
    words = [
        _word("Referensi", 72, 130, 80),
        _word("Sun,", 72, 100, 110),
        _word("X.", 105, 120, 110),
        _word("(2024).", 125, 165, 110),
        _word("Title,", 170, 205, 110),
        _word("357-", 210, 235, 110),
        _word("374.", 108, 135, 126),
        _word("https://doi.org/10.1080/17544750.2024.2425662", 140, 420, 126),
        _word("Nugraha,", 72, 125, 142),
        _word("H.", 130, 145, 142),
        _word("S.", 150, 162, 142),
        _word("(2023).", 167, 207, 142),
        _word("Etika", 212, 245, 142),
        _word("digital.", 250, 295, 142),
    ]
    pdf_path = tmp_path / "bib_url.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    with patch(
        "naskah_lint.parsers.pdf_parser.pdfplumber.open",
        return_value=_mock_pdfplumber([_fake_pdf_page(words)]),
    ):
        doc = PdfParser().parse(pdf_path)

    entries = doc.bibliography_entries
    assert len(entries) == 2
    assert entries[0].citation_key == "sun2024"
    assert entries[0].doi == "10.1080/17544750.2024.2425662"
    assert entries[1].citation_key == "nugraha2023"


def test_pdf_parser_strips_last_page_footer_fragment_above_86(tmp_path: Path) -> None:
    pages = [
        _fake_pdf_page(
            [
                _word("Isi halaman 1.", 72, 200, 150, 160),
                _word("Judul Artikel Panjang Sekali", 72, 300, 790, 800),
            ]
        ),
        _fake_pdf_page(
            [
                _word("Isi halaman 2.", 72, 200, 150, 160),
                _word("Judul Artikel Panjang Sekali", 72, 300, 790, 800),
            ]
        ),
        _fake_pdf_page(
            [
                _word("Isi halaman 3.", 72, 200, 150, 160),
                _word("Judul Artikel Panjang Sekali", 72, 300, 790, 800),
            ]
        ),
        _fake_pdf_page(
            [
                _word("Isi halaman 4.", 72, 200, 150, 160),
                _word("Judul Artikel Panjang Sekali", 72, 300, 685, 695),  # 695/842 = 0.825
            ]
        ),
    ]
    pdf_path = tmp_path / "last_footer.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    with patch(
        "naskah_lint.parsers.pdf_parser.pdfplumber.open", return_value=_mock_pdfplumber(pages)
    ):
        doc = PdfParser().parse(pdf_path)

    assert "Judul Artikel Panjang Sekali" not in doc.raw_text
    assert "Isi halaman 4." in doc.raw_text


# ---- Penanda catatan kaki (v0.2a) ------------------------------------------------------

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def test_markdown_footnote_markers_and_definitions() -> None:
    source = (
        "# Bab\n\nKlaim penting tentang hukum[^1] dan catatan lain[^akhir] di sini.\n\n"
        "Paragraf tanpa catatan kaki sama sekali di dalamnya.\n\n"
        "[^1]: Isi catatan kaki pertama dengan Sari (2020).\n"
        "    lanjutan isi catatan kaki yang menjorok.\n\n"
        "[^akhir]: Catatan kedua.\n\nParagraf penutup setelah definisi.\n"
    )
    doc = MarkdownParser().parse_text(source, Path("t.md"))
    texts = [p.text for p in doc.paragraphs]
    assert doc.metadata["footnote_paragraphs"] == [1]
    assert "[^1]" not in texts[1] and "[^akhir]" not in texts[1]
    assert not any("Isi catatan kaki" in t or "Catatan kedua" in t for t in texts)
    assert texts[-1] == "Paragraf penutup setelah definisi."
    assert doc.metadata["footnote_detection"] == "reliable"
    # v0.2b: isi definisi dibaca (termasuk baris lanjutan) dan dipetakan ke paragraf perujuk.
    assert doc.metadata["footnote_content_readable"] is True
    notes = doc.metadata["footnote_notes"][1]
    assert notes[0].startswith("Isi catatan kaki pertama") and "lanjutan" in notes[0]
    assert notes[1] == "Catatan kedua."
    assert [(c.citation_key, c.from_footnote) for c in doc.in_text_citations] == [
        ("sari2020", True)
    ]
    assert doc.in_text_citations[0].location is not None
    assert doc.in_text_citations[0].location.paragraph_index == 1


def test_docx_detects_footnote_and_endnote_references(tmp_path: Path) -> None:
    from docx import Document as new_docx
    from docx.oxml import parse_xml

    docx = new_docx()
    docx.add_heading("Pendahuluan", level=1)
    plain = docx.add_paragraph("Paragraf biasa tanpa catatan kaki apa pun di dalamnya.")
    assert plain is not None
    with_note = docx.add_paragraph("Klaim hukum yang dirujuk lewat catatan kaki.")
    with_note._p.append(parse_xml(f'<w:r xmlns:w="{_W_NS}"><w:footnoteReference w:id="2"/></w:r>'))
    with_end = docx.add_paragraph("Klaim lain yang dirujuk lewat catatan akhir.")
    with_end._p.append(parse_xml(f'<w:r xmlns:w="{_W_NS}"><w:endnoteReference w:id="3"/></w:r>'))
    path = tmp_path / "fn.docx"
    docx.save(str(path))

    doc = DocxParser().parse(path)
    assert doc.metadata["tables"] == []
    assert doc.metadata["footnote_paragraphs"] == [2, 3]
    assert doc.metadata["footnote_detection"] == "reliable"
    assert any("catatan kaki" in w for w in doc.metadata["parse_warnings"])


def test_pdf_documents_declare_footnote_detection_unavailable() -> None:
    from naskah_lint.parsers.base import Block, assemble_document

    doc = assemble_document(
        Path("x.pdf"), DocumentFormat.PDF, "id", [Block("Paragraf dari PDF.", "paragraph")]
    )
    assert doc.metadata["footnote_detection"] == "unavailable"
    assert doc.metadata["footnote_paragraphs"] == []
