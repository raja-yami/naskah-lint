"""Regresi v0.3 (langkah 4.5): halaman satu kolom tidak boleh dikira dua kolom.

Pola nyata (laporan dogfooding): pada halaman satu kolom berteks rata kiri-kanan, beberapa baris
kebetulan punya celah kata >= 8 pt tepat di tengah halaman. Dulu itu dianggap "dua kolom", sehingga
``Handoyo et al., (2024) di 21 negara ...`` terpecah: ``al., (2024) ...`` terlempar ke sesudah baris
berikutnya, dan sitasinya tidak terbaca (false ``CITE-002``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from naskah_lint.models.schemas import Document
from naskah_lint.parsers.pdf_parser import PdfParser

_PAGE_W, _PAGE_H = 595.0, 842.0


def _word(text: str, x0: float, x1: float, top: float) -> dict[str, Any]:
    return {"text": text, "x0": x0, "x1": x1, "top": top, "bottom": top + 10.0}


def _parse(words: list[dict[str, Any]], tmp_path: Path) -> Document:
    page = MagicMock()
    page.width = _PAGE_W
    page.height = _PAGE_H
    page.extract_words.return_value = words
    cm = MagicMock()
    pdf_obj = MagicMock()
    pdf_obj.pages = [page]
    cm.__enter__.return_value = pdf_obj
    cm.__exit__.return_value = False
    path = tmp_path / "sintetis.pdf"
    path.write_bytes(b"%PDF-1.4")
    with patch("naskah_lint.parsers.pdf_parser.pdfplumber.open", return_value=cm):
        return PdfParser().parse(path)


def _words(spec: list[tuple[str, float, float]], top: float) -> list[dict[str, Any]]:
    return [_word(text, x0, x1, top) for text, x0, x1 in spec]


def _single_column_page() -> list[dict[str, Any]]:
    """Satu kolom (x 57..538); tiga baris punya celah >= 8 pt di sekitar tengah (297,5)."""
    words: list[dict[str, Any]] = []
    # (akhir kata kiri, awal kata kanan): celah >= 8 pt, awal kanan berubah-ubah antarbaris.
    for (left_end, right_start), top in zip(
        ((265.0, 300.0), (280.0, 318.0), (290.0, 306.0)), (300.0, 314.0, 328.0), strict=True
    ):
        words += _words(
            [
                ("Kalimat", 57.0, 100.0),
                ("pengisi", 104.0, 150.0),
                ("narasi", 154.0, left_end),
                ("lanjutan", right_start, right_start + 50.0),
                ("teks", 480.0, 538.0),
            ],
            top,
        )
    # Baris sasaran (koordinat dari PDF nyata): "... Handoyo et" | "al., (2024) di ..."
    words += _words(
        [
            ("penelitian", 56.6, 110.0),
            ("yang", 115.1, 142.0),
            ("dilakukan", 147.9, 200.0),
            ("oleh", 204.7, 228.0),
            ("Handoyo", 233.3, 283.0),
            ("et", 288.2, 298.0),
            ("al.,", 304.5, 322.0),
            ("(2024)", 325.6, 358.0),
            ("di", 363.5, 374.0),
            ("negara", 396.1, 436.0),
            ("Asia", 516.5, 538.0),
        ],
        384.5,
    )
    words += _words(
        [
            ("menemukan", 56.6, 130.0),
            ("pada", 134.4, 160.0),
            ("hasil", 174.1, 200.0),
            ("estimasi", 206.6, 250.0),
            ("yang", 257.9, 285.0),
            ("adalah", 289.0, 330.0),
            ("investasi", 335.0, 380.0),
        ],
        397.9,
    )
    return words


def test_single_column_row_split_at_page_center_keeps_reading_order(tmp_path: Path) -> None:
    doc = _parse(_single_column_page(), tmp_path)
    assert "Handoyo et al., (2024) di" in doc.raw_text
    assert doc.raw_text.index("al., (2024)") < doc.raw_text.index("menemukan")


def test_handoyo_pattern_yields_an_in_text_citation(tmp_path: Path) -> None:
    doc = _parse(_single_column_page(), tmp_path)
    assert any(c.citation_key == "handoyo2024" for c in doc.in_text_citations)


def test_true_two_column_page_still_reads_left_column_first(tmp_path: Path) -> None:
    words: list[dict[str, Any]] = []
    for i in range(8):
        top = 200.0 + 14.0 * i
        words += _words([(f"kiri{i}a", 57.0, 110.0), (f"kiri{i}b", 115.0, 270.0)], top)
        words += _words([(f"kanan{i}a", 320.0, 380.0), (f"kanan{i}b", 385.0, 540.0)], top)
    doc = _parse(words, tmp_path)
    assert doc.raw_text.index("kiri7b") < doc.raw_text.index("kanan0a")
