"""Tes scripts/eval_verdict.py (E1-E57, D1-D9, F1-F14; klien/transport palsu & berkas sintetis, tanpa jaringan)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
import yaml
from pydantic import ValidationError

from naskah_lint.llm.client import LlmError, LlmHealth, LlmUnavailable
from naskah_lint.storage.refs_index import RefsIndex, StoredChunk
from naskah_lint.storage.refs_indexer import RefsIndexer
from naskah_lint.storage.refs_resolver import Resolution
from pdf_factory import write_text_pdf

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_ER = ROOT / "scripts" / "eval_retrieval.py"
SCRIPT_EV = ROOT / "scripts" / "eval_verdict.py"


def _load(name: str, path: Path) -> ModuleType:
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


er = _load("eval_retrieval", SCRIPT_ER)
ev = _load("eval_verdict", SCRIPT_EV)

ID_FRONT = (
    "Penelitian ini membahas pengaruh suhu terhadap laju reaksi yang terjadi pada katalis "
    "dan hasil yang diperoleh dari percobaan di laboratorium untuk para peneliti serta "
    "mahasiswa yang akan melakukan kajian dengan metode yang sama dalam bidang ini."
)
EN_FRONT = (
    "This study examines the effect of temperature on the reaction rate of the catalyst and "
    "the results that were obtained from the experiments in the laboratory for the "
    "researchers who have used this method and are interested in the topic of this work."
)
QUOTE_ID = (
    "Fermentasi anaerobik oleh ragi mengubah biomassa menjadi bioetanol dengan efisiensi tinggi"
)
QUOTE_EN = (
    "Anaerobic fermentation by yeast converts biomass into bioethanol with increased efficiency"
)
BODY_ID = (
    f"{QUOTE_ID} pada kondisi tanpa oksigen sehingga hasil produksi energi terbarukan meningkat "
    "secara konsisten dalam pengujian laboratorium skala menengah."
)
BODY_EN = (
    f"{QUOTE_EN} under oxygen free conditions so that renewable energy production increases "
    "consistently in medium scale laboratory experiments."
)


def _filler(tag: str, n: int = 40) -> str:
    return " ".join(f"{tag}{i}" for i in range(n)) + "."


class FakeClientNoTemp:
    """Klien palsu tanpa atribut temperature (untuk membuktikan suhu tidak diperiksa)."""

    provider = "ollama"

    def __init__(
        self,
        *,
        model: str = "fake-judge",
        digest: str | None = "abcdef1234567890",
        seed: int = 7,
        usable: bool = True,
        responder: Any = None,
        has_seed: bool = True,
    ) -> None:
        self.model = model
        self._digest = digest
        self._usable = usable
        self._health_called = False
        self._responder = responder
        if has_seed:
            self.seed = seed
        self.calls: list[dict[str, Any]] = []

    @property
    def model_id(self) -> str:
        if self._health_called and self._digest:
            return f"{self.model}@{self._digest[:12]}"
        return self.model

    def health(self) -> LlmHealth:
        self._health_called = True
        return LlmHealth(
            reachable=self._usable,
            model_available=self._usable,
            model_id=self.model_id,
            detail="" if self._usable else "down",
        )

    def chat_json(
        self, system: str, user: str, schema: dict[str, Any], *, max_tokens: int = 300
    ) -> str:
        self.calls.append({"system": system, "user": user, "max_tokens": max_tokens})
        if self._responder is not None:
            return str(self._responder(system, user, schema, len(self.calls)))
        if "search query" in system:
            if "in English" in system:
                return json.dumps(
                    {"query": "anaerobic fermentation yeast biomass bioethanol efficiency"}
                )
            return json.dumps({"query": "fermentasi anaerobik ragi biomassa bioetanol efisiensi"})
        return json.dumps(
            {
                "verdict": "insufficient_evidence",
                "evidence_id": "none",
                "evidence_quote": "",
                "issue_type": "none",
                "reason": "SENTINEL_REASON_XYZ",
            }
        )


def _write_yaml(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _make_gold_env(
    tmp_path: Path,
    *,
    claim_sentinel: str = "",
    note_sentinel: str = "",
    long_chunk: bool = False,
) -> tuple[Path, Path, Path, Path]:
    base = tmp_path / "base"
    if long_chunk:
        id_pages = [
            [ID_FRONT, _filler("apre", 150)],
            [_filler("bpre", 150), BODY_ID, _filler("bpost", 150)],
            [_filler("cpost", 150)],
        ]
        en_pages = [
            [EN_FRONT, _filler("epre", 150)],
            [_filler("fpre", 150), BODY_EN, _filler("fpost", 150)],
            [_filler("gpost", 150)],
        ]
    else:
        id_pages = [[ID_FRONT, _filler("a")], [BODY_ID], [_filler("a2")]]
        en_pages = [[EN_FRONT, _filler("c")], [BODY_EN], [_filler("c2")]]
    write_text_pdf(base / "id1.pdf", id_pages)
    write_text_pdf(base / "id2.pdf", [[ID_FRONT, _filler("b")], [BODY_ID], [_filler("b2")]])
    write_text_pdf(base / "en1.pdf", en_pages)
    write_text_pdf(base / "en2.pdf", [[EN_FRONT, _filler("d")], [BODY_EN], [_filler("d2")]])

    gold_items = [
        {
            "id": "g_id1",
            "pair": "id-id",
            "claim": f"Fermentasi anaerobik oleh ragi menghasilkan bioetanol tinggi. {claim_sentinel}".strip(),
            "pdf": "id1.pdf",
            "gold_pages": [2],
            "gold_anchor": "fermentasi anaerobik oleh ragi mengubah biomassa",
        },
        {
            "id": "g_id2",
            "pair": "en-id",
            "claim": "Anaerobic fermentation by yeast converts biomass into bioethanol.",
            "pdf": "id2.pdf",
            "gold_pages": [2],
            "gold_anchor": "fermentasi anaerobik oleh ragi mengubah biomassa",
        },
        {
            "id": "g_en1",
            "pair": "en-en",
            "claim": "Anaerobic fermentation by yeast produces bioethanol efficiently.",
            "pdf": "en1.pdf",
            "gold_pages": [2],
            "gold_anchor": "anaerobic fermentation by yeast converts biomass",
        },
        {
            "id": "g_en2",
            "pair": "id-en",
            "claim": "Fermentasi anaerobik mengubah biomassa menjadi bioetanol secara efisien.",
            "pdf": "en2.pdf",
            "gold_pages": [2],
            "gold_anchor": "anaerobic fermentation by yeast converts biomass",
        },
    ]
    gold_path = _write_yaml(tmp_path / "gold.yaml", {"version": 1, "items": gold_items})

    synth_items = [
        {
            "id": "s_num_1",
            "base_id": "g_id1",
            "direction": "id-id",
            "source": "id1.pdf",
            "perturbation_type": "numeric_change",
            "synthetic": True,
            "label": "contradicted",
            "claim": "Fermentasi anaerobik mencapai efisiensi 99% pada kondisi oksigen.",
            "note": f"secret note {note_sentinel}",
        },
        {
            "id": "s_num_2",
            "base_id": "g_en1",
            "direction": "en-en",
            "source": "en1.pdf",
            "perturbation_type": "numeric_change",
            "synthetic": True,
            "label": "contradicted",
            "claim": "Anaerobic fermentation reached 99% efficiency with oxygen.",
            "note": f"other note {note_sentinel}",
        },
    ]
    synth_path = _write_yaml(tmp_path / "Perturbasi.yaml", synth_items)

    cfg = {
        "version": 1,
        "proxy_labels": {
            "g_id1": "supported",
            "g_id2": "supported",
            "g_en1": "supported",
            "g_en2": "partially_supported",
        },
        "synth_file": str(synth_path),
    }
    cfg_path = _write_yaml(tmp_path / "config.yaml", cfg)
    return base, gold_path, synth_path, cfg_path


def _make_fake_gold_items(n_per_pair: int = 10) -> tuple[list[Any], dict[str, Any], dict[str, str]]:
    items: list[Any] = []
    labels: dict[str, Any] = {}
    shas: dict[str, str] = {}
    for pair in ("id-id", "en-id", "en-en", "id-en"):
        target = pair.split("-")[1]
        for i in range(n_per_pair):
            item_id = f"{pair}-{i:02d}"
            items.append(
                er.GoldItem(
                    id=item_id,
                    pair=pair,
                    claim=f"Klaim {item_id}",
                    pdf=f"{target}_{i % 2}.pdf",
                    gold_pages=[1],
                )
            )
            labels[item_id] = "supported"
            shas[item_id] = hashlib.sha256(f"{target}_{i % 2}".encode()).hexdigest()
    return items, labels, shas


# ---- E1: V-pair deterministik, kuota, shortfall, cap -----------------------------------------
def test_e1_v_pair_deterministic_quotas_shortfall_and_cap() -> None:
    items, labels, shas = _make_fake_gold_items(n_per_pair=6)
    labels["id-id-00"] = "partially_supported"

    p1, m1 = ev.build_v_pair(items, labels, shas, n_pairs=16, seed=7)
    p2, m2 = ev.build_v_pair(items, labels, shas, n_pairs=16, seed=7)
    assert p1 == p2
    assert m1 == m2
    assert len(p1) == 16
    assert m1["counts_by_language"] == {"lintas_bahasa": 8, "satu_bahasa": 8}
    assert m1["shortfall"] == {"lintas_bahasa": 0, "satu_bahasa": 0, "total": 0}
    assert len({e.source_claim_id for e in p1}) == 16
    assert all(labels[e.source_claim_id] == "supported" for e in p1)
    assert all(e.target_sha256 != shas[e.source_claim_id] for e in p1)
    assert "pair:id-id-00" not in {e.id for e in p1}

    # Kuota ganjil: lintas = N // 2, satu = N - N // 2.
    p_odd, m_odd = ev.build_v_pair(items, labels, shas, n_pairs=15, seed=7)
    assert len(p_odd) == 15
    assert m_odd["counts_by_language"] == {"lintas_bahasa": 7, "satu_bahasa": 8}

    # Shortfall ketika hanya ada PDF satu bahasa.
    id_only_items = [
        er.GoldItem(id=f"x{i}", pair="id-id", claim=f"c{i}", pdf=f"id{i % 2}.pdf", gold_pages=[1])
        for i in range(4)
    ]
    id_only_labels = {it.id: "supported" for it in id_only_items}
    id_only_shas = {it.id: f"sha{i % 2}" for i, it in enumerate(id_only_items)}
    p_sf, m_sf = ev.build_v_pair(id_only_items, id_only_labels, id_only_shas, n_pairs=4, seed=7)
    assert m_sf["counts_by_language"] == {"lintas_bahasa": 0, "satu_bahasa": 2}
    assert m_sf["shortfall"] == {"lintas_bahasa": 2, "satu_bahasa": 0, "total": 2}
    assert len(p_sf) == 2

    # Cap saat N > jumlah butir supported.
    p_cap, m_cap = ev.build_v_pair(id_only_items, id_only_labels, id_only_shas, n_pairs=99, seed=7)
    assert m_cap["capped"] is True
    assert m_cap["effective_n"] == 4
    assert len(p_cap) == 2


# ---- E2: Pembagian V-synth --------------------------------------------------------------------
def test_e2_v_synth_split_and_subset() -> None:
    types = [
        ("numeric_change", "contradicted"),
        ("polarity_flip", "contradicted"),
        ("scope_overclaim", "partially_supported"),
        ("fabricated_detail", "unsupported"),
    ]
    synth: list[ev.SynthItem] = []
    for ptype, lbl in types:
        for i in range(6):
            synth.append(
                ev.SynthItem(
                    id=f"{ptype[:3]}-{i:02d}",
                    base_id="g1",
                    direction="id-id",
                    perturbation_type=ptype,
                    label=lbl,  # type: ignore[arg-type]
                    claim=f"klaim {ptype} {i}",
                )
            )
    all_e, sel_all, test_e = ev.split_synth_items(synth, "all")
    assert len(all_e) == 24
    assert len(sel_all) == 24
    assert len(test_e) == 12
    for ptype, _ in types:
        group = [e for e in all_e if e.item.perturbation_type == ptype]
        assert sum(1 for e in group if e.split == "dev") == 3
        assert sum(1 for e in group if e.split == "test") == 3
        dev_ids = sorted(e.item.id for e in group if e.split == "dev")
        test_ids = sorted(e.item.id for e in group if e.split == "test")
        assert dev_ids == [f"{ptype[:3]}-00", f"{ptype[:3]}-02", f"{ptype[:3]}-04"]
        assert test_ids == [f"{ptype[:3]}-01", f"{ptype[:3]}-03", f"{ptype[:3]}-05"]

    _, sel_dev, test_from_dev = ev.split_synth_items(synth, "dev")
    assert len(sel_dev) == 12
    assert all(e.split == "dev" for e in sel_dev)
    assert len(test_from_dev) == 12

    _, sel_test, _ = ev.split_synth_items(synth, "test")
    assert len(sel_test) == 12
    assert all(e.split == "test" for e in sel_test)


# ---- E3: J1p ----------------------------------------------------------------------------------
def test_e3_j1p_boundaries_and_insufficient() -> None:
    def _rows(verdicts: list[str]) -> list[dict[str, Any]]:
        return [{"set": "V-proxy", "label": "supported", "verdict": v} for v in verdicts]

    r1 = ev.eval_j1p(
        _rows(["supported", "insufficient_evidence", "insufficient_evidence", "contradicted"])
    )
    assert r1["value"] == 1
    assert r1["insufficient_evidence"] == 2
    assert r1["status"] == "LULUS"

    r2 = ev.eval_j1p(_rows(["supported", "unsupported", "partially_supported"]))
    assert r2["value"] == 2
    assert r2["status"] == "GAGAL"


# ---- E4: J2 mengabaikan no_evidence/degraded --------------------------------------------------
def test_e4_j2_ignores_no_evidence_and_degraded() -> None:
    base_stats = {"outputs_validated": 10, "outputs_invalid": 1, "no_evidence": 0, "degraded": 1}
    inflated = {"outputs_validated": 10, "outputs_invalid": 1, "no_evidence": 50, "degraded": 51}
    j_base = ev.eval_j2(base_stats)
    j_infl = ev.eval_j2(inflated)
    assert j_base["value"] == j_infl["value"] == 0.9
    assert j_base["status"] == j_infl["status"] == "LULUS"
    j_fail = ev.eval_j2({"outputs_validated": 10, "outputs_invalid": 2})
    assert j_fail["status"] == "GAGAL"


# ---- E5: J3s ----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("k", "n", "expected"),
    [
        (12, 24, "LULUS"),
        (11, 24, "TIPIS"),
        (9, 24, "TIPIS"),
        (8, 24, "GAGAL"),
        (6, 12, "LULUS"),
        (5, 12, "TIPIS"),
        (4, 12, "GAGAL"),
    ],
)
def test_e5_j3s_boundaries_test_and_dev_label(k: int, n: int, expected: str) -> None:
    rows = [
        {
            "set": "V-synth",
            "label": "contradicted",
            "verdict": "contradicted" if i < k else "supported",
        }
        for i in range(n)
    ]
    res = ev.eval_j3s(rows)
    assert res["value"] == k
    assert res["n"] == n
    assert res["status"] == expected
    dev_res = ev.eval_j3s(rows, is_dev_subset=True)
    assert dev_res["status"] == ev.DEV_SUBSET_LABEL


# ---- E6: J4 -----------------------------------------------------------------------------------
def test_e6_j4_denominator_and_structural_separation() -> None:
    rows = [
        {
            "votes": [
                {"raw_verdict": "supported", "degraded_reason": None},
                {"raw_verdict": "contradicted", "degraded_reason": None},
                {"raw_verdict": "unsupported", "degraded_reason": "quote_not_in_chunk"},
                {"raw_verdict": "insufficient_evidence", "degraded_reason": None},
                {"raw_verdict": None, "degraded_reason": "invalid_json"},
                {"raw_verdict": "supported", "degraded_reason": "invalid_shape"},
            ]
        }
    ]
    # Penyebut hanya 3 (supported, contradicted, unsupported quote_not_in_chunk).
    res = ev.eval_j4(rows)
    assert res["n"] == 3
    assert res["passed"] == 2
    assert res["structural_failures"] == 2
    assert res["structural_by_reason"] == {"invalid_json": 1, "invalid_shape": 1}
    assert res["status"] == "GAGAL"


# ---- E7: J5 -----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("durs", "expected"),
    [
        ([20.0, 20.0], "LULUS"),
        ([20.01, 20.01], "TIPIS"),
        ([30.0, 30.0], "TIPIS"),
        ([30.01, 30.01], "GAGAL"),
    ],
)
def test_e7_j5_median_boundaries(durs: list[float], expected: str) -> None:
    rows = [{"set": "V-proxy", "duration_s": d} for d in durs]
    res = ev.eval_j5(rows)
    assert res["status"] == expected


# ---- E8: J7 -----------------------------------------------------------------------------------
def test_e8_j7_boundaries() -> None:
    def _pair(verdicts: list[str]) -> list[dict[str, Any]]:
        return [
            {
                "set": "V-pair",
                "label": "insufficient_evidence",
                "verdict": v,
                "language_category": "lintas_bahasa" if i % 2 == 0 else "satu_bahasa",
            }
            for i, v in enumerate(verdicts)
        ]

    assert (
        ev.eval_j7(_pair(["insufficient_evidence", "partially_supported", "unsupported"]))["status"]
        == "LULUS"
    )
    assert ev.eval_j7(_pair(["insufficient_evidence", "supported"]))["status"] == "GAGAL"
    assert ev.eval_j7(_pair(["insufficient_evidence", "contradicted"]))["status"] == "GAGAL"


# ---- E9: k=1 & non_independent cache vs no-cache ----------------------------------------------
def test_e9_k1_non_independent_cache_and_distribution() -> None:
    items = [
        {"set": "V-proxy", "n_chunks": 0, "non_independent": False, "votes": []},
        {
            "set": "V-proxy",
            "n_chunks": 1,
            "non_independent": True,
            "votes": [{"from_cache": False}, {"from_cache": True}],
        },
        {
            "set": "V-synth",
            "n_chunks": 1,
            "non_independent": True,
            "votes": [{"from_cache": False}, {"from_cache": False}],
        },
        {"set": "V-pair", "n_chunks": 2, "non_independent": False, "votes": []},
        {"set": "V-pair", "n_chunks": 3, "non_independent": False, "votes": []},
        {"set": "V-pair", "n_chunks": 4, "non_independent": False, "votes": []},
    ]
    summary = ev.compute_k1_summary(items)
    assert summary["distribution"] == {"0": 1, "1": 2, "2": 1, "3": 1, "4": 1}
    assert summary["pairs_k1"] == 2
    assert summary["non_independent"] == 2
    assert summary["non_independent_from_cache"] == 1
    assert summary["non_independent_not_from_cache"] == 1


# ---- E10: Strata k1 + k_ge2 & baris terminal k=1 ----------------------------------------------
def test_e10_strata_sum_and_terminal_k1_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    items = [
        {
            "set": "V-proxy",
            "label": "supported",
            "verdict": "contradicted",
            "n_chunks": 1,
            "duration_s": 1.0,
            "votes": [{"raw_verdict": "contradicted", "degraded_reason": None}],
        },
        {
            "set": "V-proxy",
            "label": "supported",
            "verdict": "supported",
            "n_chunks": 2,
            "duration_s": 2.0,
            "votes": [{"raw_verdict": "supported", "degraded_reason": None}],
        },
        {
            "set": "V-synth",
            "label": "contradicted",
            "verdict": "contradicted",
            "n_chunks": 1,
            "duration_s": 1.5,
            "votes": [{"raw_verdict": "contradicted", "degraded_reason": None}],
        },
        {
            "set": "V-pair",
            "label": "insufficient_evidence",
            "verdict": "supported",
            "language_category": "satu_bahasa",
            "n_chunks": 3,
            "duration_s": 3.0,
            "votes": [{"raw_verdict": "supported", "degraded_reason": None}],
        },
    ]
    strata = ev.compute_strata(items)
    assert strata["k1"]["J1p"]["n"] + strata["k_ge2"]["J1p"]["n"] == ev.eval_j1p(items)["n"]
    assert (
        strata["k1"]["J1p"]["value"] + strata["k_ge2"]["J1p"]["value"]
        == ev.eval_j1p(items)["value"]
    )
    synth_only = [r for r in items if r["set"] == "V-synth"]
    assert strata["k1"]["J3s"]["n"] + strata["k_ge2"]["J3s"]["n"] == ev.eval_j3s(synth_only)["n"]
    assert strata["k1"]["J7"]["n"] + strata["k_ge2"]["J7"]["n"] == ev.eval_j7(items)["n"]
    assert strata["k1"]["J4"]["n"] + strata["k_ge2"]["J4"]["n"] == ev.eval_j4(items)["n"]

    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / "out.json"
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"]),
    )
    assert code == 0
    stdout = capsys.readouterr().out
    assert "k=1: " in stdout
    assert "diagnostik, tidak sebanding" in stdout
    assert "terpotong: " in stdout


# ---- E11: Privasi (sentinel tidak muncul di JSON atau stdout/stderr) --------------------------
def test_e11_privacy_no_sentinel_in_json_or_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    claim_sentinel = "SENTINEL_CLAIM_ALPHA_987"
    note_sentinel = "SENTINEL_NOTE_BETA_654"
    base, gold_path, _, cfg_path = _make_gold_env(
        tmp_path, claim_sentinel=claim_sentinel, note_sentinel=note_sentinel
    )
    out = tmp_path / "priv.json"
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"]),
    )
    assert code == 0
    captured = capsys.readouterr()
    raw_json = out.read_text(encoding="utf-8")
    for sentinel in (claim_sentinel, note_sentinel, "SENTINEL_REASON_XYZ", QUOTE_ID):
        assert sentinel not in raw_json
        assert sentinel not in captured.out
        assert sentinel not in captured.err


# ---- E12: Kode keluar 0/2/3 & tanpa cek suhu --------------------------------------------------
def test_e12_exit_codes_invalid_runs_and_no_temperature_check(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)

    # 2: --judge-model hilang.
    assert ev.main(["--gold", str(gold_path), "--config", str(cfg_path)]) == 2

    # 2: label tak dikenal di config.
    bad_cfg = _write_yaml(
        tmp_path / "bad_cfg.yaml",
        {"version": 1, "proxy_labels": {"g_id1": "bogus"}, "synth_file": "Perturbasi.yaml"},
    )
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(bad_cfg),
                "--base-dir",
                str(base),
                "--judge-model",
                "m",
                "--check",
            ]
        )
        == 2
    )

    # 2: base_id tak ada di Perturbasi.
    bad_synth = _write_yaml(
        tmp_path / "bad_synth.yaml",
        [
            {
                "id": "s1",
                "base_id": "missing_id",
                "direction": "id-id",
                "perturbation_type": "numeric_change",
                "label": "contradicted",
                "claim": "x",
            }
        ],
    )
    bad_synth_cfg = _write_yaml(
        tmp_path / "bad_synth_cfg.yaml",
        {
            "version": 1,
            "proxy_labels": {
                "g_id1": "supported",
                "g_id2": "supported",
                "g_en1": "supported",
                "g_en2": "partially_supported",
            },
            "synth_file": str(bad_synth),
        },
    )
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(bad_synth_cfg),
                "--base-dir",
                str(base),
                "--judge-model",
                "m",
                "--check",
            ]
        )
        == 2
    )

    # 2: id real duplikat.
    dup_real_cfg = _write_yaml(
        tmp_path / "dup_real.yaml",
        {
            "version": 1,
            "proxy_labels": {
                "g_id1": "supported",
                "g_id2": "supported",
                "g_en1": "supported",
                "g_en2": "partially_supported",
            },
            "synth_file": str(tmp_path / "Perturbasi.yaml"),
            "real": {
                "manuscript": "m.md",
                "refs_dir": "refs",
                "items": [
                    {
                        "id": "R1",
                        "paragraph_index": 0,
                        "char_start": 0,
                        "fingerprint": "0123abcd",
                        "key_ordinal": 1,
                        "label": "supported",
                    },
                    {
                        "id": "R1",
                        "paragraph_index": 0,
                        "char_start": 0,
                        "fingerprint": "0123abcd",
                        "key_ordinal": 1,
                        "label": "contradicted",
                    },
                ],
            },
        },
    )
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(dup_real_cfg),
                "--base-dir",
                str(base),
                "--judge-model",
                "m",
                "--check",
            ]
        )
        == 2
    )

    # 0: klien palsu TANPA atribut temperature tetap valid.
    out_ok = tmp_path / "ok.json"
    c_ok = FakeClientNoTemp(seed=7)
    assert not hasattr(c_ok, "temperature")
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_ok"),
                "--judge-model",
                "fake-judge",
                "--pairs",
                "2",
                "--out",
                str(out_ok),
            ],
            client_factory=lambda **kw: c_ok,
        )
        == 0
    )
    ok_data = json.loads(out_ok.read_text(encoding="utf-8"))
    assert ok_data["invalid_run"] is False
    assert ok_data["run"]["temperature"] == 0
    assert ok_data["run"]["temperature_source"] == "konstanta_klien"

    # 3: model_id tanpa "@".
    out_nodigest = tmp_path / "nodigest.json"
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_nd"),
                "--judge-model",
                "fake-judge",
                "--pairs",
                "2",
                "--out",
                str(out_nodigest),
            ],
            client_factory=lambda **kw: FakeClientNoTemp(digest=None, seed=kw["seed"]),
        )
        == 3
    )
    nd_data = json.loads(out_nodigest.read_text(encoding="utf-8"))
    assert nd_data["invalid_run"] is True
    assert "judge_model_no_digest" in nd_data["invalid_reasons"]

    # 3: seed tak cocok dan seed hilang.
    out_badseed = tmp_path / "badseed.json"
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_bs"),
                "--judge-model",
                "fake-judge",
                "--pairs",
                "2",
                "--out",
                str(out_badseed),
            ],
            client_factory=lambda **kw: FakeClientNoTemp(seed=99),
        )
        == 3
    )
    assert (
        "judge_seed_mismatch"
        in json.loads(out_badseed.read_text(encoding="utf-8"))["invalid_reasons"]
    )

    out_noseed = tmp_path / "noseed.json"
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_ns"),
                "--judge-model",
                "fake-judge",
                "--pairs",
                "2",
                "--out",
                str(out_noseed),
            ],
            client_factory=lambda **kw: FakeClientNoTemp(has_seed=False),
        )
        == 3
    )
    assert (
        "judge_seed_missing"
        in json.loads(out_noseed.read_text(encoding="utf-8"))["invalid_reasons"]
    )

    # 3: LlmError pada panggilan penilai.
    def _boom(system: str, user: str, schema: dict[str, Any], idx: int) -> str:
        if "search query" in system:
            return json.dumps({"query": "anaerobic fermentation yeast biomass bioethanol"})
        raise LlmError("simulated failure")

    out_err = tmp_path / "llmerr.json"
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_err"),
                "--judge-model",
                "fake-judge",
                "--pairs",
                "2",
                "--out",
                str(out_err),
            ],
            client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"], responder=_boom),
        )
        == 3
    )
    err_data = json.loads(out_err.read_text(encoding="utf-8"))
    assert err_data["invalid_run"] is True
    assert "judge_llm_error" in err_data["invalid_reasons"]

    # 3: hash input berubah di tengah run.
    out_hash = tmp_path / "hash.json"

    def _mutate() -> None:
        cfg_path.write_text(
            cfg_path.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8"
        )

    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_hash"),
                "--judge-model",
                "fake-judge",
                "--pairs",
                "2",
                "--out",
                str(out_hash),
            ],
            client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"]),
            hash_hook=_mutate,
        )
        == 3
    )
    hash_data = json.loads(out_hash.read_text(encoding="utf-8"))
    assert hash_data["invalid_run"] is True
    assert hash_data["run"]["hashes"]["before_equals_after"] is False
    assert "input_hash_changed" in hash_data["invalid_reasons"]


# ---- E13: Validasi Pydantic config ------------------------------------------------------------
def test_e13_config_pydantic_validation() -> None:
    cfg = ev.EvalVerdictConfig.model_validate(
        {"version": 1, "proxy_labels": {"a": "supported"}, "synth_file": "p.yaml", "real": {}}
    )
    assert cfg.real is None
    with pytest.raises(ValidationError):
        ev.EvalVerdictConfig.model_validate(
            {"version": 1, "proxy_labels": {}, "synth_file": "p.yaml"}
        )
    with pytest.raises(ValidationError):
        ev.RealConfig.model_validate(
            {
                "manuscript": "m.pdf",
                "refs_dir": "r",
                "items": [
                    {
                        "id": "x",
                        "paragraph_index": 0,
                        "char_start": 0,
                        "fingerprint": "12345678",
                        "key_ordinal": 1,
                        "label": "supported",
                    },
                    {
                        "id": "x",
                        "paragraph_index": 1,
                        "char_start": 0,
                        "fingerprint": "abcdef01",
                        "key_ordinal": 1,
                        "label": "supported",
                    },
                ],
            }
        )


# ---- E14: Subprocess import guard -------------------------------------------------------------
def test_e14_import_guard_subprocess_no_llm() -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    code = (
        "import importlib.util, sys;"
        f"s = importlib.util.spec_from_file_location('ev', {str(SCRIPT_EV)!r});"
        "m = importlib.util.module_from_spec(s); sys.modules['ev'] = m;"
        "s.loader.exec_module(m);"
        "bad = [n for n in sys.modules if n.startswith('naskah_lint.llm') "
        "or n == 'naskah_lint.storage.semantic_cache' "
        "or n == 'naskah_lint.analyzers.claim_judge' "
        "or n == 'naskah_lint.analyzers.claim_translate'];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


# ---- E15: Pembangun evidence mode gold-evidence -----------------------------------------------
def test_e15_gold_evidence_builder() -> None:
    chunks = [
        StoredChunk(
            chunk_id=i + 1,
            doc_id=10,
            ord=i,
            page_start=page,
            page_end=page,
            char_start=i * 100,
            char_end=i * 100 + 50,
            text=text,
            text_norm=text.lower(),
            token_count=5,
        )
        for i, (page, text) in enumerate(
            [
                (1, "intro text alpha"),
                (2, "page two text beta"),
                (2, "page two text gamma"),
                (3, "special anchor phrase inside chunk"),
                (2, "page two text delta"),
                (2, "page two text epsilon"),
            ]
        )
    ]
    ev_list = ev.build_gold_evidence(
        chunks,
        path="a.pdf",
        gold_anchor="special anchor phrase",
        gold_pages=[2],
        max_chunks=4,
    )
    assert len(ev_list) == 4
    assert ev_list[0].chunk_id == 4  # anchor lebih dulu
    assert all(e.page_start in {2, 3} for e in ev_list)
    assert ev.build_gold_evidence(chunks, path="a.pdf", gold_anchor=None, gold_pages=None) == []


# ---- E16: V-real dari Markdown sementara + dua key_ordinal ------------------------------------
def test_e16_v_real_markdown_fingerprint_and_multi_ordinal(tmp_path: Path) -> None:
    md_path = tmp_path / "draft.md"
    sentence = "Hasil menunjukkan peningkatan signifikan (Alpha, 2020; Beta, 2021)."
    md_path.write_text(
        f"# Pendahuluan\n\n{sentence}\n\n## Daftar Pustaka\n\n"
        "Alpha, A. 2020. Judul Alpha.\n\nBeta, B. 2021. Judul Beta.\n",
        encoding="utf-8",
    )
    refs_dir = tmp_path / "refs"
    write_text_pdf(refs_dir / "alpha-2020.pdf", [["Alpha 2020 paper content about growth."]])
    write_text_pdf(refs_dir / "beta-2021.pdf", [["Beta 2021 paper content about decay."]])

    # Ambil posisi eksak lewat cited_sentences.
    from naskah_lint.analyzers._common import cited_sentences
    from naskah_lint.pipeline import select_parser

    doc = select_parser(md_path).parse(md_path, "auto")
    sents = cited_sentences(doc, footnote_fallback=True)
    assert len(sents) == 1
    s = sents[0]
    assert len(s.keys) == 2
    fp = hashlib.sha1(s.text.encode("utf-8")).hexdigest()[:8]

    idx = RefsIndex(tmp_path / "real.sqlite")
    RefsIndexer(idx).sync(refs_dir)
    docs_by_name = {d.path: d for d in idx.list_docs()}

    class _FakeResolver:
        def resolve(self, entry: Any) -> Resolution:
            key = entry.citation_key or ""
            target = "alpha-2020.pdf" if "alpha" in key else "beta-2021.pdf"
            d = docs_by_name[target]
            return Resolution(
                key=key,
                method="filename",
                status="resolved",
                doc_id=d.doc_id,
                path=d.path,
                doc_status=d.status,
            )

        def resolve_key(self, key: str) -> Resolution:
            target = "alpha-2020.pdf" if "alpha" in key else "beta-2021.pdf"
            d = docs_by_name[target]
            return Resolution(
                key=key,
                method="filename",
                status="resolved",
                doc_id=d.doc_id,
                path=d.path,
                doc_status=d.status,
            )

    real_cfg = ev.RealConfig(
        manuscript=str(md_path),
        refs_dir=str(refs_dir),
        items=[
            ev.RealItemConfig(
                id="S2-1",
                paragraph_index=s.paragraph.index,
                char_start=s.start,
                fingerprint=fp,
                key_ordinal=1,
                label="supported",
            ),
            ev.RealItemConfig(
                id="S2-2",
                paragraph_index=s.paragraph.index,
                char_start=s.start,
                fingerprint=fp,
                key_ordinal=2,
                label="contradicted",
            ),
        ],
    )
    entries, invalid, _, meta = ev.prepare_v_real(
        real_cfg,
        tmp_path,
        tmp_path / "ev",
        resolver_factory=lambda _i, _r: _FakeResolver(),
        index_override=idx,
    )
    assert not invalid
    assert len(entries) == 2
    assert meta["status"] == "OK"
    assert entries[0].source_sha256 != entries[1].source_sha256

    # Fingerprint salah -> invalid (run tidak valid).
    bad_cfg = ev.RealConfig(
        manuscript=str(md_path),
        refs_dir=str(refs_dir),
        items=[
            ev.RealItemConfig(
                id="S2-1",
                paragraph_index=s.paragraph.index,
                char_start=s.start,
                fingerprint="00000000",
                key_ordinal=1,
                label="supported",
            ),
        ],
    )
    _, bad_invalid, _, bad_meta = ev.prepare_v_real(
        bad_cfg,
        tmp_path,
        tmp_path / "ev",
        resolver_factory=lambda _i, _r: _FakeResolver(),
        index_override=idx,
    )
    assert bad_invalid == ["v_real_fingerprint_mismatch:S2-1"]
    assert bad_meta["failed_ids"] == ["S2-1"]


# ---- E17: --check tidak membuat klien LLM -----------------------------------------------------
def test_e17_check_mode_no_llm_and_counts_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path, note_sentinel="NOTE_SECRET_CHECK")
    called = False

    def _forbid_factory(**kw: Any) -> Any:
        nonlocal called
        called = True
        raise AssertionError("klien LLM tidak boleh dibuat pada --check")

    code = ev.main(
        [
            "--check",
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--judge-model",
            "dummy",
        ],
        client_factory=_forbid_factory,
    )
    assert code == 0
    assert not called
    out = capsys.readouterr().out
    assert "V-proxy:" in out
    assert "V-synth:" in out
    assert "V-pair:" in out
    assert "NOTE_SECRET_CHECK" not in out


# ---- E19: J6 V-proxy supported breakdown ------------------------------------------------------
def test_e19_j6_proxy_supported_breakdown() -> None:
    verdicts = (
        ["supported"] * 28
        + ["insufficient_evidence"] * 3
        + ["partially_supported"] * 1
        + ["unsupported"] * 1
        + ["contradicted"] * 1
    )
    assert len(verdicts) == 34
    rows = [{"set": "V-proxy", "label": "supported", "verdict": v} for v in verdicts]
    rows += [
        {"set": "V-proxy", "label": "partially_supported", "verdict": "partially_supported"}
    ] * 3
    j6 = ev.eval_j6(rows)
    ps = j6["proxy_supported"]
    assert ps["n"] == 34
    assert ps["supported"] == 28
    assert ps["insufficient_evidence"] == 3
    assert ps["wrong_finding"] == 3
    assert ps["supported"] + ps["insufficient_evidence"] + ps["wrong_finding"] == 34
    assert ps["wrong_by_verdict"] == {
        "partially_supported": 1,
        "unsupported": 1,
        "contradicted": 1,
    }


# ---- E20: Pemotongan bukti per mode dan himpunan ----------------------------------------------
def test_e20_truncation_counting_per_mode_and_set(tmp_path: Path) -> None:
    rows = [
        {"set": "V-proxy", "n_chunks": 2, "truncated_chunks": 1},
        {"set": "V-proxy", "n_chunks": 1, "truncated_chunks": 0},
        {"set": "V-synth", "n_chunks": 3, "truncated_chunks": 2},
    ]
    trunc = ev.compute_truncation_summary(rows)
    assert trunc["V-proxy"] == {"chunks": 3, "truncated": 1, "pairs_with_truncation": 1}
    assert trunc["V-synth"] == {"chunks": 3, "truncated": 2, "pairs_with_truncation": 1}

    base, gold_path, _, cfg_path = _make_gold_env(tmp_path, long_chunk=True)
    out = tmp_path / "trunc.json"
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev"),
                "--judge-model",
                "fake-judge",
                "--pairs",
                "2",
                "--out",
                str(out),
            ],
            client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"]),
        )
        == 0
    )
    data = json.loads(out.read_text(encoding="utf-8"))
    assert "end-to-end" in data["truncation"]
    assert data["truncation"]["end-to-end"]["V-proxy"]["truncated"] >= 1


# ---- E21: V-pair per kategori bahasa ----------------------------------------------------------
def test_e21_v_pair_by_language_category() -> None:
    rows = [
        {
            "set": "V-pair",
            "label": "insufficient_evidence",
            "verdict": "supported",
            "language_category": "satu_bahasa",
        },
        {
            "set": "V-pair",
            "label": "insufficient_evidence",
            "verdict": "insufficient_evidence",
            "language_category": "satu_bahasa",
        },
        {
            "set": "V-pair",
            "label": "insufficient_evidence",
            "verdict": "contradicted",
            "language_category": "lintas_bahasa",
        },
        {
            "set": "V-pair",
            "label": "insufficient_evidence",
            "verdict": "unsupported",
            "language_category": "lintas_bahasa",
        },
    ]
    j7 = ev.eval_j7(rows)
    j6 = ev.eval_j6(rows)
    assert (
        j7["value"]
        == j7["by_language"]["satu_bahasa"]["value"] + j7["by_language"]["lintas_bahasa"]["value"]
    )
    pbl = j6["pair_by_language"]
    assert pbl["satu_bahasa"]["n"] + pbl["lintas_bahasa"]["n"] == j6["by_set"]["V-pair"]["n"]
    for v in ev.VERDICTS:
        assert (
            pbl["satu_bahasa"]["counts"][v] + pbl["lintas_bahasa"]["counts"][v]
            == j6["by_set"]["V-pair"]["counts"][v]
        )


# ---- E22: RecordingGateway usage, length_cut, ctx_pressure, p90 -------------------------------
def test_e22_recording_gateway_usage_length_cut_and_ctx_pressure() -> None:
    gw_cls = ev._make_recording_gateway_class()
    responses: list[dict[str, Any]] = [
        {
            "message": {"content": "{}"},
            "prompt_eval_count": 100,
            "prompt_eval_cached_count": 40,
            "eval_count": 20,
            "done_reason": "stop",
        },
        # Tanpa kolom usage sama sekali
        {"message": {"content": "{}"}},
        # done_reason length dan batas ctx_pressure: 3796 + 300 == 4096 -> True
        {
            "message": {"content": "{}"},
            "prompt_eval_count": 3796,
            "eval_count": 300,
            "done_reason": "length",
        },
        # Satu kurang: 3795 + 300 == 4095 < 4096 -> False; done_reason tak dikenal -> None
        {
            "message": {"content": "{}"},
            "prompt_eval_count": 3795,
            "eval_count": 300,
            "done_reason": "unknown_reason",
        },
    ]
    call_idx = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        body = responses[call_idx]
        call_idx += 1
        return httpx.Response(200, json=body)

    recorder = ev.CallRecorder()
    gw = gw_cls(
        "http://127.0.0.1:11434",
        allow_remote=False,
        timeout=30.0,
        role="judge",
        recorder=recorder,
        transport=httpx.MockTransport(_handler),
    )
    payload: dict[str, Any] = {
        "messages": [
            {"role": "system", "content": "12345"},
            {"role": "user", "content": "abcdef"},
        ],
        "options": {"num_ctx": 4096, "num_predict": 300},
    }
    recorder.set_context(mode="end-to-end", set_name="V-proxy", item_id="g1")
    for _ in range(len(responses)):
        gw.post_json("/api/chat", payload)

    assert len(recorder.calls) == 4
    c0, c1, c2, c3 = recorder.calls
    assert c0["seq"] == 1
    assert c0["role"] == "judge"
    assert c0["mode"] == "end-to-end"
    assert c0["set"] == "V-proxy"
    assert c0["id"] == "g1"
    assert c0["outcome"] == "ok"
    assert c0["duration_s"] >= 0
    assert c0["prompt_chars"] == 11
    assert c0["num_ctx"] == 4096
    assert c0["num_predict"] == 300
    assert c0["prompt_eval_count"] == 100
    assert c0["prompt_eval_cached_count"] == 40
    assert c0["eval_count"] == 20
    assert c0["done_reason"] == "stop"
    assert c0["length_cut"] is False
    assert c0["ctx_pressure"] is False

    # Respons tanpa usage
    assert c1["prompt_eval_count"] is None
    assert c1["prompt_eval_cached_count"] is None
    assert c1["eval_count"] is None
    assert c1["done_reason"] is None
    assert c1["length_cut"] is None
    assert c1["ctx_pressure"] is None

    # Batas ctx_pressure & length_cut
    assert c2["length_cut"] is True
    assert c2["ctx_pressure"] is True
    assert c3["done_reason"] is None
    assert c3["length_cut"] is None
    assert c3["ctx_pressure"] is False

    summary = recorder.summarize()["judge|end-to-end|V-proxy"]
    assert summary["n_calls"] == 4
    assert summary["n_ok"] == 4
    assert summary["n_timeout"] == 0
    assert summary["n_error"] == 0
    assert summary["n_unavailable"] == 0
    assert summary["n_length_cut"] == 1
    assert summary["n_ctx_pressure"] == 1
    assert summary["n_usage_missing"] == 1
    assert summary["p90_s"] is not None
    assert summary["max_s"] is not None


# ---- E23: Dua timeout beruntun membuka breaker ------------------------------------------------
def test_e23_recording_gateway_consecutive_timeouts_open_breaker() -> None:
    gw_cls = ev._make_recording_gateway_class()

    def _timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout", request=request)

    recorder = ev.CallRecorder()
    gw = gw_cls(
        "http://127.0.0.1:11434",
        allow_remote=False,
        timeout=5.0,
        max_failures=2,
        role="judge_gold",
        recorder=recorder,
        transport=httpx.MockTransport(_timeout),
    )
    payload: dict[str, Any] = {"messages": [{"role": "user", "content": "hi"}], "options": {}}
    recorder.set_context(mode="gold-evidence", set_name="V-proxy", item_id="g1")

    with pytest.raises(LlmError):
        gw.post_json("/api/chat", payload)
    with pytest.raises(LlmError):
        gw.post_json("/api/chat", payload)
    with pytest.raises(LlmUnavailable):
        gw.post_json("/api/chat", payload)

    assert [c["outcome"] for c in recorder.calls] == ["timeout", "timeout", "unavailable"]
    gw_stat = recorder.gateway_summary()["judge_gold"]
    assert gw_stat["requests"] == 2
    assert gw_stat["errors"] == 2
    assert gw_stat["max_failures"] == 2
    assert gw_stat["stopped"] is True
    assert gw_stat["stopped_category"] == "timeouts"
    assert gw_stat["max_consecutive_timeouts"] == 2


# ---- E24: ConnectError, HTTP 500, dan reset timeout beruntun ----------------------------------
def test_e24_recording_gateway_connect_error_http500_and_reset() -> None:
    gw_cls = ev._make_recording_gateway_class()

    # Bagian 1: ConnectError -> unavailable & stopped_category="unavailable"
    def _conn_err(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    rec1 = ev.CallRecorder()
    gw1 = gw_cls(
        "http://127.0.0.1:11434",
        allow_remote=False,
        role="judge",
        recorder=rec1,
        transport=httpx.MockTransport(_conn_err),
    )
    with pytest.raises(LlmUnavailable):
        gw1.post_json("/api/chat", {"messages": []})
    assert rec1.calls[0]["outcome"] == "unavailable"
    assert rec1.gateway_summary()["judge"]["stopped"] is True
    assert rec1.gateway_summary()["judge"]["stopped_category"] == "unavailable"

    # Bagian 2: HTTP 500 -> error, gateway tidak stop; timeout -> ok -> timeout mereset counter
    step = 0

    def _mixed(request: httpx.Request) -> httpx.Response:
        nonlocal step
        step += 1
        if step == 1:
            return httpx.Response(500, json={"error": "server exploded"})
        if step in {2, 4}:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json={"message": {"content": "{}"}})

    rec2 = ev.CallRecorder()
    gw2 = gw_cls(
        "http://127.0.0.1:11434",
        allow_remote=False,
        max_failures=2,
        role="judge",
        recorder=rec2,
        transport=httpx.MockTransport(_mixed),
    )
    with pytest.raises(LlmError):
        gw2.post_json("/api/chat", {"messages": []})
    assert rec2.calls[0]["outcome"] == "error"
    assert rec2.gateway_summary()["judge"]["stopped"] is False

    with pytest.raises(LlmError):
        gw2.post_json("/api/chat", {"messages": []})
    gw2.post_json("/api/chat", {"messages": []})
    with pytest.raises(LlmError):
        gw2.post_json("/api/chat", {"messages": []})

    assert [c["outcome"] for c in rec2.calls] == ["error", "timeout", "ok", "timeout"]
    stat2 = rec2.gateway_summary()["judge"]
    assert stat2["stopped"] is False
    assert stat2["max_consecutive_timeouts"] == 1


# ---- E25: Tidak ada teks sentinel pada rekaman/JSON/terminal ----------------------------------
def test_e25_no_text_leak_in_recorder_and_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gw_cls = ev._make_recording_gateway_class()
    sentinel_msg = "SENTINEL_MSG_TEXT_9988"
    sentinel_err = "SENTINEL_ERR_BODY_7766"

    def _err500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": sentinel_err})

    recorder = ev.CallRecorder()
    gw = gw_cls(
        "http://127.0.0.1:11434",
        allow_remote=False,
        role="judge",
        recorder=recorder,
        transport=httpx.MockTransport(_err500),
    )
    with pytest.raises(LlmError):
        gw.post_json(
            "/api/chat",
            {"messages": [{"role": "user", "content": sentinel_msg}], "options": {}},
        )
    serialized = json.dumps(
        {
            "llm_calls": recorder.calls,
            "llm_summary": recorder.summarize(),
            "gateway": recorder.gateway_summary(),
        }
    )
    assert sentinel_msg not in serialized
    assert sentinel_err not in serialized

    base, gold_path, _, cfg_path = _make_gold_env(tmp_path, claim_sentinel=sentinel_msg)
    out = tmp_path / "e25.json"

    def _boom_with_sentinel(system: str, user: str, schema: dict[str, Any], idx: int) -> str:
        if "search query" in system:
            return json.dumps({"query": "anaerobic fermentation yeast biomass bioethanol"})
        raise LlmError(f"boom {sentinel_err}")

    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        client_factory=lambda **kw: FakeClientNoTemp(
            seed=kw["seed"], responder=_boom_with_sentinel
        ),
    )
    assert code == 3
    raw_json = out.read_text(encoding="utf-8")
    captured = capsys.readouterr()
    for sentinel in (sentinel_msg, sentinel_err):
        assert sentinel not in raw_json
        assert sentinel not in captured.out
        assert sentinel not in captured.err


# ---- E26: --llm-timeout bawaan, validasi, peringatan ------------------------------------------
@pytest.mark.parametrize("bad_timeout", ["0", "-5", "nan", "inf", "-inf", "3600.1"])
def test_e26_llm_timeout_validation_and_default(tmp_path: Path, bad_timeout: str) -> None:
    from naskah_lint.llm.gateway import DEFAULT_TIMEOUT

    assert ev.DEFAULT_LLM_TIMEOUT_S == DEFAULT_TIMEOUT
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--judge-model",
            "m",
            f"--llm-timeout={bad_timeout}",
            "--check",
        ]
    )
    assert code == 2


def test_e26_llm_timeout_non_default_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out_def = tmp_path / "def.json"
    code_def = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_def"),
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out_def),
        ],
        client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"]),
    )
    assert code_def == 0
    capsys.readouterr()
    data_def = json.loads(out_def.read_text(encoding="utf-8"))
    assert data_def["run"]["llm_timeout_s"] == ev.DEFAULT_LLM_TIMEOUT_S
    assert data_def["run"]["llm_timeout_is_default"] is True
    assert data_def["run"]["warnings"] == []
    assert data_def["run"]["calls_recorded"] is False

    out_custom = tmp_path / "custom.json"
    code_custom = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_custom"),
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--llm-timeout",
            "240.0",
            "--out",
            str(out_custom),
        ],
        client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"]),
    )
    assert code_custom == 0
    stdout_custom = capsys.readouterr().out
    data_custom = json.loads(out_custom.read_text(encoding="utf-8"))
    assert data_custom["invalid_run"] is False
    assert data_custom["run"]["llm_timeout_s"] == 240.0
    assert data_custom["run"]["llm_timeout_is_default"] is False
    assert "llm_timeout_non_default" in data_custom["run"]["warnings"]
    assert "non-bawaan" in stdout_custom


# ---- E27: J4 mengecualikan unsupported tanpa bukti & none_with_quote gagal --------------------
def test_e27_j4_unsupported_without_evidence_and_none_with_quote() -> None:
    assert "none_with_quote" in ev.GROUNDING_REASONS
    rows = [
        {
            "votes": [
                # Dikecualikan dari penyebut
                {"raw_verdict": "unsupported", "degraded_reason": None, "evidence_index": None},
                # Masuk penyebut & lulus
                {"raw_verdict": "unsupported", "degraded_reason": None, "evidence_index": 0},
                # Masuk penyebut & gagal (none_with_quote)
                {
                    "raw_verdict": "unsupported",
                    "degraded_reason": "none_with_quote",
                    "evidence_index": None,
                },
                # Dict lama tanpa kunci evidence_index tetap masuk penyebut & lulus
                {"raw_verdict": "unsupported", "degraded_reason": None},
                # Struktural tetap terpisah
                {"raw_verdict": None, "degraded_reason": "invalid_json"},
            ]
        }
    ]
    res = ev.eval_j4(rows)
    assert res["n"] == 3
    assert res["passed"] == 2
    assert res["unsupported_without_evidence"] == 1
    assert res["structural_failures"] == 1
    assert res["structural_by_reason"] == {"invalid_json": 1}
    assert res["status"] == "GAGAL"


# ---- E28: votes memuat evidence_index & stats memuat kunci cjv2 -------------------------------
def test_e28_votes_evidence_index_and_judge_stats_keys(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / "e28.json"

    def _responder(system: str, user: str, schema: dict[str, Any], idx: int) -> str:
        if "search query" in system:
            if "in English" in system:
                return json.dumps({"query": "anaerobic fermentation yeast biomass bioethanol"})
            return json.dumps({"query": "fermentasi anaerobik ragi biomassa bioetanol"})
        return json.dumps(
            {
                "verdict": "unsupported",
                "evidence_id": "none",
                "evidence_quote": "",
                "issue_type": "none",
                "reason": "tidak didukung bukti",
            }
        )

    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"], responder=_responder),
    )
    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    for key in ("none_with_quote", "unsupported_no_evidence"):
        assert key in data["stats"]["judge_e2e"]
        assert key in data["stats"]["judge_gold"]
    votes_seen = [v for item in data["items"] for v in item["votes"]]
    assert votes_seen
    assert all("evidence_index" in v for v in votes_seen)
    assert any(
        v["raw_verdict"] == "unsupported" and v["evidence_index"] is None for v in votes_seen
    )
    assert data["criteria"]["J4"]["unsupported_without_evidence"] > 0


# ---- E29: info.findings_without_evidence, v_pair_unsupported, dan J7 tak berubah --------------
def test_e29_info_findings_without_evidence_v_pair_unsupported_and_j7_unchanged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    items = [
        {
            "id": "p1",
            "set": "V-proxy",
            "label": "supported",
            "verdict": "unsupported",
            "votes": [{"evidence_index": None}],
        },
        {
            "id": "p2",
            "set": "V-proxy",
            "label": "supported",
            "verdict": "unsupported",
            "votes": [{"evidence_index": 0}],
        },
        {
            "id": "p3",
            "set": "V-proxy",
            "label": "supported",
            "verdict": "contradicted",
            "votes": [{"evidence_index": 0}],
        },
        {
            "id": "pair:1",
            "set": "V-pair",
            "label": "insufficient_evidence",
            "language_category": "satu_bahasa",
            "verdict": "unsupported",
            "votes": [{"evidence_index": None}],
        },
        {
            "id": "pair:2",
            "set": "V-pair",
            "label": "insufficient_evidence",
            "language_category": "lintas_bahasa",
            "verdict": "unsupported",
            "votes": [{"evidence_index": 1}],
        },
        {
            "id": "pair:3",
            "set": "V-pair",
            "label": "insufficient_evidence",
            "language_category": "lintas_bahasa",
            "verdict": "insufficient_evidence",
            "votes": [{"evidence_index": None}],
        },
    ]
    fwe = ev.compute_findings_without_evidence(items)
    assert fwe["unsupported_without_evidence"] == 2
    assert fwe["unsupported_with_evidence"] == 2
    assert fwe["other_findings"] == 1
    assert fwe["by_set"]["V-proxy"]["by_label"]["supported"][
        "unsupported_without_evidence_ids"
    ] == ["p1"]
    vpu = ev.compute_v_pair_unsupported(items)
    assert vpu["n"] == 3
    assert vpu["unsupported"] == 2
    assert vpu["unsupported_without_evidence"] == 1
    assert vpu["unsupported_ids"] == ["pair:1", "pair:2"]
    assert vpu["by_language"]["satu_bahasa"] == {
        "n": 1,
        "unsupported": 1,
        "unsupported_without_evidence": 1,
        "unsupported_ids": ["pair:1"],
    }
    assert vpu["by_language"]["lintas_bahasa"] == {
        "n": 2,
        "unsupported": 1,
        "unsupported_without_evidence": 0,
        "unsupported_ids": ["pair:2"],
    }
    # J7 tetap hanya menghitung supported dan contradicted
    assert ev.eval_j7(items)["value"] == 0
    assert ev.eval_j7(items)["status"] == "LULUS"

    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / "e29.json"
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev"),
                "--judge-model",
                "fake-judge",
                "--pairs",
                "2",
                "--out",
                str(out),
            ],
            client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"]),
        )
        == 0
    )
    stdout = capsys.readouterr().out
    data = json.loads(out.read_text(encoding="utf-8"))
    assert "findings_without_evidence" in data["info"]
    assert "v_pair_unsupported" in data["info"]
    assert "findings_without_evidence" in data["diagnostic_gold_evidence"]["info"]
    assert "INFO unsupported_tanpa_bukti=" in stdout
    assert "INFO V-pair unsupported=" in stdout


# ---- E30: Isolasi mode gold-evidence ----------------------------------------------------------
def test_e30_gold_isolation_partial_aborted_and_e2e_unchanged(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)

    def _ok_resp(system: str, user: str, schema: dict[str, Any], idx: int) -> str:
        if "search query" in system:
            return json.dumps({"query": "anaerobic fermentation yeast biomass bioethanol"})
        return json.dumps(
            {
                "verdict": "insufficient_evidence",
                "evidence_id": "none",
                "evidence_quote": "",
                "issue_type": "none",
                "reason": "ok",
            }
        )

    def _partial_gold(system: str, user: str, schema: dict[str, Any], idx: int) -> str:
        if idx == 1:
            raise LlmError("single gold timeout")
        return _ok_resp(system, user, schema, idx)

    def _make_factory_a(**kw: Any) -> Any:
        if kw["role"] == "judge_gold":
            return FakeClientNoTemp(seed=kw["seed"], responder=_partial_gold)
        return FakeClientNoTemp(seed=kw["seed"], responder=_ok_resp)

    # (a) LlmError biasa pada sebagian pasangan gold -> exit 0, status partial
    out_a = tmp_path / "e30a.json"
    code_a = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_a"),
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out_a),
        ],
        client_factory=_make_factory_a,
    )
    assert code_a == 0
    data_a = json.loads(out_a.read_text(encoding="utf-8"))
    assert data_a["invalid_run"] is False
    assert "gold_evidence_llm_error" in data_a["diagnostic_warnings"]
    diag_a = data_a["diagnostic_gold_evidence"]
    assert diag_a["status"] == "partial"
    assert diag_a["n_excluded"] == 1
    assert diag_a["not_run_ids"] == []
    gold_items_a = [r for r in data_a["items"] if r["mode"] == "gold-evidence"]
    excluded_a = [r for r in gold_items_a if r.get("excluded_from_diagnostic")]
    assert len(excluded_a) == 1
    assert diag_a["J5"]["n"] + 1 == len([r for r in gold_items_a if r["set"] == "V-proxy"])

    # (b) LlmUnavailable pada gold -> berhenti, sisa not_run_ids, status aborted, exit 0 (both)
    def _unavail_gold(system: str, user: str, schema: dict[str, Any], idx: int) -> str:
        if idx == 2:
            raise LlmUnavailable("breaker open")
        return _ok_resp(system, user, schema, idx)

    def _make_factory_b(**kw: Any) -> Any:
        if kw["role"] == "judge_gold":
            return FakeClientNoTemp(seed=kw["seed"], responder=_unavail_gold)
        return FakeClientNoTemp(seed=kw["seed"], responder=_ok_resp)

    out_b = tmp_path / "e30b.json"
    code_b = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_b"),
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out_b),
        ],
        client_factory=_make_factory_b,
    )
    assert code_b == 0
    data_b = json.loads(out_b.read_text(encoding="utf-8"))
    assert data_b["invalid_run"] is False
    assert "gold_evidence_llm_error" in data_b["diagnostic_warnings"]
    diag_b = data_b["diagnostic_gold_evidence"]
    assert diag_b["status"] == "aborted"
    assert diag_b["n_run"] == 1
    assert len(diag_b["not_run_ids"]) == 5
    gold_items_b = [r for r in data_b["items"] if r["mode"] == "gold-evidence"]
    assert len(gold_items_b) == 1
    assert all(r["degraded_reason"] != "llm_error" for r in gold_items_b)

    # (c) LlmError pada e2e -> judge_llm_error di invalid_reasons, exit 3
    def _e2e_err(system: str, user: str, schema: dict[str, Any], idx: int) -> str:
        if "search query" in system:
            return json.dumps({"query": "anaerobic fermentation yeast biomass bioethanol"})
        raise LlmError("e2e fail")

    def _make_factory_c(**kw: Any) -> Any:
        if kw["role"] == "judge":
            return FakeClientNoTemp(seed=kw["seed"], responder=_e2e_err)
        return FakeClientNoTemp(seed=kw["seed"], responder=_ok_resp)

    out_c = tmp_path / "e30c.json"
    code_c = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_c"),
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out_c),
        ],
        client_factory=_make_factory_c,
    )
    assert code_c == 3
    assert "judge_llm_error" in json.loads(out_c.read_text(encoding="utf-8"))["invalid_reasons"]

    # (d) --mode gold-evidence dengan status aborted -> gold_evidence_aborted, exit 3
    out_d = tmp_path / "e30d.json"
    code_d = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_d"),
            "--mode",
            "gold-evidence",
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out_d),
        ],
        client_factory=_make_factory_b,
    )
    assert code_d == 3
    data_d = json.loads(out_d.read_text(encoding="utf-8"))
    assert "gold_evidence_aborted" in data_d["invalid_reasons"]

    # (e) hash berubah -> tetap exit 3
    out_e = tmp_path / "e30e.json"

    def _mutate() -> None:
        cfg_path.write_text(cfg_path.read_text(encoding="utf-8") + "\n# mut\n", encoding="utf-8")

    code_e = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_e"),
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out_e),
        ],
        client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"]),
        hash_hook=_mutate,
    )
    assert code_e == 3
    assert "input_hash_changed" in json.loads(out_e.read_text(encoding="utf-8"))["invalid_reasons"]


# ---- E31: Klien gold terpisah & kegagalan health klien gold -----------------------------------
def test_e31_separate_gold_client_and_health_failure(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)

    roles_both: list[str] = []

    def _factory_both(**kw: Any) -> Any:
        roles_both.append(kw["role"])
        return FakeClientNoTemp(seed=kw["seed"])

    out_both = tmp_path / "both.json"
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_both"),
                "--mode",
                "both",
                "--judge-model",
                "fake-judge",
                "--pairs",
                "2",
                "--out",
                str(out_both),
            ],
            client_factory=_factory_both,
        )
        == 0
    )
    assert roles_both == ["judge", "translator", "judge_gold"]

    roles_e2e: list[str] = []

    def _factory_e2e(**kw: Any) -> Any:
        roles_e2e.append(kw["role"])
        return FakeClientNoTemp(seed=kw["seed"])

    out_e2e = tmp_path / "e2e.json"
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_e2e"),
                "--mode",
                "end-to-end",
                "--judge-model",
                "fake-judge",
                "--pairs",
                "2",
                "--out",
                str(out_e2e),
            ],
            client_factory=_factory_e2e,
        )
        == 0
    )
    assert roles_e2e == ["judge", "translator"]

    # Kegagalan health klien gold -> peringatan diagnostik aborted, e2e tetap valid (exit 0)
    def _factory_gold_down(**kw: Any) -> Any:
        if kw["role"] == "judge_gold":
            return FakeClientNoTemp(seed=kw["seed"], usable=False)
        return FakeClientNoTemp(seed=kw["seed"])

    out_down = tmp_path / "down.json"
    code_down = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_down"),
            "--mode",
            "both",
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out_down),
        ],
        client_factory=_factory_gold_down,
    )
    assert code_down == 0
    data_down = json.loads(out_down.read_text(encoding="utf-8"))
    assert data_down["invalid_run"] is False
    assert "judge_gold_health_unusable" in data_down["diagnostic_warnings"]
    assert data_down["diagnostic_gold_evidence"]["status"] == "aborted"
    assert data_down["diagnostic_gold_evidence"]["n_run"] == 0
    assert len(data_down["diagnostic_gold_evidence"]["not_run_ids"]) == 6


# ---- E32: Kode keluar 2 dan 3 serta penulisan berkas pada kode 3 ------------------------------
def test_e32_exit_codes_and_json_written_on_exit_3(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    assert ev.main(["--gold", str(gold_path), "--config", str(cfg_path)]) == 2

    out_invalid = tmp_path / "invalid.json"

    def _factory_judge_down(**kw: Any) -> Any:
        if kw["role"] == "judge":
            return FakeClientNoTemp(seed=kw["seed"], usable=False)
        return FakeClientNoTemp(seed=kw["seed"])

    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out_invalid),
        ],
        client_factory=_factory_judge_down,
    )
    assert code == 3
    assert out_invalid.is_file()
    data = json.loads(out_invalid.read_text(encoding="utf-8"))
    assert data["schema_version"] == 2
    assert data["invalid_run"] is True
    assert "judge_health_unusable" in data["invalid_reasons"]
    for key in ("diagnostic_warnings", "info", "llm_calls", "llm_summary", "gateway"):
        assert key in data


# ---- E33: schema_version == 2 dan docstring cjv2 ----------------------------------------------
def test_e33_schema_version_2_and_cjv2_docstring(tmp_path: Path) -> None:
    assert ev.SCHEMA_VERSION == 2
    assert ev.__doc__ is not None
    assert "cjv2" in ev.__doc__
    assert ("cjv" + "1") not in ev.__doc__
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / "schema.json"
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev"),
                "--judge-model",
                "fake-judge",
                "--pairs",
                "2",
                "--out",
                str(out),
            ],
            client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"]),
        )
        == 0
    )
    assert json.loads(out.read_text(encoding="utf-8"))["schema_version"] == 2


# ---- E34: Subprocess import guard & lazy gateway subclass -------------------------------------
def test_e34_import_guard_and_lazy_gateway_subclass() -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    code = (
        "import importlib.util, sys;"
        f"s = importlib.util.spec_from_file_location('ev_lazy', {str(SCRIPT_EV)!r});"
        "m = importlib.util.module_from_spec(s); sys.modules['ev_lazy'] = m;"
        "s.loader.exec_module(m);"
        "llm_mods = [n for n in sys.modules if n.startswith('naskah_lint.llm')];"
        "has_cls = hasattr(m, 'RecordingGateway');"
        "cache_size = m._make_recording_gateway_class.cache_info().currsize;"
        "assert not llm_mods, llm_mods;"
        "assert not has_cls;"
        "assert cache_size == 0, cache_size;"
        "print('ok')"
    )
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


# ---- Helper MockTransport Ollama untuk E35-E48 ------------------------------------------------
def _make_ollama_mock_transport(
    *,
    models: tuple[str, ...] = ("granite4.2:3b", "llama3.2:3b"),
    judge_thinking_calls: set[int] | None = None,
    judge_thinking_text: str = "SENTINEL_THINK_SECRET_9911",
    load_duration_ns: int | None = 500_000_000,
    unload_mode: str = "ok",
    unload_error_body: str = "SENTINEL_UNLOAD_ERR_4455",
    judge_verdict: str = "insufficient_evidence",
) -> tuple[httpx.MockTransport, list[dict[str, Any]]]:
    """Bangun ``httpx.MockTransport`` Ollama yang mencatat urutan dan body tiap permintaan."""
    requests_log: list[dict[str, Any]] = []
    judge_call_idx = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal judge_call_idx
        path = request.url.path
        body: dict[str, Any] | None = None
        if request.content:
            body = json.loads(request.content.decode("utf-8"))
        role_hint = ""
        if path == "/api/chat" and isinstance(body, dict):
            msgs = body.get("messages") or []
            sys_txt = msgs[0].get("content", "") if msgs and isinstance(msgs[0], dict) else ""
            role_hint = "translator" if "search query" in sys_txt else "judge"
        requests_log.append(
            {
                "method": request.method,
                "path": path,
                "body": json.loads(json.dumps(body)) if body is not None else None,
                "role_hint": role_hint,
            }
        )

        if path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": m, "digest": f"abc{idx:012d}"} for idx, m in enumerate(models)
                    ]
                },
            )

        if path == "/api/generate":
            if unload_mode == "http500":
                return httpx.Response(500, json={"error": unload_error_body})
            if unload_mode == "timeout":
                raise httpx.ReadTimeout("unload timed out", request=request)
            if unload_mode == "connect_error":
                raise httpx.ConnectError("unload refused", request=request)
            return httpx.Response(200, json={"done": True, "done_reason": "unload"})

        if path == "/api/chat":
            if role_hint == "translator":
                msgs = (body or {}).get("messages") or []
                sys_txt = msgs[0].get("content", "") if msgs and isinstance(msgs[0], dict) else ""
                if "in English" in sys_txt:
                    content = json.dumps(
                        {"query": "anaerobic fermentation yeast biomass bioethanol efficiency"}
                    )
                else:
                    content = json.dumps(
                        {"query": "fermentasi anaerobik ragi biomassa bioetanol efisiensi"}
                    )
                resp: dict[str, Any] = {
                    "message": {"content": content},
                    "prompt_eval_count": 50,
                    "eval_count": 12,
                    "done_reason": "stop",
                }
                if load_duration_ns is not None:
                    resp["load_duration"] = load_duration_ns
                return httpx.Response(200, json=resp)

            judge_call_idx += 1
            include_think = judge_call_idx in (judge_thinking_calls or set())
            msg_obj: dict[str, Any] = {
                "content": json.dumps(
                    {
                        "verdict": judge_verdict,
                        "evidence_id": "none",
                        "evidence_quote": "",
                        "issue_type": "none",
                        "reason": "SENTINEL_REASON_XYZ",
                    }
                )
            }
            if include_think:
                msg_obj["thinking"] = judge_thinking_text
            resp = {
                "message": msg_obj,
                "prompt_eval_count": 120,
                "eval_count": 25,
                "done_reason": "stop",
            }
            if load_duration_ns is not None:
                resp["load_duration"] = load_duration_ns
            return httpx.Response(200, json=resp)

        return httpx.Response(404, json={"error": "not found"})

    return httpx.MockTransport(_handler), requests_log


# ---- E35 (C1): Penyuntikan think:false pada RecordingGateway ----------------------------------
def test_e35_c1_think_injection_rules() -> None:
    gw_cls = ev._make_recording_gateway_class()
    sent: list[tuple[str, str, dict[str, Any]]] = []

    def _make_gw(role: str, judge_think: str, rec: ev.CallRecorder) -> Any:
        def _handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            sent.append((role, request.url.path, body))
            return httpx.Response(200, json={"message": {"content": "{}"}})

        return gw_cls(
            "http://127.0.0.1:11434",
            allow_remote=False,
            role=role,
            recorder=rec,
            judge_think=judge_think,
            transport=httpx.MockTransport(_handler),
        )

    rec = ev.CallRecorder()
    # judge & judge_gold dengan judge_think="off" -> disuntik; dict asli tidak dimutasi
    for role in ("judge", "judge_gold"):
        gw = _make_gw(role, "off", rec)
        original: dict[str, Any] = {"model": "granite4.2:3b", "messages": []}
        gw.post_json("/api/chat", original)
        assert "think" not in original
        assert sent[-1][2]["think"] is False
        assert rec.calls[-1]["think_injected"] is True

    # Payload yang sudah memuat "think" tidak ditimpa
    gw_judge = _make_gw("judge", "off", rec)
    preset: dict[str, Any] = {"model": "granite4.2:3b", "messages": [], "think": True}
    gw_judge.post_json("/api/chat", preset)
    assert sent[-1][2]["think"] is True
    assert rec.calls[-1]["think_injected"] is False

    # Peran translator tidak pernah disuntik
    gw_trans = _make_gw("translator", "off", rec)
    trans_payload: dict[str, Any] = {"model": "llama3.2:3b", "messages": []}
    gw_trans.post_json("/api/chat", trans_payload)
    assert "think" not in sent[-1][2]
    assert rec.calls[-1]["think_injected"] is False

    # judge_think="default" tidak menyuntik
    gw_def = _make_gw("judge", "default", rec)
    def_payload: dict[str, Any] = {"model": "granite4.2:3b", "messages": []}
    gw_def.post_json("/api/chat", def_payload)
    assert "think" not in sent[-1][2]
    assert rec.calls[-1]["think_injected"] is False


# ---- E36 (C2): has_thinking dan tidak ada kebocoran teks pikiran ------------------------------
def test_e36_c2_has_thinking_and_no_thought_leak(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gw_cls = ev._make_recording_gateway_class()
    sentinel = "SENTINEL_THOUGHT_SECRET_7788"
    responses: list[Any] = [
        {"message": {"content": "{}", "thinking": f"analisis {sentinel}"}},
        {"message": {"content": "{}", "thinking": "   "}},
        {"message": {"content": "{}"}},
        {"other": 1},
        httpx.Response(500, json={"error": sentinel}),
    ]
    idx = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal idx
        item = responses[idx]
        idx += 1
        if isinstance(item, httpx.Response):
            return item
        return httpx.Response(200, json=item)

    rec = ev.CallRecorder()
    gw = gw_cls(
        "http://127.0.0.1:11434",
        allow_remote=False,
        role="judge",
        recorder=rec,
        judge_think="default",
        transport=httpx.MockTransport(_handler),
    )
    for i in range(len(responses)):
        if i == 4:
            with pytest.raises(LlmError):
                gw.post_json("/api/chat", {"messages": []})
        else:
            gw.post_json("/api/chat", {"messages": []})

    assert [c["has_thinking"] for c in rec.calls] == [True, False, False, None, None]
    assert sentinel not in json.dumps(rec.calls)

    # Uji end-to-end dengan judge_think="default" dan sentinel di message.thinking
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / "c2.json"
    transport, _ = _make_ollama_mock_transport(
        judge_thinking_calls={1, 2},
        judge_thinking_text=sentinel,
    )
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--mode",
            "end-to-end",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        transport=transport,
    )
    assert code == 0
    captured = capsys.readouterr()
    raw_json = out.read_text(encoding="utf-8")
    assert sentinel not in raw_json
    assert sentinel not in captured.out
    assert sentinel not in captured.err


# ---- E37 (C3): Pengaman awal N=3 untuk think:false --------------------------------------------
def test_e37_c3_think_probe_guard(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)

    # (a) Panggilan 1..3 bersih, ke-4 & ke-5 bocor -> run tetap selesai, warning sekali
    out_late = tmp_path / "c3_late.json"
    t_late, _ = _make_ollama_mock_transport(judge_thinking_calls={4, 5})
    code_late = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_late"),
            "--mode",
            "end-to-end",
            "--schedule",
            "two-stage",
            "--judge-think",
            "off",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out_late),
        ],
        transport=t_late,
    )
    assert code_late == 0
    d_late = json.loads(out_late.read_text(encoding="utf-8"))
    assert d_late["invalid_run"] is False
    assert d_late["run"]["warnings"].count("judge_think_leak_after_probe") == 1
    assert d_late["run"]["aborted"] is None

    # (b) Panggilan ke-2 bocor pada two-stage + both -> berhenti, exit 3, gold tidak jalan
    out_abort = tmp_path / "c3_abort.json"
    t_abort, log_abort = _make_ollama_mock_transport(judge_thinking_calls={2})
    hash_called = False

    def _hash_hook() -> None:
        nonlocal hash_called
        hash_called = True

    code_abort = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_abort"),
            "--mode",
            "both",
            "--schedule",
            "two-stage",
            "--judge-think",
            "off",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out_abort),
        ],
        transport=t_abort,
        hash_hook=_hash_hook,
    )
    assert code_abort == 3
    assert hash_called is True
    d_abort = json.loads(out_abort.read_text(encoding="utf-8"))
    assert d_abort["invalid_run"] is True
    assert "judge_think_not_honored" in d_abort["invalid_reasons"]
    assert d_abort["run"]["aborted"] == {
        "reason": "judge_think_not_honored",
        "phase": "phase2",
        "n_judged": 1,
    }
    assert "diagnostic_gold_evidence" not in d_abort
    assert len(d_abort["items"]) == 1
    judge_reqs = [r for r in log_abort if r["role_hint"] == "judge"]
    assert len(judge_reqs) == 2

    # (b2) Sama pada jalur interleaved -> aborted.phase == "interleaved"
    out_il = tmp_path / "c3_il.json"
    t_il, _ = _make_ollama_mock_transport(judge_thinking_calls={2})
    code_il = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_il"),
            "--mode",
            "both",
            "--schedule",
            "interleaved",
            "--judge-think",
            "off",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out_il),
        ],
        transport=t_il,
    )
    assert code_il == 3
    d_il = json.loads(out_il.read_text(encoding="utf-8"))
    assert d_il["run"]["aborted"]["phase"] == "interleaved"
    assert "diagnostic_gold_evidence" not in d_il

    # (c) judge_think="default" dengan thinking pada panggilan ke-1 -> tidak ada pengaman
    out_def = tmp_path / "c3_def.json"
    t_def, _ = _make_ollama_mock_transport(judge_thinking_calls={1})
    code_def = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_def"),
            "--mode",
            "end-to-end",
            "--judge-think",
            "default",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out_def),
        ],
        transport=t_def,
    )
    assert code_def == 0

    # (d) judge_gold bocor pada panggilan awal -> hanya diagnostic_warnings, aborted, exit 0
    out_gold = tmp_path / "c3_gold.json"
    gw_cls = ev._make_recording_gateway_class()
    gold_hits = 0

    def _gold_handler(request: httpx.Request) -> httpx.Response:
        nonlocal gold_hits
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": "granite4.2:3b", "digest": "abc000000000001"}]},
            )
        gold_hits += 1
        msg: dict[str, Any] = {
            "content": json.dumps(
                {
                    "verdict": "insufficient_evidence",
                    "evidence_id": "none",
                    "evidence_quote": "",
                    "issue_type": "none",
                    "reason": "ok",
                }
            )
        }
        if gold_hits == 1:
            msg["thinking"] = "SECRET_GOLD_THINK"
        return httpx.Response(200, json={"message": msg, "done_reason": "stop"})

    from naskah_lint.llm.ollama import OllamaClient

    rec_g = ev.CallRecorder()
    gw_g = gw_cls(
        "http://127.0.0.1:11434",
        allow_remote=False,
        role="judge_gold",
        recorder=rec_g,
        judge_think="off",
        transport=httpx.MockTransport(_gold_handler),
    )
    gold_client_obj = OllamaClient(gw_g, "granite4.2:3b", seed=7)
    code_gold = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_gold"),
            "--mode",
            "both",
            "--judge-think",
            "off",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out_gold),
        ],
        client_factory=lambda **kw: (
            gold_client_obj if kw["role"] == "judge_gold" else FakeClientNoTemp(seed=kw["seed"])
        ),
    )
    assert code_gold == 0
    d_gold = json.loads(out_gold.read_text(encoding="utf-8"))
    assert d_gold["invalid_run"] is False
    assert "judge_think_not_honored" in d_gold["diagnostic_warnings"]
    assert d_gold["diagnostic_gold_evidence"]["status"] == "aborted"
    assert d_gold["diagnostic_gold_evidence"]["not_run_ids"]
    assert "SECRET_GOLD_THINK" not in out_gold.read_text(encoding="utf-8")


# ---- E38 (C4): Bendera run.think_injected -----------------------------------------------------
def test_e38_c4_run_think_injected_flag(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)

    # True saat --judge-think off dengan MockTransport
    out_on = tmp_path / "c4_on.json"
    t_on, _ = _make_ollama_mock_transport()
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_on"),
                "--mode",
                "end-to-end",
                "--judge-think",
                "off",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_on),
            ],
            transport=t_on,
        )
        == 0
    )
    assert json.loads(out_on.read_text(encoding="utf-8"))["run"]["think_injected"] is True

    # False saat --judge-think default
    out_def = tmp_path / "c4_def.json"
    t_def, _ = _make_ollama_mock_transport()
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_def"),
                "--mode",
                "end-to-end",
                "--judge-think",
                "default",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_def),
            ],
            transport=t_def,
        )
        == 0
    )
    assert json.loads(out_def.read_text(encoding="utf-8"))["run"]["think_injected"] is False

    # False saat client_factory suntikan tanpa gateway perekam meski --judge-think off
    out_fake = tmp_path / "c4_fake.json"
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_fake"),
                "--mode",
                "end-to-end",
                "--judge-think",
                "off",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_fake),
            ],
            client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"]),
        )
        == 0
    )
    assert json.loads(out_fake.read_text(encoding="utf-8"))["run"]["think_injected"] is False


# ---- E39 (C5): Urutan ketat dua tahap dan kesamaan urutan pasangan ----------------------------
def test_e39_c5_two_stage_order_and_unload_body(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)

    out_il = tmp_path / "c5_il.json"
    t_il, _ = _make_ollama_mock_transport()
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_il"),
                "--mode",
                "end-to-end",
                "--schedule",
                "interleaved",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_il),
            ],
            transport=t_il,
        )
        == 0
    )

    out_ts = tmp_path / "c5_ts.json"
    t_ts, log_ts = _make_ollama_mock_transport()
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_ts"),
                "--mode",
                "end-to-end",
                "--schedule",
                "two-stage",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_ts),
            ],
            transport=t_ts,
        )
        == 0
    )

    trans_idx = [i for i, r in enumerate(log_ts) if r["role_hint"] == "translator"]
    unload_idx = [i for i, r in enumerate(log_ts) if r["path"] == "/api/generate"]
    judge_idx = [i for i, r in enumerate(log_ts) if r["role_hint"] == "judge"]

    assert trans_idx
    assert judge_idx
    assert len(unload_idx) == 1
    u = unload_idx[0]
    assert max(trans_idx) < u < min(judge_idx)
    assert all(i < u for i in trans_idx)
    assert log_ts[u]["body"] == {"model": "llama3.2:3b", "keep_alive": 0}
    assert "prompt" not in log_ts[u]["body"]

    d_il = json.loads(out_il.read_text(encoding="utf-8"))
    d_ts = json.loads(out_ts.read_text(encoding="utf-8"))
    assert [r["id"] for r in d_ts["items"]] == [r["id"] for r in d_il["items"]]
    assert d_ts["run"]["phase_totals"]["phase1_s"] is not None
    assert d_ts["run"]["phase_totals"]["unload_s"] is not None
    assert d_ts["run"]["phase_totals"]["phase2_s"] is not None
    assert d_ts["run"]["phase_totals"]["gold_s"] is None


# ---- E40 (C6): Outcome unload (ok, error, timeout, unavailable, skipped_*) --------------------
@pytest.mark.parametrize(
    ("unload_mode", "expected_outcome", "expect_warning"),
    [
        ("ok", "ok", False),
        ("http500", "error", True),
        ("timeout", "timeout", True),
        ("connect_error", "unavailable", True),
    ],
)
def test_e40_c6_unload_outcomes(
    tmp_path: Path, unload_mode: str, expected_outcome: str, expect_warning: bool
) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / f"c6_{unload_mode}.json"
    transport, log = _make_ollama_mock_transport(unload_mode=unload_mode)
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / f"ev_{unload_mode}"),
            "--mode",
            "end-to-end",
            "--schedule",
            "two-stage",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        transport=transport,
    )
    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["invalid_run"] is False
    assert data["unload"]["attempted"] is True
    assert data["unload"]["model"] == "llama3.2:3b"
    assert data["unload"]["outcome"] == expected_outcome
    assert data["unload"]["duration_s"] is not None
    assert ("translator_unload_failed" in data["run"]["warnings"]) is expect_warning
    assert any(r["role_hint"] == "judge" for r in log)
    assert not any(
        c["role"] == "translator" and c.get("phase") == "phase2" for c in data["llm_calls"]
    )


def test_e40_c6_unload_skipped_cases(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)

    # Same model -> skipped_same_model, 0 /api/generate
    out_same = tmp_path / "c6_same.json"
    t_same, log_same = _make_ollama_mock_transport(models=("llama3.2:3b",))
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_same"),
                "--mode",
                "end-to-end",
                "--schedule",
                "two-stage",
                "--judge-model",
                "llama3.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_same),
            ],
            transport=t_same,
        )
        == 0
    )
    d_same = json.loads(out_same.read_text(encoding="utf-8"))
    assert d_same["unload"]["attempted"] is False
    assert d_same["unload"]["outcome"] == "skipped_same_model"
    assert not any(r["path"] == "/api/generate" for r in log_same)

    # Interleaved -> attempted False, 0 /api/generate
    out_il = tmp_path / "c6_il.json"
    t_il, log_il = _make_ollama_mock_transport()
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_il"),
                "--mode",
                "end-to-end",
                "--schedule",
                "interleaved",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_il),
            ],
            transport=t_il,
        )
        == 0
    )
    d_il = json.loads(out_il.read_text(encoding="utf-8"))
    assert d_il["unload"]["attempted"] is False
    assert not any(r["path"] == "/api/generate" for r in log_il)

    # Gateway tanpa unload_model (klien palsu) -> skipped_not_supported
    out_ns = tmp_path / "c6_ns.json"
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_ns"),
                "--mode",
                "end-to-end",
                "--schedule",
                "two-stage",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_ns),
            ],
            client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"]),
        )
        == 0
    )
    d_ns = json.loads(out_ns.read_text(encoding="utf-8"))
    assert d_ns["unload"]["attempted"] is False
    assert d_ns["unload"]["outcome"] == "skipped_not_supported"


# ---- E41 (C7): Interaksi --mode dan --schedule two-stage --------------------------------------
def test_e41_c7_mode_interactions_with_two_stage(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)

    # end-to-end + two-stage: tanpa gold
    out_e2e = tmp_path / "c7_e2e.json"
    t_e2e, _ = _make_ollama_mock_transport()
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_e2e"),
                "--mode",
                "end-to-end",
                "--schedule",
                "two-stage",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_e2e),
            ],
            transport=t_e2e,
        )
        == 0
    )
    d_e2e = json.loads(out_e2e.read_text(encoding="utf-8"))
    assert d_e2e["run"]["schedule_effective"] == "two-stage"
    assert "diagnostic_gold_evidence" not in d_e2e
    assert "judge_gold" not in d_e2e["gateway"]

    # gold-evidence + two-stage: tanpa Tahap 1, skipped_no_phase1, effective interleaved
    out_g = tmp_path / "c7_g.json"
    t_g, log_g = _make_ollama_mock_transport()
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_g"),
                "--mode",
                "gold-evidence",
                "--schedule",
                "two-stage",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_g),
            ],
            transport=t_g,
        )
        == 0
    )
    d_g = json.loads(out_g.read_text(encoding="utf-8"))
    assert d_g["run"]["schedule"] == "two-stage"
    assert d_g["run"]["schedule_effective"] == "interleaved"
    assert d_g["unload"]["outcome"] == "skipped_no_phase1"
    assert d_g["unload"]["attempted"] is False
    assert not any(r["role_hint"] == "translator" for r in log_g)
    assert not any(r["path"] == "/api/generate" for r in log_g)

    # both + two-stage: Tahap 1 -> unload -> Tahap 2 -> gold (tanpa penerjemah di gold)
    out_b = tmp_path / "c7_b.json"
    t_b, _ = _make_ollama_mock_transport()
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_b"),
                "--mode",
                "both",
                "--schedule",
                "two-stage",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_b),
            ],
            transport=t_b,
        )
        == 0
    )
    d_b = json.loads(out_b.read_text(encoding="utf-8"))
    assert d_b["run"]["schedule_effective"] == "two-stage"
    assert d_b["run"]["phase_totals"]["gold_s"] is not None
    phases_seen = [c["phase"] for c in d_b["llm_calls"]]
    assert "phase1" in phases_seen
    assert "phase2" in phases_seen
    assert "gold" in phases_seen
    assert max(i for i, p in enumerate(phases_seen) if p == "phase1") < min(
        i for i, p in enumerate(phases_seen) if p == "phase2"
    )
    assert max(i for i, p in enumerate(phases_seen) if p == "phase2") < min(
        i for i, p in enumerate(phases_seen) if p == "gold"
    )
    assert not any(c["role"] == "translator" and c["phase"] == "gold" for c in d_b["llm_calls"])


# ---- E42 (C8): Durasi fase dan eval_j5 tidak berubah ------------------------------------------
def test_e42_c8_phase_durations_and_j5_unchanged(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)

    out_ts = tmp_path / "c8_ts.json"
    t_ts, _ = _make_ollama_mock_transport()
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_ts"),
                "--mode",
                "end-to-end",
                "--schedule",
                "two-stage",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_ts),
            ],
            transport=t_ts,
        )
        == 0
    )
    d_ts = json.loads(out_ts.read_text(encoding="utf-8"))
    for item in d_ts["items"]:
        assert "duration_phase1_s" in item
        assert "duration_phase2_s" in item
        assert (
            abs(item["duration_s"] - (item["duration_phase1_s"] + item["duration_phase2_s"]))
            <= 0.0002
        )
    assert d_ts["criteria"]["J5"]["value"] == ev.eval_j5(d_ts["items"])["value"]
    assert d_ts["criteria"]["J5"]["status"] == ev.eval_j5(d_ts["items"])["status"]

    out_il = tmp_path / "c8_il.json"
    t_il, _ = _make_ollama_mock_transport()
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_il"),
                "--mode",
                "end-to-end",
                "--schedule",
                "interleaved",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_il),
            ],
            transport=t_il,
        )
        == 0
    )
    d_il = json.loads(out_il.read_text(encoding="utf-8"))
    for item in d_il["items"]:
        assert "duration_phase1_s" not in item
        assert "duration_phase2_s" not in item


# ---- E43 (C9): Varian J5 dan kunci per-item load_duration_s -----------------------------------
def test_e43_c9_j5_variants_pure_and_item_keys(tmp_path: Path) -> None:
    items = [
        {
            "id": "g1",
            "set": "V-proxy",
            "mode": "end-to-end",
            "duration_s": 10.0,
            "duration_phase1_s": 2.0,
            "duration_phase2_s": 8.0,
        },
        {
            "id": "g2",
            "set": "V-proxy",
            "mode": "end-to-end",
            "duration_s": 1.0,
            "duration_phase1_s": 0.4,
            "duration_phase2_s": 0.6,
        },
        {
            "id": "g3",
            "set": "V-proxy",
            "mode": "end-to-end",
            "duration_s": 6.0,
            "duration_phase1_s": 1.0,
            "duration_phase2_s": 5.0,
        },
        {
            "id": "g4",
            "set": "V-proxy",
            "mode": "end-to-end",
            "duration_s": 4.0,
            "duration_phase1_s": 1.5,
            "duration_phase2_s": 2.5,
        },
    ]
    calls = [
        {
            "mode": "end-to-end",
            "set": "V-proxy",
            "id": "g1",
            "outcome": "ok",
            "load_duration_s": 3.0,
        },
        {
            "mode": "end-to-end",
            "set": "V-proxy",
            "id": "g1",
            "outcome": "ok",
            "load_duration_s": 1.0,
        },
        # Clamping ke 0 (load 5.0 > dur 1.0)
        {
            "mode": "end-to-end",
            "set": "V-proxy",
            "id": "g2",
            "outcome": "ok",
            "load_duration_s": 5.0,
        },
        # Tanpa load_duration -> unmeasurable
        {
            "mode": "end-to-end",
            "set": "V-proxy",
            "id": "g3",
            "outcome": "ok",
            "load_duration_s": None,
        },
        # g4 tanpa panggilan sama sekali (cache hit) -> pakai duration_s = 4.0
    ]
    v = ev.compute_j5_variants(items, calls, calls_recorded=True)
    assert v["median_phase1_s"] == 1.25
    assert v["median_phase2_s"] == 3.75
    assert v["n_excl_load"] == 3
    assert v["n_unmeasurable"] == 1
    # excl values: g1=6.0, g2=0.0, g4=4.0 -> median = 4.0
    assert v["median_excl_load_s"] == 4.0

    # Verifikasi kunci item V-proxy saat calls_recorded True vs False
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out_rec = tmp_path / "c9_rec.json"
    t_rec, _ = _make_ollama_mock_transport(load_duration_ns=250_000_000)
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_rec"),
                "--mode",
                "end-to-end",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_rec),
            ],
            transport=t_rec,
        )
        == 0
    )
    d_rec = json.loads(out_rec.read_text(encoding="utf-8"))
    for row in d_rec["items"]:
        if row["set"] == "V-proxy":
            assert "load_duration_s" in row
            assert "duration_excl_load_s" in row

    out_norec = tmp_path / "c9_norec.json"
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_norec"),
                "--mode",
                "end-to-end",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out_norec),
            ],
            client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"]),
        )
        == 0
    )
    d_norec = json.loads(out_norec.read_text(encoding="utf-8"))
    for row in d_norec["items"]:
        assert "load_duration_s" not in row
        assert "duration_excl_load_s" not in row


# ---- E44 (C10): load_summary batas 1.0 s dan "tidak terukur" ----------------------------------
def test_e44_c10_load_summary_and_unmeasurable_terminal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = [
        {"role": "judge", "phase": "phase2", "outcome": "ok", "load_duration_s": 0.9999},
        {"role": "judge", "phase": "phase2", "outcome": "ok", "load_duration_s": 1.0},
        {"role": "judge", "phase": "phase2", "outcome": "ok", "load_duration_s": 2.5},
        {"role": "judge", "phase": "phase2", "outcome": "ok", "load_duration_s": None},
        {"role": "judge", "phase": "phase2", "outcome": "error", "load_duration_s": None},
        {"role": "translator", "phase": "phase1", "outcome": "ok", "load_duration_s": None},
    ]
    ls = ev.compute_load_summary(calls)
    jp = ls["judge|phase2"]
    assert jp["n_calls_ok"] == 4
    assert jp["n_load_missing"] == 1
    assert jp["load_total_s"] == 4.4999
    assert jp["model_loads"] == 2
    assert jp["max_load_s"] == 2.5

    tp = ls["translator|phase1"]
    assert tp["n_calls_ok"] == 1
    assert tp["n_load_missing"] == 1
    assert tp["load_total_s"] is None
    assert tp["model_loads"] is None
    assert tp["max_load_s"] is None

    # Terminal mencetak "tidak terukur" bila load_duration tidak tersedia
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / "c10.json"
    t_noload, _ = _make_ollama_mock_transport(load_duration_ns=None)
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev"),
                "--mode",
                "end-to-end",
                "--schedule",
                "two-stage",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--pairs",
                "2",
                "--out",
                str(out),
            ],
            transport=t_noload,
        )
        == 0
    )
    stdout = capsys.readouterr().out
    assert "tidak terukur" in stdout
    data = json.loads(out.read_text(encoding="utf-8"))
    for entry in data["load_summary"].values():
        assert entry["load_total_s"] is None
        assert entry["model_loads"] is None
        assert entry["max_load_s"] is None


# ---- E45 (C11): Regresi interleaved & jumlah panggilan perf_counter ---------------------------
def test_e45_c11_interleaved_perf_counter_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / "c11.json"
    real_pc = ev.time.perf_counter
    script_pc_calls = 0

    def _counting_pc() -> float:
        nonlocal script_pc_calls
        frame = sys._getframe(1)
        if frame.f_code.co_filename == str(SCRIPT_EV) and frame.f_code.co_name in {
            "main",
            "_retrieve_pair",
            "_judge_pair",
        }:
            script_pc_calls += 1
        return real_pc()

    monkeypatch.setattr(ev.time, "perf_counter", _counting_pc)
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--mode",
            "end-to-end",
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        client_factory=lambda **kw: FakeClientNoTemp(seed=kw["seed"]),
    )
    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["run"]["schedule"] == "interleaved"
    assert data["run"]["schedule_effective"] == "interleaved"
    assert data["run"]["judge_think"] == "default"
    # Tepat 2 panggilan perf_counter() per pasangan e2e di loop utama interleaved
    assert script_pc_calls == 2 * len(data["items"])


# ---- E46 (C12): Validasi opsi CLI --schedule dan --judge-think --------------------------------
@pytest.mark.parametrize(
    ("flag", "bad_val"),
    [("--schedule", "three-stage"), ("--judge-think", "auto")],
)
def test_e46_c12_cli_options_validation(tmp_path: Path, flag: str, bad_val: str) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    with pytest.raises(SystemExit) as exc_info:
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--judge-model",
                "m",
                flag,
                bad_val,
                "--check",
            ]
        )
    assert exc_info.value.code == 2


# ---- E47 (C13): Privasi pada run dua tahap ----------------------------------------------------
def test_e47_c13_two_stage_privacy(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    s_claim = "SENTINEL_C13_CLAIM_111"
    s_note = "SENTINEL_C13_NOTE_222"
    s_think = "SENTINEL_C13_THINK_333"
    s_unload = "SENTINEL_C13_UNLOAD_ERR_444"
    base, gold_path, _, cfg_path = _make_gold_env(
        tmp_path, claim_sentinel=s_claim, note_sentinel=s_note
    )
    out = tmp_path / "c13.json"
    t_priv, _ = _make_ollama_mock_transport(
        judge_thinking_calls={1},
        judge_thinking_text=s_think,
        unload_mode="http500",
        unload_error_body=s_unload,
    )
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--mode",
            "end-to-end",
            "--schedule",
            "two-stage",
            "--judge-think",
            "default",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        transport=t_priv,
    )
    assert code == 0
    captured = capsys.readouterr()
    raw_json = out.read_text(encoding="utf-8")
    for sentinel in (s_claim, s_note, s_think, s_unload, "SENTINEL_REASON_XYZ", QUOTE_ID):
        assert sentinel not in raw_json
        assert sentinel not in captured.out
        assert sentinel not in captured.err


# ---- E48 (C14): Import guard subprocess untuk simbol baru -------------------------------------
def test_e48_c14_import_guard_new_symbols_no_llm() -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    code = (
        "import importlib.util, sys;"
        f"s = importlib.util.spec_from_file_location('ev_c14', {str(SCRIPT_EV)!r});"
        "m = importlib.util.module_from_spec(s); sys.modules['ev_c14'] = m;"
        "s.loader.exec_module(m);"
        "llm_mods = [n for n in sys.modules if n.startswith('naskah_lint.llm')];"
        "assert not llm_mods, llm_mods;"
        "assert issubclass(m.ThinkNotHonored, RuntimeError);"
        "assert m.UNLOAD_TIMEOUT_S == 30.0;"
        "assert m.THINK_PROBE_MAX_CALLS == 3;"
        "assert m.RELOAD_LOAD_DURATION_S == 1.0;"
        "print('ok')"
    )
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


# ---- E49 (T1): eval_j5 tidak berubah (kunci dan ambang) ---------------------------------------
def test_e49_eval_j5_unchanged_boundaries_and_keys() -> None:
    cases = [
        ([20.0], "LULUS"),
        ([20.01], "TIPIS"),
        ([30.0], "TIPIS"),
        ([30.01], "GAGAL"),
        ([], "N/A"),
    ]
    for durs, expected_status in cases:
        rows = [{"set": "V-proxy", "duration_s": d} for d in durs]
        res = ev.eval_j5(rows)
        assert set(res.keys()) == {"value", "n", "status", "by_set"}
        assert res["status"] == expected_status
        assert res["n"] == len(durs)


# ---- E50 (T2): annotate_j5 aditif dan tidak memutasi masukan ----------------------------------
def test_e50_annotate_j5_additive_and_non_mutating() -> None:
    for dur, expected_status in (
        (20.0, "LULUS"),
        (20.01, "TIPIS"),
        (30.0, "TIPIS"),
        (30.01, "GAGAL"),
    ):
        raw = ev.eval_j5([{"set": "V-proxy", "duration_s": dur}])
        snapshot = json.loads(json.dumps(raw))
        annotated = ev.annotate_j5(raw)
        assert raw == snapshot
        for key, val in raw.items():
            assert annotated[key] == val
        assert annotated["status"] == expected_status
        assert annotated["legacy_status"] == annotated["status"]
        assert annotated["gating"] is False
        assert annotated["revision_label"] == "kriteria revisi pasca-hasil"


# ---- E51 (T3): Matematika estimate_20_claims_min ----------------------------------------------
def test_e51_annotate_j5_estimate_20_claims_math() -> None:
    a30 = ev.annotate_j5(ev.eval_j5([{"set": "V-proxy", "duration_s": 30.0}]))
    assert a30["estimate_20_claims_min"] == 10.0

    a36 = ev.annotate_j5(ev.eval_j5([{"set": "V-proxy", "duration_s": 36.2625}]))
    assert a36["estimate_20_claims_min"] == 12.1

    empty = ev.eval_j5([])
    assert empty["value"] is None
    a_empty = ev.annotate_j5(empty)
    assert a_empty["estimate_20_claims_min"] is None
    assert a_empty["legacy_status"] == "N/A"
    assert a_empty["gating"] is False


# ---- E52 (T4): Jalur utama menyertakan anotasi J5, criteria_revision, dan info.cli_gate -------
def test_e52_main_end_to_end_j5_annotation_and_cli_gate(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / "e52.json"
    transport, _ = _make_ollama_mock_transport()
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--mode",
            "end-to-end",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        transport=transport,
    )
    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["schema_version"] == 2
    assert data["run"]["criteria_revision"] == {
        "id": "j5-informasional-v1",
        "J5": {"gating": False, "label": "kriteria revisi pasca-hasil"},
    }
    j5 = data["criteria"]["J5"]
    raw_j5 = ev.eval_j5(data["items"])
    assert j5["gating"] is False
    assert j5["revision_label"] == "kriteria revisi pasca-hasil"
    assert j5["legacy_status"] == j5["status"]
    assert j5["value"] == raw_j5["value"]
    assert j5["status"] == raw_j5["status"]
    assert "estimate_20_claims_min" in j5
    assert j5["estimate_20_claims_min"] == round(20 * raw_j5["value"] / 60.0, 1)

    cli_gate = data["info"]["cli_gate"]
    assert set(cli_gate.keys()) == {
        "rule",
        "passed",
        "undetermined_reason",
        "components",
        "excluded",
        "revision_label",
    }
    assert cli_gate["excluded"] == ["J5"]
    assert cli_gate["revision_label"] == "kriteria revisi pasca-hasil"


# ---- E53 (T5): Keluaran terminal baris J5 informasional, estimasi, dan CLI gate ---------------
def test_e53_terminal_j5_informational_and_cli_gate_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / "e53.json"
    transport, _ = _make_ollama_mock_transport()
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--mode",
            "end-to-end",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        transport=transport,
    )
    assert code == 0
    lines = capsys.readouterr().out.splitlines()
    j5_lines = [line for line in lines if line.startswith("  J5: ")]
    assert len(j5_lines) == 1
    assert "kriteria revisi pasca-hasil" in j5_lines[0]
    assert "status lama:" in j5_lines[0]
    est_lines = [line for line in lines if line.startswith("  J5 estimasi 20 klaim: ")]
    assert len(est_lines) == 1
    gate_lines = [line for line in lines if line.startswith("  CLI gate: ")]
    assert len(gate_lines) == 1
    assert "J5 dikecualikan" in gate_lines[0]
    assert "kriteria revisi pasca-hasil" in gate_lines[0]


# ---- E54 (T6): Tabel kebenaran compute_cli_gate -----------------------------------------------
def test_e54_compute_cli_gate_truth_table() -> None:
    def _criteria(**statuses: str) -> dict[str, dict[str, Any]]:
        base: dict[str, dict[str, Any]] = {
            "J1p": {"status": "LULUS"},
            "J2": {"status": "LULUS"},
            "J3s": {"status": "LULUS"},
            "J4": {"status": "LULUS"},
            "J7": {"status": "LULUS"},
            "J5": {"status": "LULUS"},
        }
        for key, status in statuses.items():
            base[key] = {"status": status}
        return base

    # (a) J1p, J2, J4, J7 LULUS + J3s TIPIS -> True
    res_a = ev.compute_cli_gate(_criteria(J3s="TIPIS"), invalid_run=False)
    assert res_a["passed"] is True
    assert res_a["undetermined_reason"] is None

    # (b) J3s LULUS -> True
    res_b = ev.compute_cli_gate(_criteria(), invalid_run=False)
    assert res_b["passed"] is True
    assert res_b["undetermined_reason"] is None

    # (c) J3s GAGAL -> False
    res_c = ev.compute_cli_gate(_criteria(J3s="GAGAL"), invalid_run=False)
    assert res_c["passed"] is False
    assert res_c["undetermined_reason"] is None

    # (d) Satu dari J1p/J2/J4/J7 GAGAL -> False
    for comp in ("J1p", "J2", "J4", "J7"):
        res_d = ev.compute_cli_gate(_criteria(**{comp: "GAGAL"}), invalid_run=False)
        assert res_d["passed"] is False, comp
        assert res_d["undetermined_reason"] is None

    # (e) J5 tidak berpengaruh (termasuk bila tidak ada di dict criteria)
    assert ev.compute_cli_gate(_criteria(J5="GAGAL"), invalid_run=False)["passed"] is True
    assert (
        ev.compute_cli_gate(_criteria(J5="LULUS", J2="GAGAL"), invalid_run=False)["passed"] is False
    )
    no_j5 = _criteria()
    del no_j5["J5"]
    assert ev.compute_cli_gate(no_j5, invalid_run=False)["passed"] is True

    # (f) invalid_run=True -> None, run_invalid
    res_f = ev.compute_cli_gate(_criteria(), invalid_run=True)
    assert res_f["passed"] is None
    assert res_f["undetermined_reason"] == "run_invalid"

    # (g) J4 berstatus N/A -> None, komponen_tidak_dinilai:J4
    res_g = ev.compute_cli_gate(_criteria(J4="N/A"), invalid_run=False)
    assert res_g["passed"] is None
    assert res_g["undetermined_reason"] == "komponen_tidak_dinilai:J4"

    # (h) J3s berstatus DEV_SUBSET_LABEL -> None
    res_h = ev.compute_cli_gate(_criteria(J3s=ev.DEV_SUBSET_LABEL), invalid_run=False)
    assert res_h["passed"] is None
    assert res_h["undetermined_reason"] == "komponen_tidak_dinilai:J3s"

    # (i) Kasus status run 10c2 -> passed False
    res_i = ev.compute_cli_gate(
        _criteria(J1p="LULUS", J2="GAGAL", J3s="GAGAL", J4="GAGAL", J7="LULUS", J5="GAGAL"),
        invalid_run=False,
    )
    assert res_i["passed"] is False
    assert res_i["undetermined_reason"] is None
    assert res_i["excluded"] == ["J5"]
    assert "J5" not in res_i["components"]


# ---- E55 (T7): Payload invalid awal (judge_health_unusable) -----------------------------------
def test_e55_early_invalid_payload_has_j5_annotation_and_cli_gate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out_invalid = tmp_path / "e55_invalid.json"

    def _factory_judge_down(**kw: Any) -> Any:
        if kw["role"] == "judge":
            return FakeClientNoTemp(seed=kw["seed"], usable=False)
        return FakeClientNoTemp(seed=kw["seed"])

    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--judge-model",
            "fake-judge",
            "--pairs",
            "2",
            "--out",
            str(out_invalid),
        ],
        client_factory=_factory_judge_down,
    )
    assert code == 3
    data = json.loads(out_invalid.read_text(encoding="utf-8"))
    assert data["criteria"]["J5"]["gating"] is False
    assert data["criteria"]["J5"]["estimate_20_claims_min"] is None
    assert data["run"]["criteria_revision"] == {
        "id": "j5-informasional-v1",
        "J5": {"gating": False, "label": "kriteria revisi pasca-hasil"},
    }
    assert data["info"]["cli_gate"]["passed"] is None
    assert data["info"]["cli_gate"]["undetermined_reason"] == "run_invalid"
    stdout = capsys.readouterr().out
    assert "tidak tersedia" in stdout
    assert "alasan=run_invalid" in stdout


# ---- E56 (T8): Privasi nilai tambahan dan sentinel klaim/note/thinking ------------------------
def test_e56_j5_and_cli_gate_privacy_no_sentinel(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    s_claim = "SENTINEL_E56_CLAIM_111"
    s_note = "SENTINEL_E56_NOTE_222"
    s_think = "SENTINEL_E56_THINK_333"
    base, gold_path, _, cfg_path = _make_gold_env(
        tmp_path, claim_sentinel=s_claim, note_sentinel=s_note
    )
    out = tmp_path / "e56.json"
    t_priv, _ = _make_ollama_mock_transport(
        judge_thinking_calls={1},
        judge_thinking_text=s_think,
    )
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--mode",
            "end-to-end",
            "--schedule",
            "two-stage",
            "--judge-think",
            "default",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        transport=t_priv,
    )
    assert code == 0
    captured = capsys.readouterr()
    raw_json = out.read_text(encoding="utf-8")
    for sentinel in (s_claim, s_note, s_think, "SENTINEL_REASON_XYZ", QUOTE_ID):
        assert sentinel not in raw_json
        assert sentinel not in captured.out
        assert sentinel not in captured.err

    data = json.loads(raw_json)
    j5 = data["criteria"]["J5"]
    assert isinstance(j5["gating"], bool)
    assert isinstance(j5["revision_label"], str)
    assert isinstance(j5["legacy_status"], str)
    assert j5["estimate_20_claims_min"] is None or isinstance(
        j5["estimate_20_claims_min"], (int, float)
    )
    gate = data["info"]["cli_gate"]
    assert gate["passed"] is None or isinstance(gate["passed"], bool)
    assert isinstance(gate["rule"], str)
    assert gate["undetermined_reason"] is None or isinstance(gate["undetermined_reason"], str)
    assert gate["excluded"] == ["J5"]
    assert all(isinstance(v, str) for v in gate["components"].values())


# ---- E57 (T9): Import guard subprocess untuk simbol Paket E -----------------------------------
def test_e57_import_guard_paket_e_symbols_no_llm() -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    code = (
        "import importlib.util, sys;"
        f"s = importlib.util.spec_from_file_location('ev_paket_e', {str(SCRIPT_EV)!r});"
        "m = importlib.util.module_from_spec(s); sys.modules['ev_paket_e'] = m;"
        "s.loader.exec_module(m);"
        "llm_mods = [n for n in sys.modules if n.startswith('naskah_lint.llm')];"
        "assert not llm_mods, llm_mods;"
        "assert m.J5_REVISION_LABEL == 'kriteria revisi pasca-hasil';"
        "assert m.CRITERIA_REVISION_ID == 'j5-informasional-v1';"
        "assert m.J5_ESTIMATE_CLAIMS == 20;"
        "assert callable(m.annotate_j5);"
        "assert callable(m.compute_cli_gate);"
        "print('ok')"
    )
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


# ---- D1: read_available_ram_mb (win32 & non-win32) --------------------------------------------
@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_d1_read_available_ram_mb_win32() -> None:
    val = ev.read_available_ram_mb()
    assert isinstance(val, int) and not isinstance(val, bool)
    assert val > 0


def test_d1_read_available_ram_mb_non_win32(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ev.sys, "platform", "linux")
    assert ev.read_available_ram_mb() is None


# ---- D2: RamGuard murni -----------------------------------------------------------------------
def test_d2_ram_guard_unit() -> None:
    # (a) stop=0, warn=0 -> tidak pernah memeriksa
    probes_a = 0

    def _probe_a() -> int:
        nonlocal probes_a
        probes_a += 1
        return 100

    g_off = ev.RamGuard(
        stop_mb=0, warn_mb=0, probe=_probe_a, sleep=lambda _s: None, emit=lambda _m: None
    )
    assert g_off.enabled is False
    g_off.check("judge")
    assert probes_a == 0
    assert g_off.summary()["enabled"] is False

    # (b) 500 lalu 2000 (pulih) -> tidak trip
    seq_b = iter([500, 2000])
    sleeps_b: list[float] = []
    emitted_b: list[str] = []
    g_rec = ev.RamGuard(
        stop_mb=768,
        warn_mb=1024,
        probe=lambda: next(seq_b),
        sleep=sleeps_b.append,
        emit=emitted_b.append,
    )
    g_rec.check("judge")
    assert g_rec.tripped is False
    assert g_rec.n_checks == 1
    assert g_rec.n_warn == 1
    assert g_rec.min_seen_mb == 500
    assert sleeps_b == [ev.RAM_RECHECK_INTERVAL_S]
    assert len(emitted_b) == 1
    assert "[ram] peringatan:" in emitted_b[0]

    # (c) 500, 500, 500 -> trip & RamLow, 3 pembacaan, 2 sleep
    probe_calls_c = 0
    sleeps_c: list[float] = []
    emitted_c: list[str] = []

    def _probe_c() -> int:
        nonlocal probe_calls_c
        probe_calls_c += 1
        return 500

    g_trip = ev.RamGuard(
        stop_mb=768,
        warn_mb=1024,
        probe=_probe_c,
        sleep=sleeps_c.append,
        emit=emitted_c.append,
    )
    with pytest.raises(ev.RamLow):
        g_trip.check("judge")
    assert g_trip.tripped is True
    assert probe_calls_c == 3
    assert len(sleeps_c) == 2
    assert g_trip.trip_info == {
        "free_mb": 500,
        "readings": [500, 500, 500],
        "stop_mb": 768,
        "role": "judge",
    }
    assert any("[ram] HENTI:" in m for m in emitted_c)

    # (f) setelah tripped, check() langsung raise tanpa mengukur
    with pytest.raises(ev.RamLow):
        g_trip.check("translator")
    assert probe_calls_c == 3
    with pytest.raises(ev.RamLow):
        g_trip.raise_if_tripped()

    # (d) histeresis peringatan (n_warn naik sekali sampai free >= warn + 128)
    seq_d = iter([900, 950, 1100, 900, 1152, 900])
    emitted_d: list[str] = []
    g_hyst = ev.RamGuard(
        stop_mb=0,
        warn_mb=1024,
        probe=lambda: next(seq_d),
        sleep=lambda _s: None,
        emit=emitted_d.append,
    )
    for _ in range(5):
        g_hyst.check("judge")
    assert g_hyst.n_warn == 1
    g_hyst.check("judge")
    assert g_hyst.n_warn == 2

    # (e) probe None -> available False, tidak raise, tidak memeriksa lagi
    probe_calls_e = 0

    def _probe_e() -> int | None:
        nonlocal probe_calls_e
        probe_calls_e += 1
        return None

    g_none = ev.RamGuard(stop_mb=768, warn_mb=1024, probe=_probe_e, sleep=lambda _s: None)
    g_none.check("judge")
    g_none.check("judge")
    assert g_none.available is False
    assert g_none.summary()["source"] is None
    assert probe_calls_e == 1


# ---- D3: Validasi CLI opsi RAM ----------------------------------------------------------------
@pytest.mark.parametrize(
    "extra_args",
    [
        ["--min-free-ram-mb", "-1"],
        ["--min-free-ram-mb", "70000"],
        ["--ram-warn-mb", "-1"],
        ["--ram-warn-mb", "70000"],
        ["--min-free-ram-mb", "1024", "--ram-warn-mb", "512"],
    ],
)
def test_d3_cli_ram_validation_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], extra_args: list[str]
) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--judge-model",
            "m",
            "--check",
            *extra_args,
        ]
    )
    assert code == 2
    assert "galat:" in capsys.readouterr().err


@pytest.mark.parametrize(
    "extra_args",
    [
        ["--min-free-ram-mb", "0", "--ram-warn-mb", "0"],
        ["--min-free-ram-mb", "768", "--ram-warn-mb", "0"],
        ["--min-free-ram-mb", "768", "--ram-warn-mb", "768"],
    ],
)
def test_d3_cli_ram_validation_valid(tmp_path: Path, extra_args: list[str]) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--judge-model",
            "m",
            "--check",
            *extra_args,
        ]
    )
    assert code == 0


# ---- Helper pembaca progress.jsonl ------------------------------------------------------------
def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# ---- D4: Abort ram_low pada empat fase --------------------------------------------------------
@pytest.mark.parametrize(
    ("mode", "schedule", "expected_phase", "trip_after_unload"),
    [
        ("both", "interleaved", "interleaved", False),
        ("both", "two-stage", "phase1", False),
        ("both", "two-stage", "phase2", True),
        ("gold-evidence", "interleaved", "gold", False),
    ],
)
def test_d4_main_ram_low_abort_all_four_phases(
    tmp_path: Path,
    mode: str,
    schedule: str,
    expected_phase: str,
    trip_after_unload: bool,
) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / f"d4_{mode}_{schedule}_{expected_phase}.json"
    transport, requests_log = _make_ollama_mock_transport()

    def _probe() -> int:
        if trip_after_unload and not any(r["path"] == "/api/generate" for r in requests_log):
            return 2000
        return 500

    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / f"ev_{expected_phase}"),
            "--mode",
            mode,
            "--schedule",
            schedule,
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        transport=transport,
        ram_probe=_probe,
        ram_sleep=lambda _s: None,
    )
    assert code == 3
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["invalid_run"] is True
    assert "ram_low" in data["invalid_reasons"]
    aborted = data["run"]["aborted"]
    assert aborted is not None
    assert aborted["reason"] == "ram_low"
    assert aborted["phase"] == expected_phase
    assert aborted["free_mb"] == 500
    assert aborted["stop_mb"] == ev.DEFAULT_MIN_FREE_RAM_MB
    assert data["run"]["ram_guard"]["tripped"] is True

    if expected_phase == "phase1":
        assert data["run"]["phase_totals"]["phase1_s"] is not None
        assert data["run"]["phase_totals"]["unload_s"] is None
        assert data["run"]["phase_totals"]["phase2_s"] is None
        assert not any(r["path"] == "/api/generate" for r in requests_log)
        assert not any(r["role_hint"] == "judge" for r in requests_log)
    if expected_phase == "gold":
        assert data["run"]["phase_totals"]["gold_s"] is not None

    progress_path = out.with_name(out.stem + ".progress.jsonl")
    assert progress_path.is_file()
    assert data["run"]["progress_file"] == progress_path.name
    events = _read_jsonl(progress_path)
    assert len(events) >= 2
    assert events[-2]["kind"] == "abort"
    assert events[-2]["reason"] == "ram_low"
    assert events[-2]["phase"] == expected_phase
    assert events[-1]["kind"] == "end"
    assert events[-1]["exit_code"] == 3
    assert events[-1]["invalid"] is True
    assert events[-1]["aborted"] == "ram_low"


# ---- D5: Lonjakan sesaat (pulih) -> run selesai kode 0, n_warn >= 1 ---------------------------
def test_d5_transient_ram_dip_completes(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / "d5.json"
    transport, _ = _make_ollama_mock_transport()
    count = 0

    def _probe() -> int:
        nonlocal count
        count += 1
        return 500 if count == 1 else 2000

    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--mode",
            "end-to-end",
            "--schedule",
            "two-stage",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        transport=transport,
        ram_probe=_probe,
        ram_sleep=lambda _s: None,
    )
    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["invalid_run"] is False
    rg = data["run"]["ram_guard"]
    assert rg["n_warn"] >= 1
    assert rg["tripped"] is False
    assert rg["min_seen_mb"] == 500


# ---- D6: probe None -> kode 0, ram_guard_unavailable di run.warnings --------------------------
def test_d6_ram_probe_none_warning(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / "d6.json"
    transport, _ = _make_ollama_mock_transport()
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--mode",
            "end-to-end",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        transport=transport,
        ram_probe=lambda: None,
    )
    assert code == 0
    stdout = capsys.readouterr().out
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["run"]["warnings"].count("ram_guard_unavailable") == 1
    assert data["run"]["ram_guard"]["available"] is False
    assert data["run"]["ram_guard"]["source"] is None
    assert "ram_guard:" in stdout
    assert "ram_guard_unavailable" in stdout


# ---- D7: Progres stderr, progress.jsonl, dan privasi (pola E47) -------------------------------
def test_d7_progress_stderr_jsonl_and_privacy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    s_claim = "SENTINEL_D7_CLAIM_111"
    s_note = "SENTINEL_D7_NOTE_222"
    s_think = "SENTINEL_D7_THINK_333"
    base, gold_path, _, cfg_path = _make_gold_env(
        tmp_path, claim_sentinel=s_claim, note_sentinel=s_note
    )
    out = tmp_path / "d7.json"
    transport, _ = _make_ollama_mock_transport(
        judge_thinking_calls={1},
        judge_thinking_text=s_think,
    )
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--mode",
            "end-to-end",
            "--schedule",
            "two-stage",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        transport=transport,
        ram_probe=lambda: 1893,
    )
    assert code == 0
    captured = capsys.readouterr()
    raw_json = out.read_text(encoding="utf-8")
    data = json.loads(raw_json)
    progress_path = out.with_name(out.stem + ".progress.jsonl")
    assert progress_path.is_file()
    raw_progress = progress_path.read_text(encoding="utf-8")
    assert data["run"]["progress_file"] == progress_path.name

    events = _read_jsonl(progress_path)
    pair_events = [e for e in events if e["kind"] == "pair"]
    assert len(pair_events) == len(data["items"])
    for pe in pair_events:
        for key in (
            "seq",
            "mode",
            "set",
            "id",
            "phase",
            "verdict",
            "issue_type",
            "degraded_reason",
            "n_votes",
            "duration_s",
            "free_mb",
        ):
            assert key in pe
    phase_names = [e["name"] for e in events if e["kind"] == "phase"]
    assert "phase1_done" in phase_names
    assert "phase2_done" in phase_names
    assert events[-1] == {"kind": "end", "exit_code": 0, "invalid": False, "aborted": None}

    n_items = len(data["items"])
    assert f"[phase1 1/{n_items}]" in captured.err
    assert f"[phase2 1/{n_items}]" in captured.err
    assert f"[phase2 {n_items}/{n_items}]" in captured.err
    assert "free=1893MB" in captured.err

    for sentinel in (s_claim, s_note, s_think, "SENTINEL_REASON_XYZ", QUOTE_ID):
        assert sentinel not in raw_json
        assert sentinel not in raw_progress
        assert sentinel not in captured.out
        assert sentinel not in captured.err


# ---- D8: Perilaku bawaan & kompatibilitas skema v2 --------------------------------------------
def test_d8_default_behavior_and_schema_compat(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / "d8.json"
    transport, _ = _make_ollama_mock_transport()
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--mode",
            "end-to-end",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        transport=transport,
        ram_probe=lambda: None,
    )
    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["schema_version"] == 2
    assert set(data["criteria"].keys()) == {
        "J1p",
        "J2",
        "J3s",
        "J3s_test",
        "J4",
        "J5",
        "J7",
        "J1r",
        "J3r",
        "J3p",
        "J6",
    }
    expected_item_keys = {
        "id",
        "set",
        "mode",
        "label",
        "verdict",
        "issue_type",
        "degraded_reason",
        "n_chunks",
        "non_independent",
        "truncated_chunks",
        "votes",
        "duration_s",
        "correct",
    }
    for item in data["items"]:
        assert expected_item_keys.issubset(set(item.keys()))


# ---- D9: Import guard subprocess untuk simbol Paket D -----------------------------------------
def test_d9_import_guard_paket_d_symbols_no_llm() -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    code = (
        "import importlib.util, sys;"
        f"s = importlib.util.spec_from_file_location('ev_paket_d', {str(SCRIPT_EV)!r});"
        "m = importlib.util.module_from_spec(s); sys.modules['ev_paket_d'] = m;"
        "s.loader.exec_module(m);"
        "llm_mods = [n for n in sys.modules if n.startswith('naskah_lint.llm')];"
        "assert not llm_mods, llm_mods;"
        "assert issubclass(m.RamLow, RuntimeError);"
        "assert callable(m.read_available_ram_mb);"
        "assert m.DEFAULT_MIN_FREE_RAM_MB == 768;"
        "assert m.DEFAULT_RAM_WARN_MB == 1024;"
        "assert m.RAM_RECHECKS == 3;"
        "assert m.RAM_RECHECK_INTERVAL_S == 5.0;"
        "assert m.RAM_REARM_MARGIN_MB == 128;"
        "assert m.MAX_RAM_MB == 65536;"
        "g = m.RamGuard(0, 0);"
        "assert g.enabled is False;"
        "print('ok')"
    )
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


# ---- Helper & Tes Paket F (--sets, dev-only, --run-label, quote_diag) -------------------------
def _make_custom_ollama_transport(
    judge_content_fn: Any,
    *,
    models: tuple[str, ...] = ("granite4.2:3b", "llama3.2:3b"),
    load_duration_ns: int | None = 500_000_000,
    judge_thinking_text: str | None = None,
) -> tuple[httpx.MockTransport, list[dict[str, Any]]]:
    """Transport mock Ollama yang memungkinkan konten JSON balasan penilai diatur per panggilan."""
    requests_log: list[dict[str, Any]] = []
    judge_idx = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal judge_idx
        path = request.url.path
        body: dict[str, Any] | None = (
            json.loads(request.content.decode("utf-8")) if request.content else None
        )
        role_hint = ""
        if path == "/api/chat" and isinstance(body, dict):
            msgs = body.get("messages") or []
            sys_txt = msgs[0].get("content", "") if msgs and isinstance(msgs[0], dict) else ""
            role_hint = "translator" if "search query" in sys_txt else "judge"
        requests_log.append({"path": path, "role_hint": role_hint, "body": body})

        if path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": m, "digest": f"abc{idx:012d}"} for idx, m in enumerate(models)
                    ]
                },
            )
        if path == "/api/generate":
            return httpx.Response(200, json={"done": True, "done_reason": "unload"})
        if path == "/api/chat":
            if role_hint == "translator":
                msgs = (body or {}).get("messages") or []
                sys_txt = msgs[0].get("content", "") if msgs and isinstance(msgs[0], dict) else ""
                if "in English" in sys_txt:
                    content = json.dumps(
                        {"query": "anaerobic fermentation yeast biomass bioethanol efficiency"}
                    )
                else:
                    content = json.dumps(
                        {"query": "fermentasi anaerobik ragi biomassa bioetanol efisiensi"}
                    )
                resp: dict[str, Any] = {
                    "message": {"content": content},
                    "prompt_eval_count": 50,
                    "eval_count": 12,
                    "done_reason": "stop",
                }
                if load_duration_ns is not None:
                    resp["load_duration"] = load_duration_ns
                return httpx.Response(200, json=resp)

            judge_idx += 1
            msgs = (body or {}).get("messages") or []
            user_txt = ""
            for m in msgs:
                if isinstance(m, dict) and m.get("role") == "user":
                    user_txt = str(m.get("content", ""))
                    break
            raw_content = judge_content_fn(judge_idx, user_txt)
            msg_obj: dict[str, Any] = {"content": raw_content}
            if judge_thinking_text is not None:
                msg_obj["thinking"] = judge_thinking_text
            resp = {
                "message": msg_obj,
                "prompt_eval_count": 120,
                "eval_count": 25,
                "done_reason": "stop",
            }
            if load_duration_ns is not None:
                resp["load_duration"] = load_duration_ns
            return httpx.Response(200, json=resp)
        return httpx.Response(404, json={"error": "not found"})

    return httpx.MockTransport(_handler), requests_log


def _make_payload_from_user(user_text: str) -> dict[str, Any]:
    return {
        "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": user_text}]
    }


def _make_ollama_response(content: str) -> dict[str, Any]:
    return {"message": {"content": content}}


def _make_v_real_fixture(
    tmp_path: Path,
) -> tuple[dict[str, Any], RefsIndex, Any]:
    """Siapkan naskah Markdown V-real, indeks PDF, dan resolver palsu untuk tes integrasi."""
    md_path = tmp_path / "real_draft.md"
    sentence = "Hasil menunjukkan peningkatan signifikan pada efisiensi (Gamma, 2022)."
    md_path.write_text(
        f"# Pendahuluan\n\n{sentence}\n\n## Daftar Pustaka\n\nGamma, G. 2022. Judul Gamma.\n",
        encoding="utf-8",
    )
    refs_dir = tmp_path / "real_refs"
    write_text_pdf(
        refs_dir / "gamma-2022.pdf",
        [
            [
                "Peningkatan efisiensi diamati pada penelitian gamma yang dilakukan secara "
                "terkontrol di laboratorium dengan sampel berulang."
            ]
        ],
    )
    from naskah_lint.analyzers._common import cited_sentences
    from naskah_lint.pipeline import select_parser

    doc = select_parser(md_path).parse(md_path, "auto")
    sents = cited_sentences(doc, footnote_fallback=True)
    assert len(sents) == 1
    sent = sents[0]
    fp = hashlib.sha1(sent.text.encode("utf-8")).hexdigest()[:8]

    idx = RefsIndex(tmp_path / "real_idx.sqlite")
    RefsIndexer(idx).sync(refs_dir)
    docs = idx.list_docs()
    assert len(docs) == 1
    doc_row = docs[0]

    class _SimpleResolver:
        def resolve(self, entry: Any) -> Resolution:
            return Resolution(
                key=entry.citation_key or "",
                method="filename",
                status="resolved",
                doc_id=doc_row.doc_id,
                path=doc_row.path,
                doc_status=doc_row.status,
            )

        def resolve_key(self, key: str) -> Resolution:
            return Resolution(
                key=key,
                method="filename",
                status="resolved",
                doc_id=doc_row.doc_id,
                path=doc_row.path,
                doc_status=doc_row.status,
            )

    real_block = {
        "manuscript": str(md_path),
        "refs_dir": str(refs_dir),
        "items": [
            {
                "id": "r_real_1",
                "paragraph_index": sent.paragraph.index,
                "char_start": sent.start,
                "fingerprint": fp,
                "key_ordinal": 1,
                "label": "supported",
            }
        ],
    }
    return real_block, idx, lambda _i, _r: _SimpleResolver()


def test_f1_prompt_parser_parity() -> None:
    from naskah_lint.analyzers.claim_judge import build_judge_messages
    from naskah_lint.textutils import normalize_ws

    claim = "Suhu tinggi meningkatkan   laju reaksi secara signifikan pada katalis logam."
    excerpts_in = [
        ("Potongan pertama tentang suhu  tinggi dan laju reaksi.", 1, 1),
        ("Potongan kedua mengenai hasil percobaan selama tiga hari.", 2, 3),
        ("Potongan ketiga tanpa informasi nomor halaman.", None, None),
    ]
    _, user_msg = build_judge_messages(claim, excerpts_in)
    parsed_claim, parsed_excerpts = ev.parse_judge_prompt(user_msg)
    assert normalize_ws(parsed_claim) == normalize_ws(claim)
    assert list(parsed_excerpts.keys()) == ["C1", "C2", "C3"]
    for idx, (raw_text, _, _) in enumerate(excerpts_in, start=1):
        assert normalize_ws(parsed_excerpts[f"C{idx}"]) == normalize_ws(raw_text)


def test_f2_quote_classes_and_parse_states() -> None:
    from naskah_lint.analyzers.claim_judge import build_judge_messages

    claim = "Fermentasi ragi menghasilkan bioetanol tinggi pada suhu ruang terkendali setiap hari"
    c1 = (
        "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu "
        "nu xi omicron pi rho sigma tau upsilon phi chi psi omega "
        "katalis hijau bekerja stabil sepanjang siklus produksi bahan bakar nabati modern"
    )
    c2 = "potongan kedua memuat kalimat unik tentang pengujian tekanan tinggi di reaktor baja"
    _, user_msg = build_judge_messages(claim, [(c1, 1, 1), (c2, 2, 2)])
    payload = _make_payload_from_user(user_msg)

    def _diag(eid: str, quote: str, verdict: str = "supported") -> dict[str, Any]:
        return ev.compute_quote_diag(
            payload,
            _make_ollama_response(
                json.dumps(
                    {
                        "verdict": verdict,
                        "evidence_id": eid,
                        "evidence_quote": quote,
                        "issue_type": "none",
                        "reason": "ok",
                    }
                )
            ),
        )

    # Kontrol exact (bukan bagian klaim) -> quote_is_claim False.
    d_exact = _diag("C1", "katalis hijau bekerja stabil sepanjang siklus produksi bahan bakar")
    assert d_exact["parse_state"] == "ok"
    assert d_exact["exact_cited"] is True
    assert d_exact["quote_is_claim"] is False
    assert d_exact["quote_class"] == "exact"

    # Verbatim di potongan DAN sekaligus bagian dari klaim -> prioritas quote_class tetap exact.
    overlap = "fermentasi ragi menghasilkan bioetanol tinggi pada suhu ruang"
    _, overlap_user = build_judge_messages(
        f"Laporan menyatakan {overlap} secara konsisten.",
        [(f"Hasil awal: {overlap} dalam pengujian panjang.", 1, 1)],
    )
    d_exact_and_claim = ev.compute_quote_diag(
        _make_payload_from_user(overlap_user),
        _make_ollama_response(
            json.dumps(
                {
                    "verdict": "supported",
                    "evidence_id": "C1",
                    "evidence_quote": overlap,
                    "issue_type": "none",
                    "reason": "ok",
                }
            )
        ),
    )
    assert d_exact_and_claim["exact_cited"] is True
    assert d_exact_and_claim["quote_is_claim"] is True
    assert d_exact_and_claim["quote_class"] == "exact"

    # misattributed (ada verbatim di C2, bukan C1)
    d_mis = _diag("C1", "kalimat unik tentang pengujian tekanan tinggi di reaktor baja")
    assert d_mis["exact_cited"] is False
    assert d_mis["exact_other"] == 1
    assert d_mis["quote_class"] == "misattributed"

    # claim_echo (claim_cov >= 0.8, tidak exact di potongan mana pun)
    d_echo = _diag(
        "C1",
        "fermentasi ragi menghasilkan bioetanol tinggi pada suhu ruang terkendali ekstra",
    )
    assert d_echo["claim_cov"] >= 0.8
    assert d_echo["quote_class"] == "claim_echo"

    # near_verbatim (satu token berubah dalam kutipan 12 token)
    d_near = _diag(
        "C1",
        "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda berubah",
    )
    assert d_near["q_tokens"] == 12
    assert d_near["exact_cited"] is False
    assert d_near["quote_class"] == "near_verbatim"

    # spliced (dua segmen berurutan dipisah "..." dengan celah panjang di potongan)
    d_spliced = _diag(
        "C1",
        "alpha beta gamma delta ... katalis hijau bekerja stabil sepanjang",
    )
    assert d_spliced["ellipsis_marker"] is True
    assert d_spliced["blocks"] >= 2
    assert d_spliced["matched_frac"] >= 0.8
    assert d_spliced["quote_class"] == "spliced"

    # paraphrase (tok_cov >= 0.6 dan lcs_frac < 0.5; matched_frac < 0.8)
    d_para = _diag(
        "C1",
        "alpha beta jeda gamma ruang delta lain epsilon zeta eta theta",
    )
    assert d_para["tok_cov"] >= 0.6
    assert d_para["lcs_frac"] < 0.5
    assert d_para["quote_class"] == "paraphrase"

    # fabricated (tok_cov < 0.3)
    d_fab = _diag("C1", "kata asing satu dua tiga empat lima enam tujuh delapan")
    assert d_fab["tok_cov"] < 0.3
    assert d_fab["quote_class"] == "fabricated"

    # too_short (< MIN_QUOTE_TOKENS)
    d_short = _diag("C1", "alpha beta gamma")
    assert d_short["quote_class"] == "too_short"

    # parse_state non-ok
    d_not_json = ev.compute_quote_diag(payload, _make_ollama_response("{not valid json"))
    assert d_not_json["parse_state"] == "not_json"
    assert d_not_json["json_ok"] is False
    assert d_not_json["quote_class"] is None

    d_missing = ev.compute_quote_diag(
        payload,
        _make_ollama_response(json.dumps({"verdict": "supported"})),
    )
    assert d_missing["parse_state"] == "missing_fields"
    assert d_missing["json_ok"] is True

    d_none = ev.compute_quote_diag(
        payload,
        _make_ollama_response(
            json.dumps({"verdict": "unsupported", "evidence_id": "none", "evidence_quote": ""})
        ),
    )
    assert d_none["parse_state"] == "evidence_none"

    d_unk = ev.compute_quote_diag(
        payload,
        _make_ollama_response(
            json.dumps(
                {
                    "verdict": "supported",
                    "evidence_id": "C9",
                    "evidence_quote": "alpha beta gamma delta epsilon zeta",
                }
            )
        ),
    )
    assert d_unk["parse_state"] == "evidence_id_unknown"

    # Format OpenAI-compatible choices[0].message.content
    d_openai = ev.compute_quote_diag(
        payload,
        {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "verdict": "supported",
                                "evidence_id": "C1",
                                "evidence_quote": "alpha beta gamma delta epsilon zeta",
                            }
                        )
                    }
                }
            ]
        },
    )
    assert d_openai["parse_state"] == "ok"
    assert d_openai["quote_class"] == "exact"


@pytest.mark.parametrize(
    ("excerpt_text", "quote_text", "expect_ellipsis", "expect_zero_tokens"),
    [
        ("alpha beta gamma delta epsilon zeta", "", False, True),
        ("alpha beta gamma delta epsilon zeta", "...", True, True),
        ("alpha beta gamma delta epsilon zeta", "--", False, True),
        ("", "", False, True),
        ("", "alpha beta gamma delta epsilon zeta", False, False),
    ],
)
def test_f2b_zero_q_tokens_and_empty_excerpt(
    excerpt_text: str,
    quote_text: str,
    expect_ellipsis: bool,
    expect_zero_tokens: bool,
) -> None:
    user_msg = f'<claim>\nKlaim uji singkat.\n</claim>\n<excerpt id="C1" pages="1">\n{excerpt_text}\n</excerpt>'
    resp = _make_ollama_response(
        json.dumps(
            {
                "verdict": "supported",
                "evidence_id": "C1",
                "evidence_quote": quote_text,
                "issue_type": "none",
                "reason": "ok",
            }
        )
    )
    qd = ev.compute_quote_diag(_make_payload_from_user(user_msg), resp)
    assert qd["parse_state"] == "ok"
    assert qd["ellipsis_marker"] is expect_ellipsis
    if expect_zero_tokens:
        assert qd["q_tokens"] == 0
        assert qd["tok_cov"] == 0.0
        assert qd["lcs_run"] == 0
        assert qd["lcs_frac"] == 0.0
        assert qd["blocks"] == 0
        assert qd["matched_frac"] == 0.0
        assert qd["in_order"] is False
        assert qd["partial_ratio"] == 0.0
        assert qd["claim_cov"] == 0.0
        assert qd["exact_cited"] is False
        assert qd["exact_other"] == 0
        assert qd["quote_is_claim"] is False
        assert qd["quote_class"] == "too_short"
    else:
        assert qd["q_tokens"] == 6
        assert qd["tok_cov"] == 0.0
        assert qd["partial_ratio"] == 0.0
        assert qd["quote_class"] == "fabricated"


def test_f3_verdict_raw_any_truncated_and_invalid() -> None:
    payload = _make_payload_from_user(
        '<claim>\nc\n</claim>\n<excerpt id="C1" pages="1">\ne\n</excerpt>'
    )
    for verdict in ev.VERDICTS:
        truncated = f'{{"verdict": "{verdict}", "evidence_id": "C1", "evidence_quote": "abc'
        qd = ev.compute_quote_diag(payload, _make_ollama_response(truncated))
        assert qd["parse_state"] == "not_json"
        assert qd["json_ok"] is False
        assert qd["verdict_raw_any"] == verdict

    bad = '{"verdict": "maybe_supported", "evidence_id": "C1", "evidence_quote": "abc'
    qd_bad = ev.compute_quote_diag(payload, _make_ollama_response(bad))
    assert qd_bad["parse_state"] == "not_json"
    assert qd_bad["verdict_raw_any"] is None


def test_f4_quote_diag_privacy_no_sentinel(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    s_claim = "SENTINEL_F4_CLAIM_701"
    s_excerpt = "SENTINEL_F4_EXCERPT_702"
    s_quote = "SENTINEL_F4_QUOTE_703"
    s_note = "SENTINEL_F4_NOTE_704"
    s_think = "SENTINEL_F4_THINK_705"

    # Uji murni compute_quote_diag dengan sentinel
    user_msg = (
        f"<claim>\n{s_claim} klaim rahasia panjang.\n</claim>\n"
        f'<excerpt id="C1" pages="1">\n{s_excerpt} {s_quote} satu dua tiga empat lima.\n</excerpt>'
    )
    qd = ev.compute_quote_diag(
        _make_payload_from_user(user_msg),
        _make_ollama_response(
            json.dumps(
                {
                    "verdict": "supported",
                    "evidence_id": "C1",
                    "evidence_quote": f"{s_quote} satu dua tiga empat lima",
                    "issue_type": "none",
                    "reason": "SENTINEL_F4_REASON_706",
                }
            )
        ),
    )
    allowed_enums = set(ev.QUOTE_DIAG_PARSE_STATES) | set(ev.QUOTE_DIAG_CLASSES) | set(ev.VERDICTS)
    for val in qd.values():
        assert val is None or isinstance(val, (bool, int, float)) or val in allowed_enums
    qd_dump = json.dumps(qd)
    for sentinel in (s_claim, s_excerpt, s_quote, "SENTINEL_F4_REASON_706"):
        assert sentinel not in qd_dump

    # Uji integrasi penuh lewat main()
    base, gold_path, _, cfg_path = _make_gold_env(
        tmp_path, claim_sentinel=s_claim, note_sentinel=s_note
    )
    out = tmp_path / "f4.json"
    transport, _ = _make_custom_ollama_transport(
        lambda _i, _u: json.dumps(
            {
                "verdict": "supported",
                "evidence_id": "C1",
                "evidence_quote": f"{s_quote} satu dua tiga empat lima",
                "issue_type": "none",
                "reason": "SENTINEL_F4_REASON_706",
            }
        ),
        judge_thinking_text=s_think,
    )
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--mode",
            "end-to-end",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        transport=transport,
        ram_probe=lambda: 2048,
    )
    assert code == 0
    captured = capsys.readouterr()
    raw_json = out.read_text(encoding="utf-8")
    raw_progress = out.with_name(out.stem + ".progress.jsonl").read_text(encoding="utf-8")
    for sentinel in (s_claim, s_excerpt, s_quote, s_note, s_think, "SENTINEL_F4_REASON_706"):
        assert sentinel not in raw_json
        assert sentinel not in raw_progress
        assert sentinel not in captured.out
        assert sentinel not in captured.err


def test_f5_gateway_quote_diag_integration(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out = tmp_path / "f5.json"

    def _responder(idx: int, _u: str) -> str:
        if idx % 2 == 1:
            return json.dumps(
                {
                    "verdict": "supported",
                    "evidence_id": "C1",
                    "evidence_quote": "fermentasi anaerobik oleh ragi mengubah biomassa menjadi",
                    "issue_type": "none",
                    "reason": "ok",
                }
            )
        return json.dumps(
            {
                "verdict": "unsupported",
                "evidence_id": "none",
                "evidence_quote": "",
                "issue_type": "none",
                "reason": "none",
            }
        )

    transport, _ = _make_custom_ollama_transport(_responder)
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--mode",
            "both",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--pairs",
            "2",
            "--out",
            str(out),
        ],
        transport=transport,
        ram_probe=lambda: 2048,
    )
    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["run"]["quote_diag_version"] == 1
    assert data["run"]["quote_diag_thresholds"] == ev.QUOTE_DIAG_THRESHOLDS

    calls = data["llm_calls"]
    judge_ok = [c for c in calls if c["role"] in {"judge", "judge_gold"} and c["outcome"] == "ok"]
    trans_calls = [c for c in calls if c["role"] == "translator"]
    assert judge_ok
    assert trans_calls
    assert all(isinstance(c["quote_diag"], dict) for c in judge_ok)
    assert all(c["quote_diag"] is None for c in trans_calls)

    qd_summary = data["quote_diag_summary"]
    assert qd_summary
    for key, s in qd_summary.items():
        role, mode, set_name = key.split("|")
        matching = [
            c for c in judge_ok if c["role"] == role and c["mode"] == mode and c["set"] == set_name
        ]
        assert s["n_calls_ok"] == len(matching)
        assert sum(s["classes"].values()) == s["n_cited"]
        expected_qic = sum(1 for c in matching if c["quote_diag"].get("quote_is_claim") is True)
        assert s["n_quote_is_claim"] == expected_qic


def test_f6_sets_parsing_validation_and_default(tmp_path: Path) -> None:
    for bad in ("", "   ", "proxy,", ",synth", "unknown", "proxy,bogus"):
        with pytest.raises(ev.InputError):
            ev.parse_sets(bad)

    sel, canon = ev.parse_sets("real, synth, real, proxy")
    assert sel == frozenset({"proxy", "synth", "real"})
    assert canon == ["proxy", "synth", "real"]

    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out_def = tmp_path / "f6_def.json"
    out_exp = tmp_path / "f6_exp.json"
    t1, _ = _make_ollama_mock_transport()
    t2, _ = _make_ollama_mock_transport()
    common = [
        "--gold",
        str(gold_path),
        "--config",
        str(cfg_path),
        "--base-dir",
        str(base),
        "--mode",
        "end-to-end",
        "--judge-model",
        "granite4.2:3b",
        "--translator-model",
        "llama3.2:3b",
        "--pairs",
        "2",
    ]
    assert (
        ev.main(
            [*common, "--eval-dir", str(tmp_path / "e1"), "--out", str(out_def)],
            transport=t1,
            ram_probe=lambda: 2048,
        )
        == 0
    )
    assert (
        ev.main(
            [
                *common,
                "--sets",
                "real,pair,synth,proxy",
                "--eval-dir",
                str(tmp_path / "e2"),
                "--out",
                str(out_exp),
            ],
            transport=t2,
            ram_probe=lambda: 2048,
        )
        == 0
    )
    d1 = json.loads(out_def.read_text(encoding="utf-8"))
    d2 = json.loads(out_exp.read_text(encoding="utf-8"))
    assert d1["run"]["partial_run"] is False
    assert d1["run"]["sets"] == ["proxy", "synth", "pair", "real"]
    assert d2["run"]["partial_run"] is False
    assert d2["run"]["sets"] == ["proxy", "synth", "pair", "real"]
    assert len(d1["items"]) == len(d2["items"])

    # Kode keluar 2 untuk --sets invalid lewat CLI
    code_bad = ev.main(
        [
            *common,
            "--sets",
            "invalid_set",
            "--eval-dir",
            str(tmp_path / "e3"),
            "--out",
            str(tmp_path / "bad.json"),
        ],
        transport=_make_ollama_mock_transport()[0],
    )
    assert code_bad == 2
    code_empty = ev.main(
        [
            *common,
            "--sets",
            " ",
            "--eval-dir",
            str(tmp_path / "e4"),
            "--out",
            str(tmp_path / "empty.json"),
        ],
        transport=_make_ollama_mock_transport()[0],
    )
    assert code_empty == 2


def test_f7_sets_synth_real_dev_only_both_modes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base, gold_path, synth_path, _ = _make_gold_env(tmp_path)
    real_block, real_idx, real_resolver_factory = _make_v_real_fixture(tmp_path)
    cfg_path = _write_yaml(
        tmp_path / "cfg_real.yaml",
        {
            "version": 1,
            "proxy_labels": {
                "g_id1": "supported",
                "g_id2": "supported",
                "g_en1": "supported",
                "g_en2": "partially_supported",
            },
            "synth_file": str(synth_path),
            "real": real_block,
        },
    )
    out = tmp_path / "f7.json"
    # Kembalikan vonis non-insufficient_evidence dengan C1 agar J4 dinilai (bukan N/A).
    transport, _ = _make_custom_ollama_transport(
        lambda _i, _u: json.dumps(
            {
                "verdict": "supported",
                "evidence_id": "C1",
                "evidence_quote": "fermentasi anaerobik oleh ragi mengubah biomassa menjadi",
                "issue_type": "none",
                "reason": "ok",
            }
        )
    )
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--sets",
            "synth,real",
            "--synth-subset",
            "dev-only",
            "--mode",
            "both",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--out",
            str(out),
        ],
        transport=transport,
        resolver_factory=real_resolver_factory,
        real_index_override=real_idx,
        ram_probe=lambda: 2048,
    )
    assert code == 0
    stdout = capsys.readouterr().out
    data = json.loads(out.read_text(encoding="utf-8"))
    raw_progress = out.with_name(out.stem + ".progress.jsonl").read_text(encoding="utf-8")

    # Hanya V-synth dev (s_num_1) dan V-real (r_real_1); TIDAK ADA id uji (s_num_2).
    assert {(r["mode"], r["set"], r["id"]) for r in data["items"]} == {
        ("end-to-end", "V-synth", "s_num_1"),
        ("end-to-end", "V-real", "r_real_1"),
        ("gold-evidence", "V-synth", "s_num_1"),
    }
    assert "s_num_2" not in {r["id"] for r in data["items"]}
    assert "s_num_2" not in {c["id"] for c in data["llm_calls"]}
    assert "s_num_2" not in raw_progress

    assert data["criteria"]["J3s_test"]["n"] == 0
    assert data["criteria"]["J3s_test"]["status"] == "N/A"
    assert data["criteria"]["J3s"]["status"] == ev.DEV_SUBSET_LABEL
    assert data["criteria"]["J1p"]["status"] == "N/A"
    assert data["criteria"]["J7"]["status"] == "N/A"
    assert data["criteria"]["J4"]["status"] in {"LULUS", "GAGAL"}
    assert data["info"]["cli_gate"]["passed"] is None
    assert data["info"]["cli_gate"]["undetermined_reason"] == "komponen_tidak_dinilai:J1p,J3s,J7"
    assert data["run"]["partial_run"] is True
    assert data["run"]["sets"] == ["synth", "real"]
    assert "RUN PARSIAL: sets=synth,real; kriteria hanya informasional, bukan kriteria" in stdout


def test_f8_synth_subset_dev_legacy_and_dev_only_leak_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    out_dev = tmp_path / "f8_dev.json"
    t_dev, _ = _make_ollama_mock_transport()
    code_dev = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_dev"),
            "--sets",
            "synth",
            "--synth-subset",
            "dev",
            "--mode",
            "end-to-end",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--out",
            str(out_dev),
        ],
        transport=t_dev,
        ram_probe=lambda: 2048,
    )
    assert code_dev == 0
    d_dev = json.loads(out_dev.read_text(encoding="utf-8"))
    # s_num_2 dijalankan sebagai extra_test (tidak masuk items/J3s, masuk J3s_test & llm_calls).
    assert [r["id"] for r in d_dev["items"]] == ["s_num_1"]
    assert "s_num_2" in {c["id"] for c in d_dev["llm_calls"]}
    assert d_dev["criteria"]["J3s"]["n"] == 1
    assert d_dev["criteria"]["J3s"]["status"] == ev.DEV_SUBSET_LABEL
    assert d_dev["criteria"]["J3s_test"]["n"] == 1
    assert d_dev["criteria"]["J3s_test"]["status"] in {"LULUS", "TIPIS", "GAGAL"}

    # Simulasi kebocoran butir uji pada mode dev-only -> invalid dev_only_test_leak (kode 3).
    orig_split = ev.split_synth_items

    def _leaky_split(items: Any, subset: Any = "all") -> Any:
        all_e, _sel, test_e = orig_split(items, subset)
        return all_e, list(all_e), test_e

    monkeypatch.setattr(ev, "split_synth_items", _leaky_split)
    out_leak = tmp_path / "f8_leak.json"
    t_leak, _ = _make_ollama_mock_transport()
    code_leak = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev_leak"),
            "--sets",
            "synth",
            "--synth-subset",
            "dev-only",
            "--mode",
            "end-to-end",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--out",
            str(out_leak),
        ],
        transport=t_leak,
        ram_probe=lambda: 2048,
    )
    assert code_leak == 3
    d_leak = json.loads(out_leak.read_text(encoding="utf-8"))
    assert d_leak["invalid_run"] is True
    assert "dev_only_test_leak" in d_leak["invalid_reasons"]


def test_f9_sets_proxy_only_and_pair_synth_without_real(tmp_path: Path) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)

    out_p = tmp_path / "f9_proxy.json"
    t_p, _ = _make_ollama_mock_transport()
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_p"),
                "--sets",
                "proxy",
                "--mode",
                "end-to-end",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--out",
                str(out_p),
            ],
            transport=t_p,
            ram_probe=lambda: 2048,
        )
        == 0
    )
    dp = json.loads(out_p.read_text(encoding="utf-8"))
    assert dp["sets"]["V-proxy"]["in_sets"] is True
    for sname in ("V-synth", "V-pair", "V-real"):
        assert dp["sets"][sname]["in_sets"] is False
        assert dp["sets"][sname]["n"] == 0
        assert dp["sets"][sname]["counts_by_label"] == {}
    assert dp["criteria"]["J3s"]["status"] == "N/A"
    assert dp["criteria"]["J3s_test"]["status"] == "N/A"
    assert dp["criteria"]["J7"]["status"] == "N/A"

    out_ps = tmp_path / "f9_ps.json"
    t_ps, _ = _make_ollama_mock_transport()
    assert (
        ev.main(
            [
                "--gold",
                str(gold_path),
                "--config",
                str(cfg_path),
                "--base-dir",
                str(base),
                "--eval-dir",
                str(tmp_path / "ev_ps"),
                "--sets",
                "pair,synth",
                "--pairs",
                "2",
                "--mode",
                "end-to-end",
                "--judge-model",
                "granite4.2:3b",
                "--translator-model",
                "llama3.2:3b",
                "--out",
                str(out_ps),
            ],
            transport=t_ps,
            ram_probe=lambda: 2048,
        )
        == 0
    )
    dps = json.loads(out_ps.read_text(encoding="utf-8"))
    assert dps["sets"]["V-pair"]["in_sets"] is True
    assert dps["sets"]["V-synth"]["in_sets"] is True
    assert dps["sets"]["V-proxy"]["in_sets"] is False
    assert dps["sets"]["V-proxy"]["n"] == 0
    assert dps["sets"]["V-real"]["in_sets"] is False
    assert dps["sets"]["V-real"]["n"] == 0
    assert dps["criteria"]["J1p"]["status"] == "N/A"
    assert dps["criteria"]["J5"]["status"] == "N/A"


def test_f10_compute_cli_gate_partial_run() -> None:
    all_pass = {
        "J1p": {"status": "LULUS"},
        "J2": {"status": "LULUS"},
        "J3s": {"status": "LULUS"},
        "J4": {"status": "LULUS"},
        "J7": {"status": "LULUS"},
    }
    res_partial = ev.compute_cli_gate(all_pass, invalid_run=False, partial_run=True)
    assert res_partial["passed"] is None
    assert res_partial["undetermined_reason"] == "run_parsial"

    res_inv = ev.compute_cli_gate(all_pass, invalid_run=True, partial_run=True)
    assert res_inv["passed"] is None
    assert res_inv["undetermined_reason"] == "run_invalid"

    with_na = dict(all_pass, J7={"status": "N/A"})
    res_na = ev.compute_cli_gate(with_na, invalid_run=False, partial_run=True)
    assert res_na["passed"] is None
    assert res_na["undetermined_reason"] == "komponen_tidak_dinilai:J7"

    res_full = ev.compute_cli_gate(all_pass, invalid_run=False, partial_run=False)
    assert res_full["passed"] is True
    assert res_full["undetermined_reason"] is None


def test_f11_run_label_validation_and_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)
    common = [
        "--gold",
        str(gold_path),
        "--config",
        str(cfg_path),
        "--base-dir",
        str(base),
        "--eval-dir",
        str(tmp_path / "ev"),
        "--judge-model",
        "granite4.2:3b",
        "--translator-model",
        "llama3.2:3b",
        "--mode",
        "end-to-end",
        "--sets",
        "proxy",
    ]
    for bad_label in ("", "x" * 81, "uji non ascii \u2014", "ada\nnewline"):
        assert (
            ev.main(
                [*common, "--run-label", bad_label, "--out", str(tmp_path / "bad.json")],
                transport=_make_ollama_mock_transport()[0],
            )
            == 2
        )

    out = tmp_path / "f11.json"
    t_ok, _ = _make_ollama_mock_transport()
    assert (
        ev.main(
            [*common, "--run-label", "pilot-dev-01", "--out", str(out)],
            transport=t_ok,
            ram_probe=lambda: 2048,
        )
        == 0
    )
    stdout = capsys.readouterr().out
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["run"]["label"] == "pilot-dev-01"
    assert "LABEL: pilot-dev-01" in stdout


def test_f12_check_mode_with_sets_no_llm(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base, gold_path, _, cfg_path = _make_gold_env(tmp_path)

    def _forbid(**_kw: Any) -> Any:
        raise AssertionError("klien LLM tidak boleh dibuat pada --check")

    code = ev.main(
        [
            "--check",
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--sets",
            "real,synth",
            "--run-label",
            "cek-sets",
            "--judge-model",
            "dummy",
        ],
        client_factory=_forbid,
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "sets=synth,real" in out
    assert "partial_run=True" in out
    assert "LABEL: cek-sets" in out
    assert "RUN PARSIAL: sets=synth,real;" in out


def test_f13_real_skipped_when_not_in_sets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base, gold_path, synth_path, _ = _make_gold_env(tmp_path)
    real_block, _, _ = _make_v_real_fixture(tmp_path)
    cfg_path = _write_yaml(
        tmp_path / "cfg_with_real.yaml",
        {
            "version": 1,
            "proxy_labels": {
                "g_id1": "supported",
                "g_id2": "supported",
                "g_en1": "supported",
                "g_en2": "partially_supported",
            },
            "synth_file": str(synth_path),
            "real": real_block,
        },
    )

    def _forbid_real(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("prepare_v_real tidak boleh dipanggil bila real tidak ada di --sets")

    monkeypatch.setattr(ev, "prepare_v_real", _forbid_real)
    out = tmp_path / "f13.json"
    t_ok, _ = _make_ollama_mock_transport()
    code = ev.main(
        [
            "--gold",
            str(gold_path),
            "--config",
            str(cfg_path),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(tmp_path / "ev"),
            "--sets",
            "proxy",
            "--mode",
            "end-to-end",
            "--judge-model",
            "granite4.2:3b",
            "--translator-model",
            "llama3.2:3b",
            "--out",
            str(out),
        ],
        transport=t_ok,
        ram_probe=lambda: 2048,
    )
    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["sets"]["V-real"]["in_sets"] is False
    assert data["sets"]["V-real"]["skipped"] is True
    assert data["sets"]["V-real"]["n"] == 0


def test_f14_import_guard_paket_f_no_llm() -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    code = (
        "import importlib.util, sys;"
        f"s = importlib.util.spec_from_file_location('ev_paket_f', {str(SCRIPT_EV)!r});"
        "m = importlib.util.module_from_spec(s); sys.modules['ev_paket_f'] = m;"
        "s.loader.exec_module(m);"
        "bad = [n for n in sys.modules if n.startswith('naskah_lint.llm') or n == 'rapidfuzz' or n == 'difflib'];"
        "assert not bad, bad;"
        "assert m.CANONICAL_SETS == ('proxy', 'synth', 'pair', 'real');"
        "assert m.QUOTE_DIAG_VERSION == 1;"
        "assert callable(m.parse_sets);"
        "assert callable(m.validate_run_label);"
        "assert callable(m.compute_quote_diag);"
        "assert callable(m.compute_quote_diag_summary);"
        "print('ok')"
    )
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
