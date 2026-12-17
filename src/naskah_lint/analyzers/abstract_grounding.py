"""GROUND-002: kalimat bersitasi vs judul/abstrak/topics sumbernya (v0.2b, semua INFO).

Unit pemeriksaan: kalimat yang memuat sitasi in-text yang kuncinya cocok dengan entri pustaka
ber-abstrak (abstrak dari ``AbstractFetcher``/cache lokal). Sitasi yang berasal dari isi
catatan kaki tidak punya posisi kalimat, sehingga dilewati.

Language guardrail:

- Bahasa kalimat == bahasa abstrak: relevansi dari kemiripan leksikal TF-IDF (scikit-learn)
  terhadap judul + abstrak + topics. Skor di bawah ambang -> temuan INFO.
- Bahasa berbeda atau tidak yakin: hanya penanda netral bahasa (angka, akronim/rumus kimia,
  nama diri). Tanpa penanda -> TIDAK ADA temuan. Beda bahasa saja tidak pernah memicu temuan.

Kontradiksi angka hanya dengan syarat ketat (bahasa sama, satuan sama, istilah acuan sama dalam
jendela kalimat, nilai berbeda) dan tetap INFO dengan ``evidence.numeric_conflict = true``.
Teks abstrak tidak pernah dimasukkan ke ``Issue`` (pesan, kutipan, maupun evidence).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from naskah_lint.analyzers._common import paragraph_location, prose_paragraphs
from naskah_lint.config import ProfileConfig
from naskah_lint.langdetect import AUTO, detect_language
from naskah_lint.models.schemas import Citation, Document, Issue, IssueCategory, Severity
from naskah_lint.storage.cache import WorkAbstract
from naskah_lint.textutils import ascii_fold, normalize_ws, split_sentences

RULE_ID = "GROUND-002"
DEFAULT_MIN_SCORE = 0.02
DEFAULT_MAX_ISSUES = 15
_MIN_SENTENCE_WORDS = 6
_MAX_TERMS = 8
# Temuan "kurang terkait" hanya bila istilah konten yang sama paling banyak sebanyak ini.
DEFAULT_MAX_SHARED_TERMS = 1
_WINDOW = 6
_MIN_SHARED_TERMS = 2
_SENTENCE_LANG_MIN_WORDS = 4

_STOPWORDS_TEXT = """
    yang dan di ke dari untuk dengan pada adalah ini itu tidak dalam atau akan juga oleh sebagai
    karena dapat bahwa serta telah para antara lebih sudah saat sehingga terhadap tersebut
    merupakan dilakukan menjadi masih bagi hanya setiap secara namun maka bila jika ada sangat
    dkk et al the and of to in is that for with as on by are was this be from or which were have
    has not it at these their been can its than also such between into we our using used based
    study studies result results show shows shown paper research penelitian hasil menunjukkan
    while however where other others previous recent recently approximately reported report
    there they them those what when also more most many much some well within without
    namun selain beberapa banyak lain sebelumnya berbagai tersebut yaitu yakni
    """
_STOPWORDS = frozenset(_STOPWORDS_TEXT.split())
_TOKEN = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*")
_NUMBER_UNIT = re.compile(
    r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s?"
    r"(%|persen|percent|°c|mw|kw|gw|kwh|mwh|mpa|kpa|bar|kg|ton|mt|mg|ml|ppm|km|cm|mm|kmol)(?!\w)",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?(?![\w])")
_ACRONYM = re.compile(r"\b(?:[A-Z]{2,}[0-9]*|[A-Z][a-z]?\d[A-Za-z0-9]*)\b")
_PROPER = re.compile(r"(?<![.!?]\s)(?<!^)\b([A-ZÀ-Þ][a-zà-ÿ]{2,}(?:\s+[A-ZÀ-Þ][a-zà-ÿ]{2,})*)")
_PAREN_CITE = re.compile(r"\([^()]*(?:19|20)\d{2}[a-z]?[^()]*\)")
_UNIT_ALIASES = {"persen": "%", "percent": "%"}


@dataclass
class _Unit:
    paragraph_index: int
    sentence: str
    citation: Citation
    entry_key: str
    sources_in_sentence: int = 1
    cited_names: frozenset[str] = frozenset()


@dataclass
class _Candidate:
    unit: _Unit
    record: WorkAbstract
    evidence: dict[str, Any] = field(default_factory=dict)
    message: str = ""


def _source_text(record: WorkAbstract) -> str:
    parts = (record.title or "", record.abstract or "", " ".join(record.topics))
    return " ".join(p for p in parts if p)


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(ascii_fold(text).lower()) if t not in _STOPWORDS]


def _content_terms(text: str) -> set[str]:
    return {t for t in _tokens(text) if len(t) >= 4 and not t.isdigit()}


def _strip_citations(sentence: str) -> str:
    return normalize_ws(_PAREN_CITE.sub(" ", sentence))


def _number_value(raw: str) -> float | None:
    try:
        return float(raw.replace(",", "."))
    except ValueError:
        return None


def _is_year(raw: str) -> bool:
    return bool(re.fullmatch(r"(?:19|20)\d{2}", raw))


def excluded_name_words(names: set[str] | frozenset[str]) -> set[str]:
    """Kata-kata nama penulis (huruf kecil, tanpa aksen, tanpa tanda baca) untuk disaring."""
    words: set[str] = set()
    for name in names:
        for word in re.split(r"[\s,.&;]+", ascii_fold(name).lower()):
            if len(word) >= 2 and word not in {"dan", "and", "et", "al", "dkk"}:
                words.add(word)
    return words


def neutral_markers(text: str, exclude: set[str] | None = None) -> set[str]:
    """Penanda netral bahasa: angka (bukan tahun), akronim/rumus kimia, dan nama diri.

    ``exclude`` berisi nama penulis sitasi pada kalimat (nama sendiri bukan sinyal topik). Setiap
    kata nama dibandingkan tanpa aksen dan tanpa beda huruf besar/kecil, sehingga "Agénor",
    "Oktori & Ayunku", dan "Dewan Energi Nasional" ikut tersaring walau tertangkap sebagai
    satu frasa nama diri.
    """
    excluded = excluded_name_words(exclude or set())
    markers: set[str] = set()
    for raw in _NUMBER.findall(text):
        if not _is_year(raw):
            value = _number_value(raw)
            if value is not None:
                markers.add(f"num:{value:g}")
    for acronym in _ACRONYM.findall(text):
        markers.add(f"acr:{acronym.lower()}")
    for match in _PROPER.finditer(text):
        words = [
            ascii_fold(w).lower()
            for w in match.group(1).split()
            if ascii_fold(w).lower() not in excluded
        ]
        name = " ".join(words)
        if name and name not in _STOPWORDS:
            markers.add(f"name:{name}")
    return markers


def _numbers_with_context(text: str) -> list[tuple[float, str, set[str]]]:
    """(nilai, satuan, istilah acuan dalam jendela) untuk setiap angka bersatuan."""
    found: list[tuple[float, str, set[str]]] = []
    for sentence in split_sentences(text) or [text]:
        for match in _NUMBER_UNIT.finditer(sentence):
            value = _number_value(match.group(1))
            if value is None:
                continue
            unit = match.group(2).lower()
            unit = _UNIT_ALIASES.get(unit, unit)
            before = _tokens(sentence[: match.start()])[-_WINDOW:]
            after = _tokens(sentence[match.end() :])[:_WINDOW]
            terms = {t for t in before + after if len(t) >= 4 and not t.isdigit()}
            found.append((value, unit, terms))
    return found


def numeric_conflict(sentence: str, source: str) -> dict[str, Any] | None:
    """Kontradiksi angka ketat: satuan sama, istilah acuan sama, nilai berbeda."""
    ours = _numbers_with_context(sentence)
    if not ours:
        return None
    theirs = _numbers_with_context(source)
    for value, unit, terms in ours:
        same = [(v, t) for v, u, t in theirs if u == unit and len(terms & t) >= _MIN_SHARED_TERMS]
        if not same or any(abs(v - value) < 1e-9 for v, _t in same):
            continue  # tidak ada pembanding, atau nilai yang sama juga ada
        other, other_terms = same[0]
        return {
            "sentence_value": value,
            "source_value": other,
            "unit": unit,
            "shared_terms": sorted(terms & other_terms)[:3],
        }
    return None


def _language(text: str, fallback: str) -> str:
    """Bahasa unit pendek (kalimat/paragraf); jatuh ke ``fallback`` bila ragu."""
    detected = detect_language(text, min_words=_SENTENCE_LANG_MIN_WORDS)
    return detected if detected != AUTO else fallback


class AbstractGroundingAnalyzer:
    """Membandingkan kalimat bersitasi dengan abstrak sumber; semua temuan INFO (v0.2b)."""

    def __init__(self) -> None:
        self.last_notes: list[str] = []
        self.last_metrics: dict[str, Any] = {}

    def analyze(
        self,
        document: Document,
        profile: ProfileConfig,
        abstracts: dict[str, WorkAbstract],
    ) -> list[Issue]:
        """Kembalikan temuan GROUND-002 (paling banyak ``abstract_grounding_max_issues``)."""
        self.last_notes = []
        self.last_metrics = {}
        thresholds = profile.thresholds
        min_score = float(thresholds.get("abstract_grounding_min_score", DEFAULT_MIN_SCORE))
        max_shared = int(
            thresholds.get("abstract_grounding_max_shared_terms", DEFAULT_MAX_SHARED_TERMS)
        )
        max_issues = int(thresholds.get("abstract_grounding_max_issues", DEFAULT_MAX_ISSUES))
        usable = {k: r for k, r in abstracts.items() if r.abstract}
        units = self._units(document, usable)
        if not units:
            self.last_metrics = {"abstract_grounding_units": 0}
            return []

        same_lang: list[tuple[_Unit, WorkAbstract]] = []
        candidates: list[_Candidate] = []
        doc_lang = document.language if document.language in {"id", "en"} else AUTO
        cross = 0
        for unit in units:
            record = usable[unit.entry_key]
            paragraph = document.paragraphs[unit.paragraph_index]
            sentence_lang = _language(unit.sentence, _language(paragraph.text, doc_lang))
            source_lang = (record.language or "").lower()[:2] or _language(
                _source_text(record), AUTO
            )
            if sentence_lang != AUTO and sentence_lang == source_lang:
                same_lang.append((unit, record))
            else:
                cross += 1
                candidate = self._cross_language(unit, record, sentence_lang, source_lang)
                if candidate is not None:
                    candidates.append(candidate)

        scores = self._lexical_scores(same_lang)
        for (unit, record), score in zip(same_lang, scores, strict=True):
            candidate = self._same_language(unit, record, score, min_score, max_shared)
            if candidate is not None:
                candidates.append(candidate)

        self.last_metrics = {
            "abstract_grounding_units": len(units),
            "abstract_grounding_same_language": len(same_lang),
            "abstract_grounding_cross_language": cross,
            "abstract_grounding_scores": [round(s, 3) for s in scores],
        }
        ordered = sorted(
            candidates,
            key=lambda c: (
                0 if c.evidence.get("numeric_conflict") else 1,
                c.evidence.get("score", 1.0),
                c.unit.paragraph_index,
            ),
        )
        shown, hidden = ordered[:max_issues], ordered[max_issues:]
        if hidden:
            self.last_notes.append(
                f"{RULE_ID}: {len(hidden)} kalimat lain dengan pola serupa tidak ditampilkan "
                f"(batas {max_issues}; atur 'abstract_grounding_max_issues' di profil)."
            )
        shown.sort(key=lambda c: c.unit.paragraph_index)
        return [self._to_issue(document, c) for c in shown]

    # ---- unit --------------------------------------------------------------------------

    @staticmethod
    def _units(document: Document, usable: dict[str, WorkAbstract]) -> list[_Unit]:
        if not usable:
            return []
        lookup: dict[str, str] = {}
        for entry in document.bibliography_entries:
            if entry.citation_key and entry.citation_key in usable:
                for key in (entry.citation_key, *entry.alias_keys):
                    lookup.setdefault(key, entry.citation_key)
        by_paragraph: dict[int, list[Citation]] = {}
        all_by_paragraph: dict[int, list[Citation]] = {}
        for citation in document.in_text_citations:
            if citation.from_footnote or citation.location is None:
                continue
            if citation.location.paragraph_index is not None:
                all_by_paragraph.setdefault(citation.location.paragraph_index, []).append(citation)
            if citation.location.paragraph_index is None or citation.citation_key not in lookup:
                continue
            by_paragraph.setdefault(citation.location.paragraph_index, []).append(citation)

        units: list[_Unit] = []
        eligible = {p.index for p in prose_paragraphs(document)}
        for index, citations in sorted(by_paragraph.items()):
            if index not in eligible:
                continue
            text = document.paragraphs[index].text
            spans: list[tuple[int, int, str]] = []
            cursor = 0
            for sentence in split_sentences(text):
                start = text.find(sentence, cursor)
                if start < 0:
                    start = cursor
                spans.append((start, start + len(sentence), sentence))
                cursor = start + len(sentence)
            seen: set[tuple[int, str]] = set()
            for citation in citations:
                offset = citation.location.char_offset if citation.location else None
                offset = offset or 0
                fallback = spans[-1] if spans else None
                span = next((s for s in spans if s[0] <= offset < s[1]), fallback)
                if span is None:
                    continue
                entry_key = lookup[str(citation.citation_key)]
                if (span[0], entry_key) in seen:
                    continue
                seen.add((span[0], entry_key))
                if len(_strip_citations(span[2]).split()) < _MIN_SENTENCE_WORDS:
                    continue
                in_span = {
                    str(c.citation_key)
                    for c in all_by_paragraph.get(index, [])
                    if c.location is not None and span[0] <= (c.location.char_offset or 0) < span[1]
                }
                cited_names = {
                    name
                    for c in all_by_paragraph.get(index, [])
                    if c.location is not None and span[0] <= (c.location.char_offset or 0) < span[1]
                    for name in c.authors
                }
                cited_names.update(citation.authors)
                units.append(
                    _Unit(
                        index,
                        span[2],
                        citation,
                        entry_key,
                        max(1, len(in_span)),
                        frozenset(cited_names),
                    )
                )
        return units

    # ---- penilaian ---------------------------------------------------------------------

    @staticmethod
    def _lexical_scores(pairs: list[tuple[_Unit, WorkAbstract]]) -> list[float]:
        if not pairs:
            return []
        sentences = [" ".join(_tokens(_strip_citations(u.sentence))) for u, _r in pairs]
        sources = [" ".join(_tokens(_source_text(r))) for _u, r in pairs]
        vectorizer = TfidfVectorizer(sublinear_tf=True, token_pattern=r"(?u)\b\w\w+\b")
        try:
            matrix = vectorizer.fit_transform(sentences + sources)
        except ValueError:  # kosakata kosong
            return [0.0 for _ in pairs]
        count = len(pairs)
        return [float(cosine_similarity(matrix[i], matrix[count + i])[0, 0]) for i in range(count)]

    @staticmethod
    def _base_evidence(unit: _Unit, record: WorkAbstract) -> dict[str, Any]:
        return {
            "citation_key": unit.entry_key,
            "doi": record.doi,
            "openalex_id": record.openalex_id,
            "abstract_source": record.source,
        }

    def _same_language(
        self,
        unit: _Unit,
        record: WorkAbstract,
        score: float,
        min_score: float,
        max_shared: int,
    ) -> _Candidate | None:
        sentence = _strip_citations(unit.sentence)
        source = _source_text(record)
        matched = sorted(_content_terms(sentence) & _content_terms(source))[:_MAX_TERMS]
        conflict = numeric_conflict(sentence, record.abstract or "")
        # "Kurang terkait" hanya untuk kalimat bersumber tunggal: kalimat yang mengutip banyak
        # sumber wajar hanya sebagian beririsan dengan masing-masing abstrak.
        low_relevance = (
            unit.sources_in_sentence == 1 and score < min_score and len(matched) <= max_shared
        )
        if conflict is None and not low_relevance:
            return None
        evidence = self._base_evidence(unit, record)
        evidence.update(
            {
                "mode": "lexical",
                "score": round(score, 3),
                "threshold": min_score,
                "sources_in_sentence": unit.sources_in_sentence,
                "matched_terms": matched,
                "language": record.language,
                "numeric_conflict": conflict is not None,
            }
        )
        if conflict is not None:
            evidence["conflict"] = conflict
            message = (
                f"Angka di kalimat ini ({conflict['sentence_value']:g} {conflict['unit']}) "
                f"berbeda dengan angka bersatuan sama di abstrak sumber "
                f"({conflict['source_value']:g} {conflict['unit']}) untuk istilah yang sama."
            )
        else:
            message = (
                f"Kalimat bersitasi ini hanya sedikit beririsan dengan judul/abstrak/topics "
                f"sumbernya (skor TF-IDF {score:.2f} < {min_score:.2f})."
            )
        return _Candidate(unit, record, evidence, message)

    def _cross_language(
        self, unit: _Unit, record: WorkAbstract, sentence_lang: str, source_lang: str
    ) -> _Candidate | None:
        ours = neutral_markers(_strip_citations(unit.sentence), set(unit.cited_names))
        if len(ours) < 2:
            return None  # tanpa penanda netral yang cukup: tidak ada temuan
        theirs = neutral_markers(_source_text(record))
        shared = ours & theirs
        if shared:
            return None
        evidence = self._base_evidence(unit, record)
        evidence.update(
            {
                "mode": "neutral_markers",
                "score": 0.0,
                "sentence_language": sentence_lang,
                "language": source_lang or None,
                "markers_in_sentence": sorted(m.split(":", 1)[1] for m in ours)[:_MAX_TERMS],
                "matched_terms": [],
                "numeric_conflict": False,
            }
        )
        message = (
            "Bahasa kalimat berbeda dengan bahasa abstrak sumber, dan tidak satu pun penanda "
            "netral di kalimat (angka, akronim, nama diri) muncul di judul/abstrak/topics sumber."
        )
        return _Candidate(unit, record, evidence, message)

    @staticmethod
    def _to_issue(document: Document, candidate: _Candidate) -> Issue:
        paragraph = document.paragraphs[candidate.unit.paragraph_index]
        sentence = candidate.unit.sentence
        excerpt = sentence if len(sentence) <= 200 else sentence[:197] + "..."
        return Issue(
            rule_id=RULE_ID,
            category=IssueCategory.SOURCE_GROUNDING,
            severity=Severity.INFO,
            message=candidate.message,
            location=paragraph_location(document, paragraph),
            excerpt=excerpt,
            suggestion=(
                "Baca ulang sumber aslinya dan pastikan klaim di kalimat ini memang didukung "
                "oleh sumber yang dikutip. Ini sinyal heuristik dari abstrak, bukan bukti."
            ),
            evidence=candidate.evidence,
        )
