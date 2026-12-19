"""Tes scripts/eval_verdict.py (E1-E21; klien palsu & berkas sintetis, tanpa jaringan)."""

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

import pytest
import yaml
from pydantic import ValidationError

from naskah_lint.llm.client import LlmError, LlmHealth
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
