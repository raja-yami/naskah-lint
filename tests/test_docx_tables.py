"""Regresi posisi dan isi tabel DOCX."""

from pathlib import Path

import pytest
from docx import Document
from docx.document import Document as DocxDocument

from naskah_lint.parsers.docx_parser import DocxParser


@pytest.mark.parametrize("leading", [True, False])
def test_body_order(tmp_path: Path, leading: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    doc = Document()
    if leading:
        monkeypatch.delattr(DocxDocument, "iter_inner_content", raising=False)
    else:
        doc.add_paragraph("Awal.")
    for name in ["A", "B"] if leading else ["A"]:
        table = doc.add_table(rows=2, cols=1)
        table.cell(0, 0).text = name
        table.cell(1, 0).text = "(Sari, 2020)"
    doc.add_paragraph("Akhir.")
    path = tmp_path / "body.docx"
    doc.save(path)
    parsed = DocxParser().parse(path)
    tables = parsed.metadata["tables"]
    assert [t["after_paragraph"] for t in tables] == ([-1, -1] if leading else [0])
    assert [t["markdown"].splitlines()[0] for t in tables] == (
        ["| A |", "| B |"] if leading else ["| A |"]
    )
    assert [p.text for p in parsed.paragraphs] == (["Akhir."] if leading else ["Awal.", "Akhir."])
    assert not parsed.in_text_citations


def test_merged_and_nested(tmp_path: Path) -> None:
    doc = Document()
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "A|B\\C\nD"
    table.cell(1, 0).add_table(rows=1, cols=1)
    path = tmp_path / "cells.docx"
    doc.save(path)
    metadata = DocxParser().parse(path).metadata
    (item,) = metadata["tables"]
    assert item["markdown"].startswith("| A\\|B\\\\C<br>D |  |\n| --- | --- |\n")
    assert item["partial"]
    assert any("bersarang" in w for w in metadata["parse_warnings"])


def test_broken_grid_keeps_following_paragraph(tmp_path: Path) -> None:
    doc = Document()
    doc.add_table(rows=0, cols=1)
    doc.add_paragraph("Akhir.")
    path = tmp_path / "broken.docx"
    doc.save(path)
    parsed = DocxParser().parse(path)
    assert parsed.metadata["tables"][0]["partial"]
    assert any("rusak" in w for w in parsed.metadata["parse_warnings"])
    assert parsed.paragraphs[0].text == "Akhir."
