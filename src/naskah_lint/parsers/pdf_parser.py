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
# Baris daftar isi: judul + titik pengisi + nomor halaman (mis. "4.2 Hasil........ 25").
_DOT_LEADER = re.compile(
    r"(?:[.\u2026\u00b7]\s?){4,}\s*(?:\d{1,4}|[ivxlc]{1,6})\s*$", re.IGNORECASE
)
_TOC_WRAP_LEAD = re.compile(r"^\s*(?:\d|bab\b|gambar\b|tabel\b|lampiran\b|daftar\b|[A-ZÀ-Þ])")
_ID_NUMBER = re.compile(r"\bN[IP]M\b|\d{6,}")

# Toleransi celah antarkata proporsional terhadap ukuran font (pdfplumber `x_tolerance_ratio`).
# Diukur pada korpus: 0,20 memisahkan kata pada font jurnal 6-8 pt (celah 1,3-1,6 pt) tanpa
# memecah angka desimal ("11,59%") pada font 12 pt. 0,15 sudah memecah angka, 0,25 mulai
# menyatukan kata lagi pada font kecil.
_WORD_GAP_RATIO = 0.20
# Zona header/footer sebagai pecahan tinggi halaman. Zona atas inti sama dengan v0.1;
# baris pada zona atas diperluas (kop surat) hanya dibuang bila posisinya konsisten.
_TOP_ZONE = 0.14
_TOP_ZONE_EXTENDED = 0.20
_BOTTOM_ZONE = 0.86
_NEAR_BOTTOM_EDGE = 0.80
_Y_CONSISTENCY = 3.0
_EXT_TOP = "top_ext"
_MIN_FRAGMENT_LEN = 12
_PARITY_MIN_PAGES = 3
_PARITY_MIN_SHARE = 0.6

# --- Batas entri daftar pustaka (hanya dipakai di bagian pustaka) -------------------------
_PARTICLE_LEAD = r"(?:(?:van|von|de|der|den|di|da|del|la|le|bin|binti|al|el)\s+)*"
_BIB_NAME = rf"{_PARTICLE_LEAD}[A-ZÀ-Þ][\w'’\-]+(?:\s+[A-ZÀ-Þ][\w'’\-]+){{0,3}}"
_BIB_YEAR_ANY = re.compile(r"(?:19|20)\d{2}|n\.d\.|t\.t\.")
_BIB_SKIP_BRACKET = r"(?!(?i:diunduh|diakses|accessed|cited|dikutip|online|internet|serial))"
# Bentuk awal entri baru: "Nama, I.", "Nama INISIAL. 2017.", "[BPS] ...", "[12]",
# "Nama. (2022).", "K. Nama," (IEEE), dan "Institusi, “Judul,”".
_BIB_ENTRY_START: tuple[re.Pattern[str], ...] = (
    re.compile(rf"^{_BIB_NAME},\s*(?:[A-ZÀ-Þ]\.\s*-?\s*){{1,4}}(?:[,&.\s]|$)"),
    re.compile(
        rf"^{_BIB_NAME}\s+[A-ZÀ-Þ]{{1,3}}(?:,\s*{_BIB_NAME}\s+[A-ZÀ-Þ]{{1,3}})*"
        r"\.\s+(?:19|20)\d{2}"
    ),
    re.compile(rf"^\[{_BIB_SKIP_BRACKET}[A-Za-z][^\]]{{0,30}}\][.\s]"),
    re.compile(r"^\[\d{1,4}\](?:\s|$)"),
    re.compile(rf"^(?:[A-ZÀ-Þ]\.\s?){{1,3}}{_BIB_NAME}(?:,|\s+and\b)"),
    re.compile(r"^[^“”\"]{3,120},\w?\s*[“\"]"),
)
# Hanya dipercaya bila baris rata kiri (tata letak menggantung): "Nama. (2022)." juga cocok dengan
# lanjutan judul yang memuat tahun dalam kurung.
_BIB_ENTRY_START_FLUSH = re.compile(r"^[A-ZÀ-Þ][^()]{2,150}[.,]\s*\(\s*(?:19|20)\d{2}[a-z]?[,)\s]")
_BIB_YEAR_LEAD = re.compile(r"^(?:19|20)\d{2}[a-z]?\.\s")
_BIB_LABEL_ONLY = re.compile(r"^\[\d{1,4}\]$")
_BIB_CONTINUATION = re.compile(
    r"^(?:https?://|www\.|doi\.org|doi:|10\.\d{4,9}/|\[(?:diunduh|diakses|accessed|cited|dikutip)"
    r"|tersedia\s+(?:pada|di)\b|available\s+(?:at|from|on)\b|diunduh\b|diakses\b|retrieved\b)",
    re.IGNORECASE,
)
_BIB_URL_FRAGMENT = re.compile(r"^[\w\-./?=&%#:~]+$")
_BIB_CONNECTOR_END = re.compile(r"(?:[,&;]|\b(?:dan|and))\s*$", re.IGNORECASE)
_BIB_END_HEADING = re.compile(
    r"^(?i:appendix|lampiran)(?:\s+(?:[A-Z]|\d{1,2}|[IVX]{1,4}))?\s*[:.\-–]?\s*"
    r"(?:[A-Z0-9][^.]{0,60})?$"
)
_NUMERIC_TOKEN = re.compile(r"^[\d.,:;%×x±+\-–−()]+$|^\(cid:\d+\)$")
_UNIT_TOKENS = frozenset({"bar", "mpa", "kpa", "pa", "k", "mw", "kw", "kg", "%", "°c", "mm", "cm"})
_LOWER_PARTICLES = frozenset(
    {"van", "von", "de", "der", "den", "di", "da", "del", "la", "le", "bin", "binti", "al", "el"}
)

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
    """Kunci header/footer: huruf kecil, angka jadi '#', tanpa spasi (tahan kata menyatu)."""
    collapsed = normalize_ws(text).lower()
    return re.sub(r"\s+", "", re.sub(r"\d+", "#", collapsed))


def _verbatim_margin(text: str) -> str:
    """Kunci kop surat: huruf kecil tanpa spasi, angka dipertahankan."""
    return re.sub(r"\s+", "", normalize_ws(text).lower())


def _page_bounds(page: Any, width: float, height: float) -> tuple[float, float, float, float]:
    """Batas halaman (x0, top, x1, bottom); jatuh ke (0, 0, width, height) bila tak tersedia."""
    bbox = getattr(page, "bbox", None)
    if (
        isinstance(bbox, (tuple, list))
        and len(bbox) == 4
        and all(isinstance(v, (int, float)) for v in bbox)
    ):
        return float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])
    return 0.0, 0.0, width, height


def _extract_page_words(page: Any, width: float, height: float) -> tuple[list[_Word], int]:
    """Ambil kata satu halaman; kata yang pusatnya di luar halaman dibuang dan dihitung.

    Sebagian PDF menyimpan layer teks tersembunyi di luar area halaman (mis. versi pracetak
    pada x > lebar halaman); tanpa penyaringan ini teksnya ikut terbaca sebagai isi naskah.
    """
    raw_words: list[dict[str, Any]] = page.extract_words(
        x_tolerance_ratio=_WORD_GAP_RATIO,
        y_tolerance=3,
        keep_blank_chars=False,
        use_text_flow=False,
    )
    left, top, right, bottom = _page_bounds(page, width, height)
    words: list[_Word] = []
    off_page = 0
    for w in raw_words:
        text = str(w.get("text", ""))
        if not text.strip():
            continue
        x0, x1 = float(w["x0"]), float(w["x1"])
        w_top, w_bottom = float(w["top"]), float(w["bottom"])
        center_x, center_y = (x0 + x1) / 2.0, (w_top + w_bottom) / 2.0
        if not (left <= center_x <= right and top <= center_y <= bottom):
            off_page += 1
            continue
        words.append(_Word(text=text, x0=x0, x1=x1, top=w_top, bottom=w_bottom))
    return words, off_page


def _drop_toc_lines(pages_lines: list[list[_Line]]) -> tuple[list[list[_Line]], int]:
    """Buang baris daftar isi (titik pengisi + nomor halaman) beserta lanjutan judulnya."""
    dropped = 0
    cleaned: list[list[_Line]] = []
    for lines in pages_lines:
        drop = [bool(_DOT_LEADER.search(line.text)) for line in lines]
        for idx in range(1, len(lines)):
            prev, curr = lines[idx - 1], lines[idx]
            if (
                drop[idx]
                and not drop[idx - 1]
                and not _DOT_LEADER.search(prev.text)
                and not _SENTENCE_END.search(prev.text)
                and len(prev.text.split()) <= 12
                and _TOC_WRAP_LEAD.match(prev.text)
                and 0 <= curr.top - prev.bottom <= (prev.bottom - prev.top) * 0.9
                and abs(prev.x0 - curr.x0) < 40.0
            ):
                drop[idx - 1] = True
        dropped += sum(drop)
        cleaned.append([line for line, flag in zip(lines, drop, strict=True) if not flag])
    return cleaned, dropped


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
    """Buang header/footer berulang pada zona atas/bawah halaman.

    Baris dianggap berulang bila (a) muncul di cukup banyak halaman, atau (b) muncul di
    mayoritas halaman berparitas sama (header jurnal yang berganti genap/ganjil). Baris di
    luar zona atas/bawah tidak pernah dibuang. Baris pada zona atas yang diperluas (kop surat,
    14%-20% tinggi halaman) hanya dibuang bila posisi vertikalnya konsisten antarhalaman.
    """
    num_pages = len(pages_lines)
    if num_pages == 0:
        return pages_lines

    key_pages: Counter[tuple[str, str]] = Counter()
    key_parity: Counter[tuple[str, str, int]] = Counter()
    key_tops: dict[tuple[str, str], list[float]] = {}
    if num_pages >= 2:
        for page_idx, (lines, height) in enumerate(zip(pages_lines, page_heights, strict=True)):
            seen: dict[tuple[str, str], float] = {}
            for line in lines:
                norm = _normalize_margin(line.text)
                if not norm:
                    continue
                if line.top <= height * _TOP_ZONE:
                    seen.setdefault(("top", norm), line.top)
                elif line.top <= height * _TOP_ZONE_EXTENDED:
                    # Zona diperluas: cocokkan teks apa adanya (angka tidak dinormalkan) agar
                    # baris isi bernomor ("Isi halaman 1/2/...") tidak dianggap kop.
                    seen.setdefault((_EXT_TOP, _verbatim_margin(line.text)), line.top)
                if line.bottom >= height * _BOTTOM_ZONE:
                    seen.setdefault(("bottom", norm), line.top)
            for key, top in seen.items():
                key_pages[key] += 1
                key_parity[(key[0], key[1], page_idx % 2)] += 1
                key_tops.setdefault(key, []).append(top)

    pages_in_parity = {0: (num_pages + 1) // 2, 1: num_pages // 2}
    min_pages = 2 if num_pages == 2 else max(3, (num_pages + 1) // 2)
    repeated: set[tuple[str, str]] = set()
    for key, count in key_pages.items():
        parity_hit = num_pages >= 2 * _PARITY_MIN_PAGES and any(
            key_parity[(key[0], key[1], parity)] >= _PARITY_MIN_PAGES
            and key_parity[(key[0], key[1], parity)] >= pages_in_parity[parity] * _PARITY_MIN_SHARE
            for parity in (0, 1)
        )
        if count < min_pages and not parity_hit:
            continue
        tops = key_tops[key]
        if key[0] == _EXT_TOP and max(tops) - min(tops) > _Y_CONSISTENCY:
            continue
        repeated.add(key)
    fragments: dict[str, set[str]] = {"top": set(), "bottom": set()}
    for pos, norm in repeated:
        if pos in fragments and len(norm) >= _MIN_FRAGMENT_LEN:
            fragments[pos].add(norm)

    cleaned_pages: list[list[_Line]] = []
    for lines, height in zip(pages_lines, page_heights, strict=True):
        kept: list[_Line] = []
        last_idx = len(lines) - 1
        for idx, line in enumerate(lines):
            in_top_core = line.top <= height * _TOP_ZONE
            in_top_ext = not in_top_core and line.top <= height * _TOP_ZONE_EXTENDED
            is_bottom = line.bottom >= height * _BOTTOM_ZONE
            is_near_bottom_edge = (
                idx >= max(0, last_idx - 1) and line.bottom >= height * _NEAR_BOTTOM_EDGE
            )
            norm = _normalize_margin(line.text)
            if in_top_core and (
                ("top", norm) in repeated or any(frag in norm for frag in fragments["top"])
            ):
                continue
            if in_top_ext and (_EXT_TOP, _verbatim_margin(line.text)) in repeated:
                continue
            if (is_bottom or is_near_bottom_edge) and (
                ("bottom", norm) in repeated
                or any(frag in norm for frag in fragments["bottom"])
            ):
                continue
            if (in_top_core or is_bottom) and _STANDALONE_PAGE_NUM.match(line.text):
                continue
            kept.append(line)
        cleaned_pages.append(kept)
    return cleaned_pages

def _is_dense_numeric_row(text: str) -> bool:
    """Baris tabel padat angka ("1.83 1.10 0.57 ...", "50 bar 70 bar 90 bar")."""
    tokens = text.split()
    if len(tokens) < 3:
        return False
    numeric = sum(1 for t in tokens if _NUMERIC_TOKEN.match(t) or t.lower() in _UNIT_TOKENS)
    return numeric / len(tokens) >= 0.75 and any(ch.isdigit() for ch in text)


def _is_bib_continuation(text: str) -> bool:
    """Baris lanjutan entri pustaka: URL, "[diunduh", "Tersedia pada", huruf kecil, potongan URL."""
    stripped = text.strip()
    if not stripped:
        return False
    if _BIB_CONTINUATION.match(stripped):
        return True
    first = stripped.split()[0]
    if first[0].islower() and first not in _LOWER_PARTICLES:
        return True
    return bool(
        " " not in stripped
        and _BIB_URL_FRAGMENT.match(stripped)
        and any(ch in stripped for ch in "/-_")
    )


def _is_bib_entry_start(text: str, *, flush_left: bool = False) -> bool:
    """True bila bentuk awal baris mirip awal entri pustaka baru."""
    stripped = text.strip()
    if any(pattern.match(stripped) for pattern in _BIB_ENTRY_START):
        return True
    return flush_left and bool(_BIB_ENTRY_START_FLUSH.match(stripped))


def _detect_heading(text: str, *, in_bibliography: bool = False) -> tuple[bool, int]:
    stripped = text.strip()
    if len(stripped) < 2 or len(stripped) > 90:
        return False, 1
    if _DOT_LEADER.search(stripped):
        return False, 1  # baris daftar isi, bukan heading
    if is_bibliography_title(stripped):
        return True, 1
    if in_bibliography and _BIB_END_HEADING.match(stripped) and len(stripped.split()) <= 8:
        return True, 1  # "Appendix"/"Lampiran" mengakhiri daftar pustaka
    if _BAB_HEADING.match(stripped) and len(stripped.split()) <= 10:
        return True, 1
    num_match = _NUM_HEADING.match(stripped)
    if num_match and not _ID_NUMBER.search(stripped):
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
    buffer_text: str = "",
) -> bool:
    if (
        _detect_heading(prev.text, in_bibliography=in_bibliography)[0]
        or _detect_heading(curr.text, in_bibliography=in_bibliography)[0]
    ):
        return True
    if in_bibliography:
        if _BIB_LABEL_ONLY.match(prev.text.strip()):
            return False  # label "[n]" di kolom kiri ditempel ke entri di sebelahnya
        if _BIB_LABEL_ONLY.match(curr.text.strip()):
            return True
        if _is_bib_continuation(curr.text):
            return False
        if _BIB_YEAR_LEAD.match(curr.text) and not _BIB_YEAR_ANY.search(buffer_text):
            return False  # gaya IPB: baris penulis, lalu baris yang diawali "2017. Judul"
        if (
            _is_bib_entry_start(curr.text, flush_left=curr.x0 <= curr.col_x0 + 4.0)
            and (_BIB_YEAR_ANY.search(buffer_text) or _URL_OR_DOI_TAIL.search(buffer_text))
            and not _BIB_CONNECTOR_END.search(prev.text)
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


def _reconstruct_blocks(lines: list[_Line]) -> tuple[list[Block], int]:
    """Susun baris menjadi blok; kembalikan (blok, jumlah baris tabel di pustaka yang dibuang)."""
    if not lines:
        return [], 0
    heights = [max(4.0, line.bottom - line.top) for line in lines]
    median_height = float(median(heights))

    blocks: list[Block] = []
    in_bibliography = False
    dropped_table_rows = 0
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
        if in_bibliography and _is_dense_numeric_row(line.text):
            # Baris tabel yang terselip di bagian pustaka (mis. tabel di bawah satu kolom pustaka
            # sementara entri berlanjut di kolom sebelahnya). Dibuang tanpa mengakhiri bagian,
            # supaya entri asli sesudahnya tidak hilang.
            dropped_table_rows += 1
            continue
        is_head, head_level = _detect_heading(line.text, in_bibliography=in_bibliography)
        if prev_line is None:
            buf_text = line.text
            buf_page = line.page
        elif _should_break(
            prev_line, line, median_height, in_bibliography=in_bibliography, buffer_text=buf_text
        ):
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
    return _assign_heading_levels(_demote_list_runs(blocks)), dropped_table_rows


def _top_level_number(block: Block) -> int | None:
    """Nomor heading bernomor satu tingkat ("5. Hasil"); None untuk selainnya."""
    if block.kind != "heading":
        return None
    match = _NUM_HEADING.match(block.text)
    if match and "." not in match.group(1):
        return int(match.group(1))
    return None


def _demote_list_runs(blocks: list[Block]) -> list[Block]:
    """Gabungkan >= 3 butir bernomor berurutan tanpa isi di antaranya menjadi satu paragraf.

    Pola seperti skala hedonik "1. Putih 2. Putih kekuningan ... 5. Coklat" atau daftar nama
    pada sampul adalah butir daftar, bukan heading bagian.
    """
    result: list[Block] = []
    idx = 0
    while idx < len(blocks):
        number = _top_level_number(blocks[idx])
        if number is not None and len(blocks[idx].text.split()) <= 6:
            end = idx + 1
            previous = number
            while end < len(blocks):
                following = _top_level_number(blocks[end])
                if (
                    following is None
                    or following != previous + 1
                    or len(blocks[end].text.split()) > 6
                ):
                    break
                previous = following
                end += 1
            if end - idx >= 3:
                result.append(
                    Block(
                        text=" ".join(b.text for b in blocks[idx:end]),
                        kind="paragraph",
                        level=1,
                        page=blocks[idx].page,
                    )
                )
                idx = end
                continue
        result.append(blocks[idx])
        idx += 1
    return result


def _assign_heading_levels(blocks: list[Block]) -> list[Block]:
    """Heading bernomor yang nomornya mundur menjadi anak heading sebelumnya.

    Contoh: "1. Sebelum pemanggangan" setelah "5. Hasil Pengamatan > A. Tahap 1" bukan bagian
    level 1 baru, sehingga rantai bagian induk (dipakai pengecualian profil) tidak terputus.
    Heading level 1 tak bernomor (BAB, Daftar Pustaka, ...) mengulang penghitungan nomor.
    """
    last_top: int | None = None
    last_child: int | None = None
    child_level = 2
    previous_level: int | None = None
    for block in blocks:
        if block.kind != "heading":
            continue
        number = _top_level_number(block)
        if number is not None:
            if last_child is not None and number == last_child + 1:
                block.level = child_level  # lanjutan daftar anak yang sama
                last_child = number
            elif last_top is None or number > last_top or previous_level is None:
                last_top = number
                last_child = None
            else:
                child_level = min(3, previous_level + 1)
                block.level = child_level
                last_child = number
        else:
            last_child = None
            if block.level == 1:
                last_top = None
        previous_level = block.level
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
                off_page_words = 0
                pages_words: list[list[_Word]] = []
                page_widths: list[float] = []
                page_heights: list[float] = []
                for page in pdf.pages:
                    width = float(page.width or 595.0)
                    height = float(page.height or 842.0)
                    words, dropped = _extract_page_words(page, width, height)
                    off_page_words += dropped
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
        cleaned_pages, toc_lines = _drop_toc_lines(cleaned_pages)
        all_lines = [line for page in cleaned_pages for line in page]
        blocks, table_rows = _reconstruct_blocks(all_lines)

        warnings: list[str] = []
        if table_rows:
            warnings.append(
                f"{table_rows} baris tabel padat angka di bagian pustaka dilewati dari analisis."
            )
        if off_page_words:
            warnings.append(
                f"{off_page_words} kata berada di luar area halaman (kemungkinan layer teks "
                "tersembunyi) dan diabaikan."
            )
        if toc_lines:
            warnings.append(
                f"{toc_lines} baris daftar isi (titik pengisi + nomor halaman) dilewati "
                "dari analisis."
            )

        return assemble_document(
            path,
            DocumentFormat.PDF,
            language,
            blocks,
            metadata={
                "page_count": len(pages_words),
                "is_scanned_pdf": False,
                "parse_warnings": warnings,
                # Teks PDF kadang menyatukan dua entri pustaka dalam satu paragraf.
                "bibliography_split_inline": True,
            },
        )
