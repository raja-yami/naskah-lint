"""Ekstraksi dan triase klaim bersitasi untuk audit semantik (``claim_auditor``).

Fase 2a v0.4: blok bangun internal, belum terhubung ke CLI/pipeline; tidak ada vonis semantik.

Modul ini hanya memilih kalimat bersitasi yang layak diperiksa nanti, memakai heuristik leksikal
Indonesia + Inggris (angka, penanda kausal/universal/komparatif/hedging). Tidak ada I/O jaringan,
tidak ada LLM, dan tidak ada pencarian ke PDF; hanya status sumber dari ``RefsResolver``.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from naskah_lint.analyzers._common import (
    CitedSentence,
    bibliography_indices,
    cited_sentences,
    section_paths,
)
from naskah_lint.analyzers.source_grounding import claim_numbers, mask_quotes
from naskah_lint.config import ProfileConfig
from naskah_lint.models.schemas import Document
from naskah_lint.storage.refs_resolver import RefsResolver, Resolution

DEFAULT_MAX_CLAIMS = 40
DEFAULT_MIN_CONTENT_WORDS = 6
DEFAULT_MIN_QUOTE_WORDS = 5
QUOTE_DOMINANT_RATIO = 0.5

COUNTER_KEYS = (
    "extracted",
    "dropped_quote_dominant",
    "dropped_name_only",
    "dropped_definition",
    "source_unavailable",
    "not_selected_max_claims",
    "selected",
)

# ---- penanda leksikal (ID + EN) ---------------------------------------------------------------


def _words(*items: str) -> re.Pattern[str]:
    body = "|".join(r"\s+".join(re.escape(w) for w in item.split()) for item in items)
    return re.compile(rf"(?<!\w)(?:{body})(?!\w)", re.IGNORECASE | re.UNICODE)


CAUSAL_MARKERS = _words(
    "menyebabkan",
    "mengakibatkan",
    "berpengaruh",
    "meningkatkan",
    "menurunkan",
    "mengurangi",
    "disebabkan",
    "causes",
    "leads to",
    "results in",
    "reduces",
    "increases",
    "affects",
)
UNIVERSAL_MARKERS = _words(
    "semua", "selalu", "tidak pernah", "seluruh", "setiap", "all", "always", "never", "every"
)
COMPARATIVE_MARKERS = re.compile(
    r"(?<!\w)(?:lebih\b.*?\bdaripada|more\b.*?\bthan|paling|most|greater)(?!\w)",
    re.IGNORECASE | re.UNICODE,
)
HEDGE_MARKERS = _words("mungkin", "dapat", "diduga", "may", "might", "could", "possibly")
_DEFINITION = re.compile(
    r"(?<!\w)(?:adalah|merupakan|yaitu|ialah|is defined as|refers to|is an?)(?!\w)",
    re.IGNORECASE | re.UNICODE,
)

_CITE_PAREN = re.compile(r"\([^()]*\d{4}[^()]*\)")
_CITE_NUMERIC = re.compile(r"\[\d[\d,\s\-]*\]")
_TOKEN = re.compile(r"[^\W_]+(?:['\u2019\-][^\W_]+)*", re.UNICODE)
_FOLLOWED_BY_CITATION = re.compile(r"\s*(?:\(|et\s+al\b|dkk\b)", re.IGNORECASE | re.UNICODE)

_STOPWORDS = frozenset(
    {
        "yang",
        "dan",
        "di",
        "ke",
        "dari",
        "untuk",
        "pada",
        "dengan",
        "dalam",
        "ini",
        "itu",
        "atau",
        "juga",
        "oleh",
        "akan",
        "telah",
        "sudah",
        "adalah",
        "merupakan",
        "yaitu",
        "ialah",
        "sebagai",
        "bahwa",
        "karena",
        "menurut",
        "para",
        "serta",
        "antara",
        "tidak",
        "bukan",
        "ada",
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "are",
        "was",
        "were",
        "has",
        "have",
        "had",
        "its",
        "from",
        "into",
        "than",
        "then",
        "them",
        "they",
        "their",
        "there",
        "these",
        "those",
        "which",
        "what",
        "when",
        "where",
        "who",
        "whom",
        "how",
        "not",
        "but",
        "per",
        "via",
        "according",
    }
)


# ---- model ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceRef:
    """Status satu kunci sitasi: ``category`` "ok" bila bisa diverifikasi, selain itu alasannya."""

    doc_id: int | None
    category: str


@dataclass(frozen=True)
class ClaimCandidate:
    """Kalimat bersitasi yang lolos penyaringan, beserta skor prioritasnya."""

    paragraph_index: int
    char_start: int
    text: str
    keys: tuple[str, ...]
    doc_ids: tuple[int, ...]
    section: str
    score: int
    signals: tuple[str, ...]
    lang: str = "auto"


@dataclass
class TriageResult:
    """Hasil triase: klaim terpilih, klaim bersumber tak tersedia, penghitung, dan catatan."""

    selected: list[ClaimCandidate] = field(default_factory=list)
    source_unavailable: list[ClaimCandidate] = field(default_factory=list)
    counters: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


@dataclass
class _Extraction:
    candidates: list[ClaimCandidate] = field(default_factory=list)
    unavailable: list[ClaimCandidate] = field(default_factory=list)
    counters: Counter[str] = field(default_factory=Counter)


# ---- peta sumber ------------------------------------------------------------------------------


def _category(resolution: Resolution) -> str:
    if resolution.status == "resolved":
        return "ok" if resolution.doc_status == "ok" else str(resolution.doc_status or "error")
    return str(resolution.status)


def build_source_map(
    document: Document, resolver: RefsResolver, *, retain_unreadable_ids: bool = False
) -> dict[str, SourceRef]:
    """Petakan setiap kunci sitasi naskah ke ``SourceRef`` (status PDF lokal di ``./refs/``)."""
    entries = bibliography_indices(document)
    result: dict[str, SourceRef] = {}
    keys = sorted({c.citation_key for c in document.in_text_citations if c.citation_key})
    for key in keys:
        indices = entries.get(key, [])
        if len(indices) > 1:
            result[key] = SourceRef(None, "ambiguous")
            continue
        resolution = (
            resolver.resolve(document.bibliography_entries[indices[0]])
            if indices
            else resolver.resolve_key(key)
        )
        category = _category(resolution)
        if category == "ok" and resolution.doc_id is None:
            category = "error"
        doc_id = resolution.doc_id if category == "ok" or retain_unreadable_ids else None
        result[key] = SourceRef(doc_id=doc_id, category=category)
    return result


# ---- penyaringan dan skor ---------------------------------------------------------------------


def _close_big_quotes(text: str, min_quote_words: int) -> tuple[str, float]:
    """Kembalikan teks dengan kutipan panjang ditutup dan porsi karakter kutipan itu."""
    _masked, spans = mask_quotes(text)
    big = [(s, e) for s, e, inner in spans if len(inner.split()) >= min_quote_words]
    if not big:
        return text, 0.0
    covered = sum(e - s for s, e in big)
    pieces: list[str] = []
    cursor = 0
    for start, end in big:
        pieces.append(text[cursor:start])
        pieces.append(" ")
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces), covered / max(len(text), 1)


def _content_word_count(text: str) -> int:
    first = _TOKEN.search(text)
    drop_first = bool(first and _FOLLOWED_BY_CITATION.match(text, first.end()))
    cleaned = _CITE_NUMERIC.sub(" ", _CITE_PAREN.sub(" ", text))
    # Posisi token pertama kalimat setelah pembuangan sitasi (sitasi di awal kalimat jarang).
    tokens = _TOKEN.findall(cleaned)
    count = 0
    for position, token in enumerate(tokens):
        if position == 0:
            if drop_first:
                continue
        elif token[0].isupper():
            continue
        if len(token) < 3 or not any(ch.isalpha() for ch in token):
            continue
        if token.lower() in _STOPWORDS:
            continue
        count += 1
    return count


def _signals(text: str) -> tuple[tuple[str, ...], int]:
    names: list[str] = []
    score = 0
    if claim_numbers(text):
        names.append("number")
        score += 3
    if CAUSAL_MARKERS.search(text):
        names.append("causal")
        score += 3
    if UNIVERSAL_MARKERS.search(text):
        names.append("universal")
        score += 2
    if COMPARATIVE_MARKERS.search(text):
        names.append("comparative")
        score += 1
    if HEDGE_MARKERS.search(text):
        names.append("hedge")
        score -= 1
    return tuple(names), score


def _int_threshold(thresholds: Mapping[str, Any], name: str, default: int) -> int:
    try:
        return int(thresholds.get(name, default))
    except (TypeError, ValueError):
        return default


def _extract(
    document: Document,
    source_map: Mapping[str, SourceRef],
    thresholds: Mapping[str, Any],
) -> _Extraction:
    min_words = _int_threshold(
        thresholds, "claim_auditor_min_content_words", DEFAULT_MIN_CONTENT_WORDS
    )
    min_quote = _int_threshold(
        thresholds, "source_grounding_min_quote_words", DEFAULT_MIN_QUOTE_WORDS
    )
    paths = section_paths(document)
    doc_lang = document.language if document.language in {"id", "en"} else "auto"
    out = _Extraction()
    for name in COUNTER_KEYS:
        out.counters[name] += 0
    sentences: list[CitedSentence] = cited_sentences(document, footnote_fallback=True)
    for sentence in sentences:
        out.counters["extracted"] += 1
        evaluated, share = _close_big_quotes(sentence.text, min_quote)
        if share >= QUOTE_DOMINANT_RATIO:
            out.counters["dropped_quote_dominant"] += 1
            continue
        if _content_word_count(evaluated) < min_words:
            out.counters["dropped_name_only"] += 1
            continue
        signals, score = _signals(evaluated)
        stripped = _CITE_NUMERIC.sub(" ", _CITE_PAREN.sub(" ", evaluated))
        if (
            _DEFINITION.search(stripped)
            and "number" not in signals
            and "causal" not in signals
            and "universal" not in signals
        ):
            out.counters["dropped_definition"] += 1
            continue
        refs = [source_map.get(key, SourceRef(None, "unmatched")) for key in sentence.keys]
        doc_ids = tuple(
            sorted({r.doc_id for r in refs if r.category == "ok" and r.doc_id is not None})
        )
        chain = paths.get(sentence.paragraph.index, ())
        candidate = ClaimCandidate(
            paragraph_index=sentence.paragraph.index,
            char_start=sentence.start,
            text=sentence.text,
            keys=sentence.keys,
            doc_ids=doc_ids,
            section=chain[0] if chain else "",
            score=score,
            signals=signals,
            lang=doc_lang,
        )
        if any(r.category == "ok" for r in refs):
            out.candidates.append(candidate)
        else:
            out.counters["source_unavailable"] += 1
            out.unavailable.append(candidate)
    return out


def extract_claims(
    document: Document,
    source_map: Mapping[str, SourceRef],
    *,
    thresholds: Mapping[str, Any],
) -> list[ClaimCandidate]:
    """Kandidat klaim (belum dibatasi kuota) yang punya minimal satu sumber terverifikasi."""
    return _extract(document, source_map, thresholds).candidates


# ---- triase -----------------------------------------------------------------------------------


def _rank(candidate: ClaimCandidate) -> tuple[int, int, int]:
    return (-candidate.score, candidate.paragraph_index, candidate.char_start)


def _position(candidate: ClaimCandidate) -> tuple[int, int]:
    return (candidate.paragraph_index, candidate.char_start)


def triage(
    candidates: list[ClaimCandidate], *, max_claims: int
) -> tuple[list[ClaimCandidate], int]:
    """Pilih paling banyak ``max_claims`` klaim: jatah per bagian, lalu sisa menurut skor global.

    Mengembalikan (terpilih menurut urutan dokumen, jumlah klaim yang tidak terpilih).
    """
    limit = max(max_claims, 0)
    if limit == 0 or not candidates:
        return [], len(candidates)
    by_section: dict[str, list[ClaimCandidate]] = {}
    for candidate in candidates:
        by_section.setdefault(candidate.section, []).append(candidate)
    quota = math.ceil(limit / len(by_section))
    chosen: list[ClaimCandidate] = []
    for items in by_section.values():
        chosen.extend(sorted(items, key=_rank)[:quota])
    chosen.sort(key=_rank)
    chosen = chosen[:limit]
    if len(chosen) < limit:
        taken = {_position(c) for c in chosen}
        rest = sorted((c for c in candidates if _position(c) not in taken), key=_rank)
        chosen.extend(rest[: limit - len(chosen)])
    chosen.sort(key=_position)
    return chosen, len(candidates) - len(chosen)


def analyze_claims(
    document: Document,
    source_map: Mapping[str, SourceRef],
    profile: ProfileConfig | None = None,
    *,
    export_max_claims: int | None = None,
) -> TriageResult:
    """Ekstrak dan triase klaim bersitasi; tidak ada vonis semantik."""
    thresholds: Mapping[str, Any] = profile.thresholds if profile is not None else {}
    max_claims = _int_threshold(thresholds, "claim_auditor_max_claims", DEFAULT_MAX_CLAIMS)
    extraction = _extract(document, source_map, thresholds)
    if export_max_claims is not None:
        max_claims = export_max_claims
    if export_max_claims == 0:
        selected, truncated = sorted(extraction.candidates, key=_position), 0
    else:
        selected, truncated = triage(extraction.candidates, max_claims=max_claims)
    counters = {name: int(extraction.counters[name]) for name in COUNTER_KEYS}
    counters["not_selected_max_claims"] = truncated
    counters["selected"] = len(selected)
    notes: list[str] = []
    if truncated:
        notes.append(
            f"claim_triage: {truncated} klaim tidak diperiksa karena batas "
            f"max_claims={max_claims} (atur 'claim_auditor_max_claims' di profil)."
        )
    return TriageResult(
        selected=selected,
        source_unavailable=extraction.unavailable,
        counters=counters,
        notes=notes,
    )
