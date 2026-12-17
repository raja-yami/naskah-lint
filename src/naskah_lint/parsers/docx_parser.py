"""DOCX manuscript parser built on python-docx (MIT-compatible)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from docx import Document as open_docx

from naskah_lint.models.schemas import Document, DocumentFormat
from naskah_lint.parsers.base import BaseParser, Block, assemble_document

_MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_FOOTNOTE_TAGS = (f"{{{_WORD_NS}}}footnoteReference", f"{{{_WORD_NS}}}endnoteReference")
_HEADING_STYLE = re.compile(r"^(?:heading|judul)\s*(\d+)$", re.IGNORECASE)
_QUOTE_STYLES = ("quote", "block text", "blockquote", "kutipan")


class DocxParser(BaseParser):
    """Parses Microsoft Word (.docx) manuscripts into normalized Document objects.

    Best-effort: heading ditentukan dari nama style (`Heading N`/`Judul N`/`Title`),
    kutipan blok dari style `Quote`/`Block Text`/`Kutipan`, dan persamaan dari elemen
    OMML (`m:oMath`) dicatat di `metadata["equations"]`. Tabel, kotak teks, dan header/footer
    dilewati (dicatat di `metadata["parse_warnings"]`). Penanda catatan kaki/akhir
    (`w:footnoteReference`/`w:endnoteReference`) dideteksi per paragraf dan dicatat di
    `metadata["footnote_paragraphs"]`; ISI catatan kaki tidak dibaca (v0.2a). Nomor halaman
    tidak tersedia dari file .docx, sehingga lokasi memakai nomor paragraf.
    """

    supported_format = DocumentFormat.DOCX

    def can_parse(self, path: Path) -> bool:
        """Return True for .docx files."""
        return path.suffix.lower() == ".docx"

    def parse(self, path: Path, language: str = "id") -> Document:
        """Extract headings, paragraphs, block quotes, and equation markers."""
        try:
            docx_file = open_docx(str(path))
        except Exception as exc:  # python-docx raises several unrelated error types
            raise ValueError(f"Gagal membuka berkas DOCX '{path}': {exc}") from exc

        warnings: list[str] = []
        blocks: list[Block] = []
        for number, paragraph in enumerate(docx_file.paragraphs, start=1):
            try:
                blocks.extend(self._blocks_from_paragraph(paragraph))
            except Exception as exc:  # never crash on one complex element
                warnings.append(f"Paragraf {number} dilewati: {exc}")

        if docx_file.tables:
            warnings.append(f"{len(docx_file.tables)} tabel dilewati (belum didukung).")
        footnote_total = sum(block.footnote_refs for block in blocks)
        if footnote_total:
            warnings.append(
                f"{footnote_total} penanda catatan kaki/akhir terdeteksi; isi catatan kaki "
                "belum dibaca (hanya penandanya yang dipakai untuk menahan peringatan klaim)."
            )

        title: str | None = None
        try:
            title = (docx_file.core_properties.title or "").strip() or None
        except Exception:
            title = None

        metadata: dict[str, Any] = {"parse_warnings": warnings}
        return assemble_document(
            path, self.supported_format, language, blocks, title=title, metadata=metadata
        )

    @staticmethod
    def _style_name(paragraph: Any) -> str:
        try:
            style = paragraph.style
            return str(style.name) if style is not None and style.name else ""
        except Exception:
            return ""

    def _blocks_from_paragraph(self, paragraph: Any) -> list[Block]:
        out: list[Block] = []
        text = paragraph.text.strip()
        style = self._style_name(paragraph)
        lowered = style.lower()

        if text:
            refs = sum(1 for node in paragraph._p.iter(*_FOOTNOTE_TAGS))
            heading = _HEADING_STYLE.match(style)
            if heading:
                out.append(Block(text, "heading", int(heading.group(1))))
            elif lowered == "title":
                out.append(Block(text, "heading", 1))
            elif any(marker in lowered for marker in _QUOTE_STYLES):
                out.append(Block(text, "quote", footnote_refs=refs))
            else:
                out.append(Block(text, "paragraph", footnote_refs=refs))

        for math in paragraph._p.iter(f"{{{_MATH_NS}}}oMath"):
            equation = "".join(node.text or "" for node in math.iter(f"{{{_MATH_NS}}}t"))
            out.append(Block(equation.strip() or "[persamaan OMML]", "equation"))
        return out
