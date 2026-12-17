"""v0.2b Langkah 2: heading DOCX tanpa style, isi catatan kaki/akhir, dan sitasi catatan.

Semua teks sintetis pendek.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from docx import Document as new_docx
from docx.oxml import parse_xml
from docx.shared import Pt

from naskah_lint.analyzers.citation_sync import CitationSyncAnalyzer
from naskah_lint.analyzers.internal_grounding import InternalGroundingAnalyzer
from naskah_lint.config import load_grounding_patterns, load_profile
from naskah_lint.parsers.citation_extractor import CitationExtractor
from naskah_lint.parsers.docx_parser import DocxParser
from naskah_lint.parsers.headings import classify_unstyled_heading

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_BODY = "Ini adalah paragraf isi yang cukup panjang untuk menjadi pembanding ukuran font."


def _bold(doc: object, text: str, size: float | None = None) -> None:
    paragraph = doc.add_paragraph()  # type: ignore[attr-defined]
    run = paragraph.add_run(text)
    run.bold = True
    if size is not None:
        run.font.size = Pt(size)


def _headings(path: Path) -> list[str]:
    return [p.text for p in DocxParser().parse(path).paragraphs if p.is_heading]


# ---- heading tanpa style ----------------------------------------------------------------


def test_bold_patterned_short_lines_become_headings(tmp_path: Path) -> None:
    doc = new_docx()
    _bold(doc, "BAB I PENDAHULUAN")
    doc.add_paragraph(_BODY)
    _bold(doc, "1.1 Latar Belakang")
    doc.add_paragraph(_BODY)
    _bold(doc, "Tinjauan Pustaka")
    doc.add_paragraph(_BODY)
    path = tmp_path / "h.docx"
    doc.save(str(path))
    assert _headings(path) == ["BAB I PENDAHULUAN", "1.1 Latar Belakang", "Tinjauan Pustaka"]


def test_bold_lines_without_pattern_or_with_period_stay_paragraphs(tmp_path: Path) -> None:
    doc = new_docx()
    _bold(doc, "Catatan penting untuk pembaca")  # tebal, tanpa pola heading
    _bold(doc, "Pendahuluan.")  # diakhiri titik
    doc.add_paragraph("1.2 Latar Belakang")  # berpola tetapi tidak tebal / tidak lebih besar
    _bold(doc, "Daftar Isi 3")  # judul + nomor halaman
    doc.add_paragraph(_BODY)
    path = tmp_path / "p.docx"
    doc.save(str(path))
    assert _headings(path) == []


def test_larger_font_counts_as_signal_instead_of_bold(tmp_path: Path) -> None:
    doc = new_docx()
    for _ in range(3):
        paragraph = doc.add_paragraph()
        paragraph.add_run(_BODY).font.size = Pt(11)
    big = doc.add_paragraph()
    big.add_run("Kesimpulan").font.size = Pt(14)
    same = doc.add_paragraph()
    same.add_run("Saran").font.size = Pt(11)
    path = tmp_path / "f.docx"
    doc.save(str(path))
    assert _headings(path) == ["Kesimpulan"]


def test_outline_level_is_primary_signal(tmp_path: Path) -> None:
    doc = new_docx()
    paragraph = doc.add_paragraph("Bagian tanpa pola apa pun")
    paragraph._p.get_or_add_pPr().append(parse_xml(f'<w:outlineLvl xmlns:w="{_W}" w:val="1"/>'))
    doc.add_paragraph(_BODY)
    path = tmp_path / "o.docx"
    doc.save(str(path))
    parsed = DocxParser().parse(path)
    heads = [p for p in parsed.paragraphs if p.is_heading]
    assert [p.text for p in heads] == ["Bagian tanpa pola apa pun"]
    assert parsed.sections[0].level == 2


def test_three_consecutive_bold_numbered_lines_are_a_list(tmp_path: Path) -> None:
    doc = new_docx()
    for item in ("1. Putih", "2. Kuning", "3. Coklat"):
        _bold(doc, item)
    doc.add_paragraph(_BODY)
    path = tmp_path / "l.docx"
    doc.save(str(path))
    assert _headings(path) == []


def test_classify_requires_style_signal() -> None:
    assert classify_unstyled_heading("Pendahuluan", all_bold=False, larger_than_body=False) == (
        False,
        1,
    )
    assert classify_unstyled_heading("Pendahuluan", all_bold=True, larger_than_body=False)[0]


# ---- isi catatan kaki/akhir ---------------------------------------------------------------


def _with_notes(tmp_path: Path, body: list[tuple[str, str | None]], notes: dict[str, str]) -> Path:
    """Buat .docx dengan paragraf (teks, id_footnote) lalu sisipkan footnotes.xml sintetis."""
    doc = new_docx()
    doc.add_heading("Pendahuluan", level=1)
    for text, note_id in body:
        paragraph = doc.add_paragraph(text)
        if note_id is not None:
            paragraph._p.append(
                parse_xml(f'<w:r xmlns:w="{_W}"><w:footnoteReference w:id="{note_id}"/></w:r>')
            )
    doc.add_heading("Daftar Pustaka", level=1)
    doc.add_paragraph("Sari, D. (2020). Judul satu. Penerbit.")
    doc.add_paragraph("Putra, C. (2019). Judul dua. Penerbit.")
    raw = tmp_path / "raw.docx"
    doc.save(str(raw))

    items = "".join(
        f'<w:footnote w:id="{nid}"><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:footnote>'
        for nid, text in notes.items()
    )
    footnotes = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:footnotes xmlns:w="{_W}">'
        '<w:footnote w:type="separator" w:id="-1"><w:p/></w:footnote>'
        f"{items}</w:footnotes>"
    )
    out = io.BytesIO()
    with zipfile.ZipFile(raw) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "[Content_Types].xml":
                data = data.replace(
                    b"</Types>",
                    b'<Override PartName="/word/footnotes.xml" ContentType="application/'
                    b'vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/></Types>',
                )
            if item.filename == "word/_rels/document.xml.rels":
                data = data.replace(
                    b"</Relationships>",
                    b'<Relationship Id="rIdFn" Type="http://schemas.openxmlformats.org/'
                    b'officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/>'
                    b"</Relationships>",
                )
            dst.writestr(item, data)
        dst.writestr("word/footnotes.xml", footnotes)
    path = tmp_path / "notes.docx"
    path.write_bytes(out.getvalue())
    return path


_CLAIM = (
    "Berbagai penelitian menunjukkan bahwa angka kejadian meningkat sebesar 35 persen dalam "
    "satu dekade terakhir di wilayah tersebut."
)


def test_docx_footnote_content_is_read_and_counted_at_referring_paragraph(
    tmp_path: Path,
) -> None:
    path = _with_notes(
        tmp_path,
        [("Klaim pertama tentang hukum adat.", "1"), ("Klaim kedua.", "2")],
        {"1": "Sari, Judul Buku, Penerbit, Jakarta, 2020, hlm. 4.", "2": "Ibid., hlm. 9."},
    )
    doc = DocxParser().parse(path)
    assert doc.metadata["footnote_content_readable"] is True
    cites = [
        (c.citation_key, c.location.paragraph_index) for c in doc.in_text_citations if c.location
    ]
    assert cites == [("sari2020", 1), ("sari2020", 2)]
    cite002 = [i for i in CitationSyncAnalyzer().analyze(doc) if i.rule_id == "CITE-002"]
    assert [i.evidence["key"] for i in cite002] == ["putra2019"]
    assert cite002[0].severity.value == "warning"


def test_explanatory_footnote_does_not_hold_ground_001(rules_dir: Path, tmp_path: Path) -> None:
    path = _with_notes(
        tmp_path,
        [("Sumber utama dikutip di sini (Putra, 2019).", None), (_CLAIM, "1"), (_CLAIM, "2")],
        {"1": "Data dihimpun dari catatan lapangan penulis.", "2": "Sari (2020), hlm. 3."},
    )
    doc = DocxParser().parse(path)
    profile = load_profile("skripsi", rules_dir)
    analyzer = InternalGroundingAnalyzer(load_grounding_patterns(profile, rules_dir, "id"))
    flagged = [i.location.paragraph_index for i in analyzer.analyze(doc, profile) if i.location]
    assert flagged == [2]  # catatan penjelasan tidak menahan; catatan bersitasi menahan


# ---- bentuk sitasi di isi catatan ----------------------------------------------------------


def test_note_citation_forms() -> None:
    ex = CitationExtractor()
    legal = ex.note_citations("Hadikusuma, Hukum Adat Indonesia, Alumni, Bandung, 2003, hlm. 14.")
    assert [c.citation_key for c in legal] == ["hadikusuma2003"]
    paren = ex.note_citations("Sumardjono, Tanah dan Hak (Jakarta: Kompas, 2008), hlm. 55.")
    assert [c.citation_key for c in paren] == ["sumardjono2008"]
    ibid = ex.note_citations("Ibid., hlm. 61.", previous=paren)
    assert [c.citation_key for c in ibid] == ["sumardjono2008"]
    by_surname = {"hadikusuma": legal[0], "sumardjono": paren[0]}
    op_cit = ex.note_citations("Hadikusuma, Op. Cit., hlm. 20.", paren, by_surname)
    assert [c.citation_key for c in op_cit] == ["hadikusuma2003"]
    loc_cit = ex.note_citations("Loc. cit.", paren, by_surname)
    assert [c.citation_key for c in loc_cit] == ["sumardjono2008"]
    full = ex.note_citations("Wirawan, A., & Lestari, B. (2021).Judul Sintetis. Penerbit.")
    assert [c.citation_key for c in full] == ["wirawan2021"]
    assert ex.note_citations("Penjelasan tambahan tanpa rujukan apa pun.") == []
    assert ex.note_citations("Data dihimpun pada 2020 oleh Tim Lapangan.") == []
    edition = ex.note_citations(
        "Budi Santoso, Kebijakan Publik, Penerbit Uji, edisi revisi 2009, hlm. 7."
    )
    assert [c.citation_key for c in edition] == ["santoso2009"]
    assert ex.note_citations("Ibid.") == []  # tanpa catatan sebelumnya


def test_pdf_footnote_behaviour_unchanged() -> None:
    from naskah_lint.models.schemas import DocumentFormat
    from naskah_lint.parsers.base import Block, assemble_document

    doc = assemble_document(
        Path("x.pdf"),
        DocumentFormat.PDF,
        "id",
        [Block("Isi.", footnote_notes=["Sari (2020)."])],
        footnotes_readable=True,
    )
    assert doc.metadata["footnote_content_readable"] is False
