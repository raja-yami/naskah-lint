"""Kemiripan teks lokal naskah terhadap PDF di ``./refs/`` (``SIM-002``, v0.3, 100% lokal).

Aturan ``SIM-002`` menandai bagian naskah yang teksnya sangat dekat dengan salah satu PDF yang
sudah diindeks di ``refs.sqlite``, TERMASUK PDF yang tidak disitir (salah satu gunanya justru
menemukan teks yang terlalu dekat dengan berkas sumber atau lupa disitir). Severity paling tinggi
``WARNING``; temuan adalah petunjuk untuk ditinjau, bukan penilaian plagiarisme.

Dua tahap, hemat memori (tidak ada PDF yang dimuat utuh):

1. Naskah dipecah menjadi segmen (kelompok kalimat berurutan, sekitar 45 kata). Tiap segmen
   dikirim ke ``RefsIndex.search()`` (FTS5 atau BM25) untuk mengambil beberapa potongan kandidat
   dari seluruh dokumen berstatus ``ok``.
2. Tiap kandidat dinilai ulang pada jendela ``potongan sebelumnya + kandidat + potongan
   berikutnya`` (hanya tiga potongan dibaca dari SQLite) dengan skor yang tidak bergantung mesin
   pencari: ``skor = 0,5 * containment + 0,5 * fuzzy``. ``containment`` adalah porsi shingle
   (n-gram kata, bawaan 4) segmen yang juga ada di jendela; ``fuzzy`` adalah
   ``rapidfuzz.partial_ratio`` pada teks ternormalisasi (dihitung hanya bila containment >= 0,1).
   Salinan utuh bernilai ~1,0; satu kata diganti tiap ~8 kata ~0,7; parafrase yang sungguh
   berbeda < 0,4.

Yang tidak dibandingkan: judul, daftar pustaka, blok kutipan, paragraf/segmen pendek (di bawah
``similarity_min_words`` token), dan segmen yang sebagian besar angka/simbol (rumus, tabel).
Kutipan langsung bertanda kutip pada kalimat yang bersitasi dibuang dulu sebelum menghitung
kemiripan. Kutipan bertanda kutip TANPA sitasi tetap dibandingkan.

Severity: skor >= ``local_similarity_warning`` -> ``WARNING``; skor >= ``local_similarity_info``
-> ``INFO``. Bila PDF itu sudah disitir pada paragraf yang sama (``evidence.cited = true``),
``WARNING`` baru berlaku mulai ``local_similarity_cited_warning`` (hampir verbatim tanpa tanda
kutip); di bawahnya ``INFO``. Satu temuan per pasangan (paragraf, PDF), dengan segmen terbaik.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz

from naskah_lint.analyzers._common import paragraph_location, prose_paragraphs
from naskah_lint.analyzers.source_grounding import mask_quotes
from naskah_lint.config import ProfileConfig
from naskah_lint.models.schemas import (
    Citation,
    Document,
    Issue,
    IssueCategory,
    Paragraph,
    Severity,
)
from naskah_lint.storage.refs_index import ChunkHit, RefsIndex, StoredChunk
from naskah_lint.storage.refs_resolver import RefsResolver
from naskah_lint.textutils import normalize_ws, search_tokens, sentence_spans, split_sentences

RULE_ID = "SIM-002"
DEFAULT_INFO = 0.55
DEFAULT_WARNING = 0.72
DEFAULT_CITED_WARNING = 0.90
DEFAULT_MIN_WORDS = 25
DEFAULT_SEGMENT_WORDS = 45
DEFAULT_SHINGLE = 4
DEFAULT_CANDIDATES = 8
DEFAULT_MAX_ISSUES = 25

_MAX_SEGMENT_WORDS = 80
_MIN_ALPHA_RATIO = 0.6
_CONTAINMENT_WEIGHT = 0.5
_FUZZY_GATE = 0.1
_WINDOW_RADIUS = 1
_WINDOW_CACHE = 256
_SNIPPET_CHARS = 200
_EXCERPT_CHARS = 160
_CITE_PAREN = re.compile(r"\([^()]*\b(?:1[4-9]|20)\d{2}[a-z]?\b[^()]*\)")
_CITE_NUMERIC = re.compile(r"\[\d+(?:\s*[,\u2013-]\s*\d+)*\]")
_COUNTER_KEYS = (
    "paragraphs_checked",
    "segments_checked",
    "segments_skipped_short",
    "quotes_excluded",
    "flagged",
    "flagged_warning",
    "flagged_info",
    "flagged_cited",
)


# ---- penilaian (murni, tanpa indeks) ---------------------------------------------------------


def shingles(tokens: list[str], n: int) -> set[str]:
    """Himpunan n-gram kata (bergeser satu kata); kosong bila token kurang dari ``n``."""
    if n < 1 or len(tokens) < n:
        return set()
    return {" ".join(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def segment_text(text: str, min_words: int, target_words: int) -> list[str]:
    """Pecah ``text`` menjadi segmen berisi kalimat berurutan (sekitar ``target_words`` token).

    Sisa di ujung yang pendek digabung ke segmen sebelumnya; segmen yang lebih panjang dari batas
    atas dipotong per blok kata. Segmen yang tetap pendek dikembalikan apa adanya (pemanggil
    memutuskan melewatinya).
    """
    groups: list[str] = []
    current: list[str] = []
    words = 0
    for sentence in split_sentences(text):
        current.append(sentence)
        words += len(search_tokens(sentence))
        if words >= target_words:
            groups.append(" ".join(current))
            current, words = [], 0
    if current:
        tail = " ".join(current)
        if groups and words < min_words:
            groups[-1] = f"{groups[-1]} {tail}"
        else:
            groups.append(tail)
    result: list[str] = []
    for group in groups:
        pieces = group.split()
        if len(search_tokens(group)) <= _MAX_SEGMENT_WORDS:
            result.append(group)
            continue
        for start in range(0, len(pieces), _MAX_SEGMENT_WORDS):
            result.append(" ".join(pieces[start : start + _MAX_SEGMENT_WORDS]))
    return result


@dataclass
class _Window:
    """Teks beberapa potongan berurutan yang sudah disiapkan untuk penilaian."""

    chunks: list[StoredChunk]
    norm: str
    shingles: set[str]
    parts: list[tuple[int | None, int | None, set[str]]] = field(default_factory=list)

    @property
    def text(self) -> str:
        """Teks asli jendela (digabung saat dibutuhkan saja, untuk cuplikan)."""
        return merge_chunk_texts(self.chunks)


def merge_chunk_texts(chunks: list[StoredChunk]) -> str:
    """Gabungkan potongan berurutan; bagian yang tumpang-tindih (overlap) hanya ditulis sekali."""
    parts: list[str] = []
    end = 0
    for chunk in chunks:
        if not parts:
            parts.append(chunk.text)
        elif chunk.char_start >= end:
            parts.append(" " + chunk.text)
        else:
            parts.append(chunk.text[max(0, end - chunk.char_start) :])
        end = max(end, chunk.char_end)
    return "".join(parts)


def similarity_score(
    segment_tokens: list[str], window_norm: str, window_shingles: set[str], n: int
) -> tuple[float, float, float]:
    """Kembalikan ``(skor, containment, fuzzy)``; skor tidak bergantung pada mesin pencari."""
    wanted = shingles(segment_tokens, n)
    if not wanted:
        return 0.0, 0.0, 0.0
    containment = len(wanted & window_shingles) / len(wanted)
    fuzzy = 0.0
    if containment >= _FUZZY_GATE:
        fuzzy = fuzz.partial_ratio(" ".join(segment_tokens), window_norm) / 100
    score = _CONTAINMENT_WEIGHT * containment + (1 - _CONTAINMENT_WEIGHT) * fuzzy
    return score, containment, fuzzy


@dataclass
class _Match:
    doc_id: int
    path: str
    score: float
    containment: float
    fuzzy: float
    page_start: int | None
    page_end: int | None
    snippet: str
    segment: str
    segments_matched: int = 1


class LocalSimilarityAnalyzer:
    """Mencari bagian naskah yang sangat mirip dengan PDF lokal yang sudah diindeks (SIM-002)."""

    def __init__(self, index: RefsIndex, resolver: RefsResolver) -> None:
        self.index = index
        self.resolver = resolver
        self.last_notes: list[str] = []
        self.last_metrics: dict[str, Any] = {}
        self._windows: dict[tuple[int, int], _Window] = {}
        self._entries: dict[str, Citation] = {}
        self._resolved: dict[str, int | None] = {}
        self._shingle = DEFAULT_SHINGLE
        self._candidates = DEFAULT_CANDIDATES

    # ---- API -------------------------------------------------------------------------------

    def analyze(self, document: Document, profile: ProfileConfig | None = None) -> list[Issue]:
        """Kembalikan temuan ``SIM-002``; isi ``last_notes`` dan ``last_metrics``."""
        th = profile.thresholds if profile is not None else {}
        info = float(th.get("local_similarity_info", DEFAULT_INFO))
        warning = float(th.get("local_similarity_warning", DEFAULT_WARNING))
        cited_warning = max(
            warning, float(th.get("local_similarity_cited_warning", DEFAULT_CITED_WARNING))
        )
        min_words = int(th.get("similarity_min_words", DEFAULT_MIN_WORDS))
        target = int(th.get("similarity_segment_words", DEFAULT_SEGMENT_WORDS))
        max_issues = int(th.get("similarity_max_issues", DEFAULT_MAX_ISSUES))
        self._shingle = max(2, int(th.get("similarity_shingle", DEFAULT_SHINGLE)))
        self._candidates = max(1, int(th.get("similarity_candidates", DEFAULT_CANDIDATES)))
        self.last_notes = []
        stats: Counter[str] = Counter({name: 0 for name in _COUNTER_KEYS})

        ok_ids = [d.doc_id for d in self.index.list_docs() if d.status == "ok" and d.chunk_count]
        stats["sources_compared"] = len(ok_ids)
        if not ok_ids:
            self.last_notes.append(
                "similarity: tidak ada PDF berstatus 'ok' (ada teks) di indeks; kemiripan "
                "terhadap ./refs/ dilewati."
            )
            self._finish(stats)
            return []

        for entry in document.bibliography_entries:
            for key in (entry.citation_key, *entry.alias_keys):
                if key:
                    self._entries.setdefault(key, entry)
        own_by_par, notes_by_par = self._citations_by_paragraph(document)

        findings: list[tuple[Severity, float, Issue]] = []
        for paragraph in prose_paragraphs(document):
            own = own_by_par.get(paragraph.index, [])
            footnotes = notes_by_par.get(paragraph.index, [])
            text, removed = self._without_cited_quotes(paragraph, own, footnotes)
            stats["quotes_excluded"] += removed
            text = normalize_ws(_CITE_NUMERIC.sub(" ", _CITE_PAREN.sub(" ", text)))
            matches = self._paragraph_matches(text, ok_ids, min_words, target, stats)
            if not matches:
                continue
            cited_ids = {
                doc_id
                for key in dict.fromkeys(c.citation_key or "" for c in own + footnotes)
                if key and (doc_id := self._doc_for_key(key)) is not None
            }
            keys = [k for k in dict.fromkeys(c.citation_key or "" for c in own + footnotes) if k]
            for match in matches:
                cited = match.doc_id in cited_ids
                severity = self._severity(match.score, cited, info, warning, cited_warning)
                if severity is None:
                    continue
                issue = self._issue(document, paragraph, match, severity, cited, keys)
                findings.append((severity, match.score, issue))
                stats["flagged"] += 1
                stats["flagged_warning" if severity is Severity.WARNING else "flagged_info"] += 1
                stats["flagged_cited"] += int(cited)

        findings.sort(key=lambda item: (-item[0].rank, -item[1]))
        if len(findings) > max_issues:
            self.last_notes.append(
                f"similarity: {len(findings) - max_issues} temuan SIM-002 lain tidak ditampilkan "
                f"(batas {max_issues}; atur 'similarity_max_issues' di profil)."
            )
            findings = findings[:max_issues]
        self._finish(stats)
        self._windows.clear()
        return [issue for _s, _score, issue in findings]

    # ---- persiapan -------------------------------------------------------------------------

    def _finish(self, stats: Counter[str]) -> None:
        self.last_metrics = {f"similarity_{k}": v for k, v in sorted(stats.items())}

    @staticmethod
    def _citations_by_paragraph(
        document: Document,
    ) -> tuple[dict[int, list[Citation]], dict[int, list[Citation]]]:
        own: dict[int, list[Citation]] = {}
        notes: dict[int, list[Citation]] = {}
        for citation in document.in_text_citations:
            location = citation.location
            if not citation.citation_key or location is None or location.paragraph_index is None:
                continue
            target = notes if citation.from_footnote else own
            target.setdefault(location.paragraph_index, []).append(citation)
        return own, notes

    def _doc_for_key(self, key: str) -> int | None:
        if key not in self._resolved:
            entry = self._entries.get(key)
            resolution = self.resolver.resolve(entry) if entry else self.resolver.resolve_key(key)
            self._resolved[key] = resolution.doc_id if resolution.resolved else None
        return self._resolved[key]

    @staticmethod
    def _without_cited_quotes(
        paragraph: Paragraph, own: list[Citation], footnotes: list[Citation]
    ) -> tuple[str, int]:
        """Hapus kutipan langsung bertanda kutip yang kalimatnya bersitasi; hitung yang dihapus."""
        masked, quotes = mask_quotes(paragraph.text)
        if not quotes:
            return paragraph.text, 0
        spans = sentence_spans(masked)
        offsets = [c.location.char_offset for c in own if c.location is not None]
        chars = list(paragraph.text)
        removed = 0
        for start, end, _inner in quotes:
            first = next((s for s in spans if s[0] <= start < s[1]), None)
            last = next((s for s in spans if s[0] < end <= s[1]), first)
            cited = bool(footnotes)
            if not cited and first is not None and last is not None:
                cited = any(o is not None and first[0] <= o < last[1] for o in offsets)
            if cited:
                removed += 1
                for position in range(start, end):
                    chars[position] = " "
        return "".join(chars), removed

    # ---- pencocokan ------------------------------------------------------------------------

    def _paragraph_matches(
        self,
        text: str,
        ok_ids: list[int],
        min_words: int,
        target: int,
        stats: Counter[str],
    ) -> list[_Match]:
        best: dict[int, _Match] = {}
        counts: Counter[int] = Counter()
        compared = False
        for segment in segment_text(text, min_words, target):
            tokens = search_tokens(segment)
            alpha = sum(1 for t in tokens if t.isalpha())
            too_few = len(tokens) < min_words or alpha < min_words
            if too_few or alpha / len(tokens) < _MIN_ALPHA_RATIO:
                stats["segments_skipped_short"] += 1
                continue
            stats["segments_checked"] += 1
            compared = True
            for match in self._segment_matches(segment, tokens, ok_ids):
                counts[match.doc_id] += 1
                current = best.get(match.doc_id)
                if current is None or match.score > current.score:
                    best[match.doc_id] = match
        if compared:
            stats["paragraphs_checked"] += 1
        for doc_id, match in best.items():
            match.segments_matched = counts[doc_id]
        return sorted(best.values(), key=lambda m: -m.score)

    def _segment_matches(self, segment: str, tokens: list[str], ok_ids: list[int]) -> list[_Match]:
        """Tahap 1 (kandidat dari indeks) lalu tahap 2 (skor ulang); satu hasil terbaik per PDF."""
        hits = self.index.search(segment, limit=self._candidates, doc_ids=ok_ids)
        best: dict[int, _Match] = {}
        for hit in hits:
            window = self._window(hit)
            score, containment, fuzzy = similarity_score(
                tokens, window.norm, window.shingles, self._shingle
            )
            current = best.get(hit.doc_id)
            if current is not None and current.score >= score:
                continue
            pages = self._pages(tokens, window, hit)
            best[hit.doc_id] = _Match(
                doc_id=hit.doc_id,
                path=hit.path,
                score=score,
                containment=containment,
                fuzzy=fuzzy,
                page_start=pages[0],
                page_end=pages[1],
                snippet=self._snippet(tokens, window),
                segment=segment,
            )
        return list(best.values())

    def _window(self, hit: ChunkHit) -> _Window:
        key = (hit.doc_id, hit.ord)
        cached = self._windows.get(key)
        if cached is not None:
            return cached
        chunks = self.index.chunk_window(hit.doc_id, hit.ord, _WINDOW_RADIUS)
        # ``text_norm`` sudah ternormalisasi saat ingest; tumpang-tindih antar potongan (~100
        # karakter) ikut terhitung dua kali, tidak berpengaruh pada himpunan shingle.
        parts = [(c.page_start, c.page_end, c.text_norm.split()) for c in chunks]
        tokens = [token for _a, _b, words in parts for token in words]
        window = _Window(
            chunks=chunks,
            norm=" ".join(tokens),
            shingles=shingles(tokens, self._shingle),
            parts=[(a, b, shingles(words, self._shingle)) for a, b, words in parts],
        )
        if len(self._windows) >= _WINDOW_CACHE:
            self._windows.pop(next(iter(self._windows)))
        self._windows[key] = window
        return window

    def _pages(
        self, tokens: list[str], window: _Window, hit: ChunkHit
    ) -> tuple[int | None, int | None]:
        wanted = shingles(tokens, self._shingle)
        used = [(a, b) for a, b, grams in window.parts if grams & wanted]
        starts = [a for a, _b in used if a is not None]
        ends = [b for _a, b in used if b is not None]
        if not starts or not ends:
            return hit.page_start, hit.page_end
        return min(starts), max(ends)

    @staticmethod
    def _snippet(tokens: list[str], window: _Window) -> str:
        """Kalimat pada jendela yang paling banyak berbagi kata dengan segmen (dipotong pendek)."""
        wanted = set(tokens)
        best_sentence = ""
        best_overlap = -1
        for sentence in split_sentences(window.text):
            words = set(search_tokens(sentence))
            overlap = len(words & wanted)
            if overlap > best_overlap:
                best_sentence, best_overlap = sentence, overlap
        snippet = normalize_ws(best_sentence)
        if len(snippet) > _SNIPPET_CHARS:
            snippet = snippet[:_SNIPPET_CHARS].rstrip() + "..."
        return snippet

    # ---- pelaporan -------------------------------------------------------------------------

    @staticmethod
    def _severity(
        score: float, cited: bool, info: float, warning: float, cited_warning: float
    ) -> Severity | None:
        if score >= (cited_warning if cited else warning):
            return Severity.WARNING
        if score >= info:
            return Severity.INFO
        return None

    @staticmethod
    def _issue(
        document: Document,
        paragraph: Paragraph,
        match: _Match,
        severity: Severity,
        cited: bool,
        keys: list[str],
    ) -> Issue:
        pages = ""
        if match.page_start is not None:
            end = match.page_end if match.page_end not in (None, match.page_start) else None
            pages = f" (hlm. {match.page_start}" + (f"-{end}" if end else "") + ")"
        if cited:
            note = (
                "Sumber ini sudah disitir pada paragraf yang sama, tetapi redaksinya sangat dekat "
                "dengan teks aslinya. Pertimbangkan memakai tanda kutip atau menulis ulang."
            )
        else:
            note = (
                "Sumber ini tidak disitir pada paragraf ini. Periksa apakah bagian ini perlu "
                "disitir, diberi tanda kutip, atau ditulis ulang. Ini petunjuk untuk ditinjau, "
                "bukan penilaian plagiarisme; istilah baku, definisi umum, atau teks yang memang "
                "Anda tulis untuk sumber itu juga bisa menghasilkan skor tinggi."
            )
        return Issue(
            rule_id=RULE_ID,
            category=IssueCategory.SIMILARITY,
            severity=severity,
            message=(
                f"Kemiripan teks tinggi dengan berkas referensi lokal '{match.path}'{pages}: "
                f"skor {match.score:.0%}. {note}"
            ),
            location=paragraph_location(document, paragraph),
            excerpt=match.segment[:_EXCERPT_CHARS].rstrip(),
            suggestion=(
                f"Bandingkan dengan {match.path}{pages}. Bila memang mengambil kata-kata sumber, "
                "gunakan tanda kutip dan sitasi dengan halaman; bila parafrasa, ubah susunan "
                "kalimat dan pilihan katanya lebih jauh serta cantumkan sitasi."
            ),
            evidence={
                "source_file": match.path,
                "page_start": match.page_start,
                "page_end": match.page_end,
                "similarity": round(match.score, 3),
                "containment": round(match.containment, 3),
                "fuzzy": round(match.fuzzy, 3),
                "cited": cited,
                "cited_keys": keys,
                "segments_matched": match.segments_matched,
                "source_snippet": match.snippet,
            },
        )
