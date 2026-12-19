"""Tes scripts/eval_retrieval.py (harness evaluasi retrieval; PDF sintetis, tanpa jaringan/LLM)."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from pdf_factory import write_blank_pdf, write_text_pdf

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "eval_retrieval.py"
EXAMPLE = ROOT / "scripts" / "eval_retrieval.example.yaml"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("eval_retrieval", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["eval_retrieval"] = module
    spec.loader.exec_module(module)
    return module


er = _load()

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
ANCHOR_ID = "fermentasi anaerobik oleh ragi mengubah biomassa menjadi bioetanol"
ANCHOR_EN = "anaerobic fermentation by yeast converts biomass into bioethanol"
CLAIM_ID = "Konversi biomassa menjadi bioetanol meningkat pada fermentasi anaerobik dengan ragi."
CLAIM_EN = "Anaerobic fermentation by yeast increases the conversion of biomass into bioethanol."
CLAIM_ID_LONG = (
    "Konversi biomassa menjadi bioetanol meningkat pada fermentasi anaerobik yang dilakukan "
    "dengan ragi di dalam reaktor."
)
CLAIM_ID_EN_NUM = "Konversi biomassa menjadi bioetanol mencapai 12,5% pada fermentasi dengan ragi."
EN_NUM_PAGE = "The conversion of biomass to bioethanol reached 12.5% in the fermentation by yeast."


def filler(i: int) -> str:
    """Paragraf unik per halaman (ekstraktor membuang baris berulang antarhalaman)."""
    return " ".join(f"lorem{i}x{j}" for j in range(60)) + "."


def id_pages() -> list[list[str]]:
    return [[ID_FRONT, filler(0)], [BIO_ID], [filler(1)], [filler(2)]]


def en_pages() -> list[list[str]]:
    return [[EN_FRONT, filler(10)], [BIO_EN], [filler(11)], [filler(12)]]


def item(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"id": "g1", "pair": "id-id", "claim": CLAIM_ID, "pdf": "id/a.pdf"}
    base.update(kw)
    return base


def write_gold(path: Path, items: list[dict[str, Any]], **extra: Any) -> Path:
    data = {"version": 1, "items": items, **extra}
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


@pytest.fixture
def env(tmp_path: Path) -> Path:
    """Basis dengan id/a.pdf (id), en/b.pdf (en), dan other/c.pdf (tidak dirujuk gold)."""
    base = tmp_path / "base"
    write_text_pdf(base / "id" / "a.pdf", id_pages())
    write_text_pdf(base / "en" / "b.pdf", en_pages())
    write_text_pdf(base / "other" / "c.pdf", [[ID_FRONT, filler(20)], [BIO_ID]])
    return base


def run(
    tmp_path: Path, gold: Path, base: Path, *extra: str, tag: str = "ev"
) -> tuple[int, dict[str, Any] | None]:
    out = tmp_path / f"{tag}.json"
    code = er.main(
        [
            "--gold", str(gold), "--base-dir", str(base),
            "--eval-dir", str(tmp_path / tag), "--out", str(out), *extra,
        ]
    )  # fmt: skip
    return code, (json.loads(out.read_text(encoding="utf-8")) if out.exists() else None)


def by_id(data: dict[str, Any], item_id: str) -> dict[str, Any]:
    return next(i for i in data["items"] if i["id"] == item_id)


def write_bad(tmp_path: Path, mutate: Any) -> Path:
    data: dict[str, Any] = {"version": 1, "items": [item(gold_pages=[1])]}
    mutate(data)
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


# ---- 1. load_gold -----------------------------------------------------------------------------
def test_load_gold_valid_with_notes(tmp_path: Path) -> None:
    gold = er.load_gold(
        write_gold(tmp_path / "g.yaml", [item(gold_pages=[1, 2], gold_anchor=ANCHOR_ID)], notes="x")
    )
    assert gold.notes == "x" and gold.items[0].keys == []


def _dup(d: dict[str, Any]) -> None:
    d["items"].append(item(gold_pages=[1]))


@pytest.mark.parametrize(
    ("mutate", "needles"),
    [
        (_dup, ["g1", "id"]),
        (lambda d: d["items"][0].update(pair="fr-id"), ["g1", "pair"]),
        (lambda d: d["items"][0].update(claim="   "), ["g1", "claim"]),
        (lambda d: d["items"][0].pop("gold_pages"), ["g1", "gold_pages"]),
        (lambda d: d["items"][0].update(gold_pages=[0]), ["g1", "gold_pages"]),
        (lambda d: d["items"][0].update(gold_pages=[-2]), ["g1", "gold_pages"]),
        (lambda d: d["items"][0].update(gold_pages=[2, 2]), ["g1", "gold_pages"]),
        (lambda d: d["items"][0].update(gold_anchor="   "), ["g1", "gold_anchor"]),
        (lambda d: d["items"][0].update(gold_anchor="dua token"), ["g1", "gold_anchor"]),
        (lambda d: d["items"][0].update(ekstra="x"), ["g1", "ekstra"]),
        (lambda d: d.update(version=2), ["version"]),
        (lambda d: d.update(items=[]), ["items"]),
    ],
)
def test_load_gold_errors(tmp_path: Path, mutate: Any, needles: list[str]) -> None:
    with pytest.raises(er.GoldError) as info:
        er.load_gold(write_bad(tmp_path, mutate))
    for needle in needles:
        assert needle in str(info.value)


def test_load_gold_missing_pdf_only_with_base_dir(tmp_path: Path) -> None:
    path = write_gold(tmp_path / "g.yaml", [item(pdf="tidak/ada.pdf", gold_pages=[1])])
    er.load_gold(path)
    with pytest.raises(er.GoldError, match="g1.*pdf"):
        er.load_gold(path, tmp_path)


# ---- 2. contoh ---------------------------------------------------------------------------------
def test_example_yaml_is_valid() -> None:
    gold = er.load_gold(EXAMPLE)
    assert len(gold.items) == 3 and gold.notes


# ---- 3. same-language --------------------------------------------------------------------------
def test_same_language_recall_json_and_stdout(
    tmp_path: Path, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gold = write_gold(
        tmp_path / "g.yaml",
        [
            item(id="a", gold_anchor=ANCHOR_ID, gold_pages=[2]),
            item(id="b", pair="en-en", claim=CLAIM_EN, pdf="en/b.pdf", gold_anchor=ANCHOR_EN),
        ],
    )
    code, data = run(tmp_path, gold, env)
    assert code == 0 and data is not None
    for key in ("configs", "pairs", "items", "anchor_report", "gold_warnings"):
        assert key in data
    assert data["pairs"]["id-id"]["recall@5"] == 1.0
    assert data["pairs"]["en-en"]["recall@5"] == 1.0
    assert data["pairs"]["all"]["mrr"] > 0
    out = capsys.readouterr().out
    assert "id-id" in out and "en-en" in out and "1/1" in out


# ---- 4. staging --------------------------------------------------------------------------------
def test_staging_only_gold_pdfs_and_removes_stale(tmp_path: Path, env: Path) -> None:
    both = write_gold(
        tmp_path / "g.yaml",
        [
            item(id="a", gold_pages=[2]),
            item(id="b", pair="en-en", claim=CLAIM_EN, pdf="en/b.pdf", gold_pages=[2]),
        ],
    )
    assert run(tmp_path, both, env)[0] == 0
    stage = tmp_path / "ev" / "stage"
    assert sorted(p.name for p in stage.glob("*.pdf")) == ["01-a.pdf", "02-b.pdf"]
    from naskah_lint.storage.refs_index import RefsIndex

    docs = {d.path for d in RefsIndex(tmp_path / "ev" / "refs_eval.sqlite").list_docs()}
    assert docs == {"01-a.pdf", "02-b.pdf"}
    sentinel = tmp_path / "ev" / "keep.pdf"
    sentinel.write_bytes(b"x")
    only_a = write_gold(tmp_path / "g2.yaml", [item(id="a", gold_pages=[2])])
    assert run(tmp_path, only_a, env)[0] == 0
    assert sorted(p.name for p in stage.glob("*.pdf")) == ["01-a.pdf"]
    assert (
        sentinel.exists() and (env / "en" / "b.pdf").exists() and (env / "other" / "c.pdf").exists()
    )
    docs = {d.path for d in RefsIndex(tmp_path / "ev" / "refs_eval.sqlite").list_docs()}
    assert docs == {"01-a.pdf"}


# ---- 5. pemeriksaan gold -----------------------------------------------------------------------
def test_gold_checks_and_warnings(
    tmp_path: Path, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gold = write_gold(
        tmp_path / "g.yaml",
        [
            item(id="ok", gold_anchor=ANCHOR_ID, gold_pages=[2]),
            item(id="noanchor", gold_anchor="frasa ini sama sekali tidak ada", gold_pages=[2]),
            item(id="range", gold_anchor=ANCHOR_ID, gold_pages=[99]),
            item(id="incons", gold_anchor=ANCHOR_ID, gold_pages=[3]),
        ],
    )
    code, data = run(tmp_path, gold, env)
    assert code == 0 and data is not None
    na = by_id(data, "noanchor")["gold_checks"]
    assert na["anchor_found"] is False and na["doc_indexed"] is True
    assert by_id(data, "noanchor")["rank_strict"] is None
    assert by_id(data, "range")["gold_checks"]["pages_in_range"] is False
    inc = by_id(data, "incons")["gold_checks"]
    assert inc["anchor_found"] is True and inc["pages_consistent"] is False
    assert by_id(data, "ok")["gold_checks"]["pages_consistent"] is True
    allm = data["pairs"]["all"]
    assert allm["n_items"] == 4 and allm["n"] == 3 and allm["n_page"] == 4
    assert "noanchor: anchor_not_found" in data["gold_warnings"]
    assert "noanchor: anchor_not_found" in capsys.readouterr().out


# ---- 6. strict vs page -------------------------------------------------------------------------
def test_strict_vs_page(tmp_path: Path, env: Path) -> None:
    pages = [[ID_FRONT, filler(30)], [BIO_ID]] + [[filler(31 + i)] for i in range(12)]
    pages.append(["zeta eta theta iota kappa lambda mu nu"])
    write_text_pdf(env / "id" / "far.pdf", pages)
    gold = write_gold(
        tmp_path / "g.yaml",
        [item(pdf="id/far.pdf", gold_pages=[2], gold_anchor="zeta eta theta iota kappa lambda")],
    )
    code, data = run(tmp_path, gold, env)
    assert code == 0 and data is not None
    row = by_id(data, "g1")
    assert row["rank_page"] == 1 and row["rank_strict"] is None
    m = data["pairs"]["id-id"]
    assert m["recall@5"] == 0.0 and m["recall@5_page"] == 1.0


# ---- 7. lintas bahasa --------------------------------------------------------------------------
def _cross_gold(tmp_path: Path) -> Path:
    write_text_pdf(tmp_path / "base" / "en" / "num.pdf", [[EN_FRONT, filler(40)], [EN_NUM_PAGE]])
    return write_gold(
        tmp_path / "g.yaml",
        [
            item(
                id="plain", pair="id-en", claim=CLAIM_ID_LONG, pdf="en/b.pdf", gold_anchor=ANCHOR_EN
            ),
            item(id="num", pair="id-en", claim=CLAIM_ID_EN_NUM, pdf="en/num.pdf", gold_pages=[2]),
        ],
    )


def test_cross_lingual_neutral_split_and_recorded(
    tmp_path: Path, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gold = _cross_gold(tmp_path)
    code, data = run(tmp_path, gold, env)
    assert code == 0 and data is not None
    assert by_id(data, "plain")["reason"] == "cross_lingual_no_query"
    assert by_id(data, "plain")["n_neutral"] == 0 and by_id(data, "num")["n_neutral"] > 0
    assert by_id(data, "num")["rank_strict"] == 1
    assert data["pairs"]["id-en"]["empty_reasons"] == {"cross_lingual_no_query": 1}
    assert data["pairs"]["id-en/neutral"]["n"] == 1
    assert data["pairs"]["id-en/no-neutral"]["n"] == 1
    out = capsys.readouterr().out
    assert "id-en/neutral" in out and "id-en/no-neutral" in out
    assert {c["translation"] for c in data["configs"]} == {"none"}

    trans = tmp_path / "t.yaml"
    trans.write_text(
        yaml.safe_dump({"plain": "conversion biomass bioethanol fermentation anaerobic yeast"}),
        encoding="utf-8",
    )
    code, rec = run(tmp_path, gold, env, "--translations", str(trans), tag="ev2")
    assert code == 0 and rec is not None
    recorded = next(c for c in rec["configs"] if c["translation"] == "recorded")
    row = next(r for r in recorded["items"] if r["id"] == "plain")
    assert row["rank_strict"] == 1
    assert recorded["metrics"]["id-en"]["recall@5"] == 1.0
    assert {c["translation"] for c in rec["configs"]} == {"none", "recorded"}


def test_translations_unknown_id_is_error(
    tmp_path: Path, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gold = _cross_gold(tmp_path)
    trans = tmp_path / "t.yaml"
    trans.write_text(yaml.safe_dump({"zzz": "x"}), encoding="utf-8")
    assert run(tmp_path, gold, env, "--translations", str(trans))[0] == 2
    assert "zzz" in capsys.readouterr().err


# ---- 8. sweep ----------------------------------------------------------------------------------
def test_sweep_back_matter(tmp_path: Path, env: Path) -> None:
    dense = (
        "Fermentasi anaerobik bioetanol biomassa konversi ragi fermentasi anaerobik "
        "bioetanol biomassa konversi ragi bioetanol bioetanol bioetanol."
    )
    pages = [[ID_FRONT, BIO_ID]] + [[filler(50 + i)] for i in range(5)]
    pages.append(["References", dense, dense, dense, dense])
    write_text_pdf(env / "id" / "bm.pdf", pages)
    gold = write_gold(tmp_path / "g.yaml", [item(pdf="id/bm.pdf", gold_pages=[1])])
    code, data = run(tmp_path, gold, env, "--sweep")
    assert code == 0 and data is not None
    assert len(data["configs"]) == 8

    def share(penalty: float, anchor: bool) -> float:
        cfg = next(
            c for c in data["configs"] if c["penalty"] == penalty and c["use_anchor"] is anchor
        )
        return float(cfg["metrics"]["all"]["backmatter_share@5"])

    assert share(1.0, False) >= share(0.3, True)
    report = next(iter(data["anchor_report"].values()))
    assert report["anchor_ord"] is not None and report["anchor_heading"]

    trans = tmp_path / "t.yaml"
    trans.write_text(yaml.safe_dump({"g1": "x"}), encoding="utf-8")
    code, both = run(tmp_path, gold, env, "--sweep", "--translations", str(trans), tag="ev2")
    assert code == 0 and both is not None and len(both["configs"]) == 16


# ---- 9. --check, kode keluar, --validate-only --------------------------------------------------
def test_check_thresholds_and_exit_codes(
    tmp_path: Path, env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gold = write_gold(tmp_path / "g.yaml", [item(gold_pages=[2])])
    for key in er.THRESHOLDS:
        monkeypatch.setitem(er.THRESHOLDS, key, 0.0 if key.startswith("recall") else 1.0)
    code, data = run(tmp_path, gold, env, "--check")
    assert code == 0 and data is not None and data["check"]["provisional"] is True
    assert "provisional" in capsys.readouterr().out.lower()
    monkeypatch.setitem(er.THRESHOLDS, "recall5_same", 1.5)
    code, data = run(tmp_path, gold, env, "--check", tag="ev2")
    assert code == 1 and data is not None and data["check"]["passed"] is False
    assert run(tmp_path, gold, env, tag="ev3")[0] == 0  # tanpa --check tidak gagal


def test_invalid_input_exit_2(
    tmp_path: Path, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(tmp_path, tmp_path / "tidak-ada.yaml", env)[0] == 2
    assert "galat" in capsys.readouterr().err
    bad = write_gold(tmp_path / "bad.yaml", [item(pair="xx-yy", gold_pages=[1])])
    assert run(tmp_path, bad, env)[0] == 2
    assert "pair" in capsys.readouterr().err
    missing = write_gold(tmp_path / "m.yaml", [item(pdf="nope.pdf", gold_pages=[1])])
    assert run(tmp_path, missing, env)[0] == 2


def test_validate_only_creates_nothing(
    tmp_path: Path, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gold = write_gold(tmp_path / "g.yaml", [item(gold_pages=[2])])
    code, data = run(tmp_path, gold, env, "--validate-only")
    assert code == 0 and data is None
    assert not (tmp_path / "ev").exists() and not (tmp_path / "ev.json").exists()
    assert "OK" in capsys.readouterr().out


# ---- 10. PDF tanpa teks ------------------------------------------------------------------------
def test_blank_pdf_is_source_not_indexed(tmp_path: Path, env: Path) -> None:
    write_blank_pdf(env / "id" / "blank.pdf")
    gold = write_gold(
        tmp_path / "g.yaml",
        [item(id="a", gold_pages=[2]), item(id="blank", pdf="id/blank.pdf", gold_pages=[1])],
    )
    code, data = run(tmp_path, gold, env)
    assert code == 0 and data is not None
    blank = by_id(data, "blank")
    assert blank["gold_checks"]["error"] == "source_not_indexed"
    assert blank["gold_checks"]["doc_indexed"] is False
    assert data["pairs"]["all"]["n"] == 1 and data["pairs"]["all"]["n_items"] == 1
    assert "blank: source_not_indexed" in data["gold_warnings"]


# ---- 11. penjaga impor dan berkas ------------------------------------------------------------
def test_import_guard_subprocess() -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    code = (
        "import importlib.util, sys;"
        f"spec = importlib.util.spec_from_file_location('er', {str(SCRIPT)!r});"
        "m = importlib.util.module_from_spec(spec); sys.modules['er'] = m;"
        "spec.loader.exec_module(m);"
        "bad = [n for n in sys.modules if n.startswith('naskah_lint.llm') "
        "or n == 'naskah_lint.storage.semantic_cache'];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_main_only_writes_under_eval_dir(
    tmp_path: Path, env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    gold = write_gold(tmp_path / "g.yaml", [item(gold_pages=[2])])
    assert er.main(["--gold", str(gold), "--base-dir", str(env)]) == 0
    assert [p.name for p in cwd.iterdir()] == [".naskah-lint"]
    assert [p.name for p in (cwd / ".naskah-lint").iterdir()] == ["eval"]
    assert not list(tmp_path.rglob("semantic.sqlite"))
    names = {p.name for p in (cwd / ".naskah-lint" / "eval").iterdir()}
    assert "stage" in names and "refs_eval.sqlite" in names
    assert any(n.startswith("retrieval_") and n.endswith(".json") for n in names)


# ---- 12. determinisme --------------------------------------------------------------------------
def test_determinism(tmp_path: Path, env: Path) -> None:
    gold = write_gold(
        tmp_path / "g.yaml",
        [
            item(id="a", gold_anchor=ANCHOR_ID),
            item(id="b", pair="en-en", claim=CLAIM_EN, pdf="en/b.pdf", gold_pages=[2]),
        ],
    )
    _, first = run(tmp_path, gold, env, "--sweep", tag="e1")
    _, second = run(tmp_path, gold, env, "--sweep", tag="e2")
    assert first is not None and second is not None
    assert first["configs"] == second["configs"]
    assert first["anchor_report"] == second["anchor_report"]


# ---- 13. diagnostik item, privasi JSON, bahasa -------------------------------------------------
def test_item_diagnostics_and_json_privacy(tmp_path: Path, env: Path) -> None:
    pages = [
        [ID_FRONT, filler(60)],
        [f"{BIO_ID} katalis alfa evidencesentinelabc77."],
        [f"{filler(61)} katalis ragi bioetanol."],
        [f"{filler(62)} biomassa bioetanol reaktor."],
        [f"{filler(63)} fermentasi ragi bioetanol."],
        [f"{filler(64)} konversi anaerobik bioetanol."],
    ]
    write_text_pdf(env / "id" / "diag.pdf", pages)
    claim = (
        "Konversi biomassa menjadi bioetanol oleh ragi pada fermentasi anaerobik "
        "katalis alfa claimsentinelxyz99."
    )
    gold = write_gold(
        tmp_path / "g.yaml",
        [item(id="d1", claim=claim, pdf="id/diag.pdf", gold_pages=[2])],
    )
    code, data = run(tmp_path, gold, env, "--sweep")
    assert code == 0 and data is not None
    expected_top_keys = {"rank", "page_start", "page_end", "flags", "hit_strict", "hit_page"}
    for target in [by_id(data, "d1")] + [
        next(r for r in cfg["items"] if r["id"] == "d1") for cfg in data["configs"]
    ]:
        for key in ("claim_lang", "doc_lang", "n_queries", "n_warnings", "top"):
            assert key in target
        assert target["n_queries"] >= 1
        assert target["n_warnings"] == 0
        assert 1 <= len(target["top"]) <= 5
        for entry in target["top"]:
            assert set(entry) == expected_top_keys
            assert isinstance(entry["hit_strict"], bool)
            assert isinstance(entry["hit_page"], bool)
    raw_json = (tmp_path / "ev.json").read_text(encoding="utf-8")
    assert "claimsentinelxyz99" not in raw_json
    assert "evidencesentinelabc77" not in raw_json


def test_claim_and_doc_lang_detection(tmp_path: Path, env: Path) -> None:
    write_text_pdf(env / "id" / "long_id.pdf", [[f"{ID_FRONT} {ID_FRONT}", filler(70)], [BIO_ID]])
    gold = write_gold(
        tmp_path / "g.yaml",
        [
            item(id="ii", pair="id-id", claim=CLAIM_ID_LONG, pdf="id/long_id.pdf", gold_pages=[2]),
            item(id="ee", pair="en-en", claim=CLAIM_EN, pdf="en/b.pdf", gold_pages=[2]),
            item(id="ie", pair="id-en", claim=CLAIM_ID_LONG, pdf="en/b.pdf", gold_pages=[2]),
            item(id="ei", pair="en-id", claim=CLAIM_EN, pdf="id/long_id.pdf", gold_pages=[2]),
            item(
                id="short",
                pair="id-id",
                claim="Katalis ragi bioetanol anaerobik.",
                pdf="id/long_id.pdf",
                gold_pages=[2],
            ),
        ],
    )
    code, data = run(tmp_path, gold, env)
    assert code == 0 and data is not None
    assert (by_id(data, "ii")["claim_lang"], by_id(data, "ii")["doc_lang"]) == ("id", "id")
    assert (by_id(data, "ee")["claim_lang"], by_id(data, "ee")["doc_lang"]) == ("en", "en")
    assert (by_id(data, "ie")["claim_lang"], by_id(data, "ie")["doc_lang"]) == ("id", "en")
    assert (by_id(data, "ei")["claim_lang"], by_id(data, "ei")["doc_lang"]) == ("en", "id")
    short_row = by_id(data, "short")
    assert short_row["claim_lang_detected"] == "auto"
    assert short_row["claim_lang_hint"] == "id"
    assert short_row["claim_lang"] == "id"


def test_short_cross_lingual_claim_uses_pair_hint_and_recorded_translation(
    tmp_path: Path, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gold = write_gold(
        tmp_path / "g.yaml",
        [
            item(
                id="short_ie",
                pair="id-en",
                claim="Konversi biomassa menjadi bioetanol meningkat signifikan.",
                pdf="en/b.pdf",
                gold_anchor=ANCHOR_EN,
            )
        ],
    )
    code_none, data_none = run(tmp_path, gold, env, "--diagnose", tag="ev_none")
    assert code_none == 0 and data_none is not None
    none_row = by_id(data_none, "short_ie")
    expected_keys = {
        "id",
        "pair",
        "n_neutral",
        "claim_lang",
        "claim_lang_detected",
        "claim_lang_hint",
        "doc_lang",
        "n_queries",
        "n_warnings",
        "rank_strict",
        "rank_page",
        "status",
        "reason",
        "page_start",
        "page_end",
        "flags",
        "top5_n",
        "top5_flagged",
        "top",
        "gold_checks",
    }
    assert expected_keys <= set(none_row)
    assert none_row["claim_lang_detected"] == "auto"
    assert none_row["claim_lang_hint"] == "id"
    assert none_row["claim_lang"] == "id"
    assert none_row["doc_lang"] == "en"
    assert (none_row["status"], none_row["reason"]) == ("empty", "cross_lingual_no_query")
    assert none_row["n_queries"] == 0
    diag_out = capsys.readouterr().out
    assert "short_ie [id-en] id/en" in diag_out

    trans = tmp_path / "t.yaml"
    trans.write_text(
        yaml.safe_dump({"short_ie": "conversion biomass bioethanol fermentation anaerobic yeast"}),
        encoding="utf-8",
    )
    code_rec, data_rec = run(tmp_path, gold, env, "--translations", str(trans), tag="ev_rec")
    assert code_rec == 0 and data_rec is not None
    recorded = next(c for c in data_rec["configs"] if c["translation"] == "recorded")
    rec_row = next(r for r in recorded["items"] if r["id"] == "short_ie")
    assert rec_row["claim_lang_detected"] == "auto"
    assert rec_row["claim_lang_hint"] == "id"
    assert rec_row["claim_lang"] == "id"
    assert rec_row["n_queries"] > none_row["n_queries"]
    assert rec_row["rank_strict"] == 1


# ---- 14. saran anchor terdekat & privasi --------------------------------------------------------
def test_anchor_nearest_and_privacy(
    tmp_path: Path, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_text_pdf(
        env / "id" / "anchor_p2.pdf",
        [[ID_FRONT], [filler(90), filler(91), BIO_ID], [filler(92)]],
    )
    near_anchor = "fermentasi anaerobik oleh bakteri mengubah biomassa menjadi bioetanol"
    far_anchor = "kuantum gravitasi lubang hitam relativitas umum kosmologi"
    gold = write_gold(
        tmp_path / "g.yaml",
        [
            item(
                id="near",
                pdf="id/anchor_p2.pdf",
                gold_anchor=near_anchor,
                gold_pages=[2],
            ),
            item(
                id="far",
                pdf="id/anchor_p2.pdf",
                gold_anchor=far_anchor,
                gold_pages=[2],
            ),
        ],
    )
    code, data = run(tmp_path, gold, env)
    assert code == 0 and data is not None
    near_chk = by_id(data, "near")["gold_checks"]
    assert near_chk["anchor_found"] is False
    assert near_chk["anchor_nearest"]["score"] >= 80.0
    assert near_chk["anchor_nearest"]["page_start"] == 2
    assert near_chk["anchor_nearest"]["page_end"] == 2
    assert all(not e["hit_strict"] for e in by_id(data, "near")["top"])

    far_chk = by_id(data, "far")["gold_checks"]
    assert far_chk["anchor_found"] is False
    assert far_chk["anchor_nearest"]["score"] < 50.0

    assert data["gold_warnings"] == ["near: anchor_not_found", "far: anchor_not_found"]
    out = capsys.readouterr().out
    assert "near: anchor_not_found; terdekat skor" in out
    assert "hlm 2:" in out
    assert "biomassa menjadi bioetanol" in out
    raw_json = (tmp_path / "ev.json").read_text(encoding="utf-8")
    assert "biomassa menjadi bioetanol" not in raw_json

    empty_item = er.GoldItem(
        id="e0", pair="id-id", claim=CLAIM_ID, pdf="id/a.pdf", gold_anchor=ANCHOR_ID
    )
    empty_chk = er.check_gold_item(empty_item, er._DocData([], 1))
    assert empty_chk["anchor_found"] is False
    assert empty_chk["anchor_nearest"] is None


# ---- 15. --diagnose ----------------------------------------------------------------------------
def test_diagnose_output_and_default_unchanged(
    tmp_path: Path, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dense = (
        "Fermentasi anaerobik bioetanol biomassa konversi ragi diagnosaalpha99 "
        "fermentasi anaerobik bioetanol biomassa."
    )
    pages = (
        [[ID_FRONT], [filler(80), filler(81), f"{BIO_ID} diagnosaalpha99."]]
        + [[filler(82 + i)] for i in range(4)]
        + [["References", dense, dense, dense]]
        + [[filler(86 + i)] for i in range(5)]
        + [["zeta eta theta iota kappa lambda mu nu"]]
    )
    write_text_pdf(env / "id" / "diag_bm.pdf", pages)
    write_text_pdf(env / "id" / "long_id.pdf", [[f"{ID_FRONT} {ID_FRONT}", filler(88)], [BIO_ID]])
    gold = write_gold(
        tmp_path / "g.yaml",
        [
            item(id="hit_ok", claim=CLAIM_ID_LONG, pdf="id/long_id.pdf", gold_pages=[2]),
            item(
                id="cross_miss",
                pair="id-en",
                claim=(
                    "Penelitian yang dilakukan ini adalah tentang efek dari "
                    "katalis tersebut diagnosabeta88."
                ),
                pdf="en/b.pdf",
                gold_pages=[2],
            ),
            item(
                id="bm_miss",
                pair="id-id",
                claim="Konversi biomassa menjadi bioetanol diagnosaalpha99 pada fermentasi ragi.",
                pdf="id/diag_bm.pdf",
                gold_anchor="zeta eta theta iota kappa lambda",
            ),
        ],
    )
    shared_out = tmp_path / "same.json"
    code1 = er.main(
        [
            "--gold", str(gold), "--base-dir", str(env),
            "--eval-dir", str(tmp_path / "ev1"), "--out", str(shared_out),
        ]
    )  # fmt: skip
    out_plain = capsys.readouterr().out
    code2 = er.main(
        [
            "--gold", str(gold), "--base-dir", str(env),
            "--eval-dir", str(tmp_path / "ev2"), "--out", str(shared_out), "--diagnose",
        ]
    )  # fmt: skip
    out_diag = capsys.readouterr().out
    assert code1 == 0 and code2 == 0
    assert "== Diagnostik" not in out_plain
    assert out_diag.startswith(out_plain)
    diag_tail = out_diag[len(out_plain) :]
    assert "== Diagnostik" in diag_tail
    assert "cross_miss [id-en]" in diag_tail
    assert "bm_miss [id-id]" in diag_tail
    assert "hit_ok" not in diag_tail
    assert "empty/cross_lingual_no_query" in diag_tail
    assert re.search(r"\b\d+(?:-\d+)?:-", diag_tail)
    assert re.search(r"\b\d+(?:-\d+)?:BM\b", diag_tail)
    assert "diagnosaalpha99" not in diag_tail
    assert "diagnosabeta88" not in diag_tail


# ---- 16. --emit-translation-template & load_translations ---------------------------------------
def test_emit_translation_template(
    tmp_path: Path, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gold = write_gold(
        tmp_path / "g.yaml",
        [
            item(id="ii", pair="id-id", claim=CLAIM_ID, pdf="id/a.pdf", gold_pages=[2]),
            item(id="ee", pair="en-en", claim=CLAIM_EN, pdf="en/b.pdf", gold_pages=[2]),
            item(id="ie", pair="id-en", claim=CLAIM_ID_LONG, pdf="en/b.pdf", gold_pages=[2]),
            item(id="ei", pair="en-id", claim=CLAIM_EN, pdf="id/a.pdf", gold_pages=[2]),
        ],
    )
    tpl = tmp_path / "nested" / "tpl.yaml"
    eval_dir = tmp_path / "ev_tpl"
    out_json = tmp_path / "ev_tpl.json"
    code = er.main(
        [
            "--gold", str(gold), "--eval-dir", str(eval_dir), "--out", str(out_json),
            "--emit-translation-template", str(tpl),
        ]
    )  # fmt: skip
    assert code == 0
    assert tpl.is_file()
    assert not eval_dir.exists() and not out_json.exists()
    raw_text = tpl.read_text(encoding="utf-8")
    parsed = yaml.safe_load(raw_text)
    assert parsed["version"] == 1
    assert list(parsed["translations"]) == ["ie", "ei"]
    assert parsed["translations"] == {"ie": "", "ei": ""}
    assert CLAIM_ID_LONG in raw_text and CLAIM_EN in raw_text

    tpl.write_text("sentinel: keep\n", encoding="utf-8")
    capsys.readouterr()
    code_refuse = er.main(["--gold", str(gold), "--emit-translation-template", str(tpl)])
    assert code_refuse == 2
    assert "sudah ada" in capsys.readouterr().err
    assert tpl.read_text(encoding="utf-8") == "sentinel: keep\n"

    code_force = er.main(
        ["--gold", str(gold), "--emit-translation-template", str(tpl), "--force-template"]
    )
    assert code_force == 0
    assert yaml.safe_load(tpl.read_text(encoding="utf-8"))["translations"] == {"ie": "", "ei": ""}


def test_load_translations_template_and_legacy(
    tmp_path: Path, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gold_path = _cross_gold(tmp_path)
    gold = er.load_gold(gold_path, env)

    tpl = tmp_path / "tpl.yaml"
    tpl.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "translations": {
                    "plain": "conversion biomass bioethanol fermentation anaerobic yeast",
                    "num": "   ",
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    loaded = er.load_translations(tpl, gold)
    assert loaded == {"plain": "conversion biomass bioethanol fermentation anaerobic yeast"}
    assert "1 terjemahan kosong dilewati" in capsys.readouterr().out

    legacy = tmp_path / "legacy.yaml"
    legacy.write_text(
        yaml.safe_dump({"plain": "conversion biomass bioethanol fermentation anaerobic yeast"}),
        encoding="utf-8",
    )
    assert er.load_translations(legacy, gold) == loaded
    assert capsys.readouterr().out == ""

    bad_tpl = tmp_path / "bad_tpl.yaml"
    bad_tpl.write_text(
        yaml.safe_dump({"version": 1, "translations": {"unknown_id": ""}}), encoding="utf-8"
    )
    with pytest.raises(er.GoldError, match="unknown_id"):
        er.load_translations(bad_tpl, gold)

    bad_legacy = tmp_path / "bad_legacy.yaml"
    bad_legacy.write_text(yaml.safe_dump({"unknown_id": "x"}), encoding="utf-8")
    with pytest.raises(er.GoldError, match="unknown_id"):
        er.load_translations(bad_legacy, gold)

    code1, res_tpl = run(tmp_path, gold_path, env, "--translations", str(tpl), tag="ev_tpl")
    code2, res_leg = run(tmp_path, gold_path, env, "--translations", str(legacy), tag="ev_leg")
    assert code1 == 0 and code2 == 0 and res_tpl is not None and res_leg is not None
    rec_tpl = next(c for c in res_tpl["configs"] if c["translation"] == "recorded")
    rec_leg = next(c for c in res_leg["configs"] if c["translation"] == "recorded")
    assert rec_tpl["metrics"] == rec_leg["metrics"]
    assert rec_tpl["items"] == rec_leg["items"]


# ---- 17. deteksi bahasa dari isi tubuh & anchor_report.doc_lang --------------------------------
def test_eval_bilingual_front_detects_body_lang_and_anchor_report_doc_lang(
    tmp_path: Path, env: Path
) -> None:
    id_abstract = (
        "Kajian ini dilakukan untuk mengamati variasi suhu yang terjadi pada bahan uji dan hasil "
        "yang dicatat oleh tim peneliti di laboratorium serta dampak yang dapat muncul dalam "
        "proses tersebut karena faktor lingkungan yang telah diukur pada setiap tahap pengujian "
        "bagi pengembangan metode baru yang lebih baik untuk aplikasi industri dengan pengawasan."
    )
    en_abs2 = (
        "This paper investigates how the catalyst behaves when the system operates under "
        "different thermal regimes that were recorded during the trials by the researchers who "
        "have analyzed the data from the laboratory."
    )
    id_abs2 = (
        "Makalah ini meneliti bagaimana katalis bekerja ketika sistem beroperasi pada kondisi "
        "suhu berbeda yang telah dicatat selama pengujian oleh para peneliti yang menganalisis "
        "data dari laboratorium."
    )
    id_body_pages = (
        "Pendahuluan penelitian ini menguraikan latar belakang masalah energi terbarukan yang "
        "semakin mendesak untuk dikaji oleh para akademisi di Indonesia dan seluruh dunia.",
        "Tinjauan pustaka memaparkan berbagai teori dasar serta temuan sebelumnya dari sejumlah "
        "jurnal ilmiah yang relevan dengan topik pengembangan bahan bakar hayati modern.",
        "Metodologi percobaan dirancang secara bertahap agar setiap variabel dapat diamati dengan "
        "cermat oleh tim peneliti di dalam laboratorium kimia terpadu.",
        "Pengukuran suhu dan tekanan dilakukan berkala selama reaksi berlangsung untuk memastikan "
        "bahwa kondisi operasi tetap berada pada rentang yang telah ditetapkan.",
        "Analisis data menunjukkan adanya peningkatan efisiensi yang cukup berarti apabila proses "
        "berjalan tanpa gangguan oksigen dari lingkungan luar reaktor.",
        "Pembahasan hasil membandingkan capaian percobaan dengan kajian terdahulu yang pernah "
        "diterbitkan oleh kelompok peneliti lain di kawasan Asia Tenggara.",
        "Evaluasi kelayakan teknis memberikan gambaran mengenai peluang penerapan metode ini pada "
        "skala industri menengah yang membutuhkan pasokan energi stabil.",
        "Kesimpulan merangkum temuan utama serta saran bagi penelitian lanjutan yang akan menguji "
        "kestabilan katalis dalam jangka waktu lebih panjang.",
    )
    en_body_pages = (
        "The introduction outlines the background of renewable energy challenges that are "
        "increasingly urgent for researchers in universities and industry across the world.",
        "The literature review summarizes foundational theories and previous findings from "
        "peer reviewed journals that are relevant to modern biofuel development.",
        "Experimental procedures were designed in stages so that every variable could be "
        "monitored closely by the research team inside the chemistry laboratory.",
        "Temperature and pressure measurements were recorded periodically during the reaction "
        "to verify that operating conditions remained within the target interval.",
        "Data analysis demonstrates a substantial efficiency gain whenever the process runs "
        "without oxygen interference from the surrounding environment.",
        "The discussion compares experimental outcomes with earlier investigations that were "
        "published by other groups working in related chemical engineering fields.",
        "Technical feasibility evaluation provides insight into scaling this method for "
        "industrial plants that require a steady fuel supply throughout the year.",
        "The conclusion summarizes main findings and recommendations for future work that "
        "will test catalyst stability over longer operating cycles.",
    )
    biling_id = [
        [f"Abstrak satu. {EN_FRONT}", f"Ringkasan satu. {id_abstract}"],
        [f"Abstrak dua. {en_abs2}", f"Ringkasan dua. {id_abs2}"],
        *[
            [f"{prose} {filler(102 + i)}"] + ([BIO_ID] if i == 5 else [])
            for i, prose in enumerate(id_body_pages)
        ],
        ["Daftar Pustaka", f"Smith, J. (2020). {EN_FRONT}", f"Brown, K. (2021). {en_abs2}"],
    ]
    biling_en = [
        [f"Abstract one. {EN_FRONT}", f"Summary one. {id_abstract}"],
        [f"Abstract two. {en_abs2}", f"Summary two. {id_abs2}"],
        *[
            [f"{prose} {filler(112 + i)}"] + ([BIO_EN] if i == 5 else [])
            for i, prose in enumerate(en_body_pages)
        ],
        ["References", f"Sari, R. (2020). {ID_FRONT}", f"Putra, A. (2021). {id_abs2}"],
    ]
    write_text_pdf(env / "id" / "biling_id.pdf", biling_id)
    write_text_pdf(env / "en" / "biling_en.pdf", biling_en)

    gold = write_gold(
        tmp_path / "g.yaml",
        [
            item(
                id="bi_id",
                pair="en-id",
                claim=CLAIM_EN,
                pdf="id/biling_id.pdf",
                gold_pages=[8],
            ),
            item(
                id="bi_en",
                pair="id-en",
                claim=CLAIM_ID_LONG,
                pdf="en/biling_en.pdf",
                gold_pages=[8],
            ),
        ],
    )
    code, data = run(tmp_path, gold, env)
    assert code == 0 and data is not None
    assert by_id(data, "bi_id")["doc_lang"] == "id"
    assert by_id(data, "bi_en")["doc_lang"] == "en"

    report = data["anchor_report"]
    expected_keys = {
        "n_chunks",
        "anchor_ord",
        "anchor_fraction",
        "anchor_heading",
        "flagged_chunks",
        "reference_like_chunks",
        "doc_lang",
    }
    assert len(report) == 2
    for entry in report.values():
        assert set(entry) == expected_keys
    by_name = {name.split("-", 1)[1]: entry for name, entry in report.items()}
    assert by_name["biling_id.pdf"]["doc_lang"] == "id"
    assert by_name["biling_en.pdf"]["doc_lang"] == "en"


# ---- 18. hook translator & label generik (E2) --------------------------------------------------
def test_e2_run_config_translator_hook_and_active_attribute(tmp_path: Path, env: Path) -> None:
    from naskah_lint.storage.refs_index import RefsIndex
    from naskah_lint.storage.refs_indexer import RefsIndexer

    gold_path = write_gold(
        tmp_path / "g.yaml",
        [
            item(
                id="plain",
                pair="id-en",
                claim=CLAIM_ID_LONG,
                pdf="en/b.pdf",
                gold_anchor=ANCHOR_EN,
            ),
            item(id="same", pair="id-id", claim=CLAIM_ID, pdf="id/a.pdf", gold_anchor=ANCHOR_ID),
        ],
    )
    gold = er.load_gold(gold_path, env)
    eval_dir = tmp_path / "ev_hook"
    names = er.stage_pdfs(gold, env, eval_dir)
    index = RefsIndex(eval_dir / "refs_eval.sqlite")
    RefsIndexer(index).sync(eval_dir / "stage")
    doc_ids: dict[str, int | None] = {}
    checks: dict[str, dict[str, Any]] = {}
    for it in gold.items:
        doc = index.get_doc_by_path(names[it.id])
        doc_id = doc.doc_id if doc is not None and doc.status == "ok" else None
        doc_ids[it.id] = doc_id
        doc_data = (
            er._DocData(index.chunks_for_doc(doc_id), doc.page_count)
            if doc_id is not None and doc is not None
            else None
        )
        checks[it.id] = er.check_gold_item(it, doc_data)
    anchors: dict[int, int | None] = {
        doc_id: None for doc_id in doc_ids.values() if doc_id is not None
    }

    class PlainTranslator:
        """Penerjemah generik tanpa atribut ``active``."""

        def __init__(self) -> None:
            self.calls: list[str] = []

        def translate(self, text: str, target_lang: str) -> str | None:
            self.calls.append(target_lang)
            return "anaerobic fermentation yeast biomass bioethanol"

    plain_tr = PlainTranslator()
    cfg_plain = er.run_config(
        index,
        gold,
        doc_ids,
        checks,
        anchors,
        penalty=er.DEFAULT_PENALTY,
        use_anchor=True,
        translations=None,
        translator=plain_tr,
        label="custom",
    )
    assert cfg_plain["translation"] == "custom"
    assert plain_tr.calls == ["en"]
    plain_row = next(r for r in cfg_plain["items"] if r["id"] == "plain")
    assert plain_row["rank_strict"] == 1

    class ActiveTranslator:
        """Penerjemah generik dengan atribut ``active``."""

        def __init__(self) -> None:
            self.active: str | None = None
            self.seen_active: list[str | None] = []

        def translate(self, text: str, target_lang: str) -> str | None:
            self.seen_active.append(self.active)
            return "anaerobic fermentation yeast biomass bioethanol"

    active_tr = ActiveTranslator()
    cfg_active = er.run_config(
        index,
        gold,
        doc_ids,
        checks,
        anchors,
        penalty=er.DEFAULT_PENALTY,
        use_anchor=True,
        translations=None,
        translator=active_tr,
        label="active_custom",
    )
    assert cfg_active["translation"] == "active_custom"
    assert active_tr.seen_active == ["plain"]
    assert active_tr.active is None

    # Validasi pasangan translator/label.
    with pytest.raises(ValueError, match="bersamaan"):
        er.run_config(
            index,
            gold,
            doc_ids,
            checks,
            anchors,
            penalty=er.DEFAULT_PENALTY,
            use_anchor=True,
            translations=None,
            translator=plain_tr,
        )
    with pytest.raises(ValueError, match="bersamaan"):
        er.run_config(
            index,
            gold,
            doc_ids,
            checks,
            anchors,
            penalty=er.DEFAULT_PENALTY,
            use_anchor=True,
            translations=None,
            label="custom",
        )
    with pytest.raises(ValueError, match="kosong"):
        er.run_config(
            index,
            gold,
            doc_ids,
            checks,
            anchors,
            penalty=er.DEFAULT_PENALTY,
            use_anchor=True,
            translations=None,
            translator=plain_tr,
            label="   ",
        )

    # Tanpa translator/label, hasil identik dengan perilaku sebelumnya.
    cfg_none = er.run_config(
        index,
        gold,
        doc_ids,
        checks,
        anchors,
        penalty=er.DEFAULT_PENALTY,
        use_anchor=True,
        translations=None,
    )
    assert cfg_none["translation"] == "none"
    assert next(r for r in cfg_none["items"] if r["id"] == "plain")["reason"] == (
        "cross_lingual_no_query"
    )
