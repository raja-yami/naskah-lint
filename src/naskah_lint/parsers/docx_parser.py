"""DOCX manuscript parser built on python-docx (MIT-compatible)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from statistics import median
from typing import Any

from docx import Document as open_docx
from docx.oxml import parse_xml
from docx.table import Table
from docx.text.paragraph import Paragraph

from naskah_lint.models.schemas import Document, DocumentFormat
from naskah_lint.parsers.base import BaseParser, Block, assemble_document
from naskah_lint.parsers.headings import NUM_HEADING, classify_unstyled_heading
from naskah_lint.textutils import normalize_ws

_MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_FOOTNOTE_REF = f"{{{_WORD_NS}}}footnoteReference"
_ENDNOTE_REF = f"{{{_WORD_NS}}}endnoteReference"
_FOOTNOTE_TAGS = (_FOOTNOTE_REF, _ENDNOTE_REF)
_W_ID = f"{{{_WORD_NS}}}id"
_W_TYPE = f"{{{_WORD_NS}}}type"
_W_VAL = f"{{{_WORD_NS}}}val"
_NOTE_RELTYPES = {"footnotes": "footnote", "endnotes": "endnote"}
_HEADING_STYLE = re.compile(r"^(?:heading|judul)\s*(\d+)$", re.IGNORECASE)
_QUOTE_STYLES = ("quote", "block text", "blockquote", "kutipan")
_LIST_STYLE = re.compile(r"^(?:list|daftar)\b", re.IGNORECASE)
_MIN_BODY_WORDS = 8
_FONT_MARGIN_PT = 0.5
_MAX_OUTLINE_WORDS = 30


def _read_notes(docx_file: Any) -> dict[str, dict[str, str]]:
    """Baca isi footnotes.xml dan endnotes.xml lewat part python-docx.

    Mengembalikan ``{"footnote": {id: teks}, "endnote": {id: teks}}``. Catatan pemisah
    (separator/continuationSeparator) dilewati.
    """
    notes: dict[str, dict[str, str]] = {"footnote": {}, "endnote": {}}
    for rel in docx_file.part.rels.values():
        suffix = str(rel.reltype).rsplit("/", 1)[-1]
        kind = _NOTE_RELTYPES.get(suffix)
        if kind is None or rel.is_external:
            continue
        root = parse_xml(rel.target_part.blob)
        for note in root.iter(f"{{{_WORD_NS}}}{kind}"):
            if note.get(_W_TYPE) in {"separator", "continuationSeparator", "continuationNotice"}:
                continue
            note_id = note.get(_W_ID)
            if note_id is None:
                continue
            paragraphs = [
                "".join(t.text or "" for t in para.iter(f"{{{_WORD_NS}}}t"))
                for para in note.iter(f"{{{_WORD_NS}}}p")
            ]
            notes[kind][note_id] = normalize_ws(" ".join(paragraphs))
    return notes


def _style_chain(paragraph: Any) -> list[Any]:
    chain: list[Any] = []
    try:
        style = paragraph.style
    except Exception:
        return chain
    seen = 0
    while style is not None and seen < 10:
        chain.append(style)
        style = getattr(style, "base_style", None)
        seen += 1
    return chain


def _outline_level(paragraph: Any) -> int | None:
    """Level outline (1-9) dari ``w:outlineLvl`` paragraf atau style-nya; None bila isi biasa."""
    elements = [paragraph._p.pPr] + [getattr(s, "element", None) for s in _style_chain(paragraph)]
    for element in elements:
        if element is None:
            continue
        node = element.find(f"{{{_WORD_NS}}}outlineLvl")
        if node is None and getattr(element, "pPr", None) is not None:
            node = element.pPr.find(f"{{{_WORD_NS}}}outlineLvl")
        if node is not None:
            try:
                value = int(node.get(_W_VAL))
            except (TypeError, ValueError):
                return None
            return value + 1 if 0 <= value <= 8 else None
    return None


def _font_size_pt(paragraph: Any) -> float | None:
    """Ukuran font terbesar pada run berteks; jatuh ke style paragraf bila run tak menetapkan."""
    sizes: list[float] = []
    for run in paragraph.runs:
        if run.text.strip() and run.font.size is not None:
            sizes.append(float(run.font.size.pt))
    if sizes:
        return max(sizes)
    for style in _style_chain(paragraph):
        size = getattr(getattr(style, "font", None), "size", None)
        if size is not None:
            return float(size.pt)
    return None


def _all_bold(paragraph: Any) -> bool:
    """True bila setiap run berteks tebal (langsung atau lewat style)."""
    style_bold = False
    for style in _style_chain(paragraph):
        value = getattr(getattr(style, "font", None), "bold", None)
        if value is not None:
            style_bold = bool(value)
            break
    texts = [run for run in paragraph.runs if run.text.strip()]
    if not texts:
        return False
    for run in texts:
        bold = run.bold
        if bold is None:
            bold = style_bold
        if not bold:
            return False
    return True


def _body_items(doc: Any) -> Iterator[Paragraph | Table]:
    if hasattr(doc, "iter_inner_content"):
        yield from doc.iter_inner_content()
        return
    for child in doc.element.body:
        if child.tag == f"{{{_WORD_NS}}}p":
            yield Paragraph(child, doc)
        elif child.tag == f"{{{_WORD_NS}}}tbl":
            yield Table(child, doc)


def _table_block(table: Table, number: int, warnings: list[str]) -> Block:
    lines: list[str] = []
    seen: set[Any] = set()
    problems: set[str] = set()
    try:
        width = len(table.columns)
        if not width or not len(table.rows):
            raise ValueError("empty grid")
        for row in table.rows:
            values = [""] * getattr(row, "grid_cols_before", 0)
            for cell in row.cells:
                if cell._tc in seen:
                    values.append("")
                    continue
                seen.add(cell._tc)
                if cell.tables:
                    problems.add("tabel bersarang dilewati")
                text = cell.text.replace("\\", "\\\\").replace("|", "\\|")
                values.append("<br>".join(text.splitlines()))
            values.extend([""] * getattr(row, "grid_cols_after", 0))
            if len(values) != width:
                problems.add("jumlah sel tidak sesuai kisi")
                values = (values + [""] * width)[:width]
            lines.append("| " + " | ".join(values) + " |")
            if len(lines) == 1:
                lines.append("| " + " | ".join(["---"] * width) + " |")
    except Exception:
        problems.add("struktur tabel rusak")
    if problems:
        warnings.append(f"Tabel {number} parsial: " + ", ".join(sorted(problems)))
    return Block("\n".join(lines) or "[tabel tidak terbaca]", "table", partial=bool(problems))


class DocxParser(BaseParser):
    """Parses Microsoft Word (.docx) manuscripts into normalized Document objects.

    Best-effort. Heading ditentukan dari (1) nama style (`Heading N`/`Judul N`/`Title`),
    (2) `w:outlineLvl` pada paragraf atau style, dan (3) untuk paragraf tanpa keduanya, gabungan
    sinyal ketat (pendek, tanpa titik akhir, seluruhnya tebal atau berfont lebih besar dari isi,
    dan berpola `BAB I` / `1.2 Judul` / judul bagian baku). Heading palsu mengeluarkan paragraf
    dari pemeriksaan, sehingga presisi diutamakan. Kutipan blok dari style
    `Quote`/`Block Text`/`Kutipan`, dan persamaan dari elemen OMML (`m:oMath`) dicatat di
    `metadata["equations"]`. Tabel disimpan terpisah di metadata tables.
    Kotak teks dan header/footer dilewati. Isi catatan kaki/akhir (`footnotes.xml`, `endnotes.xml`)
    dibaca dan dipetakan ke paragraf yang merujuknya (`metadata["footnote_notes"]`); sitasi di
    dalamnya dihitung sebagai sitasi paragraf perujuk. Nomor halaman tidak tersedia dari file
    .docx, sehingga lokasi memakai nomor paragraf.
    """

    supported_format = DocumentFormat.DOCX

    def can_parse(self, path: Path) -> bool:
        """Return True for .docx files."""
        return path.suffix.lower() == ".docx"

    def parse(self, path: Path, language: str = "id") -> Document:
        """Extract headings, paragraphs, block quotes, footnotes, and equation markers."""
        try:
            docx_file = open_docx(str(path))
        except Exception as exc:  # python-docx raises several unrelated error types
            raise ValueError(f"Gagal membuka berkas DOCX '{path}': {exc}") from exc

        warnings: list[str] = []
        notes: dict[str, dict[str, str]] = {"footnote": {}, "endnote": {}}
        notes_ok = True
        try:
            notes = _read_notes(docx_file)
        except Exception as exc:  # isi catatan rusak: penanda tetap dipakai
            notes_ok = False
            warnings.append(f"Isi catatan kaki/akhir tidak terbaca: {exc}")

        body_size = self._body_font_size(docx_file.paragraphs)
        blocks: list[Block] = []
        heuristic: set[int] = set()
        number = table_number = 0
        for paragraph in _body_items(docx_file):
            if isinstance(paragraph, Table):
                table_number += 1
                blocks.append(_table_block(paragraph, table_number, warnings))
                continue
            number += 1
            try:
                made = self._blocks_from_paragraph(paragraph, notes, body_size)
            except Exception as exc:  # never crash on one complex element
                warnings.append(f"Paragraf {number} dilewati: {exc}")
                continue
            for block, is_heuristic in made:
                if is_heuristic:
                    heuristic.add(len(blocks))
                blocks.append(block)

        blocks = self._demote_heuristic_lists(blocks, heuristic)

        footnote_total = sum(block.footnote_refs for block in blocks)
        read_total = sum(len(block.footnote_notes) for block in blocks)
        readable = notes_ok and (read_total > 0 or footnote_total == 0)
        if footnote_total and readable:
            warnings.append(
                f"{footnote_total} penanda catatan kaki/akhir terdeteksi; isi {read_total} catatan "
                "dibaca dan sitasi di dalamnya dihitung di paragraf perujuk."
            )
        elif footnote_total:
            warnings.append(
                f"{footnote_total} penanda catatan kaki/akhir terdeteksi tetapi isinya tidak "
                "terbaca (hanya penandanya yang dipakai untuk menahan peringatan klaim)."
            )

        title: str | None = None
        try:
            title = (docx_file.core_properties.title or "").strip() or None
        except Exception:
            title = None

        metadata: dict[str, Any] = {"parse_warnings": warnings}
        return assemble_document(
            path,
            self.supported_format,
            language,
            blocks,
            title=title,
            metadata=metadata,
            footnotes_readable=readable,
        )

    @staticmethod
    def _style_name(paragraph: Any) -> str:
        try:
            style = paragraph.style
            return str(style.name) if style is not None and style.name else ""
        except Exception:
            return ""

    @staticmethod
    def _body_font_size(paragraphs: list[Any]) -> float | None:
        """Median ukuran font paragraf isi (>= 8 kata) sebagai pembanding heading."""
        sizes = [
            size
            for paragraph in paragraphs
            if len(paragraph.text.split()) >= _MIN_BODY_WORDS
            for size in [_font_size_pt(paragraph)]
            if size is not None
        ]
        return float(median(sizes)) if sizes else None

    def _blocks_from_paragraph(
        self, paragraph: Any, notes: dict[str, dict[str, str]], body_size: float | None
    ) -> list[tuple[Block, bool]]:
        """Blok dari satu paragraf; elemen kedua True untuk heading hasil heuristik."""
        out: list[tuple[Block, bool]] = []
        text = paragraph.text.strip()
        style = self._style_name(paragraph)
        lowered = style.lower()

        if text:
            attached: list[str] = []
            refs = 0
            for node in paragraph._p.iter(*_FOOTNOTE_TAGS):
                refs += 1
                kind = "footnote" if node.tag == _FOOTNOTE_REF else "endnote"
                content = notes[kind].get(node.get(_W_ID) or "")
                if content:
                    attached.append(content)
            heading = _HEADING_STYLE.match(style)
            if heading:
                out.append((Block(text, "heading", int(heading.group(1))), False))
            elif lowered == "title":
                out.append((Block(text, "heading", 1), False))
            elif any(marker in lowered for marker in _QUOTE_STYLES):
                quote = Block(text, "quote", footnote_refs=refs, footnote_notes=attached)
                out.append((quote, False))
            else:
                unstyled = self._unstyled_heading(paragraph, text, lowered, body_size)
                if unstyled is not None:
                    out.append((Block(text, "heading", unstyled[0]), unstyled[1]))
                else:
                    body = Block(text, "paragraph", footnote_refs=refs, footnote_notes=attached)
                    out.append((body, False))

        for math in paragraph._p.iter(f"{{{_MATH_NS}}}oMath"):
            equation = "".join(node.text or "" for node in math.iter(f"{{{_MATH_NS}}}t"))
            out.append((Block(equation.strip() or "[persamaan OMML]", "equation"), False))
        return out

    @staticmethod
    def _unstyled_heading(
        paragraph: Any, text: str, lowered_style: str, body_size: float | None
    ) -> tuple[int, bool] | None:
        """(level, dari_heuristik) bila paragraf tanpa style heading ternyata heading, else None."""
        if _LIST_STYLE.match(lowered_style):
            return None
        outline = _outline_level(paragraph)
        if outline is not None:
            if len(text.split()) <= _MAX_OUTLINE_WORDS:
                return min(outline, 6), False
            return None
        size = _font_size_pt(paragraph)
        larger = size is not None and body_size is not None and size > body_size + _FONT_MARGIN_PT
        is_heading, level = classify_unstyled_heading(
            text, all_bold=_all_bold(paragraph), larger_than_body=larger
        )
        return (level, True) if is_heading else None

    @staticmethod
    def _demote_heuristic_lists(blocks: list[Block], heuristic: set[int]) -> list[Block]:
        """Heading bernomor hasil heuristik, >= 3 berurutan tanpa isi, dianggap butir daftar."""
        result: list[Block] = []
        idx = 0
        while idx < len(blocks):
            if idx in heuristic and NUM_HEADING.match(blocks[idx].text):
                end = idx
                while (
                    end < len(blocks) and end in heuristic and NUM_HEADING.match(blocks[end].text)
                ):
                    end += 1
                if end - idx >= 3:
                    for block in blocks[idx:end]:
                        result.append(Block(block.text, "paragraph"))
                    idx = end
                    continue
            result.append(blocks[idx])
            idx += 1
        return result
