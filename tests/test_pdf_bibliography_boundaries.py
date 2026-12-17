"""v0.2b Langkah 1: batas entri daftar pustaka PDF. Semua teks sintetis pendek."""

from __future__ import annotations

from pathlib import Path

from naskah_lint.models.schemas import Document, DocumentFormat
from naskah_lint.parsers.base import Block, assemble_document
from naskah_lint.parsers.citation_extractor import split_merged_entries
from test_pdf_parser_calibration import _page, _parse, _row


def _doc(
    lines: list[tuple[str, float]], tmp_path: Path, *, indent: dict[int, float] | None = None
) -> Document:
    """Satu halaman: heading 'Daftar Pustaka' lalu baris (teks, top) mulai di x0=72."""
    words = _row("Daftar Pustaka", 100.0)
    for idx, (text, top) in enumerate(lines):
        words += _row(text, top, x0=(indent or {}).get(idx, 72.0))
    return _parse([_page(words)], tmp_path)


def _keys(doc: Document) -> list[str | None]:
    return [e.citation_key for e in doc.bibliography_entries]


def test_ipb_style_continuations_merge_and_new_entries_split(tmp_path: Path) -> None:
    lines = [
        "[BPS] Badan Pusat Statistik. 2017. Data Contoh [Internet].",
        "[diunduh 2017 Mei 3]. Tersedia pada:",
        "http://contoh.example/data/",
        "Ardiansyah HI. 2017. Judul Contoh. Bogor (ID): Penerbit.",
        "Cao J. 2015. Panduan [Internet]. [diunduh 2018 Jan 10]. Tersedia pada: https://x.example/a-",
        "b-c/",
        "Marpaung H, Herman B. 2002. Pengantar. Bandung (ID): Alfa.",
    ]
    doc = _doc([(t, 130.0 + 14.0 * i) for i, t in enumerate(lines)], tmp_path)
    assert _keys(doc) == ["badanpusatstatistik2017", "ardiansyah2017", "cao2015", "marpaung2002"]
    assert "http://contoh.example/data/" in doc.bibliography_entries[0].raw_text


def test_year_led_line_continues_organisation_author_line(tmp_path: Path) -> None:
    lines = [
        "[Kemenkop] Kementerian Koperasi dan Usaha Kecil Republik Indonesia.",
        "2017. Data Usaha Contoh [Internet]. [diunduh 2017 Des 31]. Tersedia pada:",
        "http://contoh.example/umkm/",
        "Wong J. 2010. Pemasaran. Jakarta (ID): Elex.",
    ]
    doc = _doc([(t, 130.0 + 14.0 * i) for i, t in enumerate(lines)], tmp_path)
    assert _keys(doc) == ["kementeriankoperasiusahakecil2017", "wong2010"]


def test_label_in_separate_row_is_attached_to_following_entry(tmp_path: Path) -> None:
    words = _row("References", 100.0)
    for number, (top, body) in enumerate(
        [
            (130.0, "A. Nama, Judul satu, 2020."),
            (160.0, "B. Lain, Judul dua, 2021."),
        ],
        start=1,
    ):
        words += _row(f"[{number}]", top, x0=40.0)
        words += _row(body, top + 6.0, x0=72.0)
    doc = _parse([_page(words)], tmp_path)
    assert _keys(doc) == ["1", "2"]
    assert doc.bibliography_entries[0].raw_text.startswith("[1] A. Nama")


def test_dense_numeric_rows_are_dropped_without_losing_later_entries(tmp_path: Path) -> None:
    lines = [
        "Nama, A., 2020. Judul satu.",
        "1.83 1.10 0.57",
        "50 bar 70 bar 90 bar",
        "Zeta, B., 2021. Judul dua.",
    ]
    doc = _doc([(t, 130.0 + 14.0 * i) for i, t in enumerate(lines)], tmp_path)
    assert _keys(doc) == ["nama2020", "zeta2021"]
    assert any("baris tabel" in w for w in doc.metadata["parse_warnings"])


def test_appendix_heading_ends_bibliography(tmp_path: Path) -> None:
    lines = [
        "Nama, A., 2020. Judul satu.",
        "Appendix A",
        "Teks lampiran yang bukan entri pustaka sama sekali.",
    ]
    doc = _doc([(t, 130.0 + 14.0 * i) for i, t in enumerate(lines)], tmp_path)
    assert _keys(doc) == ["nama2020"]
    assert len(doc.bibliography_paragraph_indices()) == 1


def test_wrapped_author_list_with_hanging_indent_stays_one_entry(tmp_path: Path) -> None:
    lines = [
        "Ntezimana, B., Li, Y., He, C., Zhou, J.",
        "Chen, Y., Yu, Z., & Ni, D. (2021). Judul sintetis.",
    ]
    doc = _doc([(t, 130.0 + 14.0 * i) for i, t in enumerate(lines)], tmp_path, indent={1: 108.0})
    assert _keys(doc) == ["ntezimana2021"]


_MERGED = (
    "Hosen, M. (2017). Analisis contoh sintetis. Jurnal Uji Sosial Research. "
    "Isnaini, W., Masruroh, N. A., & Dharma, I. G. B. (2025). Judul lain. Arsip Uji, 31(1)."
)


def test_split_merged_entries_splits_two_entries() -> None:
    pieces = split_merged_entries(_MERGED)
    assert len(pieces) == 2
    assert pieces[0].endswith("Research.")
    assert pieces[1].startswith("Isnaini, W.")


def test_split_merged_entries_keeps_single_entry_with_inner_sentence() -> None:
    single = "Sari, D. (2020). Judul pertama. Judul kedua. Penerbit Uji, Jakarta."
    assert split_merged_entries(single) == [single]


def test_split_applies_only_when_parser_sets_pdf_flag() -> None:
    blocks = [Block("Daftar Pustaka", kind="heading"), Block(_MERGED)]
    plain = assemble_document(Path("x.docx"), DocumentFormat.DOCX, "id", blocks)
    assert [e.citation_key for e in plain.bibliography_entries] == ["hosen2017"]
    flagged = assemble_document(
        Path("x.pdf"),
        DocumentFormat.PDF,
        "id",
        blocks,
        metadata={"bibliography_split_inline": True},
    )
    assert [e.citation_key for e in flagged.bibliography_entries] == ["hosen2017", "isnaini2025"]
