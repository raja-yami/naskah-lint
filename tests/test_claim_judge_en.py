"""Varian prompt ``cjv3-en``: hanya bahasa ``reason`` yang berbeda, ``cjv3`` tidak berubah.

Tes ini sengaja terpisah dari ``test_claim_judge.py`` dan tidak menyentuh asersi hash ``cjv3``.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from naskah_lint.analyzers import claim_judge as cj
from naskah_lint.analyzers.claim_judge import (
    JUDGE_PROMPT_VERSION,
    JUDGE_PROMPT_VERSION_EN,
    SYSTEM_TEMPLATE,
    SYSTEM_TEMPLATE_EN,
    ClaimJudge,
    build_judge_messages,
)
from naskah_lint.analyzers.claim_retrieval import Evidence
from naskah_lint.llm.client import LlmHealth
from naskah_lint.storage.semantic_cache import (
    SemanticCache,
    VerdictKey,
    claim_hash,
    evidence_hash,
)
from naskah_lint.textutils import normalize_ws

SRC_SHA = "b" * 64
EXCERPT = (
    "The authors report that the drug reduced systolic blood pressure by twelve points in "
    "adults after eight weeks of follow up in the treatment group."
)
CLAIM = "The drug increased systolic blood pressure in adults after eight weeks."
REASON_EN = "The source reports the opposite direction."


def _evidence() -> Evidence:
    return Evidence(
        doc_id=1, chunk_id=1, ord=0, path="smith-2020.pdf", page_start=1, page_end=1,
        text=EXCERPT, score=1.0, flags=(),
    )  # fmt: skip


class RecordingClient:
    """Klien tiruan yang merekam prompt sistem dan selalu menjawab ``contradicted``."""

    provider = "fake"
    model = "fake-1"

    def __init__(self, responses: list[str] | None = None) -> None:
        self.systems: list[str] = []
        self._responses = list(responses or [])

    @property
    def model_id(self) -> str:
        return "fake-1"

    def health(self) -> LlmHealth:
        return LlmHealth(True, True, "fake-1")

    def chat_json(
        self, system: str, user: str, schema: dict[str, Any], *, max_tokens: int = 300
    ) -> str:
        self.systems.append(system)
        if self._responses:
            return self._responses.pop(0)
        quote = " ".join(EXCERPT.split()[:9])
        return json.dumps(
            {
                "verdict": "contradicted",
                "evidence_id": "C1",
                "evidence_quote": quote,
                "issue_type": "direction",
                "reason": REASON_EN,
            }
        )


# ---- templat dan konstanta ------------------------------------------------------------------


def test_cjv3_constants_and_template_are_untouched() -> None:
    assert JUDGE_PROMPT_VERSION == "cjv3"
    assert "one short sentence in Indonesian" in SYSTEM_TEMPLATE
    assert "English" not in SYSTEM_TEMPLATE.split("reason is")[1][:60]


def test_en_template_differs_only_in_reason_language() -> None:
    assert JUDGE_PROMPT_VERSION_EN == "cjv3-en"
    assert SYSTEM_TEMPLATE_EN != SYSTEM_TEMPLATE
    assert "one short sentence in English" in SYSTEM_TEMPLATE_EN
    assert SYSTEM_TEMPLATE_EN.replace("in English", "in Indonesian") == SYSTEM_TEMPLATE
    assert len(SYSTEM_TEMPLATE_EN) == len(SYSTEM_TEMPLATE) - len("Indonesian") + len("English")


def test_build_messages_picks_template_by_reason_lang() -> None:
    excerpts = [(EXCERPT, 1, 1)]
    id_system, id_user = build_judge_messages(CLAIM, excerpts)
    en_system, en_user = build_judge_messages(CLAIM, excerpts, reason_lang="en")
    assert id_system == SYSTEM_TEMPLATE.replace("{n}", "1")
    assert en_system == SYSTEM_TEMPLATE_EN.replace("{n}", "1")
    assert id_user == en_user  # klaim dan potongan sama persis; hanya prompt sistem yang beda


def test_judge_rejects_unknown_reason_lang() -> None:
    with pytest.raises(ValueError, match="reason_lang"):
        ClaimJudge(RecordingClient(), reason_lang="fr")


# ---- perilaku penilai -----------------------------------------------------------------------


def test_default_judge_stays_on_cjv3_and_en_judge_uses_cjv3_en() -> None:
    id_client, en_client = RecordingClient(), RecordingClient()
    id_result = ClaimJudge(id_client).judge(CLAIM, [_evidence()], source_sha256=SRC_SHA)
    en_result = ClaimJudge(en_client, reason_lang="en").judge(
        CLAIM, [_evidence()], source_sha256=SRC_SHA
    )
    assert id_result.prompt_version == "cjv3"
    assert en_result.prompt_version == "cjv3-en"
    assert id_client.systems[0] == SYSTEM_TEMPLATE.replace("{n}", "1")
    assert en_client.systems[0] == SYSTEM_TEMPLATE_EN.replace("{n}", "1")
    assert en_result.reason == REASON_EN


def test_semantic_cache_keeps_cjv3_and_cjv3_en_separate(tmp_path: Path) -> None:
    cache = SemanticCache(tmp_path / "sem.sqlite")
    client = RecordingClient()
    ClaimJudge(client, cache).judge(CLAIM, [_evidence()], source_sha256=SRC_SHA)
    first = len(client.systems)
    assert first >= 1
    # Bahasa Inggris tidak boleh memakai hasil cache bahasa Indonesia.
    ClaimJudge(client, cache, reason_lang="en").judge(CLAIM, [_evidence()], source_sha256=SRC_SHA)
    assert len(client.systems) > first
    after_en = len(client.systems)
    # Dan sebaliknya: masing-masing versi dipakai ulang dari cache sendiri.
    ClaimJudge(client, cache).judge(CLAIM, [_evidence()], source_sha256=SRC_SHA)
    ClaimJudge(client, cache, reason_lang="en").judge(CLAIM, [_evidence()], source_sha256=SRC_SHA)
    assert len(client.systems) == after_en

    texts = [normalize_ws(EXCERPT)]
    for version in ("cjv3", "cjv3-en"):
        key = VerdictKey(
            claim_hash=claim_hash(normalize_ws(CLAIM)),
            source_sha256=SRC_SHA,
            evidence_hash=evidence_hash(texts),
            model_id="fake-1",
            prompt_version=version,
        )
        assert cache.get_verdict(key) is not None


def test_retry_key_is_namespaced_by_prompt_version(tmp_path: Path) -> None:
    cache = SemanticCache(tmp_path / "sem.sqlite")
    quote = " ".join(EXCERPT.split()[:9])
    good = json.dumps(
        {"verdict": "contradicted", "evidence_id": "C1", "evidence_quote": quote,
         "issue_type": "direction", "reason": REASON_EN}
    )  # fmt: skip
    client = RecordingClient(["not json at all", good])
    judge = ClaimJudge(client, cache, reason_lang="en", two_votes=False)
    result = judge.judge(CLAIM, [_evidence()], source_sha256=SRC_SHA)
    assert result.verdict == "contradicted"
    key = VerdictKey(
        claim_hash=claim_hash(normalize_ws(CLAIM)),
        source_sha256=SRC_SHA,
        evidence_hash=evidence_hash([normalize_ws(EXCERPT)]),
        model_id="fake-1",
        prompt_version="cjv3-en-retry",
    )
    assert cache.get_verdict(key) is not None
    assert re.search(r"cjv3-en", cj.JUDGE_PROMPT_VERSION_EN)
