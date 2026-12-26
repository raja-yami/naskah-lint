"""Checkpoint 1B: ekstraksi tabel body DOCX (NL-04) dan isolasi dari prosa/analyzer."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

from docx import Document as new_docx

from naskah_lint.parsers import docx_parser
from naskah_lint.parsers.docx_parser import DocxParser
from naskah_lint.pipeline import run_check


class _NoIterInnerContent:
    """Wrapper untuk menguji jalur fallback XML saat ``iter_inner_content`` tidak tersedia."""

    def __init__(self, real: Any) -> None:
        self._real = real

    def __getattr__(self, name: str) -> Any:
        if name == "iter_inner_content":
            raise AttributeError(name)
        return getattr(self._real, name)


def _save_ptp(path: Path) -> Path:
    doc = new_docx()
    doc.add_paragraph("Paragraf pembuka.")
    t = doc.add_table(rows=1, cols=2)
    t.cell(0, 0).text = "H1"
    t.cell(0, 1).text = "H2"
    doc.add_paragraph("Paragraf penutup.")
    doc.save(str(path))
    return path


def _save_ttp(path: Path) -> Path:
    doc = new_docx()
    t1 = doc.add_table(rows=1, cols=1)
    t1.cell(0, 0).text = "Pembuka 1"
    t2 = doc.add_table(rows=1, cols=1)
    t2.cell(0, 0).text = "Pembuka 2"
    doc.add_paragraph("Paragraf setelah dua tabel pembuka.")
    doc.save(str(path))
    return path


def _save_closing(path: Path) -> Path:
    doc = new_docx()
    doc.add_paragraph("Paragraf satu.")
    doc.add_paragraph("Paragraf dua.")
    t = doc.add_table(rows=1, cols=1)
    t.cell(0, 0).text = "Tabel penutup"
    doc.save(str(path))
    return path


def test_t1_table_positions_and_native_vs_xml_equivalence(tmp_path: Path) -> None:
    parser = DocxParser()
    real_open = docx_parser.open_docx
    for name, builder, expected_after in (
        ("ptp.docx", _save_ptp, [0]),
        ("ttp.docx", _save_ttp, [-1, -1]),
        ("closing.docx", _save_closing, [1]),
    ):
        path = builder(tmp_path / name)
        native = parser.parse(path)

        with patch(
            "naskah_lint.parsers.docx_parser.open_docx",
            side_effect=lambda p: _NoIterInnerContent(real_open(p)),
        ):
            xml_only = parser.parse(path)

        tables = native.metadata["tables"]
        assert [t["after_paragraph"] for t in tables] == expected_after
        assert [t["ordinal"] for t in tables] == list(range(1, len(expected_after) + 1))
        assert native.metadata["tables"] == xml_only.metadata["tables"]
        assert native.paragraphs == xml_only.paragraphs
        assert native.sections == xml_only.sections
        assert native.metadata["equations"] == xml_only.metadata["equations"]
        assert native.metadata["footnote_paragraphs"] == xml_only.metadata["footnote_paragraphs"]
        assert not any("tabel dilewati" in w.lower() for w in native.metadata["parse_warnings"])


def test_t2_merged_cells_pipes_newlines_empty_and_identical_values(tmp_path: Path) -> None:
    doc = new_docx()
    doc.add_paragraph("Pengantar tabel.")
    t = doc.add_table(rows=3, cols=3)
    t.cell(0, 0).text = "A | B\nbaris 2"
    t.cell(0, 0).merge(t.cell(0, 1))
    t.cell(0, 2).text = "X"
    t.cell(1, 0).text = "V"
    t.cell(1, 0).merge(t.cell(2, 0))
    t.cell(1, 1).text = ""
    t.cell(1, 2).text = "X"
    t.cell(2, 1).text = "Z"
    t.cell(2, 2).text = "W"
    path = tmp_path / "merged.docx"
    doc.save(str(path))

    parsed = DocxParser().parse(path)
    [table] = parsed.metadata["tables"]
    assert table["ordinal"] == 1
    assert table["after_paragraph"] == 0
    assert table["status"] == "complete"
    assert table["reason"] is None
    assert table["rows"] == [
        ["A | B\nbaris 2", None, "X"],
        ["V", "", "X"],
        [None, "Z", "W"],
    ]
    # 7 sel fisik unik (2 slot gabung bernilai None tidak dihitung; sel kosong "" tetap dihitung)
    cells_read = sum(1 for row in table["rows"] for cell in row if cell is not None)
    assert cells_read == 7


def test_t3_nested_table_and_broken_table_isolation(tmp_path: Path) -> None:
    doc = new_docx()
    doc.add_paragraph("Sebelum tabel pertama.")
    t1 = doc.add_table(rows=1, cols=2)
    t1.cell(0, 0).text = "OK1"
    t1.cell(0, 1).text = "OK2"

    doc.add_paragraph("Antara tabel 1 dan 2.")
    t2 = doc.add_table(rows=1, cols=1)
    t2.cell(0, 0).text = "Induk"
    inner = t2.cell(0, 0).add_table(rows=1, cols=1)
    inner.cell(0, 0).text = "Isi bersarang"

    doc.add_paragraph("Antara tabel 2 dan 3.")
    t3 = doc.add_table(rows=1, cols=1)
    t3.cell(0, 0).text = "Akan gagal"

    doc.add_paragraph("Paragraf akhir tetap terbaca.")
    path = tmp_path / "mixed.docx"
    doc.save(str(path))

    from docx.table import Table as DocxTable

    orig_rows = DocxTable.rows._fget  # type: ignore[attr-defined]
    call_count = 0

    def flaky_rows(self: DocxTable) -> Any:
        nonlocal call_count
        call_count += 1
        if call_count == 3:
            raise RuntimeError("XML tabel rusak")
        return orig_rows(self)

    with patch.object(DocxTable, "rows", property(flaky_rows)):
        parsed = DocxParser().parse(path)

    tables = parsed.metadata["tables"]
    assert len(tables) == 3  # tabel bersarang tidak dihitung sebagai tabel body tambahan
    assert [t["ordinal"] for t in tables] == [1, 2, 3]
    assert tables[0]["status"] == "complete" and tables[0]["reason"] is None
    assert tables[1]["status"] == "partial" and tables[1]["reason"] == "nested_table"
    assert tables[2]["status"] == "failed" and tables[2]["reason"] is not None
    assert parsed.paragraphs[-1].text == "Paragraf akhir tetap terbaca."
    assert not any("tabel dilewati" in w.lower() for w in parsed.metadata["parse_warnings"])


def test_t4_table_content_isolated_from_prose_and_analyzers(
    tmp_path: Path, rules_dir: Path
) -> None:
    def _build(path: Path, *, with_table: bool) -> Path:
        doc = new_docx()
        doc.add_heading("Pendahuluan", level=1)
        doc.add_paragraph("Analisis dilakukan terhadap data eksperimen (Sari, 2020).")
        if with_table:
            t = doc.add_table(rows=2, cols=2)
            t.cell(0, 0).text = "Di era digital yang berkembang pesat, ini penting."
            t.cell(0, 1).text = "Selain itu, hal ini menggarisbawahi pentingnya (Palsu, 2024)."
            t.cell(1, 0).text = "Nilai tabel 1"
            t.cell(1, 1).text = "Nilai tabel 2"
        doc.add_heading("Daftar Pustaka", level=1)
        doc.add_paragraph("Sari, D. (2020). Kajian Eksperimen. Jurnal Uji, 1(1), 1-10.")
        doc.save(str(path))
        return path

    plain_path = _build(tmp_path / "plain.docx", with_table=False)
    table_path = _build(tmp_path / "with_table.docx", with_table=True)

    d_plain, r_plain = run_check(plain_path, "skripsi", rules_dir)
    d_table, r_table = run_check(table_path, "skripsi", rules_dir)

    assert d_table.raw_text == d_plain.raw_text
    assert d_table.word_count == d_plain.word_count
    assert d_table.paragraphs == d_plain.paragraphs
    assert d_table.sections == d_plain.sections
    assert d_table.in_text_citations == d_plain.in_text_citations
    assert d_table.bibliography_entries == d_plain.bibliography_entries
    assert d_table.metadata["footnote_notes"] == d_plain.metadata["footnote_notes"]
    assert [(i.rule_id, i.message) for i in r_table.issues] == [
        (i.rule_id, i.message) for i in r_plain.issues
    ]
    assert r_table.metrics["docx_tables"]["total"] == 1
    assert r_table.metrics["docx_tables"]["complete"] == 1
    assert r_table.metrics["docx_tables"]["cells_read"] == 4
    assert r_plain.metrics["docx_tables"] == {
        "total": 0,
        "complete": 0,
        "partial": 0,
        "failed": 0,
        "cells_read": 0,
        "attention": [],
    }
