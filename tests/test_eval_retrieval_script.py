"""Tes scripts/eval_retrieval.py (harness evaluasi retrieval; PDF sintetis, tanpa jaringan/LLM)."""

from __future__ import annotations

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
