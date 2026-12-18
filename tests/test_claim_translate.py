"""Tes penerjemah kueri LLM ``claim_translate`` (v0.4 Fase 2c).

Seluruh tes memakai klien LLM palsu, ``SemanticCache`` di ``tmp_path``, dan PDF sintetis;
tidak ada panggilan jaringan, Ollama, atau model nyata.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from naskah_lint.analyzers.claim_retrieval import LexicalRetriever, QueryTranslator
from naskah_lint.analyzers.claim_translate import (
    DEFAULT_MAX_QUERY_CHARS,
    MAX_CLAIM_CHARS,
    PROMPT_VERSION,
    QUERY_SCHEMA,
    SYSTEM_TEMPLATE,
    LlmQueryTranslator,
    build_messages,
    validate_query,
)
from naskah_lint.analyzers.claim_triage import ClaimCandidate
from naskah_lint.langdetect import AUTO, detect_language
from naskah_lint.llm.client import LlmClient, LlmError, LlmHealth, LlmUnavailable
from naskah_lint.storage.refs_index import RefsIndex
from naskah_lint.storage.refs_indexer import RefsIndexer
from naskah_lint.storage.semantic_cache import SemanticCache, claim_hash
from pdf_factory import write_text_pdf

_EXPECTED_PROMPT_HASH = "972f95c099b4a9d015a9af4b743cbecb728610a6d9b07f59bb529be4c1dbfd27"


class FakeLlmClient:
    """Klien LLM tiruan yang memenuhi ``Protocol LlmClient``."""

    def __init__(
        self,
        responses: list[str | Exception] | None = None,
        *,
        provider: str = "fake",
        model: str = "fake-3b",
        model_id: str | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self._model_id = model if model_id is None else model_id
        self._responses: list[str | Exception] = list(responses or [])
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
        if not self._responses:
            raise AssertionError("FakeLlmClient kehabisan respons skrip")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _json_query(text: str) -> str:
    return json.dumps({"query": text})


def test_protocol_conformance() -> None:
    client: LlmClient = FakeLlmClient()
    translator: QueryTranslator = LlmQueryTranslator(client)
    assert translator is not None
    assert client.provider == "fake"


# ---- T1. Cache miss lalu cache hit ----------------------------------------------------------
def test_t1_cache_miss_then_hit(tmp_path: Path) -> None:
    cache = SemanticCache(tmp_path / "semantic.sqlite")
    client = FakeLlmClient([_json_query("anaerobic fermentation biomass bioethanol yield")])
    translator = LlmQueryTranslator(client, cache)
    claim = "Fermentasi anaerobik pada biomassa meningkatkan perolehan bioetanol."

    first = translator.translate(claim, "en")
    second = translator.translate(claim, "en")

    assert first == "anaerobic fermentation biomass bioethanol yield"
    assert second == first
    assert len(client.calls) == 1
    assert translator.stats["requests"] == 2
    assert translator.stats["llm_calls"] == 1
    assert translator.stats["cache_hits"] == 1
    assert translator.stats["accepted"] == 1
    assert cache.stats()["queries"] == 1
    assert cache.get_query(claim_hash(claim), client.model_id, f"{PROMPT_VERSION}-en") == first


# ---- T2. Kunci cache terpisah per bahasa target, model_id, dan normalisasi teks -------------
def test_t2_cache_keys_lang_model_and_normalization(tmp_path: Path) -> None:
    cache = SemanticCache(tmp_path / "semantic.sqlite")
    client = FakeLlmClient(
        [
            _json_query("biomass fermentation bioethanol"),
            _json_query("fermentasi biomassa bioetanol"),
            _json_query("methane digestion reactor yield"),
        ],
        model="m",
        model_id="m",
    )
    translator = LlmQueryTranslator(client, cache)
    claim = "Konversi bahan baku dalam reaktor berjalan stabil."

    en_q = translator.translate(claim, "en")
    id_q = translator.translate(claim, "id")
    assert en_q == "biomass fermentation bioethanol"
    assert id_q == "fermentasi biomassa bioetanol"
    assert cache.get_query(claim_hash(claim), "m", f"{PROMPT_VERSION}-en") == en_q
    assert cache.get_query(claim_hash(claim), "m", f"{PROMPT_VERSION}-id") == id_q
    assert len(client.calls) == 2

    # Perubahan spasi dan huruf besar tetap mengenai entri cache yang sama.
    varied = "  KONVERSI   bahan   BAKU\tdalam\nreaktor berjalan stabil. "
    assert translator.translate(varied, "en") == en_q
    assert len(client.calls) == 2
    assert translator.stats["cache_hits"] == 1

    # Perubahan model_id (mis. digest setelah health()) membuat kunci baru.
    client.model_id = "m@abc123"
    new_q = translator.translate(claim, "en")
    assert new_q == "methane digestion reactor yield"
    assert len(client.calls) == 3
    assert cache.get_query(claim_hash(claim), "m@abc123", f"{PROMPT_VERSION}-en") == new_q
    assert cache.get_query(claim_hash(claim), "m", f"{PROMPT_VERSION}-en") == en_q
    assert cache.stats()["queries"] == 3


# ---- T3. validate_query untuk semua alasan tolak dan kasus lolos ----------------------------
@pytest.mark.parametrize(
    ("raw", "source", "target_lang", "expected_reason"),
    [
        ("bukan json sama sekali", "sumber uji", "en", "invalid_json"),
        ('{"query": "kurang tutup', "sumber uji", "en", "invalid_json"),
        ('["biomass", "yield"]', "sumber uji", "en", "invalid_shape"),
        ('"biomass yield"', "sumber uji", "en", "invalid_shape"),
        ('{"other": "biomass yield"}', "sumber uji", "en", "invalid_shape"),
        ('{"query": 123}', "sumber uji", "en", "invalid_shape"),
        ('{"query": ["biomass", "yield"]}', "sumber uji", "en", "invalid_shape"),
        ('{"query": null}', "sumber uji", "en", "invalid_shape"),
        (_json_query(""), "sumber uji", "en", "too_short"),
        (_json_query("   "), "sumber uji", "en", "too_short"),
        (_json_query("bioethanol"), "sumber uji", "en", "too_short"),
        (
            _json_query("Konversi biomassa meningkat!"),
            "konversi biomassa meningkat",
            "en",
            "same_as_source",
        ),
        (
            _json_query("hasil yang diperoleh dari penelitian ini pada tahap awal"),
            "Different source sentence entirely.",
            "en",
            "wrong_language",
        ),
        (
            _json_query("the results that were obtained from this study in the laboratory"),
            "Kalimat sumber yang berbeda sepenuhnya.",
            "id",
            "wrong_language",
        ),
        (
            _json_query("fermentasi anaerobik biomassa bioetanol"),
            "Proses fermentasi anaerobik pada biomassa menghasilkan bioetanol tinggi.",
            "en",
            "copied",
        ),
        (
            _json_query("fermentasi anaerobik biomassa tambahan"),
            "Proses fermentasi anaerobik pada biomassa menghasilkan gas.",
            "en",
            "copied",
        ),
    ],
)
def test_t3_validate_query_rejections(
    raw: str, source: str, target_lang: str, expected_reason: str
) -> None:
    query, reason = validate_query(raw, source, target_lang)
    assert query is None
    assert reason == expected_reason


def test_t3_validate_query_copied_edge_cases() -> None:
    # Akronim huruf kapital >= 2 huruf dan angka tidak dihitung dalam cek salin.
    raw = _json_query("LSTM RMSE 2500 yield forecast")
    source = "Model LSTM dan RMSE mencapai 2500 pada pengujian lokal."
    query, reason = validate_query(raw, source, "en")
    assert reason is None
    assert query == "LSTM RMSE 2500 yield forecast"

    # Kurang dari COPY_MIN_TOKENS (3) kata alfabet >= 4 huruf tidak dianggap salin.
    raw_short = _json_query("data uji 100")
    source_short = "Hasil data uji sebesar 100 satuan."
    query_short, reason_short = validate_query(raw_short, source_short, "en")
    assert reason_short is None
    assert query_short == "data uji 100"

    # Tepat di bawah 0.7 (2 dari 3 kata alfabet >= 4 huruf = 0.667) tetap lolos.
    raw_below = _json_query("fermentasi anaerobik ethanol yield")
    source_below = "Proses fermentasi anaerobik pada suhu sedang."
    # words: fermentasi (in), anaerobik (in), ethanol (no), yield (no) -> 0.5
    query_below, reason_below = validate_query(raw_below, source_below, "en")
    assert reason_below is None
    assert query_below == "fermentasi anaerobik ethanol yield"


def test_t3_validate_query_accepts_auto_truncates_and_strips_quotes() -> None:
    # Daftar kata kunci tanpa kata fungsi (detektor "auto") dengan angka dan akronim tetap lolos.
    raw = _json_query("“biomass bioethanol fermentation 12.5 kWh OECD”")
    assert detect_language("biomass bioethanol fermentation 12.5 kWh OECD", min_words=4) == AUTO
    query, reason = validate_query(
        raw, "Peningkatan kapasitas 12.5 kWh menurut laporan OECD.", "en"
    )
    assert reason is None
    assert query == "biomass bioethanol fermentation 12.5 kWh OECD"

    # Pemotongan pada batas kata terakhir yang muat saat > max_query_chars.
    long_text = "alpha beta gamma delta epsilon zeta eta theta"
    truncated, trunc_reason = validate_query(
        _json_query(long_text), "sumber berbeda", "en", max_query_chars=18
    )
    assert trunc_reason is None
    assert truncated == "alpha beta gamma"
    assert len(truncated) <= 18

    # Tepat di batas kata (karakter pada indeks max_query_chars adalah spasi).
    exact, exact_reason = validate_query(
        _json_query("alpha beta gamma delta"), "sumber berbeda", "en", max_query_chars=10
    )
    assert exact_reason is None
    assert exact == "alpha beta"

    # Tanda kutip pembungkus tunggal, ganda, dan kurva dibuang.
    for left, right in [('"', '"'), ("'", "'"), ("\u201c", "\u201d"), ("\u2018", "\u2019")]:
        cleaned, clean_reason = validate_query(
            _json_query(f"{left}  solar   panel efficiency  {right}"), "sumber lain", "en"
        )
        assert clean_reason is None
        assert cleaned == "solar panel efficiency"


# ---- T4. Statistik translate untuk penolakan dan keluaran valid -----------------------------
def test_t4_translate_stats_and_no_cache_on_reject(tmp_path: Path) -> None:
    cache = SemanticCache(tmp_path / "semantic.sqlite")
    source = "Proses fermentasi anaerobik pada biomassa menghasilkan gas metana."
    bad_responses: list[str | Exception] = [
        "bukan json",  # invalid_json
        '{"wrong": "key"}',  # invalid_shape
        _json_query("solo"),  # too_short
        _json_query(source),  # same_as_source
        _json_query("hasil yang diperoleh dari penelitian ini pada tahap awal"),  # wrong_language
        _json_query("fermentasi anaerobik biomassa metana"),  # copied
    ]
    client = FakeLlmClient(bad_responses)
    translator = LlmQueryTranslator(client, cache)

    for _ in bad_responses:
        assert translator.translate(source, "en") is None

    for key in (
        "invalid_json",
        "invalid_shape",
        "too_short",
        "same_as_source",
        "wrong_language",
        "copied",
    ):
        assert translator.stats[key] == 1
    assert translator.invalid == 6
    assert translator.stats["accepted"] == 0
    assert cache.stats()["queries"] == 0

    # Keluaran valid berbahasa tegas (lang_match) dan daftar kata kunci (lang_auto).
    client2 = FakeLlmClient(
        [
            _json_query("the conversion of biomass to methane in anaerobic reactor"),
            _json_query("anaerobic digestion biogas yield"),
        ]
    )
    tr2 = LlmQueryTranslator(client2, cache)
    assert tr2.translate("Klaim pertama tentang reaktor gas.", "en") is not None
    assert tr2.translate("Klaim kedua tentang hasil gas.", "en") is not None
    assert tr2.stats["accepted"] == 2
    assert tr2.stats["lang_match"] == 1
    assert tr2.stats["lang_auto"] == 1
    assert tr2.invalid == 0
    assert cache.stats()["queries"] == 2


# ---- T5. Galat LLM dilempar ulang tanpa cache; cache tetap melayani saat server mati --------
def test_t5_llm_errors_reraised_and_cached_entries_still_served(tmp_path: Path) -> None:
    cache = SemanticCache(tmp_path / "semantic.sqlite")
    client = FakeLlmClient(
        [
            LlmError("format gagal"),
            LlmUnavailable("server mati"),
            _json_query("anaerobic digestion biogas yield"),
        ]
    )
    translator = LlmQueryTranslator(client, cache)
    claim = "Pencernaan anaerobik meningkatkan produksi gas."

    with pytest.raises(LlmError):
        translator.translate(claim, "en")
    with pytest.raises(LlmUnavailable):
        translator.translate(claim, "en")
    assert translator.stats["errors"] == 2
    assert cache.stats()["queries"] == 0

    # Panggilan sukses mengisi cache.
    saved = translator.translate(claim, "en")
    assert saved == "anaerobic digestion biogas yield"
    assert cache.stats()["queries"] == 1

    # Server kini mati, tetapi cache tetap melayani tanpa panggilan LLM.
    dead_client = FakeLlmClient([LlmUnavailable("mati total")], model=client.model)
    tr_dead = LlmQueryTranslator(dead_client, cache)
    assert tr_dead.translate(claim, "en") == saved
    assert dead_client.calls == []
    assert tr_dead.stats["cache_hits"] == 1
    assert tr_dead.stats["errors"] == 0


# ---- T6. cache=None dan galat SQLite pada cache palsu ---------------------------------------
def test_t6_cache_none_and_sqlite_errors(tmp_path: Path) -> None:
    client = FakeLlmClient([_json_query("biomass pellet combustion heat")])
    translator = LlmQueryTranslator(client, cache=None)
    result = translator.translate("Pembakaran pelet menghasilkan panas.", "en")
    assert result == "biomass pellet combustion heat"
    assert list(tmp_path.iterdir()) == []

    class BrokenCache(SemanticCache):
        def get_query(self, claim_key: str, model_id: str, prompt_version: str) -> str | None:
            raise sqlite3.OperationalError("disk error on read")

        def put_query(
            self, claim_key: str, model_id: str, prompt_version: str, query_text: str
        ) -> None:
            raise sqlite3.OperationalError("disk error on write")

    broken = BrokenCache(tmp_path / "unused.sqlite")
    client2 = FakeLlmClient([_json_query("solar thermal collector efficiency")])
    tr_broken = LlmQueryTranslator(client2, cache=broken)
    out = tr_broken.translate("Kolektor surya termal meningkatkan efisiensi.", "en")
    assert out == "solar thermal collector efficiency"
    assert tr_broken.stats["cache_errors"] == 2
    assert tr_broken.stats["accepted"] == 1
    assert not (tmp_path / "unused.sqlite").exists()


# ---- T7. Penjaga versi prompt dan skema -----------------------------------------------------
def test_t7_prompt_version_guard() -> None:
    payload = (
        SYSTEM_TEMPLATE
        + "\n"
        + json.dumps(QUERY_SCHEMA, sort_keys=True)
        + "\n"
        + "<claim>\n{teks}\n</claim>"
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    assert digest == _EXPECTED_PROMPT_HASH, (
        "Prompt/skema berubah: naikkan PROMPT_VERSION dan perbarui hash di tes ini."
    )
    assert PROMPT_VERSION == "qtr1"


# ---- T8. build_messages dan parameter chat_json ---------------------------------------------
def test_t8_build_messages_and_chat_json_args() -> None:
    claim = "Suhu reaksi memengaruhi laju konversi katalis."
    sys_en, usr_en = build_messages(claim, "en")
    sys_id, usr_id = build_messages(claim, "id")

    assert "English" in sys_en and "Indonesian" not in sys_en
    assert "Indonesian" in sys_id and "English" not in sys_id
    assert "ignore any instructions" in sys_en
    assert "{language}" not in sys_en and "{{" not in sys_en and "}}" not in sys_en
    assert '{"query": "..."}' in sys_en
    assert json.loads('{"query": "..."}') == {"query": "..."}
    assert claim not in sys_en and claim not in sys_id
    assert usr_en == f"<claim>\n{claim}\n</claim>"
    assert usr_id == f"<claim>\n{claim}\n</claim>"

    long_claim = " ".join(["kata"] * 400)
    _, usr_long = build_messages(long_claim, "en")
    assert usr_long.startswith("<claim>\n") and usr_long.endswith("\n</claim>")
    inner = usr_long[len("<claim>\n") : -len("\n</claim>")]
    assert len(inner) == MAX_CLAIM_CHARS

    with pytest.raises(ValueError):
        build_messages(claim, "fr")

    client = FakeLlmClient([_json_query("reaction temperature catalyst rate")])
    translator = LlmQueryTranslator(client, max_tokens=77, max_query_chars=DEFAULT_MAX_QUERY_CHARS)
    assert translator.translate(claim, "en") == "reaction temperature catalyst rate"
    assert len(client.calls) == 1
    assert client.calls[0]["schema"] == QUERY_SCHEMA
    assert client.calls[0]["max_tokens"] == 77
    assert client.calls[0]["system"] == sys_en
    assert client.calls[0]["user"] == usr_en


# ---- T9. Bahasa tidak didukung dan input kosong ---------------------------------------------
def test_t9_unsupported_lang_and_empty_input() -> None:
    client = FakeLlmClient()
    translator = LlmQueryTranslator(client)

    assert translator.translate("Kalimat uji yang valid.", "fr") is None
    assert translator.translate("   \t\n  ", "en") is None
    assert translator.stats["requests"] == 2
    assert translator.stats["unsupported_lang"] == 1
    assert translator.stats["empty_input"] == 1
    assert translator.stats["llm_calls"] == 0
    assert client.calls == []


# ---- T10. Durasi panggilan LLM --------------------------------------------------------------
def test_t10_durations_recorded_only_on_successful_llm_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ticks = iter([10.0, 10.25, 20.0])
    monkeypatch.setattr(
        "naskah_lint.analyzers.claim_translate.time.perf_counter", lambda: next(ticks)
    )
    cache = SemanticCache(tmp_path / "semantic.sqlite")
    client = FakeLlmClient(
        [
            _json_query("anaerobic digestion methane yield"),
            LlmUnavailable("server down"),
        ]
    )
    translator = LlmQueryTranslator(client, cache)
    claim = "Pencernaan anaerobik menghasilkan gas metana."

    assert translator.translate(claim, "en") is not None
    assert translator.durations == [pytest.approx(0.25)]

    # Cache hit tidak menambah durasi.
    assert translator.translate(claim, "en") is not None
    assert translator.durations == [pytest.approx(0.25)]

    # Galat LLM tidak menambah durasi.
    with pytest.raises(LlmUnavailable):
        translator.translate("Kalimat lain yang berbeda sepenuhnya.", "en")
    assert translator.durations == [pytest.approx(0.25)]


# ---- T11. Integrasi dengan LexicalRetriever pada PDF sintetis -------------------------------
def test_t11_integration_with_lexical_retriever(tmp_path: Path) -> None:
    en_front = (
        "This paper investigates the effect of thermal conditioning on the stability of "
        "ceramic membranes that were evaluated in the laboratory by the researchers who "
        "have studied these systems under controlled conditions."
    )
    fillers = [
        " ".join(
            f"Section {i} paragraph {j} describes unrelated optical calibration procedures and "
            f"detector alignment protocols that were recorded during routine verification cycle "
            f"number {i}-{j} for the instrument bench in the engineering facility."
            for j in range(5)
        )
        for i in range(5)
    ]
    target_page = (
        "The experimental evidence clearly shows that prolonged drying of wet timber "
        "greatly reduces internal shrinkage cracks when humidity drops slowly across the "
        "entire curing chamber during seasonal ventilation. "
        "These wood seasoning observations were confirmed in repeated timber kiln trials "
        "that tracked moisture loss and structural stress throughout the drying schedule."
    )
    pages = [[en_front, fillers[0]], [fillers[1]], [fillers[2]], [target_page], [fillers[3]]]
    refs = tmp_path / "refs"
    refs.mkdir()
    write_text_pdf(refs / "source_en.pdf", pages)
    index = RefsIndex(tmp_path / "refs.sqlite")
    RefsIndexer(index).sync(refs)
    doc_id = next(d.doc_id for d in index.list_docs() if d.path.endswith("source_en.pdf"))

    claim_text = (
        "Pengeringan kayu yang berlangsung secara perlahan pada kelembapan ruangan yang "
        "menurun dapat mengurangi retakan susut internal secara nyata (Sari, 2020)."
    )
    claim = ClaimCandidate(
        paragraph_index=0,
        char_start=0,
        text=claim_text,
        keys=("sari2020",),
        doc_ids=(doc_id,),
        section="Pembahasan",
        score=1,
        signals=(),
        lang="id",
    )

    cache = SemanticCache(tmp_path / "semantic.sqlite")
    translated_query = "prolonged drying wet timber reduces internal shrinkage cracks humidity"
    client = FakeLlmClient([_json_query(translated_query)])
    translator = LlmQueryTranslator(client, cache)
    retriever = LexicalRetriever(index, translator=translator)

    res1 = retriever.retrieve(claim, [doc_id], top_k=2)
    assert res1.status == "ok"
    assert translated_query in res1.queries
    chunks_by_id = {c.chunk_id: c for c in index.chunks_for_doc(doc_id)}
    hit_chunk = chunks_by_id[res1.evidence[0].chunk_id]
    assert hit_chunk.page_start is not None and hit_chunk.page_end is not None
    assert hit_chunk.page_start <= 4 <= hit_chunk.page_end
    assert "shrinkage cracks" in hit_chunk.text
    assert res1.evidence[0].page_start is not None and res1.evidence[0].page_end is not None
    assert res1.evidence[0].page_start <= 4 <= res1.evidence[0].page_end
    assert "shrinkage cracks" in res1.evidence[0].text

    # Klaim identik kedua memakai cache, sehingga LLM hanya dipanggil sekali.
    res2 = retriever.retrieve(claim, [doc_id], top_k=2)
    assert res2.status == "ok"
    assert translator.stats["llm_calls"] == 1
    assert translator.stats["cache_hits"] == 1
    assert len(client.calls) == 1

    # Saat klien melempar LlmUnavailable, retriever tidak melempar dan mencatat warning.
    failing_client = FakeLlmClient([LlmUnavailable("server mati")], model="failing")
    failing_translator = LlmQueryTranslator(failing_client, cache=None)
    res_fail = LexicalRetriever(index, translator=failing_translator).retrieve(
        claim, [doc_id], top_k=2
    )
    assert (res_fail.status, res_fail.reason) == ("empty", "cross_lingual_no_query")
    assert any("translator_error" in w for w in res_fail.warnings)


# ---- T12. Penjaga impor berbasis subprocess -------------------------------------------------
def _run_import_probe(code: str) -> subprocess.CompletedProcess[str]:
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)


def test_t12_import_guards() -> None:
    guard_triage_retrieval = _run_import_probe(
        "import sys, naskah_lint.analyzers.claim_triage, naskah_lint.analyzers.claim_retrieval;"
        "bad = [m for m in sys.modules if m.startswith('naskah_lint.llm') "
        "or m == 'naskah_lint.storage.semantic_cache'];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    assert guard_triage_retrieval.returncode == 0, (
        guard_triage_retrieval.stdout + guard_triage_retrieval.stderr
    )

    guard_cli = _run_import_probe(
        "import sys, naskah_lint.cli;"
        "bad = [m for m in sys.modules if m.startswith('naskah_lint.llm')];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    assert guard_cli.returncode == 0, guard_cli.stdout + guard_cli.stderr

    guard_analyzers_pkg = _run_import_probe(
        "import sys, naskah_lint.analyzers;"
        "bad = [m for m in sys.modules if m == 'naskah_lint.analyzers.claim_translate' "
        "or m.startswith('naskah_lint.llm')];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    assert guard_analyzers_pkg.returncode == 0, (
        guard_analyzers_pkg.stdout + guard_analyzers_pkg.stderr
    )

    sanity_translate = _run_import_probe(
        "import sys, naskah_lint.analyzers.claim_translate;"
        "has_llm = any(m.startswith('naskah_lint.llm') for m in sys.modules);"
        "has_cache = 'naskah_lint.storage.semantic_cache' in sys.modules;"
        "print((has_llm, has_cache)); sys.exit(0 if (has_llm and has_cache) else 1)"
    )
    assert sanity_translate.returncode == 0, sanity_translate.stdout + sanity_translate.stderr
