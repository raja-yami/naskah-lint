"""Audit klaim semantik (``--semantic``): evidence-first, dengan umpan balik Sokratik.

Alur satu run: (1) triase kalimat bersitasi (``claim_triage``), (2) pengambilan potongan bukti
dan nomor halaman dari indeks PDF lokal (``LexicalRetriever``, tanpa LLM kecuali penerjemah
kueri lintas bahasa yang opsional), (3) penilaian tiap pasangan klaim-sumber oleh ``ClaimJudge``.

Modul ini TIDAK mengimpor ``naskah_lint.llm``, ``claim_judge``, maupun ``semantic_cache`` pada
tingkat modul (paket ``analyzers`` mengimpornya di setiap run offline). Penilai dan retriever
disuntikkan oleh pemanggil (``pipeline``), yang hanya membuatnya saat ``--semantic`` aktif.

Pemetaan vonis ke temuan (enum internal ``insufficient_evidence`` pada ``claim_judge`` tidak
diubah; hanya tampilannya yang dipetakan):

- ``contradicted``        -> ``CLAIM-001`` WARNING
- ``unsupported``         -> ``CLAIM-002`` INFO
- ``partially_supported`` -> ``CLAIM-003`` INFO
- ``insufficient_evidence``, sumber ambigu, bukti kosong, timeout, atau endpoint gagal
  -> ``CLAIM-000`` INFO berlabel ``ABSTAIN (Insufficient Evidence)``
- ``supported``           -> tidak ada temuan (hanya dihitung di metrik)

Setiap temuan memuat lokasi bukti (``source_file``, halaman, cuplikan bila ada) dan satu atau dua
kalimat pertanyaan Sokratik agar penulis memeriksa sumbernya sendiri. Pertanyaan berasal dari
templat deterministik, bukan dari LLM, dan alat ini tidak pernah menulis ulang paragraf penulis.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from naskah_lint.analyzers.claim_retrieval import Evidence, Retriever
from naskah_lint.analyzers.claim_triage import (
    ClaimCandidate,
    SourceRef,
    analyze_claims,
    build_source_map,
)
from naskah_lint.config import ProfileConfig
from naskah_lint.models.schemas import (
    Document,
    Issue,
    IssueCategory,
    Severity,
    SourceLocation,
)
from naskah_lint.storage.refs_index import RefsIndex, SourceDoc
from naskah_lint.storage.refs_resolver import RefsResolver
from naskah_lint.textutils import normalize_ws

if TYPE_CHECKING:
    from naskah_lint.analyzers.claim_judge import ClaimJudge, PairVerdict

RULE_CONTRADICTED = "CLAIM-001"
RULE_UNSUPPORTED = "CLAIM-002"
RULE_PARTIAL = "CLAIM-003"
RULE_ABSTAIN = "CLAIM-000"

ABSTAIN_LABEL = "ABSTAIN (Insufficient Evidence)"
DEFAULT_MAX_CLAIMS = 10
DEFAULT_TOP_K = 4
MAX_DOCS_PER_CLAIM = 3
_MAX_EXCERPT_CHARS = 300
_TIMEOUT_MARKER = "batas waktu"  # teks galat timeout dari ``LlmGateway``

# Urutan keparahan saat satu klaim dinilai terhadap beberapa sumber.
_VERDICT_RANK = {
    "contradicted": 4,
    "partially_supported": 3,
    "unsupported": 2,
    "insufficient_evidence": 1,
}

_VERDICT_RULE: dict[str, tuple[str, Severity]] = {
    "contradicted": (RULE_CONTRADICTED, Severity.WARNING),
    "unsupported": (RULE_UNSUPPORTED, Severity.INFO),
    "partially_supported": (RULE_PARTIAL, Severity.INFO),
    "insufficient_evidence": (RULE_ABSTAIN, Severity.INFO),
}

# Teks tampilan per bahasa klaim. Kunci vonis memakai nama enum internal.
_STATUS_LABEL: dict[str, dict[str, str]] = {
    "id": {
        "contradicted": "BERTENTANGAN dengan sumber",
        "partially_supported": "SEBAGIAN didukung sumber",
        "unsupported": "TIDAK didukung sumber",
        "insufficient_evidence": ABSTAIN_LABEL,
    },
    "en": {
        "contradicted": "CONTRADICTED by source",
        "partially_supported": "PARTIALLY supported by source",
        "unsupported": "UNSUPPORTED by source",
        "insufficient_evidence": ABSTAIN_LABEL,
    },
}

_ABSTAIN_REASON: dict[str, dict[str, str]] = {
    "id": {
        "insufficient_evidence": "Potongan sumber yang ditemukan belum cukup untuk memutuskan.",
        "no_evidence": "Tidak ada potongan sumber yang cukup relevan untuk dibandingkan.",
        "ambiguous_source": "Kunci sitasi cocok dengan lebih dari satu entri pustaka.",
        "llm_timeout": "Model tidak menjawab sebelum batas waktu.",
        "llm_error": "Model atau endpoint gagal menjawab.",
        "llm_unavailable": "Model atau endpoint tidak tersedia pada run ini.",
        "vote_disagreement": "Dua penilaian model saling berbeda, sehingga tidak diputuskan.",
        "invalid_output": "Keluaran model tidak lolos verifikasi kutipan.",
    },
    "en": {
        "insufficient_evidence": "The retrieved source passages are not enough to decide.",
        "no_evidence": "No sufficiently relevant source passage was found to compare against.",
        "ambiguous_source": "The citation key matches more than one bibliography entry.",
        "llm_timeout": "The model did not answer before the time limit.",
        "llm_error": "The model or endpoint failed to answer.",
        "llm_unavailable": "The model or endpoint was unavailable in this run.",
        "vote_disagreement": "Two model passes disagreed, so no decision was made.",
        "invalid_output": "The model output failed quote verification.",
    },
}

_FINDING_HEAD: dict[str, dict[str, str]] = {
    "id": {
        "contradicted": "Klaim ini tampak bertentangan dengan isi sumber yang disitir.",
        "partially_supported": "Sumber hanya mendukung sebagian klaim ini.",
        "unsupported": "Potongan sumber yang ditemukan tidak mendukung klaim ini.",
        "insufficient_evidence": "Alat ini memilih tidak menilai klaim ini.",
    },
    "en": {
        "contradicted": "This claim appears to conflict with the cited source.",
        "partially_supported": "The source supports only part of this claim.",
        "unsupported": "The retrieved source passages do not support this claim.",
        "insufficient_evidence": "The checker chose not to judge this claim.",
    },
}

# Pertanyaan Sokratik: {src} diganti dengan nama berkas dan halaman sumber.
_QUESTIONS: dict[str, dict[str, dict[str, str]]] = {
    "en": {
        "contradicted": {
            "direction": (
                "Open {src}: does it report the effect in the same direction as your sentence, "
                "or the opposite? Which one should your text follow?"
            ),
            "scope_or_magnitude": (
                "Open {src}: does the number or scope in your sentence match what the source "
                "reports? Where exactly do they differ?"
            ),
            "default": (
                "Open {src} and read the passage shown: does it say what your sentence says? "
                "If not, should the sentence or the citation change?"
            ),
        },
        "partially_supported": {
            "overgeneralization": (
                "Does {src} limit its finding to a specific group or condition? "
                "Does your sentence keep that limit?"
            ),
            "causal_vs_correlation": (
                "Does {src} show that one thing causes the other, or only that they occur "
                "together? Which wording can you defend from that page?"
            ),
            "scope_or_magnitude": (
                "Which part of your sentence does {src} actually state, and which part goes "
                "beyond it?"
            ),
            "default": (
                "Which part of your sentence does {src} actually state, and which part is "
                "your own addition? Can you mark that difference in the text?"
            ),
        },
        "unsupported": {
            "default": (
                "Which passage in {src} supports this sentence? If you cannot find one, "
                "should the sentence or the citation change?"
            ),
        },
        "insufficient_evidence": {
            "ambiguous_source": (
                "Two bibliography entries match this citation key. Which one did you mean, "
                "and how can you make the in-text citation unambiguous?"
            ),
            "default": (
                "Which page of the cited source backs this sentence? Does it say the same "
                "thing in its own words?"
            ),
        },
    },
    "id": {
        "contradicted": {
            "direction": (
                "Buka {src}: apakah arah efek yang dilaporkan sama dengan kalimat Anda, atau "
                "berlawanan? Mana yang seharusnya diikuti tulisan Anda?"
            ),
            "scope_or_magnitude": (
                "Buka {src}: apakah angka atau cakupan pada kalimat Anda sama dengan yang "
                "dilaporkan sumber? Di bagian mana tepatnya keduanya berbeda?"
            ),
            "default": (
                "Buka {src} dan baca bagian yang ditampilkan: apakah isinya sama dengan kalimat "
                "Anda? Jika tidak, kalimat atau sitasinya yang perlu diubah?"
            ),
        },
        "partially_supported": {
            "overgeneralization": (
                "Apakah {src} membatasi temuannya pada kelompok atau kondisi tertentu? "
                "Apakah kalimat Anda mempertahankan batas itu?"
            ),
            "causal_vs_correlation": (
                "Apakah {src} menunjukkan hubungan sebab-akibat, atau hanya dua hal yang "
                "muncul bersamaan? Rumusan mana yang bisa Anda pertahankan dari halaman itu?"
            ),
            "scope_or_magnitude": (
                "Bagian mana dari kalimat Anda yang benar-benar dinyatakan {src}, dan bagian "
                "mana yang melampauinya?"
            ),
            "default": (
                "Bagian mana dari kalimat Anda yang benar-benar dinyatakan {src}, dan bagian "
                "mana tambahan Anda sendiri? Bisakah perbedaan itu Anda tandai di teks?"
            ),
        },
        "unsupported": {
            "default": (
                "Bagian mana dari {src} yang mendukung kalimat ini? Jika tidak ditemukan, "
                "apakah kalimat atau sitasinya yang perlu diubah?"
            ),
        },
        "insufficient_evidence": {
            "ambiguous_source": (
                "Dua entri pustaka cocok dengan kunci sitasi ini. Mana yang Anda maksud, dan "
                "bagaimana membuat sitasi di teks tidak ambigu?"
            ),
            "default": (
                "Di halaman mana sumber yang disitir mendukung kalimat ini? Apakah isinya "
                "sama dengan yang Anda tulis, dengan kata-kata sumber sendiri?"
            ),
        },
    },
}

_UNKNOWN_SOURCE = {"id": "sumber yang disitir", "en": "the cited source"}


@dataclass(frozen=True)
class _Outcome:
    """Hasil penilaian satu klaim: vonis tampilan, bukti terpilih, dan alasan abstain."""

    verdict: str
    pair: PairVerdict | None = None
    doc: SourceDoc | None = None
    abstain_reason: str | None = None


def _pages(start: int | None, end: int | None, lang: str) -> str:
    if start is None:
        return ""
    word = "hlm." if lang == "id" else ("p." if end in {None, start} else "pp.")
    if end is None or end == start:
        return f"{word} {start}"
    return f"{word} {start}-{end}"


def _abstain_reason_for(pair: PairVerdict) -> str:
    reason = pair.degraded_reason
    if reason is None:
        return "insufficient_evidence"
    if reason == "no_evidence":
        return "no_evidence"
    if reason == "vote_disagreement":
        return "vote_disagreement"
    return "invalid_output"


class ClaimAuditor:
    """Mengaudit apakah kalimat bersitasi selaras dengan potongan PDF sumber di ``./refs/``.

    ``retriever`` dan ``judge`` disuntikkan (lihat ``pipeline._run_semantic_checks``). Auditor
    tidak membuat klien LLM dan tidak membaca kunci API. Galat LLM per klaim tidak menghentikan
    run: klaim itu menjadi ``CLAIM-000`` (ABSTAIN) dan audit berlanjut.
    """

    def __init__(
        self,
        index: RefsIndex,
        resolver: RefsResolver,
        retriever: Retriever,
        judge: ClaimJudge,
        *,
        top_k: int = DEFAULT_TOP_K,
        max_docs_per_claim: int = MAX_DOCS_PER_CLAIM,
        report_lang: str = "id",
    ) -> None:
        self.index = index
        self.resolver = resolver
        self.retriever = retriever
        self.judge = judge
        self.top_k = top_k
        self.max_docs_per_claim = max_docs_per_claim
        # Bahasa tampilan (pesan, label, pertanyaan); penilai memakai varian prompt yang sama.
        self.report_lang = report_lang if report_lang in _STATUS_LABEL else "id"
        self.last_notes: list[str] = []
        self.last_metrics: dict[str, Any] = {}
        self._llm_down = False

    def analyze(
        self,
        document: Document,
        profile: ProfileConfig | None = None,
        *,
        max_claims: int = DEFAULT_MAX_CLAIMS,
        llm_available: bool = True,
    ) -> list[Issue]:
        """Triase, ambil bukti lokal, lalu nilai klaim; kembalikan temuan ``CLAIM-*``.

        ``llm_available=False`` (server/model gagal pada cek kesehatan) melewati semua panggilan
        LLM: setiap klaim menjadi ``CLAIM-000`` (ABSTAIN) tanpa menyentuh jaringan.
        """
        self._llm_down = not llm_available
        base = profile if profile is not None else ProfileConfig()
        limited = base.model_copy(
            update={"thresholds": {**base.thresholds, "claim_auditor_max_claims": max_claims}}
        )
        source_map = build_source_map(document, self.resolver)
        triage = analyze_claims(document, source_map, limited)
        self.last_notes = list(triage.notes)
        docs = {d.doc_id: d for d in self.index.list_docs()}

        # Tahap 1: pengambilan bukti (lokal; tanpa LLM pada kasus satu bahasa).
        retrieved = [
            (claim, self._retrieve(claim, docs)) for claim in triage.selected
        ]
        # Tahap 2: penilaian LLM.
        findings: list[tuple[tuple[int, int], Issue]] = []
        counts: dict[str, int] = {"supported": 0}
        for claim, per_doc in retrieved:
            outcome = self._judge_claim(claim, per_doc)
            if outcome.verdict == "supported":
                counts["supported"] += 1
                continue
            counts[outcome.verdict] = counts.get(outcome.verdict, 0) + 1
            issue = self._issue(document, claim, outcome)
            findings.append(((claim.paragraph_index, claim.char_start), issue))

        ambiguous = self._ambiguous_claims(triage.source_unavailable, source_map, max_claims)
        for claim in ambiguous:
            counts["insufficient_evidence"] = counts.get("insufficient_evidence", 0) + 1
            outcome = _Outcome("insufficient_evidence", abstain_reason="ambiguous_source")
            findings.append(
                ((claim.paragraph_index, claim.char_start), self._issue(document, claim, outcome))
            )
        skipped = len(triage.source_unavailable) - len(ambiguous)
        if skipped > 0:
            if self.report_lang == "en":
                self.last_notes.append(
                    f"claim_auditor: {skipped} cited sentence(s) skipped because the source PDF "
                    "is not in ./refs/ or could not be read (see GROUND-003/GROUND-004)."
                )
            else:
                self.last_notes.append(
                    f"claim_auditor: {skipped} kalimat bersitasi dilewati karena PDF sumbernya "
                    "tidak ada di ./refs/ atau tidak bisa dibaca (lihat GROUND-003/GROUND-004)."
                )

        findings.sort(key=lambda item: item[0])
        stats = self.judge.stats
        self.last_metrics = {
            "semantic_claims_selected": len(triage.selected) + len(ambiguous),
            "semantic_supported": counts["supported"],
            "semantic_contradicted": counts.get("contradicted", 0),
            "semantic_partially_supported": counts.get("partially_supported", 0),
            "semantic_unsupported": counts.get("unsupported", 0),
            "semantic_abstained": counts.get("insufficient_evidence", 0),
            "semantic_llm_calls": stats["llm_calls"],
            "semantic_cache_hits": stats["cache_hits"],
            "semantic_llm_errors": stats["errors"],
        }
        return [issue for _, issue in findings]

    # ---- tahap 1 ----------------------------------------------------------------------------

    def _retrieve(
        self, claim: ClaimCandidate, docs: dict[int, SourceDoc]
    ) -> list[tuple[SourceDoc, tuple[Evidence, ...]]]:
        result: list[tuple[SourceDoc, tuple[Evidence, ...]]] = []
        for doc_id in claim.doc_ids[: self.max_docs_per_claim]:
            doc = docs.get(doc_id)
            if doc is None:
                continue
            retrieval = self.retriever.retrieve(claim, [doc_id], top_k=self.top_k)
            result.append((doc, retrieval.evidence if retrieval.status == "ok" else ()))
        return result

    @staticmethod
    def _ambiguous_claims(
        unavailable: list[ClaimCandidate],
        source_map: Mapping[str, SourceRef],
        limit: int,
    ) -> list[ClaimCandidate]:
        picked = [
            c
            for c in unavailable
            if any(source_map.get(k, SourceRef(None, "")).category == "ambiguous" for k in c.keys)
        ]
        return picked[: max(limit, 0)]

    # ---- tahap 2 ----------------------------------------------------------------------------

    def _judge_claim(
        self,
        claim: ClaimCandidate,
        per_doc: list[tuple[SourceDoc, tuple[Evidence, ...]]],
    ) -> _Outcome:
        """Nilai satu klaim terhadap tiap sumbernya; satu sumber yang mendukung sudah cukup.

        Bila tidak ada sumber yang mendukung, vonis terparah yang dipakai (bertentangan, lalu
        sebagian, lalu tidak didukung, lalu abstain). Galat LLM menjadi abstain, bukan exception.
        """
        from naskah_lint.llm.client import LlmError, LlmUnavailable

        if not per_doc:
            return _Outcome("insufficient_evidence", abstain_reason="no_evidence")
        best: _Outcome | None = None
        for doc, evidence in per_doc:
            if self._llm_down:
                outcome = _Outcome("insufficient_evidence", None, doc, "llm_unavailable")
            else:
                try:
                    pair = self.judge.judge(claim.text, evidence, source_sha256=doc.sha256)
                except LlmUnavailable:
                    self._llm_down = True
                    outcome = _Outcome("insufficient_evidence", None, doc, "llm_unavailable")
                except LlmError as exc:
                    reason = "llm_timeout" if _TIMEOUT_MARKER in str(exc) else "llm_error"
                    outcome = _Outcome("insufficient_evidence", None, doc, reason)
                else:
                    abstained = pair.verdict == "insufficient_evidence"
                    why = _abstain_reason_for(pair) if abstained else None
                    outcome = _Outcome(pair.verdict, pair, doc, why)
            if outcome.verdict == "supported":
                return outcome
            if best is None or _VERDICT_RANK[outcome.verdict] > _VERDICT_RANK[best.verdict]:
                best = outcome
        assert best is not None
        return best

    # ---- pembuatan temuan -------------------------------------------------------------------

    def _issue(self, document: Document, claim: ClaimCandidate, outcome: _Outcome) -> Issue:
        lang = self.report_lang
        verdict = outcome.verdict
        rule_id, severity = _VERDICT_RULE[verdict]
        label = _STATUS_LABEL[lang][verdict]
        pair, doc = outcome.pair, outcome.doc

        file_name = doc.path if doc is not None else None
        page_start = pair.page_start if pair is not None else None
        page_end = pair.page_end if pair is not None else None
        pages = _pages(page_start, page_end, lang)
        quote = pair.quote if pair is not None else None
        issue_type = pair.issue_type if pair is not None else "none"

        src_short = Path(file_name).name if file_name else _UNKNOWN_SOURCE[lang]
        if file_name and pages:
            src_short = f"{src_short}, {pages}"
        question = self._question(lang, verdict, issue_type, outcome.abstain_reason, src_short)

        head = _FINDING_HEAD[lang][verdict]
        model_reason = pair.reason if pair is not None and pair.reason else None
        lines = [f"[{label}] {head}"]
        abstain_text: str | None = None
        if outcome.abstain_reason is not None:
            abstain_text = _ABSTAIN_REASON[lang][outcome.abstain_reason]
            # Alasan model (varian prompt sesuai bahasa laporan) lebih informatif bila ada.
            if outcome.abstain_reason == "insufficient_evidence" and model_reason:
                abstain_text = model_reason
            lines.append(abstain_text)
        elif model_reason:
            lines.append(model_reason)
        if file_name:
            where = f"{'Sumber' if lang == 'id' else 'Source'}: {file_name}"
            lines.append(f"{where}, {pages}" if pages else where)
        if quote:
            lines.append(f"\u201c{quote}\u201d")

        idx = claim.paragraph_index
        paragraph_page = next((p.page_number for p in document.paragraphs if p.index == idx), None)
        location = SourceLocation(
            section=claim.section or None,
            paragraph_index=idx,
            line_number=document.paragraph_line(idx),
            page_number=paragraph_page,
            char_offset=claim.char_start,
        )
        excerpt = normalize_ws(claim.text)
        if len(excerpt) > _MAX_EXCERPT_CHARS:
            excerpt = excerpt[: _MAX_EXCERPT_CHARS - 1].rstrip() + "\u2026"
        evidence: dict[str, Any] = {
            "verdict": verdict,
            "status_label": label,
            "issue_type": issue_type,
            "source_file": file_name,
            "page_start": page_start,
            "page_end": page_end,
            "quote": quote,
            "reason": model_reason,
            "finding": head,
            "abstain_text": abstain_text,
            "abstain_reason": outcome.abstain_reason,
            "degraded_reason": pair.degraded_reason if pair is not None else None,
            "socratic_question": question,
            "citation_keys": list(claim.keys),
            "claim_lang": lang,
            "model_id": pair.model_id if pair is not None else None,
        }
        return Issue(
            rule_id=rule_id,
            category=IssueCategory.CLAIM_AUDIT,
            severity=severity,
            message="\n".join(lines),
            location=location,
            excerpt=excerpt,
            suggestion=question,
            evidence=evidence,
        )

    @staticmethod
    def _question(
        lang: str, verdict: str, issue_type: str, abstain_reason: str | None, src: str
    ) -> str:
        by_key = _QUESTIONS[lang][verdict]
        key = abstain_reason if verdict == "insufficient_evidence" else issue_type
        template = by_key.get(key or "default", by_key["default"])
        return template.format(src=src)
