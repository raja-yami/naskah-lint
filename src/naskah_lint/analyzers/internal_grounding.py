"""GROUND-001: empirical claims or study references without a formal in-text citation.

Offline, heuristic, single-file audit (v0.2a). It never opens ./refs/ and never uses the
network. Findings are review prompts, not accusations: severity is INFO by default.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from naskah_lint.analyzers._common import (
    compile_section_patterns,
    paragraph_location,
    prose_paragraphs,
    section_paths,
    title_matches,
)
from naskah_lint.config import GroundingPattern, ProfileConfig
from naskah_lint.models.schemas import (
    Document,
    DocumentFormat,
    Issue,
    IssueCategory,
    Paragraph,
    Severity,
)
from naskah_lint.textutils import count_words, split_sentences

RULE_ID = "GROUND-001"
DEFAULT_MIN_WORDS = 12
DEFAULT_MAX_ISSUES = 25

_EXEMPTION_KINDS = frozenset({"self_reference", "cross_reference", "legal_reference"})
# Teks rumus PDF yang korup ("P%[$*"#2^...") penuh simbol dan nyaris tanpa huruf.
_NOISE_SYMBOLS = re.compile(r"[^\w\s.,;:!?()\x27\"\u2019\u201c\u201d/\-\u2013]", re.UNICODE)
_MIN_NOISE_SYMBOLS = 4
_MAX_NOISE_PER_LETTER = 0.4


def _is_corrupt_formula(sentence: str) -> bool:
    """True if the sentence is mostly symbols (garbled formula text), not prose."""
    symbols = len(_NOISE_SYMBOLS.findall(sentence))
    letters = sum(1 for ch in sentence if ch.isalpha())
    return symbols >= _MIN_NOISE_SYMBOLS and symbols / max(letters, 1) >= _MAX_NOISE_PER_LETTER


def _family(pattern_id: str) -> str:
    """Language-neutral pattern id: GRD-ID-NUM-001 and GRD-EN-NUM-001 -> GRD-NUM-001."""
    return re.sub(r"-(?:ID|EN)-", "-", pattern_id)


def _overlaps(span: tuple[int, int], others: list[tuple[int, int]]) -> bool:
    return any(span[0] < end and start < span[1] for start, end in others)


@dataclass
class _Hit:
    pattern: GroundingPattern
    snippet: str
    sentence: str


@dataclass
class _Candidate:
    paragraph: Paragraph
    study: list[_Hit] = field(default_factory=list)
    numeric: list[_Hit] = field(default_factory=list)

    @property
    def both(self) -> bool:
        return bool(self.study) and bool(self.numeric)

    @property
    def first(self) -> _Hit:
        return (self.study or self.numeric)[0]


class InternalGroundingAnalyzer:
    """Flags paragraphs with external-study or numeric claims lacking an in-text citation.

    Aturan penilaian (heuristik, sengaja longgar demi menekan salah tuduh):
    - Paragraf yang punya sitasi in-text formal atau penanda catatan kaki dianggap tercakup.
    - Pemicu studi eksternal dibatalkan oleh rujukan diri/silang/hukum pada kalimat yang sama.
    - Pemicu angka dibatalkan bila paragraf memuat rujukan diri atau silang (data sendiri,
      "Tabel 2", dst.) atau kalimatnya memuat rujukan hukum.
    - Bagian yang dikecualikan profil dilewati; angka saja dikecualikan di bagian numerik.
    - Tanpa sitasi in-text dan tanpa penanda catatan kaki yang terbaca: satu INFO tingkat
      dokumen (netral: belum ada sitasi, atau gaya sitasi belum dikenali), bukan per paragraf.
    """

    def __init__(self, patterns: list[GroundingPattern]) -> None:
        self.patterns = patterns
        self._study = self._compile("external_study")
        self._numeric = self._compile("numeric_claim")
        self._numeric_ignore = [rx for _p, rx in self._compile("numeric_ignore")]
        self._exempt = [
            (p, re.compile(p.pattern, re.IGNORECASE | re.UNICODE))
            for p in patterns
            if p.kind in _EXEMPTION_KINDS
        ]
        self.last_notes: list[str] = []

    def _compile(self, kind: str) -> list[tuple[GroundingPattern, re.Pattern[str]]]:
        return [
            (p, re.compile(p.pattern, re.IGNORECASE | re.UNICODE))
            for p in self.patterns
            if p.kind == kind
        ]

    def analyze(self, document: Document, profile: ProfileConfig) -> list[Issue]:
        """Return GROUND-001 issues for the document (INFO unless both signals combine)."""
        self.last_notes = []
        if not self._study and not self._numeric:
            return []

        thresholds = profile.thresholds
        min_words = int(thresholds.get("grounding_min_words", DEFAULT_MIN_WORDS))
        max_issues = int(thresholds.get("internal_max_issues", DEFAULT_MAX_ISSUES))
        exempt_all = compile_section_patterns(profile.grounding_exempt_sections)
        exempt_numeric = compile_section_patterns(profile.grounding_exempt_numeric_sections)

        covered = {
            c.location.paragraph_index
            for c in document.in_text_citations
            if c.location is not None and c.location.paragraph_index is not None
        }
        marker_paragraphs = _marker_only_paragraphs(document)
        covered.update(marker_paragraphs)
        paths = section_paths(document)

        candidates: list[_Candidate] = []
        for paragraph in prose_paragraphs(document):
            if paragraph.index in covered or count_words(paragraph.text) < min_words:
                continue
            chain = paths.get(paragraph.index, ())
            if chain and title_matches(chain, exempt_all):
                continue
            numeric_exempt = bool(chain) and title_matches(chain, exempt_numeric)
            candidate = self._scan(paragraph, numeric_exempt)
            if candidate.study or candidate.numeric:
                candidates.append(candidate)

        if not candidates:
            return []

        # Tanpa satu pun sitasi in-text/catatan kaki yang terbaca, per-paragraf tidak bermakna:
        # semua paragraf berklaim akan tampak "tanpa sitasi", baik karena naskah memang tanpa
        # sitasi maupun karena gaya sitasinya tidak dikenali.
        if not document.in_text_citations and not marker_paragraphs:
            return [self._document_level_issue(document, candidates)]

        is_pdf = document.format == DocumentFormat.PDF
        ranked = sorted(
            candidates,
            key=lambda c: (0 if (c.both and not is_pdf) else 1, c.paragraph.index),
        )
        shown, hidden = ranked[:max_issues], ranked[max_issues:]
        if hidden:
            self.last_notes.append(
                f"{RULE_ID}: {len(hidden)} paragraf lain dengan pola serupa tidak ditampilkan "
                f"(batas {max_issues} temuan; atur 'internal_max_issues' di profil)."
            )
        if is_pdf and shown:
            self.last_notes.append(
                f"{RULE_ID}: naskah berformat PDF, penanda catatan kaki tidak dapat dideteksi "
                "sehingga sitasi yang hanya ada di catatan kaki bisa terbaca 'tanpa sitasi'. "
                "Semua temuan diturunkan ke INFO."
            )
        return [self._to_issue(document, c, is_pdf) for c in sorted(shown, key=_by_index)]

    # ---- internals --------------------------------------------------------------------

    def _scan(self, paragraph: Paragraph, numeric_exempt: bool) -> _Candidate:
        candidate = _Candidate(paragraph)
        sentences = [s for s in split_sentences(paragraph.text) if not _is_corrupt_formula(s)]
        sentence_exempt = [self._exempt_hits(s) for s in sentences]
        paragraph_self_or_xref = any(
            kind in {"self_reference", "cross_reference"}
            for kinds in sentence_exempt
            for kind in kinds
        )
        for sentence, kinds in zip(sentences, sentence_exempt, strict=True):
            if not kinds:
                candidate.study.extend(self._hits(self._study, sentence))
            if not numeric_exempt and not paragraph_self_or_xref and "legal_reference" not in kinds:
                ignored = [m.span() for rx in self._numeric_ignore for m in rx.finditer(sentence)]
                candidate.numeric.extend(self._hits(self._numeric, sentence, ignored))
        return candidate

    def _exempt_hits(self, sentence: str) -> set[str]:
        return {p.kind for p, rx in self._exempt if rx.search(sentence)}

    @staticmethod
    def _hits(
        compiled: list[tuple[GroundingPattern, re.Pattern[str]]],
        sentence: str,
        ignored: list[tuple[int, int]] | None = None,
    ) -> list[_Hit]:
        """One hit per pattern; the ID/EN twin of a pattern on the same text counts once.

        Pola kembar bahasa (GRD-ID-NUM-001 dan GRD-EN-NUM-001 pada "45%" saat bahasa
        "auto") dilebur menjadi satu pemicu. Pola berbeda yang tumpang tindih (mis. dua
        pola studi) tetap dihitung terpisah. Potongan di dalam span `numeric_ignore`
        (taraf signifikansi, nama perlakuan) dilewati.
        """
        hits: list[_Hit] = []
        taken: list[tuple[tuple[int, int], str]] = []
        for pattern, rx in compiled:
            family = _family(pattern.id)
            for match in rx.finditer(sentence):
                span = match.span()
                if _overlaps(span, [s for s, f in taken if f == family]):
                    continue
                if _overlaps(span, ignored or []):
                    continue
                hits.append(_Hit(pattern, match.group(0)[:60], sentence))
                taken.append((span, family))
                break
        return hits

    def _to_issue(self, document: Document, candidate: _Candidate, is_pdf: bool) -> Issue:
        severity = Severity.WARNING if candidate.both and not is_pdf else Severity.INFO
        labels = []
        if candidate.study:
            labels.append("rujukan studi/klaim dari sumber lain")
        if candidate.numeric:
            labels.append("angka/persentase")
        hits = candidate.study + candidate.numeric
        return Issue(
            rule_id=RULE_ID,
            category=IssueCategory.SOURCE_GROUNDING,
            severity=severity,
            message=(
                f"Heuristik pola (bukan verifikasi sumber): paragraf ini memuat "
                f"{' dan '.join(labels)} tetapi tidak ada sitasi in-text formal "
                "(penulis-tahun atau nomor) di paragraf yang sama. Sitasi di paragraf lain, "
                "hasil penelitian Anda sendiri, dan gaya sitasi yang tidak dikenali "
                "tidak dibedakan; periksa manual dan abaikan bila sumbernya sudah jelas."
            ),
            location=paragraph_location(document, candidate.paragraph),
            excerpt=candidate.first.sentence[:160],
            suggestion=candidate.first.pattern.suggestion,
            evidence={
                "triggers": [h.pattern.id for h in hits],
                "matches": [h.snippet for h in hits[:3]],
                "has_study_signal": bool(candidate.study),
                "has_numeric_signal": bool(candidate.numeric),
                "scope": "paragraph",
                "basis": "heuristic_pattern",
            },
        )

    def _document_level_issue(self, document: Document, candidates: list[_Candidate]) -> Issue:
        first = candidates[0]
        bibliography = len(document.bibliography_entries)
        bib_note = (
            f" Daftar pustaka terdeteksi ({bibliography} entri), tetapi tidak ada sitasi in-text "
            "yang cocok dengan gaya yang dikenali."
            if bibliography
            else ""
        )
        return Issue(
            rule_id=RULE_ID,
            category=IssueCategory.SOURCE_GROUNDING,
            severity=Severity.INFO,
            message=(
                f"Ditemukan {len(candidates)} paragraf dengan klaim empiris atau rujukan studi, "
                "tetapi tidak ada sitasi in-text maupun catatan kaki yang terdeteksi di naskah. "
                "Kemungkinannya: belum ada sitasi/daftar pustaka di naskah, atau gaya sitasi "
                "belum dikenali pemeriksa."
                f"{bib_note} Pemeriksaan per paragraf dilewati agar tidak berisik; ini bukan "
                "tanda bahwa naskah aman."
            ),
            location=paragraph_location(document, first.paragraph),
            excerpt=first.first.sentence[:160],
            suggestion=(
                "Tambahkan sitasi in-text formal beserta daftar pustaka, atau gunakan gaya "
                "APA/Harvard/IEEE agar dapat dikenali."
            ),
            evidence={"candidate_paragraphs": len(candidates), "scope": "document"},
        )


def _marker_only_paragraphs(document: Document) -> set[int]:
    """Paragraf yang ditahan hanya oleh PENANDA catatan kaki karena isinya tidak terbaca.

    Bila isi catatan terbaca (DOCX/Markdown), sitasi di dalamnya sudah masuk
    ``in_text_citations`` pada paragraf perujuk, dan catatan penjelasan saja tidak menahan.
    """
    if document.metadata.get("footnote_content_readable", False):
        return set()
    return {int(i) for i in document.metadata.get("footnote_paragraphs", [])}


def _by_index(candidate: _Candidate) -> int:
    return candidate.paragraph.index
