"""PDF parser for manuscripts and local ./refs/ PDFs using pdfplumber (MIT)."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any

import pdfplumber

from naskah_lint.models.schemas import Document, DocumentFormat
from naskah_lint.parsers.base import BaseParser, Block, assemble_document
from naskah_lint.parsers.citation_extractor import is_bibliography_title
from naskah_lint.textutils import normalize_ws

_STANDALONE_PAGE_NUM = re.compile(
    r"^\s*(?:[-–—]\s*)?\d{1,4}(?:\s*[-–—])?\s*$|"
    r"^\s*(?:hal\.?|halaman|page|p\.)\s*\d+(?:\s*(?:of|dari|/)\s*\d+)?\s*$|"
    r"^\s*\d+\s*/\s*\d+\s*$",
    re.IGNORECASE,
)
_BAB_HEADING = re.compile(r"^\s*bab\s+(?:[ivxlc]+|\d+)\b", re.IGNORECASE)
_NUM_HEADING = re.compile(r"^\s*(\d+(?:\.\d+)*)\.?\s+([A-ZÀ-Þ].+)$")
_ALPHA_HEADING = re.compile(r"^\s*([A-Z])\.\s+([A-ZÀ-Þ].+)$")
_ROMAN_HEADING = re.compile(r"^\s*([IVXLC]+)\.\s+([A-ZÀ-Þ].+)$")
_LIST_OR_BIB_LEAD = re.compile(r"^\s*(?:\[\d{1,4}\]|\d{1,3}[.)]|[•\-*])\s+")
_HYPHEN_BREAK = re.compile(r"[A-Za-zÀ-Þà-þ]-$")
_URL_OR_DOI_TAIL = re.compile(r"(?:https?://|doi:\s*|10\.\d{4,9}/)\S+$", re.IGNORECASE)
_PAGE_RANGE_URL_CONT = re.compile(
    r"^\s*\d{1,4}\.\s+(?:https?://|doi:\s*|10\.\d{4,9}/)", re.IGNORECASE
)
_BIB_YEAR_PATTERN = re.compile(r"(?:^|[.(,\s])(?:19|20)\d{2}[a-z]?(?:[.)\s,]|$)")
_SENTENCE_END = re.compile(r"[.?!:][\"'\u201d\u2019)]*$")

_COMMON_HEADINGS = frozenset(
    {
        "abstrak",
        "abstract",
        "pendahuluan",
        "latar belakang",
        "rumusan masalah",
        "tujuan penelitian",
        "tinjauan pustaka",
        "landasan teori",
        "kajian pustaka",
        "metode",
        "metode penelitian",
        "metodologi",
        "metodologi penelitian",
        "hasil dan pembahasan",
        "hasil penelitian",
        "pembahasan",
        "kesimpulan",
        "simpulan",
        "kesimpulan dan saran",
        "saran",
        "penutup",
        "ucapan terima kasih",
        "acknowledgments",
        "acknowledgements",
        "lampiran",
    }
)


@dataclass(frozen=True)
class _Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float


@dataclass(frozen=True)
class _Line:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    page: int
    col_x0: float
    col_x1: float


@dataclass(frozen=True)
class _Row:
    words: tuple[_Word, ...]
    top: float
    bottom: float


def _normalize_margin(text: str) -> str:
    collapsed = normalize_ws(text).lower()
    return re.sub(r"\d+", "#", collapsed)


def _group_words_into_rows(words: list[_Word], y_tolerance: float = 3.5) -> list[_Row]:
    if not words:
        return []
    ordered = sorted(words, key=lambda w: (w.top, w.x0))
    rows: list[_Row] = []
    bucket: list[_Word] = [ordered[0]]
    anchor_top = ordered[0].top
    for word in ordered[1:]:
        if abs(word.top - anchor_top) <= y_tolerance:
            bucket.append(word)
        else:
            bucket.sort(key=lambda w: w.x0)
            rows.append(
                _Row(
                    words=tuple(bucket),
                    top=min(w.top for w in bucket),
                    bottom=max(w.bottom for w in bucket),
                )
            )
            bucket = [word]
            anchor_top = word.top
    bucket.sort(key=lambda w: w.x0)
    rows.append(
        _Row(
            words=tuple(bucket),
            top=min(w.top for w in bucket),
            bottom=max(w.bottom for w in bucket),
        )
    )
    return rows


def _make_line(words: list[_Word], page_num: int, col_x0: float, col_x1: float) -> _Line:
    ordered = sorted(words, key=lambda w: w.x0)
    text = normalize_ws(" ".join(w.text for w in ordered))
    return _Line(
        text=text,
        x0=min(w.x0 for w in ordered),
        x1=max(w.x1 for w in ordered),
        top=min(w.top for w in ordered),
        bottom=max(w.bottom for w in ordered),
        page=page_num,
        col_x0=col_x0,
        col_x1=col_x1,
    )


def _order_page_lines(words: list[_Word], page_width: float, page_num: int) -> list[_Line]:
    rows = _group_words_into_rows(words)
    if not rows:
        return []

    mid_x = page_width / 2.0
    gutter_half = max(4.0, page_width * 0.015)

    def split_row(row: _Row) -> tuple[bool, list[_Word], list[_Word]]:
        left: list[_Word] = []
        right: list[_Word] = []
        for w in row.words:
            if w.x0 < mid_x - gutter_half and w.x1 > mid_x + gutter_half:
                return True, [], []
            if w.x1 <= mid_x + gutter_half:
                left.append(w)
            else:
                right.append(w)
        return False, left, right

    classified = [split_row(r) for r in rows]
    both_sides_count = sum(
        1
        for crossing, left, right in classified
        if not crossing
        and left
        and right
        and (min(w.x0 for w in right) - max(w.x1 for w in left)) >= 8.0
    )

    if both_sides_count < 3:
        col_x0 = min(w.x0 for r in rows for w in r.words)
        col_x1 = max(w.x1 for r in rows for w in r.words)
        return [_make_line(list(r.words), page_num, col_x0, col_x1) for r in rows]

    # Segment page into full-width zones and 2-column zones.
    lines: list[_Line] = []
    idx = 0
    while idx < len(rows):
        crossing, left, right = classified[idx]
        if crossing:
            row_words = list(rows[idx].words)
            lines.append(
                _make_line(
                    row_words,
                    page_num,
                    min(w.x0 for w in row_words),
                    max(w.x1 for w in row_words),
                )
            )
            idx += 1
            continue

        zone_start = idx
        while idx < len(rows) and not classified[idx][0]:
            idx += 1
        zone_rows = rows[zone_start:idx]
        zone_parts = classified[zone_start:idx]
        zone_both = sum(
            1
            for _, l_words, r_words in zone_parts
            if l_words
            and r_words
            and (min(w.x0 for w in r_words) - max(w.x1 for w in l_words)) >= 8.0
        )

        if zone_both < 2:
            col_x0 = min(w.x0 for r in zone_rows for w in r.words)
            col_x1 = max(w.x1 for r in zone_rows for w in r.words)
            for r in zone_rows:
                lines.append(_make_line(list(r.words), page_num, col_x0, col_x1))
            continue

        left_groups = [l_words for _, l_words, _ in zone_parts if l_words]
        right_groups = [r_words for _, _, r_words in zone_parts if r_words]
        if left_groups:
            l_x0 = min(w.x0 for grp in left_groups for w in grp)
            l_x1 = max(w.x1 for grp in left_groups for w in grp)
            for grp in left_groups:
                lines.append(_make_line(grp, page_num, l_x0, l_x1))
        if right_groups:
            r_x0 = min(w.x0 for grp in right_groups for w in grp)
            r_x1 = max(w.x1 for grp in right_groups for w in grp)
            for grp in right_groups:
                lines.append(_make_line(grp, page_num, r_x0, r_x1))

    return lines


def _strip_running_headers_footers(
    pages_lines: list[list[_Line]], page_heights: list[float]
) -> list[list[_Line]]:
    num_pages = len(pages_lines)
    if num_pages == 0:
        return pages_lines

    margin_counts: Counter[tuple[str, str]] = Counter()
    if num_pages >= 2:
        for lines, height in zip(pages_lines, page_heights, strict=True):
            if not lines:
                continue
            seen_on_page: set[tuple[str, str]] = set()
            for line in lines:
                if line.top <= height * 0.14:
                    seen_on_page.add(("top", _normalize_margin(line.text)))
                if line.bottom >= height * 0.86:
                    seen_on_page.add(("bottom", _normalize_margin(line.text)))
            for key in seen_on_page:
                margin_counts[key] += 1

    min_pages = 2 if num_pages == 2 else max(3, (num_pages + 1) // 2)
    repeated = {key for key, count in margin_counts.items() if count >= min_pages}
    repeated_fragments = {norm for (_pos, norm) in repeated if len(norm) >= 10}

    cleaned_pages: list[list[_Line]] = []
    for lines, height in zip(pages_lines, page_heights, strict=True):
        kept: list[_Line] = []
        last_idx = len(lines) - 1
        for idx, line in enumerate(lines):
            is_top = line.top <= height * 0.14
            is_bottom = line.bottom >= height * 0.86
            is_near_bottom_edge = idx >= max(0, last_idx - 1) and line.bottom >= height * 0.80
            norm = _normalize_margin(line.text)
            if is_top and (
                ("top", norm) in repeated
                or any(frag in norm for frag in repeated_fragments)
            ):
                continue
            if (is_bottom or is_near_bottom_edge) and (
                ("bottom", norm) in repeated
                or any(frag in norm for frag in repeated_fragments)
            ):
                continue
            if (is_top or is_bottom) and _STANDALONE_PAGE_NUM.match(line.text):
                continue
            kept.append(line)
        cleaned_pages.append(kept)
    return cleaned_pages


def _detect_heading(text: str, *, in_bibliography: bool = False) -> tuple[bool, int]:
    stripped = text.strip()
    if len(stripped) < 2 or len(stripped) > 90:
        return False, 1
    if is_bibliography_title(stripped):
        return True, 1
    if _BAB_HEADING.match(stripped) and len(stripped.split()) <= 10:
        return True, 1
    num_match = _NUM_HEADING.match(stripped)
    if num_match:
        first_num = int(num_match.group(1).split(".")[0])
        rest = num_match.group(2).strip()
        has_long_colon_clause = ":" in rest and len(rest.split(":", 1)[1].split()) >= 3
        if (
            first_num < 50
            and len(rest.split()) <= 12
            and not has_long_colon_clause
            and not stripped.endswith((".", ",", ";"))
        ):
            return True, min(3, num_match.group(1).count(".") + 1)
    alpha_match = _ALPHA_HEADING.match(stripped)
    if (
        not in_bibliography
        and alpha_match
        and len(stripped.split()) <= 10
        and not stripped.endswith((".", ",", ";"))
        and not _BIB_YEAR_PATTERN.search(stripped)
    ):
        return True, 2
    roman_match = _ROMAN_HEADING.match(stripped)
    if roman_match and len(stripped.split()) <= 10 and not stripped.endswith((".", ",", ";")):
        return True, 1
    if stripped.lower().rstrip(":") in _COMMON_HEADINGS and not stripped.endswith("."):
        return True, 1
    return False, 1


def _join_lines(prev_text: str, curr_text: str) -> str:
    if _HYPHEN_BREAK.search(prev_text) and curr_text and curr_text[0].islower():
        return f"{prev_text[:-1]}{curr_text}"
    if (
        _URL_OR_DOI_TAIL.search(prev_text)
        and curr_text
        and " " not in curr_text.split()[0]
        and (prev_text.endswith(("/", "-", "_")) or curr_text.startswith(("/", "-", "_", ".")))
    ):
        return f"{prev_text}{curr_text}"
    return f"{prev_text} {curr_text}"


def _should_break(
    prev: _Line,
    curr: _Line,
    median_height: float,
    *,
    in_bibliography: bool,
) -> bool:
    if (
        _detect_heading(prev.text, in_bibliography=in_bibliography)[0]
        or _detect_heading(curr.text, in_bibliography=in_bibliography)[0]
    ):
        return True
    if _LIST_OR_BIB_LEAD.match(curr.text) and not (
        in_bibliography and _PAGE_RANGE_URL_CONT.match(curr.text)
    ):
        return True

    same_page = prev.page == curr.page
    same_col = same_page and abs(prev.col_x0 - curr.col_x0) < 25.0
    if not same_page or not same_col:
        if in_bibliography:
            if prev.x0 - curr.x0 > 6.0:
                return True
            if curr.x0 <= curr.col_x0 + 4.0 and _URL_OR_DOI_TAIL.search(prev.text):
                return True
        return bool(_SENTENCE_END.search(prev.text))

    gap = curr.top - prev.bottom
    if gap > median_height * 0.75:
        return True

    if in_bibliography:
        if prev.x0 - curr.x0 > 6.0:
            return True
        return bool(
            curr.x0 <= curr.col_x0 + 4.0
            and (_SENTENCE_END.search(prev.text) or _URL_OR_DOI_TAIL.search(prev.text))
        )

    if curr.x0 - curr.col_x0 > 10.0 and _SENTENCE_END.search(prev.text):
        return True
    col_width = max(1.0, prev.col_x1 - prev.col_x0)
    prev_width = prev.x1 - prev.col_x0
    return bool(prev_width < col_width * 0.65 and _SENTENCE_END.search(prev.text))


def _reconstruct_blocks(lines: list[_Line]) -> list[Block]:
    if not lines:
        return []
    heights = [max(4.0, line.bottom - line.top) for line in lines]
    median_height = float(median(heights))

    blocks: list[Block] = []
    in_bibliography = False
    buf_text = ""
    buf_page = lines[0].page
    prev_line: _Line | None = None

    def flush() -> None:
        nonlocal buf_text
        cleaned = normalize_ws(buf_text)
        if cleaned:
            is_head, level = _detect_heading(cleaned, in_bibliography=in_bibliography)
            blocks.append(
                Block(
                    text=cleaned,
                    kind="heading" if is_head else "paragraph",
                    level=level if is_head else 1,
                    page=buf_page,
                )
            )
        buf_text = ""

    for line in lines:
        is_head, head_level = _detect_heading(line.text, in_bibliography=in_bibliography)
        if prev_line is None:
            buf_text = line.text
            buf_page = line.page
        elif _should_break(prev_line, line, median_height, in_bibliography=in_bibliography):
            flush()
            buf_text = line.text
            buf_page = line.page
        else:
            buf_text = _join_lines(buf_text, line.text)

        if is_head:
            flush()
            if is_bibliography_title(line.text):
                in_bibliography = True
            elif head_level == 1:
                in_bibliography = False
            prev_line = None
            continue

        prev_line = line

    flush()
    return blocks


class PdfParser(BaseParser):
    """Extracts page-aware, column-aware text from PDF manuscripts using pdfplumber (MIT)."""

    supported_format = DocumentFormat.PDF

    def can_parse(self, path: Path) -> bool:
        """Return True for .pdf files."""
        return path.suffix.lower() == ".pdf"

    def parse(self, path: Path, language: str = "id") -> Document:
        """Extract structured sections, paragraphs, and citations from a PDF manuscript."""
        try:
            with pdfplumber.open(path) as pdf:
                pages_words: list[list[_Word]] = []
                page_widths: list[float] = []
                page_heights: list[float] = []
                for page in pdf.pages:
                    width = float(page.width or 595.0)
                    height = float(page.height or 842.0)
                    raw_words: list[dict[str, Any]] = page.extract_words(
                        x_tolerance=3,
                        y_tolerance=3,
                        keep_blank_chars=False,
                        use_text_flow=False,
                    )
                    words = [
                        _Word(
                            text=str(w["text"]),
                            x0=float(w["x0"]),
                            x1=float(w["x1"]),
                            top=float(w["top"]),
                            bottom=float(w["bottom"]),
                        )
                        for w in raw_words
                        if str(w.get("text", "")).strip()
                    ]
                    pages_words.append(words)
                    page_widths.append(width)
                    page_heights.append(height)
        except Exception as exc:
            raise ValueError(f"Gagal membuka file PDF '{path}': {exc}") from exc

        total_chars = sum(len(w.text) for page in pages_words for w in page)
        if not pages_words or total_chars < 20:
            return assemble_document(
                path,
                DocumentFormat.PDF,
                language,
                [],
                metadata={
                    "page_count": len(pages_words),
                    "is_scanned_pdf": True,
                    "parse_warnings": [
                        "PDF tidak memiliki layer teks yang cukup (kemungkinan hasil scan/gambar) "
                        "dan OCR belum didukung."
                    ],
                },
            )

        pages_lines = [
            _order_page_lines(words, width, idx + 1)
            for idx, (words, width) in enumerate(zip(pages_words, page_widths, strict=True))
        ]
        cleaned_pages = _strip_running_headers_footers(pages_lines, page_heights)
        all_lines = [line for page in cleaned_pages for line in page]
        blocks = _reconstruct_blocks(all_lines)

        return assemble_document(
            path,
            DocumentFormat.PDF,
            language,
            blocks,
            metadata={
                "page_count": len(pages_words),
                "is_scanned_pdf": False,
                "parse_warnings": [],
            },
        )
