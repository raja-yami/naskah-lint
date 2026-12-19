"""Tes scripts/eval_translator.py (evaluasi penerjemah kueri LLM; klien palsu & PDF sintetis)."""

from __future__ import annotations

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

from naskah_lint.llm.client import LlmHealth, LlmUnavailable
from pdf_factory import write_blank_pdf, write_text_pdf

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_ER = ROOT / "scripts" / "eval_retrieval.py"
SCRIPT_ET = ROOT / "scripts" / "eval_translator.py"


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


er = _load("eval_retrieval", SCRIPT_ER)
et = _load("eval_translator", SCRIPT_ET)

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
BIO_ID = (
    "Fermentasi anaerobik oleh ragi mengubah biomassa menjadi bioetanol dengan efisiensi "
    "yang meningkat pada kondisi tanpa oksigen, sehingga konversi biomassa menjadi bioetanol "
    "menjadi lebih tinggi."
)
BIO_EN = (
    "Anaerobic fermentation by yeast converts biomass into bioethanol with increased "
    "efficiency under oxygen free conditions, so that the conversion of biomass into "
    "bioethanol becomes higher."
)
EN_NUM_PAGE = "The conversion of biomass to bioethanol reached 12.5% in the fermentation by yeast."
ID_NUM_PAGE = "Konversi biomassa menjadi bioetanol mencapai 12,5% pada fermentasi oleh ragi."
ANCHOR_ID = "fermentasi anaerobik oleh ragi mengubah biomassa menjadi bioetanol"
ANCHOR_EN = "anaerobic fermentation by yeast converts biomass into bioethanol"

CLAIM_ID_EN_SENTINEL = (
    "claimsentinelalpha konversi biomassa menjadi bioetanol meningkat signifikan."
)
CLAIM_EN_ID_SENTINEL = "claimsentinelbeta anaerobic fermentation by yeast increases bioethanol."
CLAIM_ID_NUM = "Konversi biomassa menjadi bioetanol mencapai 12,5% pada fermentasi dengan ragi."
CLAIM_EN_NUM = "The conversion of biomass to bioethanol reached 12.5% during fermentation."
CLAIM_ID_SAME = (
    "Konversi biomassa menjadi bioetanol meningkat pada fermentasi anaerobik dengan ragi."
)
CLAIM_EN_SAME = (
    "Anaerobic fermentation by yeast increases the conversion of biomass into bioethanol."
)

QUERY_EN_SENTINEL = "anaerobic fermentation yeast biomass bioethanol conversion querysentinelgamma"
QUERY_ID_SENTINEL = "fermentasi anaerobik ragi biomassa bioetanol konversi querysentineldelta"


def filler(i: int) -> str:
    return " ".join(f"lorem{i}x{j}" for j in range(60)) + "."


def _write_gold(path: Path, items: list[dict[str, Any]]) -> Path:
    data = {"version": 1, "items": items}
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


class FakeClient:
    """Klien LLM palsu yang memenuhi Protocol ``LlmClient``."""

    provider = "ollama"
    seed = 7

    def __init__(
        self,
        *,
        model: str = "fake-3b",
        digest: str = "deadbeef12345678",
        usable: bool = True,
        detail: str = "",
        responder: Any = None,
        warmup_error: Exception | None = None,
    ) -> None:
        self.model = model
        self._digest = digest
        self._health_called = False
        self._usable = usable
        self._detail = detail
        self._responder = responder
        self._warmup_error = warmup_error
        self.calls: list[dict[str, Any]] = []

    @property
    def model_id(self) -> str:
        return f"{self.model}@{self._digest[:12]}" if self._health_called else self.model

    def health(self) -> LlmHealth:
        self._health_called = True
        return LlmHealth(
            reachable=self._usable,
            model_available=self._usable,
            model_id=self.model_id,
            detail=self._detail,
        )

    def chat_json(
        self, system: str, user: str, schema: dict[str, Any], *, max_tokens: int = 300
    ) -> str:
        self.calls.append({"system": system, "user": user, "max_tokens": max_tokens})
        if "Warm-up." in user:
            if self._warmup_error is not None:
                raise self._warmup_error
            return json.dumps({"query": "warmup test query"})
        if self._responder is not None:
            return str(self._responder(system, user, len(self.calls)))
        if "in English" in system:
            return json.dumps({"query": QUERY_EN_SENTINEL})
        return json.dumps({"query": QUERY_ID_SENTINEL})


def _make_base(tmp_path: Path) -> Path:
    base = tmp_path / "base"
    write_text_pdf(
        base / "id" / "a.pdf", [[ID_FRONT, filler(0)], [BIO_ID], [filler(1)], [filler(2)]]
    )
    write_text_pdf(
        base / "en" / "b.pdf", [[EN_FRONT, filler(10)], [BIO_EN], [filler(11)], [filler(12)]]
    )
    write_text_pdf(base / "en" / "num.pdf", [[EN_FRONT, filler(20)], [EN_NUM_PAGE], [filler(21)]])
    write_text_pdf(base / "id" / "num.pdf", [[ID_FRONT, filler(30)], [ID_NUM_PAGE], [filler(31)]])
    write_blank_pdf(base / "id" / "blank.pdf")
    return base


def _sample_items() -> list[dict[str, Any]]:
    return [
        {
            "id": "h_ie",
            "pair": "id-en",
            "claim": CLAIM_ID_EN_SENTINEL,
            "pdf": "en/b.pdf",
            "gold_anchor": ANCHOR_EN,
            "gold_pages": [2],
        },
        {
            "id": "h_ei",
            "pair": "en-id",
            "claim": CLAIM_EN_ID_SENTINEL,
            "pdf": "id/a.pdf",
            "gold_anchor": ANCHOR_ID,
            "gold_pages": [2],
        },
        {
            "id": "n_ie",
            "pair": "id-en",
            "claim": CLAIM_ID_NUM,
            "pdf": "en/num.pdf",
            "gold_pages": [2],
        },
        {
            "id": "n_ei",
            "pair": "en-id",
            "claim": CLAIM_EN_NUM,
            "pdf": "id/num.pdf",
            "gold_pages": [2],
        },
        {
            "id": "s_ii",
            "pair": "id-id",
            "claim": CLAIM_ID_SAME,
            "pdf": "id/a.pdf",
            "gold_anchor": ANCHOR_ID,
        },
        {
            "id": "s_ee",
            "pair": "en-en",
            "claim": CLAIM_EN_SAME,
            "pdf": "en/b.pdf",
            "gold_anchor": ANCHOR_EN,
        },
    ]


def _write_translations(path: Path) -> Path:
    data = {
        "version": 1,
        "translations": {
            "h_ie": "anaerobic fermentation yeast biomass bioethanol conversion",
            "h_ei": "fermentasi anaerobik ragi biomassa bioetanol konversi",
        },
    }
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


# ---- E1. K-criteria (fungsi murni) ------------------------------------------------------------
@pytest.mark.parametrize(
    ("hits", "n", "expected_label"),
    [
        (5, 6, "LULUS"),
        (6, 6, "LULUS"),
        (4, 6, "ITERASI"),
        (3, 6, "ITERASI"),
        (2, 6, "GAGAL"),
        (0, 0, "N/A"),
        (1, 1, "LULUS"),
        (6, 7, "LULUS"),  # ceil(35/6)=6
        (5, 7, "ITERASI"),  # ceil(7/2)=4
    ],
)
def test_e1_k1_boundaries(hits: int, n: int, expected_label: str) -> None:
    res = et.eval_k1(hits, n)
    assert res["label"] == expected_label
    assert res["value"] == f"{hits}/{n}"


@pytest.mark.parametrize(
    ("valid", "n", "expected_label"),
    [
        (17, 19, "LULUS"),
        (19, 19, "LULUS"),
        (16, 19, "TIPIS"),
        (15, 19, "GAGAL"),
        (0, 0, "N/A"),
        (5, 5, "LULUS"),  # ceil(85/19)=5
        (4, 5, "TIPIS"),
        (3, 5, "GAGAL"),
    ],
)
def test_e1_k2_boundaries(valid: int, n: int, expected_label: str) -> None:
    res = et.eval_k2(valid, n)
    assert res["label"] == expected_label
    assert res["value"] == f"{valid}/{n}"


@pytest.mark.parametrize(
    ("hits", "n", "expected_label"),
    [
        (16, 19, "LULUS"),
        (19, 19, "LULUS"),
        (15, 19, "TIPIS"),
        (14, 19, "GAGAL"),
        (0, 0, "N/A"),
        (6, 7, "LULUS"),  # ceil(112/19)=6
        (5, 7, "TIPIS"),
        (4, 7, "GAGAL"),
    ],
)
def test_e1_k3_boundaries(hits: int, n: int, expected_label: str) -> None:
    res = et.eval_k3(hits, n)
    assert res["label"] == expected_label
    assert res["value"] == f"{hits}/{n}"


@pytest.mark.parametrize(
    ("hits_llm", "hits_none", "n", "expected_label"),
    [
        (3, 3, 5, "LULUS"),
        (4, 3, 5, "LULUS"),
        (2, 3, 5, "GAGAL"),
        (0, 0, 0, "N/A"),
    ],
)
def test_e1_k4_boundaries(hits_llm: int, hits_none: int, n: int, expected_label: str) -> None:
    assert et.eval_k4(hits_llm, hits_none, n)["label"] == expected_label


@pytest.mark.parametrize(
    ("median_s", "n", "expected_label"),
    [
        (20.0, 5, "LULUS"),
        (19.99, 5, "LULUS"),
        (20.1, 5, "TIPIS"),
        (30.0, 5, "TIPIS"),
        (30.1, 5, "GAGAL"),
        (None, 0, "N/A"),
    ],
)
def test_e1_k5_boundaries(median_s: float | None, n: int, expected_label: str) -> None:
    assert et.eval_k5(median_s, n)["label"] == expected_label


def test_e1_duration_stats_empty_and_non_empty() -> None:
    assert et.compute_duration_stats([]) == {
        "median": None,
        "p90": None,
        "max": None,
        "total": 0.0,
        "n": 0,
    }
    stats = et.compute_duration_stats([1.0, 2.0, 3.0, 4.0, 5.0])
    assert stats["n"] == 5 and stats["median"] == 3.0 and stats["max"] == 5.0
    assert stats["p90"] == 5.0 and stats["total"] == 15.0


# ---- E3. ObservedTranslator --------------------------------------------------------------------
def test_e3_observed_translator_outcomes_and_durations() -> None:
    class StubInner:
        def __init__(
            self, script: list[tuple[str | None, dict[str, int], Exception | None]]
        ) -> None:
            self.script = list(script)
            self.stats: dict[str, int] = {
                "cache_hits": 0,
                "llm_calls": 0,
                "errors": 0,
                "invalid_json": 0,
                "invalid_shape": 0,
                "too_short": 0,
                "same_as_source": 0,
                "wrong_language": 0,
                "copied": 0,
                "unsupported_lang": 0,
                "empty_input": 0,
            }

        def translate(self, text: str, target_lang: str) -> str | None:
            result, deltas, exc = self.script.pop(0)
            for k, v in deltas.items():
                self.stats[k] += v
            if exc is not None:
                raise exc
            return result

    script: list[tuple[str | None, dict[str, int], Exception | None]] = [
        ("ok query", {"llm_calls": 1}, None),
        ("cached query", {"cache_hits": 1}, None),
        (None, {"llm_calls": 1, "invalid_json": 1}, None),
        (None, {"llm_calls": 1, "invalid_shape": 1}, None),
        (None, {"llm_calls": 1, "too_short": 1}, None),
        (None, {"llm_calls": 1, "same_as_source": 1}, None),
        (None, {"llm_calls": 1, "wrong_language": 1}, None),
        (None, {"llm_calls": 1, "copied": 1}, None),
        (None, {"llm_calls": 1, "errors": 1}, LlmUnavailable("down")),
    ]
    obs = et.ObservedTranslator(StubInner(script))
    expected = [
        ("i1", "accepted", True),
        ("i2", "cache_hit", False),
        ("i3", "rejected:invalid_json", True),
        ("i4", "rejected:invalid_shape", True),
        ("i5", "rejected:too_short", True),
        ("i6", "rejected:same_as_source", True),
        ("i7", "rejected:wrong_language", True),
        ("i8", "rejected:copied", True),
    ]
    for item_id, exp_outcome, exp_has_sec in expected:
        obs.active = item_id
        obs.translate("x", "en")
        outcome, sec = obs.item_outcome(item_id)
        assert outcome == exp_outcome
        assert (sec is not None) is exp_has_sec

    obs.active = "i_err"
    with pytest.raises(LlmUnavailable):
        obs.translate("x", "en")
    assert obs.item_outcome("i_err")[0] == "error"
    assert obs.item_outcome("i_err")[1] is not None
    assert obs.item_outcome("never_called") == ("not_called", None)
    assert len(obs.llm_durations()) == 8


# ---- E4. End-to-end ---------------------------------------------------------------------------
def test_e4_end_to_end_and_privacy(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = _make_base(tmp_path)
    gold = _write_gold(tmp_path / "g.yaml", _sample_items())
    trans = _write_translations(tmp_path / "t.yaml")
    out = tmp_path / "run.json"
    eval_dir = tmp_path / "ev"
    client = FakeClient()

    code = et.main(
        [
            "--gold", str(gold), "--base-dir", str(base),
            "--eval-dir", str(eval_dir), "--translations", str(trans),
            "--heldout-ids", "h_ie,h_ei", "--out", str(out),
        ],
        client_factory=lambda **kw: client,
    )  # fmt: skip
    stdout = capsys.readouterr().out
    assert code == 0
    raw_json = out.read_text(encoding="utf-8")
    data = json.loads(raw_json)

    assert data["version"] == 1
    assert data["gold_file"] == "g.yaml"
    assert data["llm"]["model_id"] == "fake-3b@deadbeef1234"
    assert data["llm"]["prompt_version"] == "qtr1"
    assert isinstance(data["llm"]["warmup_s"], float)
    assert data["llm"]["endpoint_is_local"] is True
    assert set(data["groups"]) == {"none", "recorded", "llm"}
    assert set(data["k_criteria"]) == {"K1", "K2", "K3", "K4", "K5"}
    assert data["k_criteria"]["K1"]["label"] == "LULUS"
    assert data["groups"]["none"]["HELDOUT"]["R@5"] == "0/2"
    assert data["groups"]["llm"]["HELDOUT"]["R@5"] == "2/2"

    # Pemanasan tidak masuk translator_stats: hanya 4 butir lintas bahasa memanggil LLM.
    assert data["translator_stats"]["llm_calls"] == 4
    assert data["translator_stats"]["errors"] == 0
    assert len(client.calls) == 5  # 1 warmup + 4 cross-lingual items
    assert data["durations_s"]["n"] == 4

    by_id = {row["id"]: row for row in data["items"]}
    assert by_id["h_ie"]["group"] == "HELDOUT"
    assert by_id["h_ie"]["outcome"] == "accepted"
    assert by_id["h_ie"]["rank_none"] is None
    assert by_id["h_ie"]["rank_llm"] == 1
    assert by_id["s_ii"]["group"] == "SAME_LANG"
    assert by_id["s_ii"]["outcome"] == "not_called"
    assert by_id["s_ii"]["seconds"] is None

    # Privasi: tidak ada substring unik klaim atau kueri di JSON maupun stdout.
    for sentinel in (
        "claimsentinelalpha",
        "claimsentinelbeta",
        "querysentinelgamma",
        "querysentineldelta",
    ):
        assert sentinel not in raw_json
        assert sentinel not in stdout


# ---- E5. Cache baru per pemanggilan & pemakaian ulang --cache-db ------------------------------
def test_e5_fresh_cache_per_run_and_reuse(tmp_path: Path) -> None:
    base = _make_base(tmp_path)
    gold = _write_gold(tmp_path / "g.yaml", _sample_items())
    eval_dir = tmp_path / "ev"

    c1 = FakeClient()
    assert et.main(
        ["--gold", str(gold), "--base-dir", str(base), "--eval-dir", str(eval_dir),
         "--heldout-ids", "h_ie,h_ei", "--out", str(tmp_path / "r1.json")],
        client_factory=lambda **kw: c1,
    ) == 0  # fmt: skip
    c2 = FakeClient()
    assert et.main(
        ["--gold", str(gold), "--base-dir", str(base), "--eval-dir", str(eval_dir),
         "--heldout-ids", "h_ie,h_ei", "--out", str(tmp_path / "r2.json")],
        client_factory=lambda **kw: c2,
    ) == 0  # fmt: skip
    d1 = json.loads((tmp_path / "r1.json").read_text(encoding="utf-8"))
    d2 = json.loads((tmp_path / "r2.json").read_text(encoding="utf-8"))
    assert d1["cache_db"] != d2["cache_db"]
    assert d2["translator_stats"]["llm_calls"] == 4
    assert d2["translator_stats"]["cache_hits"] == 0
    assert len(list(eval_dir.glob("semantic_eval_*.sqlite"))) == 2

    shared = tmp_path / "shared_cache.sqlite"
    c3 = FakeClient()
    assert et.main(
        ["--gold", str(gold), "--base-dir", str(base), "--eval-dir", str(eval_dir),
         "--cache-db", str(shared), "--heldout-ids", "h_ie,h_ei",
         "--out", str(tmp_path / "r3.json")],
        client_factory=lambda **kw: c3,
    ) == 0  # fmt: skip
    c4 = FakeClient()
    assert et.main(
        ["--gold", str(gold), "--base-dir", str(base), "--eval-dir", str(eval_dir),
         "--cache-db", str(shared), "--heldout-ids", "h_ie,h_ei",
         "--out", str(tmp_path / "r4.json")],
        client_factory=lambda **kw: c4,
    ) == 0  # fmt: skip
    d4 = json.loads((tmp_path / "r4.json").read_text(encoding="utf-8"))
    assert d4["translator_stats"]["cache_hits"] == 4
    assert d4["translator_stats"]["llm_calls"] == 0


# ---- E6. --compare ----------------------------------------------------------------------------
def test_e6_compare_diff_and_missing_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _make_base(tmp_path)
    gold = _write_gold(tmp_path / "g.yaml", _sample_items())
    eval_dir = tmp_path / "ev"
    r1 = tmp_path / "r1.json"
    r2 = tmp_path / "r2.json"

    assert et.main(
        ["--gold", str(gold), "--base-dir", str(base), "--eval-dir", str(eval_dir),
         "--heldout-ids", "h_ie,h_ei", "--out", str(r1)],
        client_factory=lambda **kw: FakeClient(),
    ) == 0  # fmt: skip
    capsys.readouterr()

    def reject_first(system: str, user: str, call_idx: int) -> str:
        if call_idx == 2:
            return "bukan json"
        return json.dumps(
            {"query": QUERY_EN_SENTINEL if "in English" in system else QUERY_ID_SENTINEL}
        )

    assert et.main(
        ["--gold", str(gold), "--base-dir", str(base), "--eval-dir", str(eval_dir),
         "--heldout-ids", "h_ie,h_ei", "--compare", str(r1), "--out", str(r2)],
        client_factory=lambda **kw: FakeClient(responder=reject_first),
    ) == 0  # fmt: skip
    out = capsys.readouterr().out
    d2 = json.loads(r2.read_text(encoding="utf-8"))
    assert d2["compare"]["label"] == "INFORMASIONAL (K dinilai dari run pertama)"
    assert d2["compare"]["changed_count"] == 1
    assert d2["compare"]["changes"][0]["id"] == "h_ie"
    assert "INFORMASIONAL" in out and "h_ie" in out

    # Berkas --compare tidak ada -> kode 2.
    code_miss = et.main(
        ["--gold", str(gold), "--base-dir", str(base), "--eval-dir", str(tmp_path / "ev_m"),
         "--compare", str(tmp_path / "tidak_ada.json")],
        client_factory=lambda **kw: FakeClient(),
    )  # fmt: skip
    assert code_miss == 2


# ---- E7. Health gagal, endpoint remote tanpa izin, dan --llm-max-requests kecil ---------------
def test_e7_health_unusable_remote_blocked_and_budget(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _make_base(tmp_path)
    gold = _write_gold(tmp_path / "g.yaml", _sample_items())

    # Health tidak usable -> kode 2 tanpa membuat eval_dir/cache/JSON.
    ev_h = tmp_path / "ev_h"
    out_h = tmp_path / "out_h.json"
    code_h = et.main(
        [
            "--gold",
            str(gold),
            "--base-dir",
            str(base),
            "--eval-dir",
            str(ev_h),
            "--out",
            str(out_h),
        ],
        client_factory=lambda **kw: FakeClient(usable=False, detail="model tidak ada"),
    )
    assert code_h == 2
    assert "model tidak ada" in capsys.readouterr().err
    assert not ev_h.exists() and not out_h.exists()

    # Endpoint non-loopback tanpa --llm-allow-remote (tanpa client_factory) -> kode 2.
    ev_r = tmp_path / "ev_r"
    out_r = tmp_path / "out_r.json"
    code_r = et.main(
        [
            "--gold", str(gold), "--base-dir", str(base),
            "--eval-dir", str(ev_r), "--out", str(out_r),
            "--llm-endpoint", "http://example.com:11434",
        ]
    )  # fmt: skip
    assert code_r == 2
    err_r = capsys.readouterr().err
    assert "localhost" in err_r.lower() or "endpoint" in err_r.lower()
    assert not ev_r.exists() and not out_r.exists()

    # --llm-max-requests kecil lewat MockTransport -> galat anggaran -> kode 3.
    from naskah_lint.llm.factory import build_client

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "llama3.2:3b", "digest": "abc123def456"}]}
            )
        return httpx.Response(
            200, json={"message": {"content": json.dumps({"query": QUERY_EN_SENTINEL})}}
        )

    transport = httpx.MockTransport(handler)
    ev_b = tmp_path / "ev_b"
    out_b = tmp_path / "out_b.json"
    code_b = et.main(
        [
            "--gold", str(gold), "--base-dir", str(base),
            "--eval-dir", str(ev_b), "--out", str(out_b),
            "--llm-max-requests", "3",
        ],
        client_factory=lambda **kw: build_client(**kw, transport=transport),
    )  # fmt: skip
    captured_b = capsys.readouterr()
    assert code_b == 3
    assert "RUN TIDAK VALID" in captured_b.out
    assert "RUN TIDAK VALID" in captured_b.err
    assert out_b.is_file()
    data_b = json.loads(out_b.read_text(encoding="utf-8"))
    assert data_b["translator_stats"]["errors"] > 0


# ---- E8. LlmUnavailable di tengah run ---------------------------------------------------------
def test_e8_llm_unavailable_mid_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = _make_base(tmp_path)
    gold = _write_gold(tmp_path / "g.yaml", _sample_items())
    out = tmp_path / "mid.json"

    def fail_after_one(system: str, user: str, call_idx: int) -> str:
        if call_idx >= 3:  # 1 warmup, 2 item pertama sukses, >=3 mati
            raise LlmUnavailable("koneksi terputus")
        return json.dumps(
            {"query": QUERY_EN_SENTINEL if "in English" in system else QUERY_ID_SENTINEL}
        )

    code = et.main(
        ["--gold", str(gold), "--base-dir", str(base), "--eval-dir", str(tmp_path / "ev"),
         "--heldout-ids", "h_ie,h_ei", "--out", str(out)],
        client_factory=lambda **kw: FakeClient(responder=fail_after_one),
    )  # fmt: skip
    assert code == 3
    assert "RUN TIDAK VALID" in capsys.readouterr().out
    assert out.is_file()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["translator_stats"]["errors"] == 3
    by_id = {row["id"]: row for row in data["items"]}
    assert by_id["h_ie"]["outcome"] == "accepted"
    assert by_id["h_ei"]["outcome"] == "error"
    assert by_id["n_ie"]["outcome"] == "error"
    assert by_id["n_ei"]["outcome"] == "error"


# ---- E9. Penjaga impor & batas tulis ----------------------------------------------------------
def test_e9_import_guard_and_write_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    code = (
        "import importlib.util, sys;"
        f"s1 = importlib.util.spec_from_file_location('er', {str(SCRIPT_ER)!r});"
        "m1 = importlib.util.module_from_spec(s1); sys.modules['er'] = m1;"
        "s1.loader.exec_module(m1);"
        f"s2 = importlib.util.spec_from_file_location('et', {str(SCRIPT_ET)!r});"
        "m2 = importlib.util.module_from_spec(s2); sys.modules['et'] = m2;"
        "s2.loader.exec_module(m2);"
        "bad = [n for n in sys.modules if n.startswith('naskah_lint.llm') "
        "or n == 'naskah_lint.storage.semantic_cache' "
        "or n == 'naskah_lint.analyzers.claim_translate'];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr

    base = _make_base(tmp_path)
    gold = _write_gold(tmp_path / "g.yaml", _sample_items())
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    assert et.main(
        ["--gold", str(gold), "--base-dir", str(base)],
        client_factory=lambda **kw: FakeClient(),
    ) == 0  # fmt: skip
    assert [p.name for p in cwd.iterdir()] == [".naskah-lint"]
    assert [p.name for p in (cwd / ".naskah-lint").iterdir()] == ["eval"]
    assert not list(tmp_path.rglob("semantic.sqlite"))


# ---- E10. Tanpa --translations ----------------------------------------------------------------
def test_e10_without_translations(tmp_path: Path) -> None:
    base = _make_base(tmp_path)
    gold = _write_gold(tmp_path / "g.yaml", _sample_items())
    out = tmp_path / "no_tr.json"
    assert et.main(
        ["--gold", str(gold), "--base-dir", str(base), "--eval-dir", str(tmp_path / "ev"),
         "--heldout-ids", "h_ie,h_ei", "--out", str(out)],
        client_factory=lambda **kw: FakeClient(),
    ) == 0  # fmt: skip
    data = json.loads(out.read_text(encoding="utf-8"))
    assert set(data["groups"]) == {"none", "llm"}
    assert set(data["harness_metrics"]) == {"none", "llm"}
    assert set(data["k_criteria"]) == {"K1", "K2", "K3", "K4", "K5"}
    assert all(row["rank_recorded"] is None for row in data["items"])


# ---- E12. Paritas dengan eval_retrieval.main --------------------------------------------------
def test_e12_parity_with_eval_retrieval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = _make_base(tmp_path)
    items = [
        {
            "id": "valid_anchor",
            "pair": "id-id",
            "claim": CLAIM_ID_SAME,
            "pdf": "id/a.pdf",
            "gold_anchor": ANCHOR_ID,
            "gold_pages": [2],
        },
        {
            "id": "missing_anchor",
            "pair": "en-en",
            "claim": CLAIM_EN_SAME,
            "pdf": "en/b.pdf",
            "gold_anchor": "frasa ini tidak pernah muncul di pdf",
            "gold_pages": [2],
        },
        {
            "id": "cross_plain",
            "pair": "id-en",
            "claim": CLAIM_ID_EN_SENTINEL,
            "pdf": "en/b.pdf",
            "gold_anchor": ANCHOR_EN,
        },
        {
            "id": "blank_pdf",
            "pair": "id-id",
            "claim": CLAIM_ID_SAME,
            "pdf": "id/blank.pdf",
            "gold_pages": [1],
        },
    ]
    gold = _write_gold(tmp_path / "g.yaml", items)
    trans = tmp_path / "t.yaml"
    trans.write_text(
        yaml.safe_dump({"cross_plain": "anaerobic fermentation yeast biomass bioethanol"}),
        encoding="utf-8",
    )
    er_out = tmp_path / "er.json"
    et_out = tmp_path / "et.json"

    assert (
        er.main(
            [
                "--gold", str(gold), "--base-dir", str(base),
                "--eval-dir", str(tmp_path / "ev_er"),
                "--translations", str(trans), "--out", str(er_out),
            ]
        )
        == 0
    )  # fmt: skip
    er_data = json.loads(er_out.read_text(encoding="utf-8"))
    er_by_mode = {cfg["translation"]: cfg for cfg in er_data["configs"] if cfg["is_default"]}

    captured_et_cfgs: dict[str, dict[str, Any]] = {}
    orig_run_config = er.run_config

    def spy_run_config(*args: Any, **kwargs: Any) -> dict[str, Any]:
        res = orig_run_config(*args, **kwargs)
        captured_et_cfgs[res["translation"]] = res
        return res

    monkeypatch.setattr(er, "run_config", spy_run_config)
    assert et.main(
        [
            "--gold", str(gold), "--base-dir", str(base),
            "--eval-dir", str(tmp_path / "ev_et"),
            "--translations", str(trans), "--heldout-ids", "cross_plain",
            "--out", str(et_out),
        ],
        client_factory=lambda **kw: FakeClient(),
    ) == 0  # fmt: skip
    et_data = json.loads(et_out.read_text(encoding="utf-8"))

    fields = (
        "id",
        "rank_strict",
        "rank_page",
        "status",
        "reason",
        "n_queries",
        "strict_eligible",
        "indexed",
    )
    for mode in ("none", "recorded"):
        assert et_data["harness_metrics"][mode] == er_by_mode[mode]["metrics"]
        er_tuples = [tuple(r[f] for f in fields) for r in er_by_mode[mode]["items"]]
        et_tuples = [tuple(r[f] for f in fields) for r in captured_et_cfgs[mode]["items"]]
        assert et_tuples == er_tuples


# ---- E13. Kelompok per arah (informasional) ---------------------------------------------------
def test_e13_direction_groups_and_k_invariance(tmp_path: Path) -> None:
    base = _make_base(tmp_path)
    words_id = ("pertama", "kedua", "ketiga", "keempat")
    words_en = ("first", "second", "third", "fourth")
    items: list[dict[str, Any]] = [
        {
            "id": f"h_ie_{i}",
            "pair": "id-en",
            "claim": f"kajian {words_id[i]} konversi biomassa menjadi bioetanol meningkat signifikan.",
            "pdf": "en/b.pdf",
            "gold_anchor": ANCHOR_EN,
        }
        for i in range(4)
    ] + [
        {
            "id": f"h_ei_{i}",
            "pair": "en-id",
            "claim": f"study {words_en[i]} anaerobic fermentation by yeast increases bioethanol.",
            "pdf": "id/a.pdf",
            "gold_anchor": ANCHOR_ID,
        }
        for i in range(4)
    ]
    gold = _write_gold(tmp_path / "g.yaml", items)
    trans = tmp_path / "t.yaml"
    trans.write_text(
        yaml.safe_dump(
            {
                **{
                    f"h_ie_{i}": "anaerobic fermentation yeast biomass bioethanol" for i in range(4)
                },
                **{f"h_ei_{i}": "fermentasi anaerobik ragi biomassa bioetanol" for i in range(4)},
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "dir.json"
    heldout = ",".join([f"h_ie_{i}" for i in range(3)] + [f"h_ei_{i}" for i in range(3)])
    assert et.main(
        [
            "--gold", str(gold), "--base-dir", str(base),
            "--eval-dir", str(tmp_path / "ev"),
            "--translations", str(trans),
            "--heldout-ids", heldout, "--out", str(out),
        ],
        client_factory=lambda **kw: FakeClient(),
    ) == 0  # fmt: skip
    data = json.loads(out.read_text(encoding="utf-8"))
    for mode in ("none", "recorded", "llm"):
        g = data["groups"][mode]
        for dir_name in et.DIRECTION_GROUPS:
            assert "label" not in g[dir_name]
            assert "threshold" not in g[dir_name]
        assert g["HELDOUT_ID_EN"]["n"] == 3 and g["HELDOUT_ID_EN"]["small_n"] is True
        assert g["HELDOUT_EN_ID"]["n"] == 3 and g["HELDOUT_EN_ID"]["small_n"] is True
        assert g["CROSS_ID_EN"]["n"] == 4 and g["CROSS_ID_EN"]["small_n"] is True
        assert g["CROSS_EN_ID"]["n"] == 4 and g["CROSS_EN_ID"]["small_n"] is True
        assert g["CROSS_ALL"]["n"] == 8 and g["CROSS_ALL"]["small_n"] is False
    assert data["groups"]["none"]["HELDOUT_ID_EN"]["R@5"] == "0/3"
    assert data["groups"]["llm"]["HELDOUT_ID_EN"]["R@5"] == "3/3"
    assert data["groups"]["recorded"]["HELDOUT_EN_ID"]["R@5"] == "3/3"

    # K1-K5 tidak bergantung pada kelompok arah.
    assert data["k_criteria"]["K1"] == et.eval_k1(6, 6)
    assert data["k_criteria"]["K2"] == et.eval_k2(8, 8)
    assert data["k_criteria"]["K3"] == et.eval_k3(8, 8)
    assert data["k_criteria"]["K4"] == et.eval_k4(0, 0, 0)
    assert data["k_criteria"]["K5"] == et.eval_k5(
        data["durations_s"]["median"], data["durations_s"]["n"]
    )
