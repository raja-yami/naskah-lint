"""Pemeriksaan isi sumber terhadap PDF lokal ``./refs/``: kutipan langsung dan angka (v0.3).

Aturan:

- ``GROUND-003`` (``WARNING``): kutipan langsung yang bersitasi tidak ditemukan (atau hanya mirip)
  di teks PDF sumbernya.
- ``GROUND-004`` (``INFO``): angka pada kalimat bersitasi tidak muncul di teks PDF sumbernya.

Hanya sitasi yang dipetakan ``RefsResolver`` ke tepat satu dokumen berstatus ``ok`` yang
diperiksa. Sitasi ``ambiguous``/``unmatched``/``missing_file``/``no_text``/``error`` tidak pernah
menjadi temuan; jumlahnya dirangkum sebagai catatan level run ("tidak bisa diverifikasi"). Bila
satu kalimat mengutip beberapa sumber dan salah satunya tidak bisa diverifikasi, ketiadaan
kutipan/angka tidak dilaporkan (bisa saja ada di sumber yang tidak terbaca).

Kutipan dicocokkan pada teks yang dinormalisasi (huruf kecil, tanpa aksen, tanpa tanda baca dan
spasi), sehingga pemenggalan kata lintas baris, variasi tanda kutip/apostrof, ligatur, dan spasi
berlebih tidak menggagalkan kecocokan. Potongan indeks yang saling tumpang-tindih digabung
kembali lewat posisi karakternya, sehingga kutipan yang melintasi batas potongan tetap ketemu.
Elipsis (``...``, ``…``) dan sisipan ``[...]`` memecah kutipan menjadi bagian yang dicocokkan
secara berurutan dan tidak tumpang-tindih di satu sumber. Kutipan yang bahasanya berbeda dari PDF
sumber (terjemahan) dilewati.

Angka dinormalisasi lintas format (``12,5%`` = ``12.5%``; ``1.500`` = ``1,500`` = 1500; bentuk
ambigu seperti ``1.500`` juga dicoba sebagai 1,5; tanda minus ASCII ``-`` dan Unicode ``−``
U+2212 disetarakan dan dibedakan dari nilai positif/rentang ``10-12``) dan dicari di seluruh
potongan dokumen sumber, bukan lewat pencarian teks (yang tidak lintas bahasa). Tahun, nomor
halaman/bab/gambar/tabel, penanda sitasi, tanggal, dan bilangan bulat positif satu digit tanpa
satuan tidak diperiksa. Metrik ``source_grounding_number_present_lexical`` hanya menyatakan
kemunculan leksikal token angka (bukan verifikasi variabel, satuan, atau makna). Angka yang tidak
ditemukan bisa saja berada di tabel/gambar atau hasil hitungan penulis, karena itu hanya ``INFO``.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from rapidfuzz import fuzz

from naskah_lint.analyzers._common import bibliography_key_map, paragraph_location
from naskah_lint.config import ProfileConfig
from naskah_lint.langdetect import AUTO, detect_language
from naskah_lint.models.schemas import (
    Citation,
    Document,
    Issue,
    IssueCategory,
    Paragraph,
    Severity,
    SourceLocation,
)
from naskah_lint.storage.refs_index import RefsIndex, StoredChunk
from naskah_lint.storage.refs_resolver import RefsResolver, Resolution
from naskah_lint.textutils import normalize_ws, search_tokens, sentence_spans

QUOTE_RULE_ID = "GROUND-003"
NUMBER_RULE_ID = "GROUND-004"
DEFAULT_MAX_ISSUES = 30
DEFAULT_MIN_QUOTE_WORDS = 5
DEFAULT_FUZZY_RATIO = 0.85

_MIN_FRAGMENT_TOKENS = 3
_MAX_QUOTE_CHARS = 800
_MAX_DOC_CACHE = 6
_LANG_SAMPLE_CHARS = 6000
_LANG_MIN_WORDS = 10
_SNIPPET_CHARS = 200
_QUOTE_CHARS_IN_EVIDENCE = 300
_FUZZY_CUTOFF = 60.0
_MAX_NOT_VERIFIABLE_KEYS = 8
_COUNTER_KEYS = (
    "sources_total",
    "sources_verifiable",
    "sources_unverifiable",
    "quote_checked",
    "quote_verified",
    "quote_flagged",
    "quote_skipped_short",
    "quote_skipped_other_language",
    "quote_skipped_unverifiable_source",
    "quote_skipped_partial_sources",
    "quotes_without_citation",
    "number_checked",
    "number_present_lexical",
    "number_flagged",
    "number_skipped_unverifiable_source",
    "number_skipped_partial_sources",
)

_CURLY_QUOTE = re.compile(rf"\u201c([^\u201c\u201d]{{1,{_MAX_QUOTE_CHARS}}})\u201d")
_STRAIGHT_QUOTE = re.compile(rf'"([^"\n]{{1,{_MAX_QUOTE_CHARS}}})"')
_ELLIPSIS = re.compile(r"\.{3}|\u2026|\[[^\]]*\]")
_CITE_PAREN = re.compile(r"\([^()]*\b(?:1[4-9]|20)\d{2}[a-z]?\b[^()]*\)")
_CITE_NUMERIC = re.compile(r"\[\d+(?:\s*[,\u2013-]\s*\d+)*\]")
_PAGE_REF = re.compile(
    r"\b(?:hlm|hal|halaman|pp?|pages?)\.?\s*\d+(?:\s*[\u2013-]\s*\d+)?", re.IGNORECASE
)
_LABELLED = re.compile(
    r"\b(?:bab|gambar|gbr|tabel|tab|table|figure|fig|pasal|ayat|section|bagian|persamaan|"
    r"eq|equation|rumus|lampiran|appendix|chapter|butir|poin|nomor|no)\b\.?\s*\(?\d+(?:[.,]\d+)*\)?",
    re.IGNORECASE,
)
_MONTHS = (
    "januari|februari|maret|april|mei|juni|juli|agustus|september|oktober|november|desember|"
    "january|february|march|may|june|july|august|october|december"
)
_DATE = re.compile(rf"\b\d{{1,2}}\s+(?:{_MONTHS})\b(?:\s+\d{{4}})?", re.IGNORECASE)
_ISO_DATE = re.compile(r"\b(?:1[5-9]|20)\d{2}-(?:0?[1-9]|1[0-2])-(?:0?[1-9]|[12]\d|3[01])\b")
_UNITS = (
    r"%|persen\b|percent\b|\u00b0c|kg|mg|ml|ton|km|cm|mm|ppm|mw|kw|gw|kwh|mwh|mpa|kpa|bar|kmol|"
    r"juta|miliar|triliun|ribu|million|billion|thousand|rupiah|usd"
)
_NUM_BODY = r"\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
_NUMBER = re.compile(
    rf"(?:(?<![\w\-\u2212%])(?P<sign>[-\u2212])(?=\d)|(?<![\w.,]))"
    rf"(?P<num>{_NUM_BODY})"
    rf"(?P<unit>\s?(?:{_UNITS}))?(?!\w)",
    re.IGNORECASE,
)
_YEAR = re.compile(r"(?:1[5-9]|20)\d{2}")
_GROUPED = re.compile(r"\d{1,3}(?:[.,]\d{3})+")
_GROUPED_DECIMAL = re.compile(r"(?P<int>\d{1,3}(?:[.,]\d{3})+)[.,](?P<frac>\d+)")
_SIMPLE_DECIMAL = re.compile(r"(?P<int>\d+)[.,](?P<frac>\d+)")


# ---- normalisasi -----------------------------------------------------------------------------


def squash(text: str) -> str:
    """Bentuk pembanding kutipan: token alfanumerik berurutan tanpa pemisah apa pun."""
    return "".join(search_tokens(text))


def _canon(value: float) -> str:
    return format(value, ".12g")


def numeric_variants(raw: str) -> frozenset[str]:
    """Nilai kanonik yang mungkin untuk token angka ``raw`` lintas format Indonesia/Inggris.

    ``12,5`` dan ``12.5`` menjadi ``{"12.5"}``; ``1.500`` dan ``1,500`` menjadi
    ``{"1500", "1.5"}`` (ribuan atau desimal; keduanya sah); ``1.234.567`` menjadi ``{"1234567"}``.
    Tanda minus ASCII ``-`` dan U+2212 ``−`` dinormalisasi ke ``-`` dan diterapkan pada seluruh
    varian magnitudo; tanda ``+`` diabaikan (nilai positif).
    """
    negative = False
    mag = raw
    if raw.startswith(("-", "\u2212")):
        negative = True
        mag = raw[1:]
    elif raw.startswith("+"):
        mag = raw[1:]

    variants: frozenset[str] = frozenset()
    mixed = _GROUPED_DECIMAL.fullmatch(mag)
    if mixed and mag[len(mixed.group("int"))] not in set(mixed.group("int")):
        whole = re.sub(r"[.,]", "", mixed.group("int"))
        variants = frozenset({_canon(float(f"{whole}.{mixed.group('frac')}"))})
    elif _GROUPED.fullmatch(mag):
        found = {_canon(float(re.sub(r"[.,]", "", mag)))}
        if len(re.findall(r"[.,]", mag)) == 1:
            found.add(_canon(float(mag.replace(",", "."))))
        variants = frozenset(found)
    elif simple := _SIMPLE_DECIMAL.fullmatch(mag):
        variants = frozenset({_canon(float(f"{simple.group('int')}.{simple.group('frac')}"))})
    elif mag.isdigit():
        variants = frozenset({_canon(float(mag))})

    if negative and variants:
        return frozenset(f"-{v}" if v != "0" else v for v in variants)
    return variants


def all_numbers(text: str) -> set[str]:
    """Semua nilai kanonik angka pada ``text`` (untuk sisi PDF sumber; tanpa penyaringan)."""
    found: set[str] = set()
    for match in _NUMBER.finditer(text):
        sign = match.group("sign") or ""
        found |= numeric_variants(f"{sign}{match.group('num')}")
    return found


@dataclass(frozen=True)
class ClaimNumber:
    """Angka kuantitatif pada kalimat naskah beserta nilai kanonik yang mungkin."""

    raw: str
    variants: frozenset[str]


def claim_numbers(sentence: str) -> list[ClaimNumber]:
    """Angka kuantitatif pada kalimat: tanpa tahun, label bab/gambar/tabel, sitasi, atau tanggal.

    Yang dihitung: angka bertanda negatif, angka dengan persen/satuan, desimal, ribuan, atau
    bilangan bulat >= 10.
    """
    cleaned = sentence
    for pattern in (_CITE_PAREN, _CITE_NUMERIC, _PAGE_REF, _LABELLED, _ISO_DATE, _DATE):
        cleaned = pattern.sub(" ", cleaned)
    result: list[ClaimNumber] = []
    seen: set[str] = set()
    for match in _NUMBER.finditer(cleaned):
        sign = match.group("sign") or ""
        num = match.group("num")
        raw = f"{sign}{num}"
        has_unit = bool(match.group("unit"))
        plain_int = not sign and num.isdigit()
        if plain_int and not has_unit and (_YEAR.fullmatch(num) or int(num) < 10):
            continue
        variants = numeric_variants(raw)
        norm_sign = "-" if sign else ""
        dedup_key = f"{norm_sign}{num}"
        if not variants or dedup_key in seen:
            continue
        seen.add(dedup_key)
        shown = (raw + (match.group("unit") or "")).strip()
        result.append(ClaimNumber(shown, variants))
    return result


def quote_fragments(quote: str) -> list[str]:
    """Pecah kutipan pada elipsis dan sisipan ``[...]``; kembalikan bagian yang cukup panjang."""
    parts = [normalize_ws(p) for p in _ELLIPSIS.split(quote)]
    return [p for p in parts if len(search_tokens(p)) >= _MIN_FRAGMENT_TOKENS]


# ---- model internal --------------------------------------------------------------------------


@dataclass
class _DocData:
    """Isi satu PDF sumber yang disiapkan untuk pencocokan (dimuat sekali per run)."""

    doc_id: int
    path: str
    squashed: str
    language: str
    chunk_numbers: dict[int, tuple[int | None, set[str]]]
    all_numbers: set[str]


@dataclass
class _Unit:
    """Satu kutipan atau kalimat bersitasi yang diperiksa."""

    paragraph: Paragraph
    keys: list[str]
    offset: int
    sentence: str
    text: str = ""


@dataclass
class _QuoteOutcome:
    status: Literal["verified", "flagged", "skipped"]
    issue: Issue | None = None
    skipped: str | None = None


@dataclass
class _NumberOutcome:
    status: Literal["present_lexical", "flagged", "skipped"]
    issue: Issue | None = None
    skipped: str | None = None


def _merge_chunks(chunks: Sequence[StoredChunk]) -> str:
    """Gabungkan potongan berurutan berdasarkan ``char_start`` tanpa menduplikasi zona overlap."""
    ordered = sorted(chunks, key=lambda c: (c.char_start, c.ord))
    parts: list[str] = []
    end = 0
    for chunk in ordered:
        if not parts:
            parts.append(chunk.text)
            end = chunk.char_start + len(chunk.text)
            continue
        if chunk.char_start >= end:
            if chunk.char_start > end:
                parts.append(" ")
            parts.append(chunk.text)
            end = chunk.char_start + len(chunk.text)
            continue
        overlap = end - chunk.char_start
        if overlap < len(chunk.text):
            parts.append(chunk.text[overlap:])
            end = chunk.char_start + len(chunk.text)
    return "".join(parts)


@dataclass
class _Stats:
    counters: Counter[str] = field(default_factory=Counter)


def _short(text: str, limit: int = 240) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _category(resolution: Resolution) -> str:
    """Kategori kemampuan verifikasi: ``ok`` atau alasan tidak bisa diverifikasi."""
    if resolution.status == "resolved":
        return "ok" if resolution.doc_status == "ok" else str(resolution.doc_status or "error")
    return resolution.status


def mask_quotes(text: str) -> tuple[str, list[tuple[int, int, str]]]:
    """Kembalikan teks bertopeng (isi kutipan jadi ``x``) dan daftar ``(awal, akhir, isi)``.

    Topeng menjaga panjang teks sehingga offset sitasi tetap berlaku, dan mencegah titik di dalam
    kutipan dipotong sebagai batas kalimat. Tanda baca penutup kalimat di akhir isi dipertahankan.
    """
    spans: list[tuple[int, int, str]] = []
    taken: list[tuple[int, int]] = []
    for pattern in (_CURLY_QUOTE, _STRAIGHT_QUOTE):
        for match in pattern.finditer(text):
            start, end = match.start(), match.end()
            if any(start < b and a < end for a, b in taken):
                continue
            taken.append((start, end))
            spans.append((start, end, match.group(1)))
    spans.sort()
    chars = list(text)
    for start, end, inner in spans:
        for position in range(start + 1, end - 1):
            if not chars[position].isspace():
                chars[position] = "x"
        if inner and inner[-1] in ".!?":
            chars[end - 2] = inner[-1]
    return "".join(chars), spans


class SourceGroundingAnalyzer:
    """Memverifikasi kutipan langsung dan angka terhadap PDF lokal yang sudah diindeks."""

    def __init__(self, index: RefsIndex, resolver: RefsResolver) -> None:
        self.index = index
        self.resolver = resolver
        self.last_notes: list[str] = []
        self.last_metrics: dict[str, Any] = {}
        self._docs: dict[int, _DocData] = {}
        self._resolutions: dict[str, Resolution] = {}
        self._entry_map: dict[str, tuple[int, ...]] = {}
        self._document: Document = Document(path=Path("."))
        self._min_words = DEFAULT_MIN_QUOTE_WORDS
        self._fuzzy = DEFAULT_FUZZY_RATIO

    # ---- API -------------------------------------------------------------------------------

    def analyze(self, document: Document, profile: ProfileConfig | None = None) -> list[Issue]:
        """Kembalikan temuan ``GROUND-003``/``GROUND-004``; isi ``last_notes``/``last_metrics``."""
        thresholds = profile.thresholds if profile is not None else {}
        max_issues = int(thresholds.get("source_grounding_max_issues", DEFAULT_MAX_ISSUES))
        self._min_words = int(
            thresholds.get("source_grounding_min_quote_words", DEFAULT_MIN_QUOTE_WORDS)
        )
        self._fuzzy = float(thresholds.get("source_grounding_fuzzy_ratio", DEFAULT_FUZZY_RATIO))
        self.last_notes = []
        self._document = document
        stats = _Stats()
        for name in _COUNTER_KEYS:
            stats.counters[name] += 0
        self._prepare_sources(document, stats)

        quote_issues: list[Issue] = []
        number_issues: list[Issue] = []
        quote_units, number_units = self._units(document, stats)
        for unit in quote_units:
            outcome = self._check_quote(unit, stats)
            self._tally_quote(stats, outcome)
            if outcome.issue is not None:
                quote_issues.append(outcome.issue)
        for unit in number_units:
            outcome_num = self._check_numbers(unit, stats)
            self._tally_number(stats, outcome_num)
            if outcome_num.issue is not None:
                number_issues.append(outcome_num.issue)

        issues = quote_issues + number_issues
        if len(issues) > max_issues:
            hidden = len(issues) - max_issues
            issues = issues[:max_issues]
            self.last_notes.append(
                f"source_grounding: {hidden} temuan lain tidak ditampilkan (batas {max_issues}; "
                "atur 'source_grounding_max_issues' di profil)."
            )
        self._add_skip_notes(stats)
        self.last_metrics = {f"source_grounding_{k}": v for k, v in sorted(stats.counters.items())}
        self._docs.clear()
        return issues

    # ---- sumber ----------------------------------------------------------------------------

    def _prepare_sources(self, document: Document, stats: _Stats) -> None:
        """Petakan semua kunci sitasi naskah dan catat yang tidak bisa diverifikasi."""
        self._resolutions.clear()
        self._entry_map = bibliography_key_map(document)
        keys = sorted({c.citation_key for c in document.in_text_citations if c.citation_key})
        unverifiable: dict[str, list[str]] = {}
        for key in keys:
            resolution = self._resolve(key)
            category = _category(resolution)
            stats.counters["sources_total"] += 1
            if category == "ok":
                stats.counters["sources_verifiable"] += 1
            else:
                stats.counters["sources_unverifiable"] += 1
                stats.counters[f"sources_{category}"] += 1
                unverifiable.setdefault(category, []).append(key)
        if not unverifiable:
            return
        labels = {
            "ambiguous": "ambiguous (lebih dari satu entri pustaka atau PDF cocok)",
            "unmatched": "unmatched (tidak ada PDF yang cocok)",
            "missing_file": "missing_file (berkas di index.yaml tidak ada)",
            "no_text": "no_text (PDF pindai, tanpa lapisan teks)",
            "error": "error (PDF gagal diekstrak)",
        }
        total = sum(len(v) for v in unverifiable.values())
        breakdown = "; ".join(
            f"{labels.get(cat, cat)}: {len(items)}" for cat, items in sorted(unverifiable.items())
        )
        sample = sorted(k for items in unverifiable.values() for k in items)
        shown = ", ".join(sample[:_MAX_NOT_VERIFIABLE_KEYS])
        if len(sample) > _MAX_NOT_VERIFIABLE_KEYS:
            shown += ", ..."
        self.last_notes.append(
            f"source_grounding: {total} dari {len(keys)} sumber yang disitasi tidak bisa "
            f"diverifikasi ke PDF lokal ({breakdown}). Ini BUKAN temuan salah: kutipan dan "
            f"angka yang mengutip sumber ini dilewati. Sumber: {shown}. Jalankan "
            "'naskah-lint refs-status --manuscript <naskah>' untuk melihat pemetaannya atau "
            "lengkapi refs/index.yaml."
        )

    def _resolve(self, key: str) -> Resolution:
        cached = self._resolutions.get(key)
        if cached is None:
            indices = self._entry_map.get(key, ())
            if len(indices) > 1:
                cached = Resolution(
                    status="ambiguous",
                    key=key,
                    detail=f"{len(indices)} entri daftar pustaka berbagi kunci '{key}'.",
                )
            elif len(indices) == 1:
                cached = self.resolver.resolve(self._document.bibliography_entries[indices[0]])
            else:
                cached = self.resolver.resolve_key(key)
            self._resolutions[key] = cached
        return cached

    def _doc_data(self, resolution: Resolution) -> _DocData | None:
        doc_id = resolution.doc_id
        if doc_id is None:
            return None
        cached = self._docs.get(doc_id)
        if cached is not None:
            return cached
        chunks = self.index.chunks_for_doc(doc_id)
        merged = _merge_chunks(chunks)
        numbers: dict[int, tuple[int | None, set[str]]] = {}
        union: set[str] = set()
        for chunk in chunks:
            found = all_numbers(chunk.text)
            numbers[chunk.ord] = (chunk.page_start, found)
            union |= found
        detected = detect_language(merged[:_LANG_SAMPLE_CHARS], min_words=_LANG_MIN_WORDS)
        data = _DocData(
            doc_id=doc_id,
            path=resolution.path or "",
            squashed=squash(merged),
            language=detected,
            chunk_numbers=numbers,
            all_numbers=union,
        )
        if len(self._docs) >= _MAX_DOC_CACHE:
            self._docs.pop(next(iter(self._docs)))
        self._docs[doc_id] = data
        return data

    def _targets(self, keys: list[str]) -> tuple[list[tuple[str, Resolution]], list[str]]:
        """Pisahkan kunci menjadi sumber terverifikasi (satu per dokumen) dan yang tidak."""
        verifiable: list[tuple[str, Resolution]] = []
        unverifiable: list[str] = []
        seen_docs: set[int] = set()
        for key in keys:
            resolution = self._resolve(key)
            if _category(resolution) != "ok" or resolution.doc_id is None:
                unverifiable.append(key)
            elif resolution.doc_id not in seen_docs:
                seen_docs.add(resolution.doc_id)
                verifiable.append((key, resolution))
        return verifiable, unverifiable

    # ---- unit ------------------------------------------------------------------------------

    def _units(self, document: Document, stats: _Stats) -> tuple[list[_Unit], list[_Unit]]:
        by_paragraph: dict[int, list[Citation]] = {}
        footnote_by_paragraph: dict[int, list[Citation]] = {}
        for citation in document.in_text_citations:
            location = citation.location
            if not citation.citation_key or location is None or location.paragraph_index is None:
                continue
            target = footnote_by_paragraph if citation.from_footnote else by_paragraph
            target.setdefault(location.paragraph_index, []).append(citation)
        bibliography = document.bibliography_paragraph_indices()
        quote_units: list[_Unit] = []
        number_units: list[_Unit] = []
        for paragraph in document.paragraphs:
            if paragraph.is_heading or paragraph.index in bibliography:
                continue
            own = by_paragraph.get(paragraph.index, [])
            footnotes = footnote_by_paragraph.get(paragraph.index, [])
            if paragraph.is_quote:
                unit = self._block_quote_unit(document, paragraph, own, footnotes, by_paragraph)
                if unit is not None:
                    quote_units.append(unit)
                continue
            if not own and not footnotes:
                continue
            masked, quotes = mask_quotes(paragraph.text)
            spans = sentence_spans(masked)
            for start, end, inner in quotes:
                unit = self._inline_quote_unit(paragraph, spans, start, end, inner, own, footnotes)
                if unit is None:
                    stats.counters["quotes_without_citation"] += 1
                else:
                    quote_units.append(unit)
            for span_start, span_end in spans:
                keys = self._keys_in(own, span_start, span_end)
                if not keys:
                    continue
                sentence = masked[span_start:span_end]
                if claim_numbers(sentence):
                    original = paragraph.text[span_start:span_end]
                    number_units.append(
                        _Unit(
                            paragraph,
                            keys,
                            span_start,
                            normalize_ws(original),
                            masked[span_start:span_end],
                        )
                    )
        return quote_units, number_units

    @staticmethod
    def _keys_in(citations: list[Citation], start: int, end: int) -> list[str]:
        keys: list[str] = []
        for citation in citations:
            offset = citation.location.char_offset if citation.location else None
            if offset is not None and start <= offset < end and citation.citation_key:
                keys.append(citation.citation_key)
        return list(dict.fromkeys(keys))

    def _inline_quote_unit(
        self,
        paragraph: Paragraph,
        spans: list[tuple[int, int]],
        start: int,
        end: int,
        inner: str,
        own: list[Citation],
        footnotes: list[Citation],
    ) -> _Unit | None:
        first = next((s for s in spans if s[0] <= start < s[1]), None)
        last = next((s for s in spans if s[0] < end <= s[1]), first)
        if first is None or last is None:
            return None
        keys = self._keys_in(own, first[0], last[1])
        if not keys:
            footnote_keys = list(dict.fromkeys(c.citation_key or "" for c in footnotes))
            keys = [k for k in footnote_keys if k] if len(footnote_keys) == 1 else []
        if not keys:
            return None
        sentence = normalize_ws(paragraph.text[first[0] : last[1]])
        return _Unit(paragraph, keys, start, sentence, inner)

    def _block_quote_unit(
        self,
        document: Document,
        paragraph: Paragraph,
        own: list[Citation],
        footnotes: list[Citation],
        by_paragraph: dict[int, list[Citation]],
    ) -> _Unit | None:
        keys = list(dict.fromkeys(c.citation_key or "" for c in own + footnotes))
        keys = [k for k in keys if k]
        if not keys and paragraph.index > 0:
            previous = document.paragraphs[paragraph.index - 1]
            if not previous.is_heading and not previous.is_quote:
                masked, _ = mask_quotes(previous.text)
                spans = sentence_spans(masked)
                if spans:
                    keys = self._keys_in(by_paragraph.get(previous.index, []), *spans[-1])
        if not keys:
            return None
        text = _CITE_PAREN.sub(" ", paragraph.text)
        text = normalize_ws(text).strip("\"'\u201c\u201d\u2018\u2019 ")
        return _Unit(paragraph, keys, 0, normalize_ws(paragraph.text), text)

    # ---- pemeriksaan -----------------------------------------------------------------------

    @staticmethod
    def _tally_quote(stats: _Stats, outcome: _QuoteOutcome) -> None:
        if outcome.status == "skipped" and outcome.skipped:
            stats.counters[f"quote_skipped_{outcome.skipped}"] += 1
            return
        stats.counters["quote_checked"] += 1
        if outcome.status == "verified":
            stats.counters["quote_verified"] += 1
        elif outcome.status == "flagged":
            stats.counters["quote_flagged"] += 1

    @staticmethod
    def _tally_number(stats: _Stats, outcome: _NumberOutcome) -> None:
        if outcome.status == "skipped" and outcome.skipped:
            stats.counters[f"number_skipped_{outcome.skipped}"] += 1
            return
        stats.counters["number_checked"] += 1
        if outcome.status == "present_lexical":
            stats.counters["number_present_lexical"] += 1
        elif outcome.status == "flagged":
            stats.counters["number_flagged"] += 1

    def _check_quote(self, unit: _Unit, stats: _Stats) -> _QuoteOutcome:
        fragments = quote_fragments(unit.text)
        if sum(len(search_tokens(f)) for f in fragments) < self._min_words:
            return _QuoteOutcome(status="skipped", skipped="short")
        verifiable, unverifiable = self._targets(unit.keys)
        if not verifiable:
            return _QuoteOutcome(status="skipped", skipped="unverifiable_source")
        quote_lang = detect_language(unit.text, min_words=4)
        best: tuple[float, str, _DocData] | None = None
        compared = 0
        for key, resolution in verifiable:
            data = self._doc_data(resolution)
            if data is None:
                continue
            if AUTO not in (quote_lang, data.language) and quote_lang != data.language:
                continue
            compared += 1
            ratio = self._quote_similarity(fragments, data)
            if ratio >= 1.0:
                return _QuoteOutcome(status="verified")
            if best is None or ratio > best[0]:
                best = (ratio, key, data)
        if best is None:
            return _QuoteOutcome(status="skipped", skipped="other_language")
        if unverifiable:
            return _QuoteOutcome(status="skipped", skipped="partial_sources")
        ratio, key, data = best
        return _QuoteOutcome(status="flagged", issue=self._quote_issue(unit, key, data, ratio))

    def _quote_similarity(self, fragments: list[str], data: _DocData) -> float:
        """1.0 bila semua bagian kutipan cocok berurutan tanpa tumpang-tindih di satu sumber."""
        cursor = 0
        worst = 1.0
        for fragment in fragments:
            needle = squash(fragment)
            if not needle:
                continue
            pos = data.squashed.find(needle, cursor)
            if pos != -1:
                cursor = pos + len(needle)
                continue
            remainder = data.squashed[cursor:]
            ratio = (
                fuzz.partial_ratio(needle, remainder, score_cutoff=_FUZZY_CUTOFF) / 100
                if remainder
                else 0.0
            )
            worst = min(worst, min(ratio, 0.99))
        return worst

    def _nearest(self, query: str, data: _DocData) -> dict[str, Any]:
        hits = self.index.search(query, limit=1, doc_ids=[data.doc_id])
        if not hits:
            return {}
        hit = hits[0]
        snippet = normalize_ws(hit.text)
        if len(snippet) > _SNIPPET_CHARS:
            snippet = snippet[:_SNIPPET_CHARS].rstrip() + "..."
        return {
            "nearest_page": hit.page_start,
            "nearest_page_end": hit.page_end,
            "nearest_snippet": snippet,
        }

    def _where(self, unit: _Unit) -> SourceLocation:
        base = paragraph_location(self._document, unit.paragraph)
        return base.model_copy(update={"char_offset": unit.offset})

    def _quote_issue(self, unit: _Unit, key: str, data: _DocData, ratio: float) -> Issue:
        quote = normalize_ws(unit.text)
        similar = ratio >= self._fuzzy
        if similar:
            message = (
                f"Kutipan langsung mirip tetapi tidak identik dengan teks PDF sumber '{key}' "
                f"(kemiripan {ratio:.0%}). Mungkin ada kata yang berubah, dihilangkan, atau "
                "ditambah tanpa tanda elipsis/kurung siku."
            )
        else:
            message = (
                f"Kutipan langsung tidak ditemukan di teks PDF sumber '{key}'. Bisa karena "
                "kutipan memang berbeda dari aslinya, kutipan terjemahan/parafrasa yang diberi "
                "tanda kutip, atau teks sumber tidak terbaca utuh dari PDF (tabel, kolom, "
                "ligatur); periksa manual."
            )
        evidence: dict[str, Any] = {
            "quote": quote[:_QUOTE_CHARS_IN_EVIDENCE],
            "citation_key": key,
            "source_file": data.path,
            "match": "approximate" if similar else "not_found",
            "similarity": round(ratio, 3),
            "cited_keys": unit.keys,
        }
        evidence.update(self._nearest(quote, data))
        page = evidence.get("nearest_page")
        where = f" (potongan terdekat: hlm. {page})" if page else ""
        return Issue(
            rule_id=QUOTE_RULE_ID,
            category=IssueCategory.SOURCE_GROUNDING,
            severity=Severity.WARNING,
            message=message,
            location=self._where(unit),
            excerpt=_short(unit.sentence),
            suggestion=(
                f"Bandingkan dengan {data.path}{where}. Salin kutipan persis (gunakan [...] untuk "
                "bagian yang dihilangkan) dan cantumkan halaman, atau hilangkan tanda kutip bila "
                "ini parafrasa."
            ),
            evidence=evidence,
        )

    def _check_numbers(self, unit: _Unit, stats: _Stats) -> _NumberOutcome:
        numbers = claim_numbers(unit.text)
        if not numbers:
            return _NumberOutcome(status="skipped", skipped="no_numbers")
        verifiable, unverifiable = self._targets(unit.keys)
        if not verifiable:
            return _NumberOutcome(status="skipped", skipped="unverifiable_source")
        datas = [d for _k, r in verifiable if (d := self._doc_data(r)) is not None]
        if not datas:
            return _NumberOutcome(status="skipped", skipped="unverifiable_source")
        missing = [n for n in numbers if not any(n.variants & d.all_numbers for d in datas)]
        if not missing:
            return _NumberOutcome(status="present_lexical")
        if unverifiable:
            return _NumberOutcome(status="skipped", skipped="partial_sources")
        return _NumberOutcome(
            status="flagged",
            issue=self._number_issue(unit, numbers, missing, verifiable, datas),
        )

    def _support_page(self, query: str, variants: frozenset[str], data: _DocData) -> int | None:
        """Halaman potongan terbaik (peringkat BM25 pada ``query``) yang memuat angka tersebut."""
        for hit in self.index.search(query, limit=25, doc_ids=[data.doc_id]):
            entry = data.chunk_numbers.get(hit.ord)
            if entry is not None and entry[1] & variants:
                return hit.page_start
        for _ord, (page, found) in sorted(data.chunk_numbers.items()):
            if found & variants:
                return page
        return None

    def _number_issue(
        self,
        unit: _Unit,
        numbers: list[ClaimNumber],
        missing: list[ClaimNumber],
        verifiable: list[tuple[str, Resolution]],
        datas: list[_DocData],
    ) -> Issue:
        shown = ", ".join(n.raw for n in missing)
        keys = [k for k, _r in verifiable]
        query = _NUMBER.sub(" ", unit.text)
        missing_raws = {n.raw for n in missing}
        found_pages: dict[str, int] = {}
        for number in numbers:
            if number.raw in missing_raws:
                continue
            for data in datas:
                if number.variants & data.all_numbers:
                    page = self._support_page(query, number.variants, data)
                    if page is not None:
                        found_pages[number.raw] = page
                    break
        evidence: dict[str, Any] = {
            "numbers_missing": [n.raw for n in missing],
            "numbers_checked": [n.raw for n in numbers],
            "citation_keys": keys,
            "source_files": [d.path for d in datas],
        }
        if found_pages:
            evidence["numbers_found_on_page"] = found_pages
        evidence.update(self._nearest(query, datas[0]))
        return Issue(
            rule_id=NUMBER_RULE_ID,
            category=IssueCategory.SOURCE_GROUNDING,
            severity=Severity.INFO,
            message=(
                f"Angka {shown} pada kalimat bersitasi ini tidak ditemukan di teks PDF sumber "
                f"({', '.join(keys)}). Angka bisa berada di tabel/gambar yang tidak terbaca, "
                "ditulis dengan format lain, atau merupakan hasil konversi/perhitungan penulis."
            ),
            location=self._where(unit),
            excerpt=_short(unit.sentence),
            suggestion=(
                "Cek angka ini pada sumbernya (termasuk tabel dan gambar). Bila hasil hitungan "
                "sendiri, tulis bahwa angka itu diolah penulis."
            ),
            evidence=evidence,
        )

    # ---- catatan ---------------------------------------------------------------------------

    def _add_skip_notes(self, stats: _Stats) -> None:
        counters = stats.counters
        partial = (
            counters["quote_skipped_partial_sources"] + counters["number_skipped_partial_sources"]
        )
        if partial:
            self.last_notes.append(
                f"source_grounding: {partial} kutipan/kalimat berangka dilewati karena sebagian "
                "sumber yang disitasi tidak bisa diverifikasi (kutipan atau angkanya bisa saja "
                "ada di sumber itu)."
            )
        if counters["quote_skipped_other_language"]:
            self.last_notes.append(
                f"source_grounding: {counters['quote_skipped_other_language']} kutipan dilewati "
                "karena bahasanya berbeda dari PDF sumber (terjemahan tidak bisa dicocokkan "
                "kata per kata)."
            )
        if counters["quote_skipped_short"]:
            self.last_notes.append(
                f"source_grounding: {counters['quote_skipped_short']} kutipan pendek "
                f"(< {self._min_words} kata) tidak diperiksa."
            )
