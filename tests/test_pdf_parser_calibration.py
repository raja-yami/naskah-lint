"""Kalibrasi v0.2a.1 PdfParser: spasi kata, header/footer, kop, daftar isi, heading bernomor.

Semua teks sintetis pendek; tidak ada isi dokumen nyata.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from naskah_lint.analyzers._common import section_paths
from naskah_lint.models.schemas import Document
from naskah_lint.parsers.pdf_parser import PdfParser

_PAGE_W, _PAGE_H = 595.0, 842.0


def _word(text: str, x0: float, x1: float, top: float) -> dict[str, Any]:
    return {"text": text, "x0": x0, "x1": x1, "top": top, "bottom": top + 10.0}


def _row(text: str, top: float, x0: float = 72.0) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    x = x0
    for token in text.split():
        width = len(token) * 5.0
        words.append(_word(token, x, x + width, top))
        x += width + 4.0
    return words


def _page(words: list[dict[str, Any]]) -> MagicMock:
    page = MagicMock()
    page.width = _PAGE_W
    page.height = _PAGE_H
    page.extract_words.return_value = words
    return page


def _parse(pages: list[MagicMock], tmp_path: Path) -> Document:
    cm = MagicMock()
    pdf_obj = MagicMock()
    pdf_obj.pages = pages
    cm.__enter__.return_value = pdf_obj
    cm.__exit__.return_value = False
    path = tmp_path / "sintetis.pdf"
    path.write_bytes(b"%PDF-1.4")
    with patch("naskah_lint.parsers.pdf_parser.pdfplumber.open", return_value=cm):
        return PdfParser().parse(path)


def _build_pdf(chunks: list[tuple[float, float, float, str]]) -> bytes:
    """PDF satu halaman minimal (font Courier: lebar tiap huruf = 0,6 x ukuran font)."""
    stream = (
        "BT\n"
        + "".join(
            f"/F1 {size} Tf 1 0 0 1 {x} {_PAGE_H - top} Tm ({text}) Tj\n"
            for size, x, top, text in chunks
        )
        + "ET\n"
    )
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_W} {_PAGE_H}] "
        "/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}endstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return bytes(out)


# ---- butir 1: spasi kata proporsional terhadap font ----------------------------------------


def test_word_gap_splits_small_font_but_keeps_decimal_number_on_normal_font(
    tmp_path: Path,
) -> None:
    # Font 7 pt: "Sit" (3 x 4,2 = 12,6 pt) lalu celah 1,8 pt (< 3 pt absolut, > 0,2 x 7).
    # Font 12 pt: "11," lalu "59%" dengan celah 1,2 pt (< 0,2 x 12): tetap satu kata.
    chunks = [
        (7.0, 72.0, 100.0, "Sit"),
        (7.0, 72.0 + 12.6 + 1.8, 100.0, "et"),
        (7.0, 72.0 + 12.6 + 1.8 + 8.4 + 1.8, 100.0, "al.,"),
        (12.0, 72.0, 140.0, "11,"),
        (12.0, 72.0 + 21.6 + 1.2, 140.0, "59%"),
        (12.0, 72.0 + 21.6 + 1.2 + 21.6 + 7.2, 140.0, "baking"),
    ]
    pdf = tmp_path / "gap.pdf"
    pdf.write_bytes(_build_pdf(chunks))
    doc = PdfParser().parse(pdf)
    assert "Sit et al.," in doc.raw_text
    assert "11,59%" in doc.raw_text


# ---- butir 1 (tambahan): kata di luar area halaman ------------------------------------------


def test_words_outside_page_are_ignored_with_warning(tmp_path: Path) -> None:
    words = _row("Isi utama naskah yang terlihat di halaman", 200)
    words += [_word("Tersembunyi", 720.0, 780.0, 200), _word("kiri", -373.0, -340.0, 220)]
    doc = _parse([_page(words)], tmp_path)
    assert "Tersembunyi" not in doc.raw_text
    assert "kiri" not in doc.raw_text
    assert "Isi utama naskah" in doc.raw_text
    assert any("2 kata" in w and "luar area halaman" in w for w in doc.metadata["parse_warnings"])


# ---- butir 2: header genap/ganjil dan kop surat --------------------------------------------


def test_alternating_even_odd_headers_are_stripped_but_repeated_body_lines_stay(
    tmp_path: Path,
) -> None:
    pages = []
    for index in range(11):
        words: list[dict[str, Any]] = []
        if index > 0:  # halaman 1 tanpa header
            header = (
                f"{index + 1} Alfa Beta et al. / Jurnal Uji 12 (2020) 1-9"
                if index % 2
                else f"Alfa Beta et al. / Jurnal Uji 12 (2020) 1-9 {index + 1}"
            )
            words += _row(header, 40)
        words += _row(f"Paragraf unik nomor {index} untuk uji isi naskah.", 300)
        words += _row("Catatan: semua nilai dalam satuan SI.", 400)
        pages.append(_page(words))
    doc = _parse(pages, tmp_path)
    assert "Jurnal Uji" not in doc.raw_text
    assert doc.raw_text.count("semua nilai dalam satuan SI") == 11
    assert "Paragraf unik nomor 7" in doc.raw_text


def test_letterhead_below_core_zone_is_stripped_only_when_position_is_consistent(
    tmp_path: Path,
) -> None:
    consistent = []
    shifting = []
    for index in range(6):
        body = _row(f"Isi halaman {index} cukup panjang untuk diuji.", 300)
        consistent.append(
            _page(
                _row("Telepon (0281) 638791 Faksimile", 126)
                + _row("Surel: info@contoh.ac.id", 139)
                + body
            )
        )
        shifting.append(_page(_row("Telepon (0281) 638791 Faksimile", 126 + index * 8) + body))
    clean = _parse(consistent, tmp_path)
    assert "Telepon" not in clean.raw_text and "Surel" not in clean.raw_text
    assert "Isi halaman 3" in clean.raw_text
    moved = _parse(shifting, tmp_path)
    assert "Telepon" in moved.raw_text  # posisi tidak konsisten: dianggap isi


def test_repeated_text_outside_header_footer_zones_is_never_removed(tmp_path: Path) -> None:
    pages = [
        _page(
            _row("Judul Bagian Berulang Dalam Isi Naskah", 400)
            + _row(f"Isi halaman {index} cukup panjang untuk diuji.", 300)
        )
        for index in range(6)
    ]
    doc = _parse(pages, tmp_path)
    assert doc.raw_text.count("Judul Bagian Berulang Dalam Isi Naskah") == 6


# ---- butir 3: daftar isi dan heading bernomor ----------------------------------------------


def test_toc_lines_with_dot_leaders_are_dropped_and_not_headings(tmp_path: Path) -> None:
    words = (
        _row("4.2.2 Kebutuhan Panas Pengeringan ........ 25", 100)
        + _row("Bab I Pendahuluan ........ 1", 130)
        + _row("1. Pendahuluan", 200)
        + _row("Latar belakang penelitian ini dijelaskan di sini.", 230)
    )
    doc = _parse([_page(words)], tmp_path)
    assert "Kebutuhan Panas" not in doc.raw_text
    assert [p.text for p in doc.paragraphs if p.is_heading] == ["1. Pendahuluan"]
    assert any("2 baris daftar isi" in w for w in doc.metadata["parse_warnings"])


def test_non_sequential_numbered_heading_becomes_child_and_keeps_parent_chain(
    tmp_path: Path,
) -> None:
    words = (
        _row("5. Hasil Pengamatan", 100)
        + _row("A. Tahap 1", 130)
        + _row("1. Sebelum pemanggangan", 160)
        + _row("Nilai rata-rata tercatat 12,5 persen pada sampel.", 190)
        + _row("2. Setelah pemanggangan", 230)
        + _row("Nilai rata-rata tercatat 10,5 persen pada sampel.", 260)
        + _row("1. Sebelum pemanggangan", 300)
        + _row("Nilai rata-rata tercatat 11,5 persen pada sampel.", 330)
    )
    doc = _parse([_page(words)], tmp_path)
    levels = [(s.title, s.level) for s in doc.sections if s.title != "(Pembuka)"]
    assert levels == [
        ("5. Hasil Pengamatan", 1),
        ("A. Tahap 1", 2),
        ("1. Sebelum pemanggangan", 3),
        ("2. Setelah pemanggangan", 3),
        ("1. Sebelum pemanggangan", 3),
    ]
    paths = section_paths(doc)
    last_body = next(p for p in doc.paragraphs if "11,5" in p.text)
    assert paths[last_body.index][0] == "5. Hasil Pengamatan"


def test_consecutive_numbered_scale_items_are_merged_into_one_paragraph(tmp_path: Path) -> None:
    words = (
        _row("5. Hasil Pengamatan", 100)
        + _row("A. Warna", 130)
        + _row("1. Putih", 160)
        + _row("2. Putih kekuningan", 174)
        + _row("3. Kuning", 188)
        + _row("4. Kuning kecoklatan", 202)
        + _row("5. Coklat kekuningan", 216)
        + _row("Panelis menilai warna produk dengan skala lima tingkat.", 260)
    )
    doc = _parse([_page(words)], tmp_path)
    assert [p.text for p in doc.paragraphs if p.is_heading] == ["5. Hasil Pengamatan", "A. Warna"]
    assert "1. Putih 2. Putih kekuningan 3. Kuning 4. Kuning kecoklatan 5. Coklat" in doc.raw_text
    section = next(s for s in doc.sections if s.title == "A. Warna")
    assert len(section.paragraphs) == 2


def test_numbered_line_with_student_id_is_not_a_heading(tmp_path: Path) -> None:
    words = (
        _row("2. Contoh Nama Mahasiswa NIM A1F024063", 100)
        + _row("1. Judul Acara", 160)
        + _row("Uji pengeringan nanas dengan oven rak.", 190)
    )
    doc = _parse([_page(words)], tmp_path)
    assert [p.text for p in doc.paragraphs if p.is_heading] == ["1. Judul Acara"]


def test_regular_numbered_sections_stay_level_one(tmp_path: Path) -> None:
    words = (
        _row("1. Pendahuluan", 100)
        + _row("Paragraf pembuka naskah uji yang cukup panjang.", 130)
        + _row("2. Metode", 170)
        + _row("Paragraf metode naskah uji yang cukup panjang.", 200)
        + _row("3. Hasil", 240)
        + _row("Paragraf hasil naskah uji yang cukup panjang.", 270)
    )
    doc = _parse([_page(words)], tmp_path)
    assert [(s.title, s.level) for s in doc.sections if s.title != "(Pembuka)"] == [
        ("1. Pendahuluan", 1),
        ("2. Metode", 1),
        ("3. Hasil", 1),
    ]
