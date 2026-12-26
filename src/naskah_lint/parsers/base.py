"""Abstract parser contract and the shared Document builder used by all parsers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from naskah_lint.langdetect import AUTO, detect_language
from naskah_lint.models.schemas import Document, DocumentFormat, Paragraph, Section
from naskah_lint.parsers.citation_extractor import CitationExtractor, find_bibliography_indices

PREAMBLE_TITLE = "(Pembuka)"

BlockKind = Literal["heading", "paragraph", "quote", "equation", "table"]
TableStatus = Literal["complete", "partial", "failed"]


@dataclass(frozen=True)
class TablePayload:
    """Extracted structural payload for a body table (never mixed into prose)."""

    rows: list[list[str | None]] = field(default_factory=list)
    status: TableStatus = "complete"
    reason: str | None = None


@dataclass
class Block:
    """Format-neutral unit emitted by a concrete parser before Document assembly."""

    text: str
    kind: BlockKind = "paragraph"
    level: int = 1
    line: int | None = None
    page: int | None = None
    footnote_refs: int = 0  # jumlah penanda catatan kaki/akhir di blok ini
    # isi catatan yang terbaca, menurut urutan rujukan di blok ini
    footnote_notes: list[str] = field(default_factory=list)
    table: TablePayload | None = None


class BaseParser(ABC):
    """Base parser contract converting raw manuscript files into Document."""

    supported_format: DocumentFormat = DocumentFormat.UNKNOWN

    @abstractmethod
    def can_parse(self, path: Path) -> bool:
        """Return True if this parser handles the given file extension or format."""

    @abstractmethod
    def parse(self, path: Path, language: str = "id") -> Document:
        """Parse the manuscript at path into a normalized Document model."""


def assemble_document(
    path: Path,
    fmt: DocumentFormat,
    language: str,
    blocks: list[Block],
    *,
    raw_text: str | None = None,
    title: str | None = None,
    metadata: dict[str, Any] | None = None,
    footnotes_readable: bool = False,
) -> Document:
    """Turn parser blocks into a Document (sections, bibliography split, citations).

    If `raw_text` is None (e.g. .docx), raw_text becomes one paragraph per line and
    line numbers are marked as not corresponding to a source file.
    """
    paragraphs: list[Paragraph] = []
    sections: list[Section] = []
    equations: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    heading_levels: dict[int, int] = {}
    paragraph_lines: dict[int, int] = {}
    footnote_paragraphs: list[int] = []
    footnote_notes: dict[int, list[str]] = {}
    current: Section | None = None
    section_title: str | None = None

    for block in blocks:
        if block.kind == "table":
            payload = block.table or TablePayload()
            tables.append(
                {
                    "ordinal": len(tables) + 1,
                    "after_paragraph": len(paragraphs) - 1,
                    "rows": [list(row) for row in payload.rows],
                    "status": payload.status,
                    "reason": payload.reason,
                }
            )
            continue
        text = block.text.strip()
        if not text:
            continue
        if block.kind == "equation":
            equations.append(
                {"text": text, "line": block.line, "after_paragraph": len(paragraphs) - 1}
            )
            continue

        index = len(paragraphs)
        if block.kind == "heading":
            level = max(1, block.level)
            current = Section(title=text, level=level)
            sections.append(current)
            section_title = text
            heading_levels[index] = level
            paragraph = Paragraph(
                index=index, text=text, section=text, page_number=block.page, is_heading=True
            )
        else:
            if current is None:
                current = Section(title=PREAMBLE_TITLE, level=1)
                sections.append(current)
                section_title = PREAMBLE_TITLE
            paragraph = Paragraph(
                index=index,
                text=text,
                section=section_title,
                page_number=block.page,
                is_quote=block.kind == "quote",
            )
            current.paragraphs.append(paragraph)
        paragraphs.append(paragraph)
        if block.line is not None:
            paragraph_lines[index] = block.line
        if block.footnote_refs > 0:
            footnote_paragraphs.append(index)
        if block.footnote_notes:
            footnote_notes[index] = list(block.footnote_notes)

    source_lines = raw_text is not None
    if raw_text is None:
        raw_text = "\n".join(p.text for p in paragraphs)
        paragraph_lines = {p.index: p.index + 1 for p in paragraphs}

    marker, bib_indices = find_bibliography_indices(paragraphs, heading_levels)
    meta: dict[str, Any] = dict(metadata or {})
    meta.update(
        {
            "paragraph_lines": paragraph_lines,
            "line_numbers_are_source": source_lines,
            "bibliography_heading_index": marker,
            "bibliography_paragraph_indices": sorted(bib_indices),
            "equations": equations,
            "tables": tables,
            "footnote_paragraphs": footnote_paragraphs,
            # True bila ISI catatan kaki/akhir terbaca (DOCX, Markdown); sitasi di dalamnya
            # dihitung sebagai sitasi di paragraf perujuk. PDF tidak pernah terbaca.
            "footnote_content_readable": bool(footnotes_readable)
            and fmt not in {DocumentFormat.PDF, DocumentFormat.UNKNOWN},
            "footnote_notes": footnote_notes,
            # PDF: angka superskrip tidak bisa dibedakan dari angka biasa, jadi penanda
            # catatan kaki tidak dapat dideteksi dan analisis klaim harus lebih konservatif.
            "footnote_detection": (
                "unavailable" if fmt in {DocumentFormat.PDF, DocumentFormat.UNKNOWN} else "reliable"
            ),
        }
    )

    if language == AUTO:
        # Isi naskah saja (tanpa heading dan daftar pustaka); "auto" tetap bila ragu.
        prose = " ".join(
            p.text for p in paragraphs if not p.is_heading and p.index not in bib_indices
        )
        language = detect_language(prose)
        meta["language_detected"] = language

    if title is None:
        title = next(
            (p.text for p in paragraphs if p.is_heading and heading_levels[p.index] == 1), None
        )

    document = Document(
        path=path,
        format=fmt,
        language=language,
        title=title,
        raw_text=raw_text,
        sections=sections,
        paragraphs=paragraphs,
        metadata=meta,
    )
    extractor = CitationExtractor()
    document.in_text_citations = extractor.extract_in_text(document)
    document.bibliography_entries = extractor.extract_bibliography(document)
    document.metadata["footnote_citation_paragraphs"] = sorted(
        {
            c.location.paragraph_index
            for c in document.in_text_citations
            if c.from_footnote and c.location is not None and c.location.paragraph_index is not None
        }
    )
    return document
