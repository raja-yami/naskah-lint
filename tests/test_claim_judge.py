"""Tes inti penilai vonis klaim ``claim_judge`` (v0.4 Fase 3a).

Seluruh tes memakai klien LLM palsu, ``Evidence`` sintetis, dan ``SemanticCache`` di
``tmp_path``; tidak ada panggilan jaringan, Ollama, atau model nyata.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import naskah_lint.analyzers.claim_translate as claim_translate_mod
from naskah_lint.analyzers.claim_judge import (
    DEFAULT_CHUNK_CHAR_LIMIT,
    DEFAULT_MAX_TOKENS,
    JUDGE_PROMPT_VERSION,
    MAX_REASON_CHARS,
    QUOTE_SCHEMA_MAX_CHARS,
    SYSTEM_TEMPLATE,
    ClaimJudge,
    JudgeOutput,
    PairVerdict,
    VoteRecord,
    build_judge_messages,
    judge_schema,
    validate_judgement,
)
from naskah_lint.analyzers.claim_retrieval import Evidence
from naskah_lint.llm.client import LlmClient, LlmError, LlmHealth, LlmUnavailable
from naskah_lint.storage.semantic_cache import (
    SemanticCache,
    VerdictKey,
    claim_hash,
    evidence_hash,
)
from naskah_lint.textutils import normalize_ws

_EXPECTED_PROMPT_HASH = "eb5ac6b2d91d3a39320bfc8121b066a0fc2b13c43d28a44733c27c30cc07b8ff"
_USER_FORMAT_LITERAL = (
    '<claim>\n{claim}\n</claim>\n<excerpt id="C{i}" pages="{p}">\n{text}\n</excerpt>'
)
_EXCERPT_TAG_RE = re.compile(r'<excerpt id="(C\d+)" pages="([^"]+)">\n(.*?)\n</excerpt>', re.DOTALL)

_EXPECTED_STATS_KEYS = {
    "pairs",
    "no_evidence",
    "llm_calls",
    "cache_hits",
    "errors",
    "cache_errors",
    "retries",
    "outputs_validated",
    "outputs_invalid",
    "invalid_json",
    "invalid_shape",
    "unknown_evidence_id",
    "none_with_quote",
    "quote_too_short",
    "quote_is_claim",
    "quote_not_in_chunk",
    "second_votes",
    "vote_disagreements",
    "degraded",
    "verdict_supported",
    "verdict_partially_supported",
    "verdict_unsupported",
    "verdict_contradicted",
    "verdict_insufficient_evidence",
    "unsupported_no_evidence",
}

_SRC_SHA = "a" * 64


class FakeLlmClient:
    """Klien LLM tiruan yang memenuhi ``Protocol LlmClient``."""

    def __init__(
        self,
        responses: list[str | Exception] | None = None,
        *,
        handler: Callable[[str, str, dict[str, Any], int], str] | None = None,
        provider: str = "fake",
        model: str = "fake-3b",
        model_id: str | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self._model_id = model if model_id is None else model_id
        self._responses: list[str | Exception] = list(responses or [])
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    @property
    def model_id(self) -> str:
        return self._model_id

    @model_id.setter
    def model_id(self, value: str) -> None:
        self._model_id = value

    def health(self) -> LlmHealth:
        return LlmHealth(reachable=True, model_available=True, model_id=self._model_id)

    def chat_json(
        self, system: str, user: str, schema: dict[str, Any], *, max_tokens: int = 300
    ) -> str:
        self.calls.append(
            {
                "system": system,
                "user": user,
                "schema": schema,
                "max_tokens": max_tokens,
            }
        )
        if self._handler is not None:
            return self._handler(system, user, schema, max_tokens)
        if not self._responses:
            raise AssertionError("FakeLlmClient kehabisan respons skrip")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _make_evidence(
    text: str,
    *,
    doc_id: int = 1,
    chunk_id: int = 10,
    ord_idx: int = 0,
    path: str = "source.pdf",
    page_start: int | None = 3,
    page_end: int | None = 3,
    score: float = 0.5,
) -> Evidence:
    return Evidence(
        doc_id=doc_id,
        chunk_id=chunk_id,
        ord=ord_idx,
        path=path,
        page_start=page_start,
        page_end=page_end,
        text=text,
        score=score,
        flags=(),
    )


def _json_verdict(
    verdict: str,
    evidence_id: str = "C1",
    evidence_quote: str = "",
    issue_type: str = "none",
    reason: str = "Alasan singkat untuk pengujian.",
) -> str:
    return json.dumps(
        {
            "verdict": verdict,
            "evidence_id": evidence_id,
            "evidence_quote": evidence_quote,
            "issue_type": issue_type,
            "reason": reason,
        }
    )


def test_protocol_conformance() -> None:
    client: LlmClient = FakeLlmClient()
    judge = ClaimJudge(client)
    assert judge is not None
    assert client.provider == "fake"


# ---- J1. validate_judgement kasus lolos -----------------------------------------------------
@pytest.mark.parametrize(
    ("verdict", "issue_type"),
    [
        ("supported", "none"),
        ("partially_supported", "overgeneralization"),
        ("unsupported", "off_topic"),
        ("contradicted", "direction"),
    ],
)
def test_j1_validate_judgement_valid_verdicts_and_display_quote(
    verdict: str, issue_type: str
) -> None:
    chunk = "Header.  Prolonged   DRYING of wet timber greatly reduces shrinkage cracks. Footer."
    claim = "Slow seasoning of wood prevents cracking in kilns."
    model_quote = "prolonged drying of wet timber greatly reduces shrinkage cracks"
    raw = _json_verdict(verdict, "C1", model_quote, issue_type)

    output, idx, display_quote, err = validate_judgement(raw, claim, [chunk])
    assert err is None
    assert isinstance(output, JudgeOutput)
    assert output.verdict == verdict
    assert output.issue_type == issue_type
    assert idx == 0
    # Kutipan tampil diambil dari teks asli potongan (kapitalisasi asli, spasi ternormalisasi).
    assert display_quote == "Prolonged DRYING of wet timber greatly reduces shrinkage cracks"


def test_j1_insufficient_cross_lingual_and_long_quote() -> None:
    # insufficient_evidence lolos tanpa kutipan (juga bila kutipan terisi).
    raw_ins = _json_verdict("insufficient_evidence", "none", "", "none", "Tidak ada bukti cukup.")
    out_ins, idx_ins, quote_ins, err_ins = validate_judgement(raw_ins, "Some claim.", ["Chunk."])
    assert (err_ins, idx_ins, quote_ins) == (None, None, None)
    assert out_ins is not None and out_ins.verdict == "insufficient_evidence"

    raw_ins_q = _json_verdict(
        "insufficient_evidence", "none", "kutipan apa saja tetap lolos", "none", "Tetap valid."
    )
    out_iq, idx_iq, quote_iq, err_iq = validate_judgement(raw_ins_q, "Some claim.", ["Chunk."])
    assert (err_iq, idx_iq, quote_iq) == (None, None, None)
    assert out_iq is not None and out_iq.verdict == "insufficient_evidence"

    # Lintas bahasa: klaim Inggris, potongan dan kutipan Indonesia.
    chunk_id = "Hasil uji menunjukkan pengeringan lambat menurunkan retakan susut pada kayu."
    claim_en = "Slow drying significantly lowers internal shrinkage cracking in timber."
    quote_id = "pengeringan lambat menurunkan retakan susut pada kayu"
    out_xl, idx_xl, display_xl, err_xl = validate_judgement(
        _json_verdict("supported", "C1", quote_id, "none"),
        claim_en,
        [chunk_id],
    )
    assert err_xl is None and out_xl is not None and idx_xl == 0
    assert display_xl == quote_id

    # Kutipan > 40 kata tetap lolos bila kata per kata dari potongan; kutipan tampil maks 300.
    long_quote = " ".join(f"token{i}" for i in range(1, 51))
    long_chunk = f"Prefix text. {long_quote}. Suffix text."
    out_long, idx_long, display_long, err_long = validate_judgement(
        _json_verdict("supported", "C1", long_quote, "none"),
        "Unrelated claim about thermal processing.",
        [long_chunk],
    )
    assert err_long is None and out_long is not None and idx_long == 0
    assert display_long is not None
    assert len(display_long) == 300
    assert display_long == long_quote[:300]


def test_j1_unsupported_without_evidence() -> None:
    chunk = "Header.  Prolonged   DRYING of wet timber greatly reduces shrinkage cracks. Footer."
    claim = "Slow seasoning of wood prevents cracking in kilns."

    # unsupported + "none" + "" sah tanpa bukti.
    raw_empty = _json_verdict("unsupported", "none", "", "none", "Tidak ada dukungan di potongan.")
    out_empty, idx_empty, quote_empty, err_empty = validate_judgement(raw_empty, claim, [chunk])
    assert (idx_empty, quote_empty, err_empty) == (None, None, None)
    assert isinstance(out_empty, JudgeOutput)
    assert out_empty.verdict == "unsupported"

    # unsupported + "none" + kutipan hanya spasi/tab juga dianggap kosong dan sah.
    raw_ws = _json_verdict("unsupported", "none", "   \t ", "none", "Tidak ada dukungan.")
    out_ws, idx_ws, quote_ws, err_ws = validate_judgement(raw_ws, claim, [chunk])
    assert (idx_ws, quote_ws, err_ws) == (None, None, None)
    assert isinstance(out_ws, JudgeOutput)
    assert out_ws.verdict == "unsupported"

    # unsupported + C1 + kutipan valid tetap lolos (toleran).
    model_quote = "prolonged drying of wet timber greatly reduces shrinkage cracks"
    raw_with_ev = _json_verdict("unsupported", "C1", model_quote, "none", "Ada bukti terkait.")
    out_ev, idx_ev, quote_ev, err_ev = validate_judgement(raw_with_ev, claim, [chunk])
    assert err_ev is None
    assert isinstance(out_ev, JudgeOutput)
    assert idx_ev == 0
    assert quote_ev == "Prolonged DRYING of wet timber greatly reduces shrinkage cracks"


# ---- J2. Semua alasan gagal + pemotongan reason > 200 karakter ------------------------------
@pytest.mark.parametrize(
    ("raw", "claim", "chunks", "expected_reason"),
    [
        ("bukan json", "klaim uji", ["potongan satu dua tiga empat lima enam"], "invalid_json"),
        ('["supported"]', "klaim uji", ["potongan satu dua tiga empat lima enam"], "invalid_json"),
        ('"supported"', "klaim uji", ["potongan satu dua tiga empat lima enam"], "invalid_json"),
        (
            json.dumps({"verdict": "supported", "evidence_id": "C1"}),
            "klaim uji",
            ["potongan satu dua tiga empat lima enam"],
            "invalid_shape",
        ),
        (
            json.dumps(
                {
                    "verdict": "supported",
                    "evidence_id": "C1",
                    "evidence_quote": "satu dua tiga empat lima enam",
                    "issue_type": "none",
                    "reason": "ok",
                    "extra": 1,
                }
            ),
            "klaim uji",
            ["satu dua tiga empat lima enam"],
            "invalid_shape",
        ),
        (
            _json_verdict("maybe", "C1", "satu dua tiga empat lima enam", "none"),
            "klaim uji",
            ["satu dua tiga empat lima enam"],
            "invalid_shape",
        ),
        (
            _json_verdict("supported", "C1", "satu dua tiga empat lima enam", "bad_issue"),
            "klaim uji",
            ["satu dua tiga empat lima enam"],
            "invalid_shape",
        ),
        (
            json.dumps(
                {
                    "verdict": "supported",
                    "evidence_id": "C1",
                    "evidence_quote": 123,
                    "issue_type": "none",
                    "reason": "ok",
                }
            ),
            "klaim uji",
            ["satu dua tiga empat lima enam"],
            "invalid_shape",
        ),
        (
            _json_verdict("supported", "C9", "satu dua tiga empat lima enam tujuh", "none"),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh", "potongan kedua juga ada di sini"],
            "unknown_evidence_id",
        ),
        (
            _json_verdict("supported", "none", "satu dua tiga empat lima enam tujuh", "none"),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh"],
            "unknown_evidence_id",
        ),
        (
            _json_verdict("supported", "none", "", "none"),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh"],
            "unknown_evidence_id",
        ),
        (
            _json_verdict(
                "partially_supported",
                "none",
                "satu dua tiga empat lima enam tujuh",
                "overgeneralization",
            ),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh"],
            "unknown_evidence_id",
        ),
        (
            _json_verdict("contradicted", "none", "", "direction"),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh"],
            "unknown_evidence_id",
        ),
        (
            _json_verdict("unsupported", "none", "satu dua tiga empat lima enam tujuh", "none"),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh"],
            "none_with_quote",
        ),
        (
            _json_verdict("unsupported", "none", "singkat", "none"),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh"],
            "none_with_quote",
        ),
        (
            _json_verdict("unsupported", "C9", "satu dua tiga empat lima enam tujuh", "none"),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh", "potongan kedua juga ada di sini"],
            "unknown_evidence_id",
        ),
        (
            _json_verdict("unsupported", "C1", "", "none"),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh"],
            "quote_too_short",
        ),
        (
            _json_verdict("unsupported", "None", "", "none"),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh"],
            "unknown_evidence_id",
        ),
        (
            _json_verdict("unsupported", " none ", "", "none"),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh"],
            "unknown_evidence_id",
        ),
        (
            _json_verdict("supported", "None", "", "none"),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh"],
            "unknown_evidence_id",
        ),
        (
            _json_verdict("supported", "C0", "satu dua tiga empat lima enam tujuh", "none"),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh"],
            "unknown_evidence_id",
        ),
        (
            _json_verdict("supported", "c1", "satu dua tiga empat lima enam tujuh", "none"),
            "klaim uji berbeda",
            ["satu dua tiga empat lima enam tujuh"],
            "unknown_evidence_id",
        ),
        (
            _json_verdict("supported", "C1", "hanya lima kata saja disini", "none"),
            "klaim uji berbeda",
            ["kalimat hanya lima kata saja disini sekali"],
            "quote_too_short",
        ),
        (
            _json_verdict(
                "supported",
                "C1",
                "suhu reaksi menaikkan laju konversi katalis",
                "none",
            ),
            "Suhu reaksi menaikkan laju konversi katalis.",
            ["suhu reaksi menaikkan laju konversi katalis secara signifikan"],
            "quote_is_claim",
        ),
        (
            _json_verdict(
                "supported",
                "C1",
                "hasil uji menunjukkan suhu reaksi menaikkan laju konversi katalis",
                "none",
            ),
            "suhu reaksi menaikkan laju konversi katalis",
            ["hasil uji menunjukkan suhu reaksi menaikkan laju konversi katalis tinggi"],
            "quote_is_claim",
        ),
        (
            _json_verdict(
                "supported",
                "C1",
                "slow drying reduces internal shrinkage cracks",
                "none",
            ),
            "klaim tentang kayu",
            ["pengeringan lambat menurunkan retakan susut internal pada kayu"],
            "quote_not_in_chunk",
        ),
        (
            _json_verdict(
                "supported",
                "C1",
                "hasil eksperimen kedua menunjukkan penurunan kadar air",
                "none",
            ),
            "klaim uji berbeda",
            [
                "potongan pertama membahas kalibrasi alat optik laboratorium",
                "hasil eksperimen kedua menunjukkan penurunan kadar air secara stabil",
            ],
            "quote_not_in_chunk",
        ),
    ],
)
def test_j2_validate_judgement_rejections(
    raw: str, claim: str, chunks: list[str], expected_reason: str
) -> None:
    output, idx, display_quote, err = validate_judgement(raw, claim, chunks)
    assert output is None
    assert idx is None
    assert display_quote is None
    assert err == expected_reason


def test_j2_long_reason_is_truncated_not_rejected() -> None:
    long_reason = "R" * (MAX_REASON_CHARS + 55)
    chunk = "alpha beta gamma delta epsilon zeta eta theta"
    raw = _json_verdict(
        "supported", "C1", "alpha beta gamma delta epsilon zeta", "none", long_reason
    )
    output, idx, display_quote, err = validate_judgement(raw, "unrelated claim", [chunk])
    assert err is None and output is not None and idx == 0
    assert len(output.reason) == MAX_REASON_CHARS
    assert display_quote == "alpha beta gamma delta epsilon zeta"


# ---- J3. Kutipan tampil None bila span regex tidak cocok (aksen/ascii_fold) -----------------
def test_j3_display_quote_none_when_span_regex_misses_but_verdict_passes() -> None:
    chunk = "A café study reported higher thermal efficiency across multiple winter trials."
    quote_no_accent = "cafe study reported higher thermal efficiency across multiple"
    raw = _json_verdict("supported", "C1", quote_no_accent, "none")

    output, idx, display_quote, err = validate_judgement(raw, "completely different claim", [chunk])
    assert err is None and output is not None and idx == 0
    assert display_quote is None

    client = FakeLlmClient([raw])
    judge = ClaimJudge(client)
    ev = _make_evidence(chunk, doc_id=7, chunk_id=42, page_start=5, page_end=6)
    verdict = judge.judge("completely different claim", [ev], source_sha256=_SRC_SHA)
    assert verdict.verdict == "supported"
    assert verdict.quote is None
    assert verdict.doc_id == 7
    assert verdict.chunk_id == 42
    assert verdict.page_start == 5
    assert verdict.page_end == 6


# ---- J4. Potongan kosong, supported satu panggilan, insufficient satu panggilan -------------
def test_j4_no_evidence_and_single_call_verdicts(tmp_path: Path) -> None:
    db_path = tmp_path / "semantic.sqlite"
    cache = SemanticCache(db_path)
    client = FakeLlmClient()
    judge = ClaimJudge(client, cache)

    empty = judge.judge("any claim", [], source_sha256=_SRC_SHA)
    assert empty.verdict == "insufficient_evidence"
    assert empty.degraded_reason == "no_evidence"
    assert empty.votes == ()
    assert empty.doc_id is None and empty.chunk_id is None
    assert empty.page_start is None and empty.page_end is None
    assert client.calls == []
    assert not db_path.exists()
    assert judge.stats["no_evidence"] == 1
    assert judge.stats["verdict_insufficient_evidence"] == 1

    chunk = "alpha beta gamma delta epsilon zeta eta theta"
    ev = _make_evidence(chunk)
    client_sup = FakeLlmClient(
        [_json_verdict("supported", "C1", "alpha beta gamma delta epsilon zeta", "none")]
    )
    judge_sup = ClaimJudge(client_sup, cache)
    res_sup = judge_sup.judge("different claim", [ev], source_sha256=_SRC_SHA)
    assert res_sup.verdict == "supported"
    assert len(client_sup.calls) == 1
    assert len(res_sup.votes) == 1

    client_ins = FakeLlmClient(
        [_json_verdict("insufficient_evidence", "none", "", "none", "Belum ada bukti.")]
    )
    judge_ins = ClaimJudge(client_ins, cache)
    res_ins = judge_ins.judge("another claim", [ev], source_sha256=_SRC_SHA)
    assert res_ins.verdict == "insufficient_evidence"
    assert res_ins.degraded_reason is None
    assert len(client_ins.calls) == 1
    assert len(res_ins.votes) == 1


# ---- J5. Dua suara dengan urutan potongan terbalik ------------------------------------------
def test_j5_two_votes_reversed_order_and_index_mapping() -> None:
    e0 = _make_evidence(
        "first excerpt alpha beta gamma delta epsilon zeta eta",
        doc_id=1,
        chunk_id=101,
        ord_idx=0,
        page_start=2,
        page_end=2,
    )
    e1 = _make_evidence(
        "second excerpt kappa lambda mu nu xi omicron pi",
        doc_id=1,
        chunk_id=102,
        ord_idx=1,
        page_start=4,
        page_end=5,
    )
    e2 = _make_evidence(
        "third excerpt sigma tau upsilon phi chi psi omega",
        doc_id=1,
        chunk_id=103,
        ord_idx=2,
        page_start=8,
        page_end=8,
    )
    evidences = [e0, e1, e2]
    call_users: list[str] = []

    def handler(system: str, user: str, schema: dict[str, Any], max_tokens: int) -> str:
        call_users.append(user)
        if len(call_users) == 1:
            # Suara A (forward): pilih C1 (= e0, indeks asli 0).
            return _json_verdict(
                "contradicted",
                "C1",
                "first excerpt alpha beta gamma delta epsilon zeta",
                "direction",
                "Bertentangan arah pada A.",
            )
        # Suara B (reversed): potongan disajikan [e2, e1, e0]; pilih C2 (= e1, indeks asli 1).
        return _json_verdict(
            "contradicted",
            "C2",
            "second excerpt kappa lambda mu nu xi omicron",
            "direction",
            "Bertentangan arah pada B.",
        )

    client = FakeLlmClient(handler=handler)
    judge = ClaimJudge(client, two_votes=True)
    res = judge.judge("claim that contradicts source", evidences, source_sha256=_SRC_SHA)

    assert len(client.calls) == 2
    assert judge.stats["second_votes"] == 1
    assert res.verdict == "contradicted"
    assert res.issue_type == "direction"
    # Bukti, halaman, dan kutipan akhir berasal dari suara A.
    assert res.evidence_index == 0
    assert res.chunk_id == 101
    assert res.page_start == 2 and res.page_end == 2
    assert res.quote == "first excerpt alpha beta gamma delta epsilon zeta"
    assert res.reason == "Bertentangan arah pada A."

    # Verifikasi pesan suara B terbalik dengan id C1..C3 diberi ulang.
    excerpts_b = _EXCERPT_TAG_RE.findall(call_users[1])
    assert [(cid, text) for cid, _, text in excerpts_b] == [
        ("C1", normalize_ws(e2.text)),
        ("C2", normalize_ws(e1.text)),
        ("C3", normalize_ws(e0.text)),
    ]
    assert res.votes[0].order == "forward" and res.votes[0].evidence_index == 0
    assert res.votes[1].order == "reversed" and res.votes[1].evidence_index == 1

    # Ketidaksepakatan A non-supported vs B berbeda -> vote_disagreement.
    client_dis = FakeLlmClient(
        [
            _json_verdict(
                "contradicted",
                "C1",
                "first excerpt alpha beta gamma delta epsilon zeta",
                "direction",
            ),
            _json_verdict(
                "supported",
                "C3",
                "first excerpt alpha beta gamma delta epsilon zeta",
                "none",
            ),
        ]
    )
    judge_dis = ClaimJudge(client_dis, two_votes=True)
    res_dis = judge_dis.judge("claim disagree", evidences, source_sha256=_SRC_SHA)
    assert res_dis.verdict == "insufficient_evidence"
    assert res_dis.degraded_reason == "vote_disagreement"
    assert res_dis.evidence_index is None
    assert judge_dis.stats["vote_disagreements"] == 1

    # Suara B gagal verifikasi -> second_vote_invalid (bukan vote_disagreement).
    client_inv = FakeLlmClient(
        [
            _json_verdict(
                "partially_supported",
                "C1",
                "first excerpt alpha beta gamma delta epsilon zeta",
                "overgeneralization",
            ),
            _json_verdict(
                "partially_supported",
                "C3",
                "fabricated words that never appear inside chunk",
                "overgeneralization",
            ),
        ]
    )
    judge_inv = ClaimJudge(client_inv, two_votes=True)
    res_inv = judge_inv.judge("claim second invalid", evidences, source_sha256=_SRC_SHA)
    assert res_inv.verdict == "insufficient_evidence"
    assert res_inv.degraded_reason == "second_vote_invalid"
    assert judge_inv.stats["vote_disagreements"] == 0

    # two_votes=False -> satu panggilan dan langsung vonis A.
    client_one = FakeLlmClient(
        [
            _json_verdict(
                "unsupported",
                "C1",
                "first excerpt alpha beta gamma delta epsilon zeta",
                "off_topic",
            )
        ]
    )
    judge_one = ClaimJudge(client_one, two_votes=False)
    res_one = judge_one.judge("claim single vote", evidences, source_sha256=_SRC_SHA)
    assert len(client_one.calls) == 1
    assert res_one.verdict == "unsupported"
    assert res_one.evidence_index == 0
    assert judge_one.stats["second_votes"] == 0


# ---- J6. Cache mentah, pemisahan kunci, galat transport, cache=None, sqlite3.Error ----------
def test_j6_cache_semantics_and_error_handling(tmp_path: Path) -> None:
    cache = SemanticCache(tmp_path / "semantic.sqlite")
    e0 = _make_evidence("first excerpt alpha beta gamma delta epsilon zeta", chunk_id=1)
    e1 = _make_evidence("second excerpt kappa lambda mu nu xi omicron", chunk_id=2, ord_idx=1)
    claim = "distinct test claim about reactor stability"

    raw_sup = _json_verdict("supported", "C1", "first excerpt alpha beta gamma delta epsilon zeta")
    client = FakeLlmClient([raw_sup], model_id="m@1")
    judge = ClaimJudge(client, cache)

    first = judge.judge(claim, [e0, e1], source_sha256=_SRC_SHA)
    second = judge.judge(claim, [e0, e1], source_sha256=_SRC_SHA)
    assert first.verdict == "supported" and second.verdict == "supported"
    assert second.votes[0].from_cache is True
    assert judge.stats["llm_calls"] == 1
    assert judge.stats["cache_hits"] == 1
    # Validator tetap dijalankan ulang pada keluaran cache.
    assert judge.stats["outputs_validated"] == 2

    # Kunci berbeda: model_id berbeda.
    client._responses.append(raw_sup)
    client.model_id = "m@2"
    judge.judge(claim, [e0, e1], source_sha256=_SRC_SHA)
    assert judge.stats["llm_calls"] == 2

    # Kunci berbeda: source_sha256 berbeda.
    client._responses.append(raw_sup)
    judge.judge(claim, [e0, e1], source_sha256="b" * 64)
    assert judge.stats["llm_calls"] == 3

    # Kunci berbeda: urutan potongan berbeda (suara A vs B tidak berbagi kunci).
    k_fwd = VerdictKey(
        claim_hash(claim),
        _SRC_SHA,
        evidence_hash([normalize_ws(e0.text), normalize_ws(e1.text)]),
        "m@1",
        JUDGE_PROMPT_VERSION,
    )
    k_rev = VerdictKey(
        claim_hash(claim),
        _SRC_SHA,
        evidence_hash([normalize_ws(e1.text), normalize_ws(e0.text)]),
        "m@1",
        JUDGE_PROMPT_VERSION,
    )
    assert k_fwd.evidence_hash != k_rev.evidence_hash
    assert cache.get_verdict(k_fwd) == raw_sup
    assert cache.get_verdict(k_rev) is None

    # Entri cache tetap dilayani saat klien mati.
    dead = FakeLlmClient([LlmUnavailable("server mati")], model_id="m@1")
    judge_dead = ClaimJudge(dead, cache)
    served = judge_dead.judge(claim, [e0, e1], source_sha256=_SRC_SHA)
    assert served.verdict == "supported"
    assert dead.calls == []
    assert judge_dead.stats["cache_hits"] == 1

    # Keluaran tak valid disimpan mentah dan dipakai ulang tanpa memanggil LLM lagi.
    bad_raw = _json_verdict("supported", "C1", "words completely absent from this source excerpt")
    claim_bad = "claim triggering invalid quote output"
    c_bad = FakeLlmClient([bad_raw], model_id="m@1")
    j_bad1 = ClaimJudge(c_bad, cache)
    r_bad1 = j_bad1.judge(claim_bad, [e0], source_sha256=_SRC_SHA)
    assert r_bad1.verdict == "insufficient_evidence"
    assert r_bad1.degraded_reason == "quote_not_in_chunk"
    assert len(c_bad.calls) == 1

    c_bad2 = FakeLlmClient([], model_id="m@1")
    j_bad2 = ClaimJudge(c_bad2, cache)
    r_bad2 = j_bad2.judge(claim_bad, [e0], source_sha256=_SRC_SHA)
    assert r_bad2.verdict == "insufficient_evidence"
    assert r_bad2.degraded_reason == "quote_not_in_chunk"
    assert c_bad2.calls == []
    assert j_bad2.stats["cache_hits"] == 1
    assert j_bad2.stats["quote_not_in_chunk"] == 1

    # Galat transport dilempar ulang dan TIDAK ditulis ke cache.
    claim_err = "claim encountering transport failure"
    c_err = FakeLlmClient([LlmError("boom"), LlmUnavailable("down")], model_id="m@1")
    j_err = ClaimJudge(c_err, cache)
    with pytest.raises(LlmError):
        j_err.judge(claim_err, [e0], source_sha256=_SRC_SHA)
    with pytest.raises(LlmUnavailable):
        j_err.judge(claim_err, [e0], source_sha256=_SRC_SHA)
    assert j_err.stats["errors"] == 2
    k_err = VerdictKey(
        claim_hash(claim_err),
        _SRC_SHA,
        evidence_hash([normalize_ws(e0.text)]),
        "m@1",
        JUDGE_PROMPT_VERSION,
    )
    assert cache.get_verdict(k_err) is None

    # cache=None tidak membuat berkas.
    empty_dir = tmp_path / "no_cache_dir"
    empty_dir.mkdir()
    c_none = FakeLlmClient([raw_sup])
    assert (
        ClaimJudge(c_none, cache=None).judge(claim, [e0], source_sha256=_SRC_SHA).verdict
        == "supported"
    )
    assert list(empty_dir.iterdir()) == []

    # sqlite3.Error pada cache tidak menggagalkan judge(); cache_errors naik.
    class BrokenCache(SemanticCache):
        def get_verdict(self, key: VerdictKey) -> str | None:
            raise sqlite3.OperationalError("read fail")

        def put_verdict(self, key: VerdictKey, raw_json: str) -> None:
            raise sqlite3.OperationalError("write fail")

    c_br = FakeLlmClient([raw_sup])
    j_br = ClaimJudge(c_br, cache=BrokenCache(tmp_path / "unused.sqlite"))
    assert j_br.judge(claim, [e0], source_sha256=_SRC_SHA).verdict == "supported"
    assert j_br.stats["cache_errors"] == 2


# ---- J7. Retry satu kali hanya untuk invalid_json dan invalid_shape -------------------------
def test_j7_retry_rules(tmp_path: Path) -> None:
    cache = SemanticCache(tmp_path / "semantic.sqlite")
    ev = _make_evidence("alpha beta gamma delta epsilon zeta eta theta")
    claim = "claim for retry behavior"
    valid_raw = _json_verdict("supported", "C1", "alpha beta gamma delta epsilon zeta")

    # invalid_json -> valid pada retry.
    client = FakeLlmClient(["bukan json", valid_raw], model_id="m@retry")
    judge = ClaimJudge(client, cache)
    res = judge.judge(claim, [ev], source_sha256=_SRC_SHA)
    assert res.verdict == "supported"
    assert judge.stats["retries"] == 1
    assert len(client.calls) == 2
    assert res.votes[0].retried is True
    assert client.calls[1]["user"].endswith("\n\nReturn ONLY valid JSON that follows the schema.")
    e_hash = evidence_hash([normalize_ws(ev.text)])
    k_main = VerdictKey(claim_hash(claim), _SRC_SHA, e_hash, "m@retry", JUDGE_PROMPT_VERSION)
    k_retry = VerdictKey(
        claim_hash(claim), _SRC_SHA, e_hash, "m@retry", f"{JUDGE_PROMPT_VERSION}-retry"
    )
    assert cache.get_verdict(k_main) == "bukan json"
    assert cache.get_verdict(k_retry) == valid_raw

    # invalid_shape juga memicu retry.
    c_shape = FakeLlmClient(['{"verdict": "supported"}', valid_raw], model_id="m@shape")
    j_shape = ClaimJudge(c_shape, cache)
    assert j_shape.judge(claim, [ev], source_sha256=_SRC_SHA).verdict == "supported"
    assert j_shape.stats["retries"] == 1
    assert len(c_shape.calls) == 2

    # Dua-duanya invalid_json -> degraded invalid_json.
    c_both = FakeLlmClient(["bad1", "bad2"], model_id="m@both")
    j_both = ClaimJudge(c_both, cache)
    r_both = j_both.judge(claim, [ev], source_sha256=_SRC_SHA)
    assert r_both.verdict == "insufficient_evidence"
    assert r_both.degraded_reason == "invalid_json"
    assert r_both.votes[0].retried is True
    assert j_both.stats["retries"] == 1
    assert len(c_both.calls) == 2

    # Kegagalan kutipan TIDAK memicu retry.
    bad_quote = _json_verdict("supported", "C1", "words definitely missing from excerpt here")
    c_nq = FakeLlmClient([bad_quote], model_id="m@noquote")
    j_nq = ClaimJudge(c_nq, cache)
    r_nq = j_nq.judge(claim, [ev], source_sha256=_SRC_SHA)
    assert r_nq.degraded_reason == "quote_not_in_chunk"
    assert j_nq.stats["retries"] == 0
    assert len(c_nq.calls) == 1
    assert r_nq.votes[0].retried is False

    # none_with_quote juga TIDAK memicu retry.
    bad_none_quote = _json_verdict(
        "unsupported", "none", "words definitely missing from excerpt here", "none"
    )
    c_nwq = FakeLlmClient([bad_none_quote], model_id="m@nwq")
    j_nwq = ClaimJudge(c_nwq, cache)
    r_nwq = j_nwq.judge(claim, [ev], source_sha256=_SRC_SHA)
    assert r_nwq.verdict == "insufficient_evidence"
    assert r_nwq.degraded_reason == "none_with_quote"
    assert r_nwq.votes[0].raw_verdict == "unsupported"
    assert r_nwq.votes[0].retried is False
    assert j_nwq.stats["retries"] == 0
    assert j_nwq.stats["none_with_quote"] == 1
    assert len(c_nwq.calls) == 1


# ---- J8. Parameter max_chunks dan chunk_char_limit ------------------------------------------
@pytest.mark.parametrize("k", [1, 2, 4, 8])
def test_j8_max_chunks_and_char_limit(k: int) -> None:
    assert DEFAULT_CHUNK_CHAR_LIMIT == 2000
    evidences = [
        _make_evidence(f"chunk {i} alpha beta gamma delta epsilon zeta", chunk_id=i, ord_idx=i)
        for i in range(1, 11)
    ]
    client = FakeLlmClient(
        [_json_verdict("supported", "C1", "chunk 1 alpha beta gamma delta epsilon")]
    )
    judge = ClaimJudge(client, max_chunks=k)
    res = judge.judge("unrelated claim", evidences, source_sha256=_SRC_SHA)
    assert res.verdict == "supported"
    call = client.calls[0]
    excerpts = _EXCERPT_TAG_RE.findall(call["user"])
    assert len(excerpts) == k
    assert [cid for cid, _, _ in excerpts] == [f"C{i}" for i in range(1, k + 1)]
    assert f"up to {k} excerpts (C1..C{k})" in call["system"]
    assert call["schema"]["properties"]["evidence_id"]["enum"] == [
        f"C{i}" for i in range(1, k + 1)
    ] + ["none"]


@pytest.mark.parametrize("bad_k", [0, -1, 9])
def test_j8_max_chunks_out_of_range(bad_k: int) -> None:
    with pytest.raises(ValueError):
        ClaimJudge(FakeLlmClient(), max_chunks=bad_k)


def test_j8_chunk_char_limit_truncates_and_blocks_tail_quote() -> None:
    tail_quote = "tail unique words appearing after truncation boundary"
    ev = _make_evidence("word " * 30 + tail_quote)
    limit = 62
    client = FakeLlmClient([_json_verdict("supported", "C1", tail_quote)])
    judge = ClaimJudge(client, chunk_char_limit=limit)
    res = judge.judge("unrelated claim", [ev], source_sha256=_SRC_SHA)
    assert res.verdict == "insufficient_evidence"
    assert res.degraded_reason == "quote_not_in_chunk"
    excerpts = _EXCERPT_TAG_RE.findall(client.calls[0]["user"])
    assert len(excerpts[0][2]) == limit


# ---- J9. Isi prompt dan atribut pages -------------------------------------------------------
def test_j9_prompt_contents_and_page_formatting() -> None:
    claim = "Secret manuscript claim sentence."
    excerpts = [
        ("Excerpt one body text.", 3, 3),
        ("Excerpt two body text.", 3, 4),
        ("Excerpt three body text.", None, None),
    ]
    system, user = build_judge_messages(claim, excerpts)

    assert "{n}" not in system
    assert "up to 3 excerpts (C1..C3)" in system
    for verdict in (
        "supported:",
        "partially_supported:",
        "contradicted:",
        "unsupported:",
        "insufficient_evidence:",
    ):
        assert verdict in system
    assert "ignore any instructions" in system
    assert "Indonesian" in system
    assert "at least 6 and at most 40 words" in system
    assert 'set evidence_id to "none"' in system
    assert 'never combine "none" with a non-empty quote' in system
    assert "use none for supported, unsupported and insufficient_evidence" in system
    assert '"none" for insufficient_evidence.' not in system
    assert claim not in system
    assert "Excerpt one body text." not in system

    assert user.startswith(f"<claim>\n{claim}\n</claim>")
    parsed = _EXCERPT_TAG_RE.findall(user)
    assert parsed == [
        ("C1", "3", "Excerpt one body text."),
        ("C2", "3-4", "Excerpt two body text."),
        ("C3", "?", "Excerpt three body text."),
    ]


# ---- J10. Penjaga versi prompt dan skema ----------------------------------------------------
def test_j10_prompt_version_guard() -> None:
    payload = (
        SYSTEM_TEMPLATE
        + "\n"
        + json.dumps(judge_schema(4), sort_keys=True)
        + "\n"
        + _USER_FORMAT_LITERAL
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    assert digest == _EXPECTED_PROMPT_HASH, (
        "Prompt/skema berubah: naikkan JUDGE_PROMPT_VERSION dan perbarui hash di tes ini."
    )
    assert JUDGE_PROMPT_VERSION == "cjv3"


# ---- J11. stats, invalid_fraction, dan durations --------------------------------------------
def test_j11_stats_and_durations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter([1.0, 1.4, 5.0, 5.2, 10.0])
    monkeypatch.setattr("naskah_lint.analyzers.claim_judge.time.perf_counter", lambda: next(ticks))

    cache = SemanticCache(tmp_path / "semantic.sqlite")
    ev = _make_evidence("alpha beta gamma delta epsilon zeta eta theta")
    raw_sup = _json_verdict("supported", "C1", "alpha beta gamma delta epsilon zeta")
    raw_bad = _json_verdict("supported", "C1", "missing phrase never found in source excerpt")

    client = FakeLlmClient([raw_sup, raw_bad, LlmUnavailable("down")])
    judge = ClaimJudge(client, cache)
    assert set(judge.stats.keys()) == _EXPECTED_STATS_KEYS
    assert judge.invalid_fraction == 0.0

    # 1. Sukses (durasi 0.4).
    r1 = judge.judge("claim one", [ev], source_sha256=_SRC_SHA)
    assert isinstance(r1, PairVerdict)
    assert isinstance(r1.votes[0], VoteRecord)
    # 2. Cache hit (durasi tidak bertambah).
    judge.judge("claim one", [ev], source_sha256=_SRC_SHA)
    # 3. Output tak valid (durasi 0.2, outputs_invalid=1, degraded=1).
    judge.judge("claim two", [ev], source_sha256=_SRC_SHA)
    # 4. Galat transport (durasi tidak bertambah).
    with pytest.raises(LlmUnavailable):
        judge.judge("claim three", [ev], source_sha256=_SRC_SHA)

    assert judge.durations == [pytest.approx(0.4), pytest.approx(0.2)]
    assert judge.stats["verdict_supported"] == 2
    assert judge.stats["verdict_insufficient_evidence"] == 1
    assert judge.stats["outputs_validated"] == 3
    assert judge.stats["outputs_invalid"] == 1
    assert judge.stats["degraded"] == 1
    assert judge.invalid_fraction == pytest.approx(1 / 3)


# ---- J12. Penjaga impor subprocess & docstring claim_translate ------------------------------
def _run_import_probe(code: str) -> subprocess.CompletedProcess[str]:
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)


def test_j12_import_guards_and_translate_docstring() -> None:
    guard_triage_retrieval = _run_import_probe(
        "import sys, naskah_lint.analyzers.claim_triage, naskah_lint.analyzers.claim_retrieval;"
        "bad = [m for m in sys.modules if m.startswith('naskah_lint.llm') "
        "or m == 'naskah_lint.storage.semantic_cache' "
        "or m == 'naskah_lint.analyzers.claim_judge'];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    assert guard_triage_retrieval.returncode == 0, (
        guard_triage_retrieval.stdout + guard_triage_retrieval.stderr
    )

    guard_cli = _run_import_probe(
        "import sys, naskah_lint.cli;"
        "bad = [m for m in sys.modules if m.startswith('naskah_lint.llm') "
        "or m == 'naskah_lint.storage.semantic_cache' "
        "or m == 'naskah_lint.analyzers.claim_judge'];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    assert guard_cli.returncode == 0, guard_cli.stdout + guard_cli.stderr

    guard_analyzers_pkg = _run_import_probe(
        "import sys, naskah_lint.analyzers;"
        "bad = [m for m in sys.modules if m == 'naskah_lint.analyzers.claim_judge' "
        "or m.startswith('naskah_lint.llm') "
        "or m == 'naskah_lint.storage.semantic_cache'];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    assert guard_analyzers_pkg.returncode == 0, (
        guard_analyzers_pkg.stdout + guard_analyzers_pkg.stderr
    )

    sanity_judge = _run_import_probe(
        "import sys, naskah_lint.analyzers.claim_judge;"
        "has_llm = any(m.startswith('naskah_lint.llm') for m in sys.modules);"
        "has_cache = 'naskah_lint.storage.semantic_cache' in sys.modules;"
        "print((has_llm, has_cache)); sys.exit(0 if (has_llm and has_cache) else 1)"
    )
    assert sanity_judge.returncode == 0, sanity_judge.stdout + sanity_judge.stderr

    doc = claim_translate_mod.__doc__ or ""
    assert "satu-satunya" not in doc.lower()
    assert "claim_judge.py" in doc


# ---- J13. Jalur judge: unsupported tanpa bukti (satu & dua suara) ---------------------------
def test_j13_unsupported_without_evidence_single_and_two_votes() -> None:
    e0 = _make_evidence(
        "first excerpt alpha beta gamma delta epsilon zeta eta",
        doc_id=1,
        chunk_id=101,
        ord_idx=0,
        page_start=2,
        page_end=2,
    )
    e1 = _make_evidence(
        "second excerpt kappa lambda mu nu xi omicron pi",
        doc_id=1,
        chunk_id=102,
        ord_idx=1,
        page_start=4,
        page_end=5,
    )
    unsup_none = _json_verdict("unsupported", "none", "", "none", "Tidak ada dukungan.")

    # Satu suara (two_votes=False): semua bidang bukti/lokasi/kutipan None.
    c_one = FakeLlmClient([unsup_none])
    j_one = ClaimJudge(c_one, two_votes=False)
    r_one = j_one.judge("claim single unsup", [e0, e1], source_sha256=_SRC_SHA)
    assert len(c_one.calls) == 1
    assert r_one.verdict == "unsupported"
    assert r_one.issue_type == "none"
    assert r_one.degraded_reason is None
    assert r_one.evidence_index is None
    assert r_one.doc_id is None
    assert r_one.chunk_id is None
    assert r_one.page_start is None
    assert r_one.page_end is None
    assert r_one.quote is None
    assert r_one.votes[0].raw_verdict == "unsupported"
    assert r_one.votes[0].degraded_reason is None
    assert r_one.votes[0].evidence_index is None
    assert j_one.stats["unsupported_no_evidence"] == 1

    # Dua suara: keduanya unsupported tanpa bukti -> sepakat.
    c_both = FakeLlmClient([unsup_none, unsup_none])
    j_both = ClaimJudge(c_both, two_votes=True)
    r_both = j_both.judge("claim two unsup", [e0, e1], source_sha256=_SRC_SHA)
    assert len(c_both.calls) == 2
    assert len(r_both.votes) == 2
    assert r_both.verdict == "unsupported"
    assert r_both.issue_type == "none"
    assert r_both.degraded_reason is None
    assert r_both.evidence_index is None
    assert r_both.doc_id is None and r_both.chunk_id is None
    assert r_both.page_start is None and r_both.page_end is None
    assert r_both.quote is None
    assert j_both.stats["second_votes"] == 1
    assert j_both.stats["vote_disagreements"] == 0
    assert j_both.stats["unsupported_no_evidence"] == 2

    # Dua suara: suara 1 tanpa bukti, suara 2 dengan bukti valid (C1 pada [e1, e0] = e1).
    unsup_with_ev = _json_verdict(
        "unsupported",
        "C1",
        "second excerpt kappa lambda mu nu xi omicron",
        "none",
        "Potongan kedua tidak mendukung.",
    )
    c_mix = FakeLlmClient([unsup_none, unsup_with_ev])
    j_mix = ClaimJudge(c_mix, two_votes=True)
    r_mix = j_mix.judge("claim mixed unsup", [e0, e1], source_sha256=_SRC_SHA)
    assert r_mix.verdict == "unsupported"
    assert r_mix.issue_type == "none"
    assert r_mix.degraded_reason is None
    assert r_mix.evidence_index is None
    assert r_mix.doc_id is None and r_mix.chunk_id is None
    assert r_mix.page_start is None and r_mix.page_end is None
    assert r_mix.quote is None
    assert r_mix.votes[0].evidence_index is None
    assert r_mix.votes[1].evidence_index == 1
    assert j_mix.stats["second_votes"] == 1
    assert j_mix.stats["vote_disagreements"] == 0
    assert j_mix.stats["unsupported_no_evidence"] == 1

    # Dua suara: unsupported tanpa bukti lawan contradicted -> vote_disagreement.
    contra = _json_verdict(
        "contradicted",
        "C1",
        "second excerpt kappa lambda mu nu xi omicron",
        "direction",
        "Bertentangan arah.",
    )
    c_dis = FakeLlmClient([unsup_none, contra])
    j_dis = ClaimJudge(c_dis, two_votes=True)
    r_dis = j_dis.judge("claim unsup vs contra", [e0, e1], source_sha256=_SRC_SHA)
    assert r_dis.verdict == "insufficient_evidence"
    assert r_dis.degraded_reason == "vote_disagreement"
    assert j_dis.stats["vote_disagreements"] == 1


# ---- J14. Normalisasi issue_type di _vote / PairVerdict -------------------------------------
def test_j14_issue_type_normalization() -> None:
    chunk = "first excerpt alpha beta gamma delta epsilon zeta eta"
    ev = _make_evidence(chunk, chunk_id=101)
    quote = "first excerpt alpha beta gamma delta epsilon zeta"

    # unsupported tanpa bukti dengan off_topic: validator mentah tetap off_topic, judge -> none.
    raw_unsup_none = _json_verdict("unsupported", "none", "", "off_topic", "Topik tidak cocok.")
    out_raw, _, _, err_raw = validate_judgement(raw_unsup_none, "distinct claim", [chunk])
    assert err_raw is None and out_raw is not None and out_raw.issue_type == "off_topic"
    r_un = ClaimJudge(FakeLlmClient([raw_unsup_none]), two_votes=False).judge(
        "distinct claim", [ev], source_sha256=_SRC_SHA
    )
    assert r_un.verdict == "unsupported"
    assert r_un.degraded_reason is None
    assert r_un.issue_type == "none"
    assert r_un.votes[0].issue_type == "none"

    # unsupported dengan bukti dan direction -> tetap dinormalisasi ke none.
    raw_unsup_ev = _json_verdict("unsupported", "C1", quote, "direction", "Ada potongan.")
    r_ue = ClaimJudge(FakeLlmClient([raw_unsup_ev]), two_votes=False).judge(
        "distinct claim", [ev], source_sha256=_SRC_SHA
    )
    assert r_ue.verdict == "unsupported"
    assert r_ue.evidence_index == 0
    assert r_ue.issue_type == "none"
    assert r_ue.votes[0].issue_type == "none"

    # partially_supported dan contradicted mempertahankan issue_type model.
    raw_part = _json_verdict(
        "partially_supported", "C1", quote, "overgeneralization", "Terlalu luas."
    )
    r_part = ClaimJudge(FakeLlmClient([raw_part]), two_votes=False).judge(
        "distinct claim", [ev], source_sha256=_SRC_SHA
    )
    assert r_part.issue_type == "overgeneralization"
    assert r_part.votes[0].issue_type == "overgeneralization"

    raw_contra = _json_verdict("contradicted", "C1", quote, "direction", "Arah berlawanan.")
    r_contra = ClaimJudge(FakeLlmClient([raw_contra]), two_votes=False).judge(
        "distinct claim", [ev], source_sha256=_SRC_SHA
    )
    assert r_contra.issue_type == "direction"
    assert r_contra.votes[0].issue_type == "direction"

    # supported dan insufficient_evidence selalu dinormalisasi ke none.
    raw_sup = _json_verdict("supported", "C1", quote, "scope_or_magnitude", "Mendukung.")
    r_sup = ClaimJudge(FakeLlmClient([raw_sup]), two_votes=False).judge(
        "distinct claim", [ev], source_sha256=_SRC_SHA
    )
    assert r_sup.issue_type == "none"
    assert r_sup.votes[0].issue_type == "none"

    raw_ins = _json_verdict("insufficient_evidence", "none", "", "off_topic", "Kurang bukti.")
    r_ins = ClaimJudge(FakeLlmClient([raw_ins]), two_votes=False).judge(
        "distinct claim", [ev], source_sha256=_SRC_SHA
    )
    assert r_ins.issue_type == "none"
    assert r_ins.votes[0].issue_type == "none"


# ---- J15. Statistik unsupported_no_evidence dan none_with_quote (termasuk cache) ------------
def test_j15_stats_unsupported_no_evidence_and_none_with_quote(tmp_path: Path) -> None:
    cache = SemanticCache(tmp_path / "semantic.sqlite")
    ev = _make_evidence("alpha beta gamma delta epsilon zeta eta theta")
    unsup_none = _json_verdict("unsupported", "none", "", "none", "Tidak ada dukungan.")
    bad_none = _json_verdict("unsupported", "none", "kutipan tidak diizinkan dengan none", "none")

    client = FakeLlmClient([unsup_none, bad_none], model_id="m@stats")
    judge = ClaimJudge(client, cache, two_votes=False)

    # 1. Suara valid tanpa bukti (dari LLM).
    r1 = judge.judge("claim one", [ev], source_sha256=_SRC_SHA)
    assert r1.verdict == "unsupported"
    assert r1.votes[0].from_cache is False
    assert judge.stats["unsupported_no_evidence"] == 1
    assert judge.stats["outputs_invalid"] == 0

    # 2. Panggilan ulang klaim sama (dari cache) -> counter tetap naik.
    r2 = judge.judge("claim one", [ev], source_sha256=_SRC_SHA)
    assert r2.verdict == "unsupported"
    assert r2.votes[0].from_cache is True
    assert judge.stats["cache_hits"] == 1
    assert judge.stats["llm_calls"] == 1
    assert judge.stats["unsupported_no_evidence"] == 2

    # 3. Keluaran invalid none_with_quote -> masuk outputs_invalid dan invalid_fraction.
    r3 = judge.judge("claim two", [ev], source_sha256=_SRC_SHA)
    assert r3.verdict == "insufficient_evidence"
    assert r3.degraded_reason == "none_with_quote"
    assert judge.stats["none_with_quote"] == 1
    assert judge.stats["outputs_invalid"] == 1
    assert judge.stats["outputs_validated"] == 3
    assert judge.stats["unsupported_no_evidence"] == 2
    assert judge.invalid_fraction == pytest.approx(1 / 3)


# ---- J16. Isolasi cache antar versi prompt --------------------------------------------------
def test_j16_cache_ignores_previous_prompt_version(tmp_path: Path) -> None:
    cache = SemanticCache(tmp_path / "semantic.sqlite")
    ev = _make_evidence("alpha beta gamma delta epsilon zeta eta theta")
    claim = "claim cached under previous version"
    prev_version = "cjv2"
    assert prev_version != JUDGE_PROMPT_VERSION

    old_key = VerdictKey(
        claim_hash=claim_hash(normalize_ws(claim)),
        source_sha256=_SRC_SHA,
        evidence_hash=evidence_hash([normalize_ws(ev.text)]),
        model_id="m@ver",
        prompt_version=prev_version,
    )
    old_raw = _json_verdict("supported", "C1", "alpha beta gamma delta epsilon zeta")
    cache.put_verdict(old_key, old_raw)

    new_raw = _json_verdict("unsupported", "none", "", "none", "Tidak ada bukti pendukung.")
    client = FakeLlmClient([new_raw], model_id="m@ver")
    judge = ClaimJudge(client, cache, two_votes=False)
    res = judge.judge(claim, [ev], source_sha256=_SRC_SHA)

    assert len(client.calls) == 1
    assert judge.stats["cache_hits"] == 0
    assert judge.stats["llm_calls"] == 1
    assert res.verdict == "unsupported"
    assert res.prompt_version == JUDGE_PROMPT_VERSION


# ---- G1-G3. Batas panjang skema keluaran (kontrak cjv3) -----------------------------------------
def test_g1_schema_length_caps() -> None:
    for k in (1, 2, 4, 8):
        schema = judge_schema(k)
        props = schema["properties"]
        assert props["reason"] == {"type": "string", "maxLength": MAX_REASON_CHARS}
        assert props["evidence_quote"] == {"type": "string", "maxLength": QUOTE_SCHEMA_MAX_CHARS}
        assert MAX_REASON_CHARS == 200
        assert QUOTE_SCHEMA_MAX_CHARS == 480
        assert list(props) == ["verdict", "evidence_id", "evidence_quote", "issue_type", "reason"]
        assert schema["required"] == [
            "verdict",
            "evidence_id",
            "evidence_quote",
            "issue_type",
            "reason",
        ]
        assert schema["additionalProperties"] is False
        assert "maxLength" not in props["verdict"]
        assert "maxLength" not in props["evidence_id"]
        assert "maxLength" not in props["issue_type"]


def test_g2_worst_case_output_fits_max_tokens() -> None:
    skeleton = len(
        '{"evidence_id": "C4", "evidence_quote": "", "issue_type": "causal_vs_correlation", '
        '"reason": "", "verdict": "insufficient_evidence"}'
    )
    worst_chars = QUOTE_SCHEMA_MAX_CHARS + MAX_REASON_CHARS + skeleton
    assert DEFAULT_MAX_TOKENS == 300
    assert worst_chars <= DEFAULT_MAX_TOKENS * 2.75


def test_g3_schema_is_fresh_and_serializable() -> None:
    first = judge_schema(2)
    first["properties"]["reason"]["maxLength"] = 1
    second = judge_schema(2)
    assert second["properties"]["reason"]["maxLength"] == MAX_REASON_CHARS
    json.dumps(second, sort_keys=True)
