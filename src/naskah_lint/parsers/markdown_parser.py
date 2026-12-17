"""Markdown (.md) manuscript parser. Pure standard library, no extra dependency."""

from __future__ import annotations

import re
from pathlib import Path

from naskah_lint.models.schemas import Document, DocumentFormat
from naskah_lint.parsers.base import BaseParser, Block, BlockKind, assemble_document
from naskah_lint.parsers.citation_extractor import is_bibliography_title
from naskah_lint.textutils import normalize_ws

_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_HR = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
_LIST = re.compile(r"^(\s*)(?:[-*+\u2022]|\d+[.)])\s+(.*)$")
_BULLET = re.compile(r"^\s*[-*+\u2022]\s+(.*)$")
_QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_FOOTNOTE_DEF = re.compile(r"^\s{0,3}\[\^([^\]\s]+)\]:\s*(.*)$")
_FOOTNOTE_REF = re.compile(r"\[\^([^\]\s]+)\]")


def clean_inline(text: str) -> str:
    """Strip inline Markdown markers (bold, italic, code, links) from prose."""
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)([^*]+?)(?<!\s)\*(?![\w*])", r"\1", text)
    text = re.sub(r"(?<!\w)_(?!\s)([^_]+?)(?<!\s)_(?!\w)", r"\1", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    return normalize_ws(text)


class MarkdownParser(BaseParser):
    """Parses Markdown manuscripts into normalized Document objects.

    Dilewati dari analisis prosa: front matter YAML, blok kode, tabel, gambar, garis
    pemisah, dan definisi catatan kaki (`[^n]: ...`) sebagai paragraf. Penanda `[^n]` dihapus
    dari teks paragraf dan dicatat di `metadata["footnote_paragraphs"]`; isi definisinya dibaca
    dan dipetakan ke paragraf perujuk (`metadata["footnote_notes"]`), sehingga sitasi di dalamnya
    dihitung di paragraf perujuk. Persamaan `$$...$$` dicatat
    di `metadata["equations"]`. Blockquote ditandai `is_quote`. Teks mentah asli tetap
    disimpan di `Document.raw_text`.
    """

    supported_format = DocumentFormat.MARKDOWN

    def can_parse(self, path: Path) -> bool:
        """Return True for .md and .markdown files."""
        return path.suffix.lower() in {".md", ".markdown"}

    def parse(self, path: Path, language: str = "id") -> Document:
        """Read and parse a Markdown file."""
        raw_text = path.read_text(encoding="utf-8-sig")
        return self.parse_text(raw_text, path, language)

    def parse_text(self, raw_text: str, path: Path, language: str = "id") -> Document:
        """Parse Markdown source text (path is only used as the document identity)."""
        blocks: list[Block] = []
        buf: list[str] = []
        buf_kind: BlockKind = "paragraph"
        buf_start = 0
        in_code = False
        in_math = False
        math_buf: list[str] = []
        math_start = 0
        in_front = False
        in_bib = False
        in_footnote_def = False
        definitions: dict[str, list[str]] = {}
        current_label = ""
        referencing: list[tuple[Block, list[str]]] = []

        def flush() -> None:
            nonlocal buf
            if buf:
                joined = " ".join(buf)
                labels = _FOOTNOTE_REF.findall(joined)
                text = (
                    clean_inline(_FOOTNOTE_REF.sub("", joined)) if labels else clean_inline(joined)
                )
                block = Block(text, buf_kind, 1, buf_start, footnote_refs=len(labels))
                blocks.append(block)
                if labels:
                    referencing.append((block, labels))
                buf = []

        def start(kind: BlockKind, line_no: int) -> None:
            nonlocal buf_kind, buf_start
            buf_kind, buf_start = kind, line_no

        for line_no, line in enumerate(raw_text.splitlines(), start=1):
            stripped = line.strip()

            if line_no == 1 and stripped == "---":
                in_front = True
                continue
            if in_front:
                if stripped in {"---", "..."}:
                    in_front = False
                continue

            if _FENCE.match(line):
                flush()
                in_code = not in_code
                continue
            if in_code:
                continue

            if in_math:
                if "$$" in stripped:
                    math_buf.append(stripped.split("$$")[0])
                    blocks.append(Block(" ".join(math_buf), "equation", 1, math_start))
                    in_math = False
                else:
                    math_buf.append(stripped)
                continue
            if stripped.startswith("$$"):
                flush()
                rest = stripped[2:]
                if "$$" in rest:
                    blocks.append(Block(rest.split("$$")[0], "equation", 1, line_no))
                else:
                    in_math, math_buf, math_start = True, [rest], line_no
                continue

            if not stripped:
                flush()
                continue

            definition = _FOOTNOTE_DEF.match(line)
            if definition:
                flush()
                in_footnote_def = True
                current_label = definition.group(1)
                definitions[current_label] = [definition.group(2)]
                continue
            if in_footnote_def:
                if line[:1].isspace():
                    definitions[current_label].append(stripped)  # lanjutan isi catatan kaki
                    continue
                in_footnote_def = False

            heading = _HEADING.match(line)
            if heading:
                flush()
                title = clean_inline(heading.group(2))
                blocks.append(Block(title, "heading", len(heading.group(1)), line_no))
                in_bib = is_bibliography_title(title)
                continue

            if _HR.match(line) or stripped.startswith("|") or stripped.startswith("!["):
                flush()
                continue
            if stripped.startswith("<!--"):
                continue

            quote = _QUOTE.match(line)
            if quote:
                if buf_kind != "quote":
                    flush()
                if not buf:
                    start("quote", line_no)
                buf.append(quote.group(1))
                continue
            if buf_kind == "quote" and buf:
                flush()

            if in_bib:
                bullet = _BULLET.match(line)
                if line[:1].isspace() and buf and not bullet:
                    buf.append(stripped)
                else:
                    flush()
                    start("paragraph", line_no)
                    buf.append(bullet.group(1) if bullet else stripped)
                continue

            item = _LIST.match(line)
            if item:
                flush()
                start("paragraph", line_no)
                buf.append(item.group(2))
                continue

            if not buf:
                start("paragraph", line_no)
            buf.append(stripped)

        flush()
        for block, labels in referencing:
            for label in labels:
                content = clean_inline(" ".join(definitions.get(label, [])))
                if content:
                    block.footnote_notes.append(content)
        return assemble_document(
            path,
            self.supported_format,
            language,
            blocks,
            raw_text=raw_text,
            footnotes_readable=True,
        )
