"""SIM-001: near-identical paragraphs inside the same manuscript.

Offline and single-file (v0.2a): compares paragraphs of one manuscript against each other
with word n-gram shingles confirmed by sentence-level fuzzy matching. It does not compare
against ./refs/ (that is planned for v0.3). One issue is emitted per paragraph pair.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from rapidfuzz import fuzz

from naskah_lint.analyzers._common import (
    compile_section_patterns,
    paragraph_location,
    prose_paragraphs,
    section_paths,
    title_matches,
)
from naskah_lint.config import GroundingPattern, ProfileConfig
from naskah_lint.models.schemas import Document, Issue, IssueCategory, Paragraph, Severity
from naskah_lint.textutils import count_words, split_sentences

RULE_ID = "SIM-001"
_NON_WORD = re.compile(r"[^\w\s]|_", re.UNICODE)
_CAPTION = re.compile(r"^\s*(?:gambar|tabel|grafik|figure|fig\.|table)\s+\d", re.IGNORECASE)
# Blok legenda tabel/gambar ("Keterangan: ...", "Sumber: ...", "Catatan: ...") berulang antar
# tabel dan bukan duplikasi isi. Dibuang dari label sampai akhir paragraf.
_LEGEND = re.compile(
    r"(?:^|(?<=[.!?]\s))\s*(?:keterangan|sumber|catatan|note|source)\s*:.*\Z",
    re.IGNORECASE | re.DOTALL,
)
_SENTENCE_RATIO = 92.0
_MAX_PARAGRAPHS_PER_NGRAM = 10  # n-gram yang muncul di banyak paragraf = frasa baku


@dataclass
class _Unit:
    """A paragraph reduced to comparable sentences and n-gram shingles."""

    paragraph: Paragraph
    sentences: list[str]  # kalimat asli (setelah frasa baku dibuang)
    normalized: list[str]  # kalimat ternormalisasi (huruf kecil, tanpa tanda baca)
    ngrams: set[str]


def _normalize(sentence: str) -> str:
    return " ".join(_NON_WORD.sub(" ", sentence.lower()).split())


class InternalDuplicationAnalyzer:
    """Detects paragraphs that repeat each other almost verbatim within one manuscript.

    Pagar pengaman:
    - Kalimat pendek (< `internal_dup_min_sentence_words`, default 12 kata) diabaikan.
    - Pasangan butuh minimal `internal_dup_min_shared_words` (default 24) kata pada kalimat
      yang cocok, sehingga satu kalimat templat pendek tidak cukup.
    - Pola hipotesis/rumusan paralel (H1:, Ho:, ...) dan frasa baku dari YAML
      (`kind: similarity_ignore`) dibuang sebelum perbandingan.
    - Paragraf di bagian yang dikecualikan profil (Abstrak/Kesimpulan, Prosedur dan Lampiran
      pada laporan praktikum) dilewati, termasuk subbab di bawahnya.
    - Blok legenda ("Keterangan:", "Sumber:", "Catatan:") dibuang dari label sampai akhir
      paragraf karena legenda yang sama memang berulang di tiap tabel/gambar.
    """

    def __init__(self, patterns: list[GroundingPattern]) -> None:
        self._ignore = [
            re.compile(p.pattern, re.IGNORECASE | re.UNICODE)
            for p in patterns
            if p.kind == "similarity_ignore"
        ]
        self.last_notes: list[str] = []

    def analyze(self, document: Document, profile: ProfileConfig) -> list[Issue]:
        """Return one SIM-001 issue per near-duplicate paragraph pair."""
        self.last_notes = []
        thresholds = profile.thresholds
        n = max(2, int(thresholds.get("internal_dup_ngram", 8)))
        min_overlap = float(thresholds.get("internal_dup_min_overlap", 0.5))
        warn_overlap = float(thresholds.get("internal_dup_warning", 0.8))
        min_shared_words = int(thresholds.get("internal_dup_min_shared_words", 24))
        min_sentence_words = int(thresholds.get("internal_dup_min_sentence_words", 12))
        max_issues = int(thresholds.get("internal_max_issues", 25))
        exempt = compile_section_patterns(profile.duplication_exempt_sections)
        paths = section_paths(document)

        units: list[_Unit] = []
        for paragraph in prose_paragraphs(document):
            chain = paths.get(paragraph.index, ())
            if chain and title_matches(chain, exempt):
                continue
            if _CAPTION.match(paragraph.text):
                continue
            unit = self._build_unit(paragraph, n, min_sentence_words)
            if unit.ngrams:
                units.append(unit)

        index: dict[str, list[int]] = defaultdict(list)
        for position, unit in enumerate(units):
            for gram in unit.ngrams:
                index[gram].append(position)

        shared: dict[tuple[int, int], int] = defaultdict(int)
        for positions in index.values():
            if len(positions) < 2 or len(positions) > _MAX_PARAGRAPHS_PER_NGRAM:
                continue
            for i, a in enumerate(positions):
                for b in positions[i + 1 :]:
                    shared[(a, b)] += 1

        findings: list[tuple[float, Issue]] = []
        for (a, b), count in shared.items():
            first, second = units[a], units[b]
            overlap = count / min(len(first.ngrams), len(second.ngrams))
            if overlap < min_overlap:
                continue
            matched, shared_words = self._match_sentences(first, second)
            if not matched or shared_words < min_shared_words:
                continue
            severity = (
                Severity.WARNING if overlap >= warn_overlap and len(matched) >= 2 else Severity.INFO
            )
            issue = self._to_issue(
                document, first, second, matched, shared_words, overlap, severity
            )
            findings.append((overlap, issue))

        findings.sort(key=lambda item: (-item[1].severity.rank, -item[0]))
        if len(findings) > max_issues:
            self.last_notes.append(
                f"{RULE_ID}: {len(findings) - max_issues} pasangan paragraf lain tidak "
                f"ditampilkan (batas {max_issues} temuan; atur 'internal_max_issues' di profil)."
            )
            findings = findings[:max_issues]
        return [issue for _overlap, issue in findings]

    # ---- internals --------------------------------------------------------------------

    def _build_unit(self, paragraph: Paragraph, n: int, min_sentence_words: int) -> _Unit:
        text = _LEGEND.sub("", paragraph.text)
        for rx in self._ignore:
            text = rx.sub(" ", text)
        sentences: list[str] = []
        normalized: list[str] = []
        ngrams: set[str] = set()
        for sentence in split_sentences(text):
            if count_words(sentence) < min_sentence_words:
                continue
            norm = _normalize(sentence)
            tokens = norm.split()
            if len(tokens) < n:
                continue
            sentences.append(sentence)
            normalized.append(norm)
            ngrams.update(" ".join(tokens[i : i + n]) for i in range(len(tokens) - n + 1))
        return _Unit(paragraph, sentences, normalized, ngrams)

    @staticmethod
    def _match_sentences(first: _Unit, second: _Unit) -> tuple[list[tuple[int, int]], int]:
        """Return matched (i, j) sentence pairs and the word count of matched sentences."""
        matched: list[tuple[int, int]] = []
        used: set[int] = set()
        words = 0
        for i, left in enumerate(first.normalized):
            for j, right in enumerate(second.normalized):
                if j in used:
                    continue
                if fuzz.ratio(left, right) >= _SENTENCE_RATIO:
                    matched.append((i, j))
                    used.add(j)
                    words += len(left.split())
                    break
        return matched, words

    @staticmethod
    def _to_issue(
        document: Document,
        first: _Unit,
        second: _Unit,
        matched: list[tuple[int, int]],
        shared_words: int,
        overlap: float,
        severity: Severity,
    ) -> Issue:
        earlier = paragraph_location(document, first.paragraph)
        i, j = matched[0]
        return Issue(
            rule_id=RULE_ID,
            category=IssueCategory.SIMILARITY,
            severity=severity,
            message=(
                f"Paragraf ini hampir identik dengan paragraf di {earlier.describe()}: "
                f"{len(matched)} kalimat ({shared_words} kata) sama atau nyaris sama "
                f"(tumpang tindih {overlap:.0%}). Abaikan bila pengulangan ini disengaja."
            ),
            location=paragraph_location(document, second.paragraph),
            excerpt=second.sentences[j][:160],
            suggestion=(
                "Gabungkan atau hapus salah satu, atau tulis ulang dengan informasi baru "
                "agar subbab tidak mengulang isi yang sama."
            ),
            evidence={
                "paragraph_a": first.paragraph.index,
                "paragraph_b": second.paragraph.index,
                "matched_sentences": len(matched),
                "shared_words": shared_words,
                "ngram_overlap": round(overlap, 3),
                "earlier_excerpt": first.sentences[i][:160],
            },
        )
