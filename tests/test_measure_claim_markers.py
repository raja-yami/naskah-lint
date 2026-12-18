"""Tes skrip pengembang scripts/measure_claim_markers.py (M1-M8; paket 9)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from naskah_lint.models.schemas import Citation
from pdf_factory import write_text_pdf

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "measure_claim_markers.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("measure_claim_markers", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["measure_claim_markers"] = module
    spec.loader.exec_module(module)
    return module


mm = _load()

EN_TITLE = "Effect of temperature on the reaction rate in the catalytic conversion process"
ID_TITLE = "Pengaruh suhu terhadap laju reaksi yang terjadi pada proses konversi katalitik"
SHORT_TITLE = "Katalis termal"

EN_PDF_BODY = (
    "This study examines the effect of temperature on the reaction rate of the catalyst "
    "and the results that were obtained from the experiments in the laboratory for the "
    "researchers who have used this method and are interested in the topic of this work."
)
ID_PDF_BODY = (
    "Penelitian ini membahas pengaruh suhu terhadap laju reaksi yang terjadi pada katalis "
    "dan hasil yang diperoleh dari percobaan di laboratorium untuk para peneliti serta "
    "mahasiswa yang akan melakukan kajian dengan metode yang sama dalam bidang ini."
)

SAMPLE_MD = f"""# Pendahuluan

Kajian terdahulu menunjukkan bahwa konversi biomassa yang dilakukan dengan ragi dan suhu terkendali meningkat pesat tanpa hambatan dalam reaktor (Andi, 2020).

Pengujian lain membuktikan bahwa konversi biomassa yang dilakukan dengan ragi mencapai 12,5% pada reaktor tertutup dalam kondisi anaerobik (Andi, 2020).

Analisis lebih lanjut menemukan bahwa efisiensi reaksi kimia yang dihasilkan pada suhu tinggi meningkat tajam karena katalis bekerja optimal (Budi, 2021).

Laporan teknis menjelaskan bahwa proses fermentasi anaerobik yang dijalankan pada tekanan normal menghasilkan keluaran stabil tanpa gangguan berarti (Citra, 2022).

Sumber tambahan menyebutkan bahwa kestabilan katalis padat dalam percobaan jangka panjang tidak mengalami penurunan berarti selama pengujian (Hilang, 2023).

# Daftar Pustaka

Andi, P. (2020). {EN_TITLE}. Journal of Testing, 4(1), 1-10.

Budi, S. (2021). {ID_TITLE}. Jurnal Kimia, 5(2), 11-20.

Citra, L. (2022). {SHORT_TITLE}. Prosiding Nasional, 1, 5-9.
"""


def _write_md(tmp_path: Path, name: str = "naskah.md", content: str = SAMPLE_MD) -> Path:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


# ---- M1: entry_language & monotonisitas ---------------------------------------------------------
def test_m1_entry_language_and_monotonicity() -> None:
    en_entry = Citation(
        raw_text=f"Andi, P. (2020). {EN_TITLE}. Journal of Testing, 4(1), 1-10.",
        citation_key="andi2020",
        title=EN_TITLE,
        is_bibliography_entry=True,
    )
    id_entry = Citation(
        raw_text=f"Budi, S. (2021). {ID_TITLE}. Jurnal Kimia, 5(2), 11-20.",
        citation_key="budi2021",
        title=ID_TITLE,
        is_bibliography_entry=True,
    )
    short_entry = Citation(
        raw_text=f"Citra, L. (2022). {SHORT_TITLE}. Prosiding Nasional, 1, 5-9.",
        citation_key="citra2022",
        title=SHORT_TITLE,
        is_bibliography_entry=True,
    )
    assert mm.entry_language(en_entry, 2) == "en"
    assert mm.entry_language(id_entry, 2) == "id"
    assert mm.entry_language(short_entry, 3) == "auto"

    for entry in (en_entry, id_entry, short_entry):
        r1 = mm.entry_language(entry, 1)
        r2 = mm.entry_language(entry, 2)
        r3 = mm.entry_language(entry, 3)
        if r3 != "auto":
            assert r2 == r3
        if r2 != "auto":
            assert r1 == r2


# ---- M2 & M3: klasifikasi pasangan & source_unavailable -----------------------------------------
def test_m2_m3_pair_classification_and_source_unavailable(tmp_path: Path) -> None:
    md = _write_md(tmp_path)
    out = tmp_path / "out.json"
    eval_dir = tmp_path / "eval"
    code = mm.main(["--manuscript", str(md), "--eval-dir", str(eval_dir), "--out", str(out)])
    assert code == 0

    data = json.loads(out.read_text(encoding="utf-8"))
    rec = data["manuscripts"][0]
    assert rec["error"] is None
    assert rec["triage_counters"]["source_unavailable"] == 1

    m = rec["groups"]["all"]["2"]
    assert m["n_claims"] == 4
    assert m["n_pairs"] == 4
    assert m["same"] == 1
    assert m["cross"] == 2
    assert m["cross_with_neutral"] == 1
    assert m["cross_no_neutral"] == 1
    assert m["unknown"] == 1
    assert m["unknown_no_neutral"] == 1
    assert m["claims_needs_translator"] == 1
    assert m["claims_maybe"] == 1
    assert m["lower"] == pytest.approx(1 / 4)
    assert m["upper"] == pytest.approx(2 / 4)
    assert m["lower"] <= m["upper"]
    assert m["lower_count"] == "1/4"
    assert m["upper_count"] == "2/4"
    assert m["pair_breakdown"]["id>en"] == 2
    assert m["pair_breakdown"]["id>id"] == 1
    assert m["pair_breakdown"]["*>auto"] == 1
    assert len(m["locations_needs_translator"]) == 1


# ---- M4: kuota & determinisme -------------------------------------------------------------------
def test_m4_max_claims_quota_and_determinism(tmp_path: Path) -> None:
    md = _write_md(tmp_path)
    eval_dir = tmp_path / "eval"
    out1 = tmp_path / "run1.json"
    out2 = tmp_path / "run2.json"

    assert (
        mm.main(
            [
                "--manuscript",
                str(md),
                "--max-claims",
                "2",
                "--eval-dir",
                str(eval_dir),
                "--out",
                str(out1),
            ]
        )
        == 0
    )
    assert (
        mm.main(
            [
                "--manuscript",
                str(md),
                "--max-claims",
                "2",
                "--eval-dir",
                str(eval_dir),
                "--out",
                str(out2),
            ]
        )
        == 0
    )

    p1 = json.loads(out1.read_text(encoding="utf-8"))
    p2 = json.loads(out2.read_text(encoding="utf-8"))
    p1.pop("generated_utc")
    p2.pop("generated_utc")
    assert p1 == p2
    assert p1["manuscripts"][0]["groups"]["selected"]["2"]["n_claims"] == 2
    assert p1["manuscripts"][0]["groups"]["all"]["2"]["n_claims"] == 4


# ---- M5: privasi --------------------------------------------------------------------------------
def test_m5_privacy_no_text_or_keys_in_json_or_terminal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secret_claim = "KLAIMUNIKXYZ"
    secret_title = "JUDULUNIKXYZ"
    secret_author = "Penulisunikxyz"
    secret_key = "penulisunikxyz"
    md_text = f"""# Pendahuluan

Kajian {secret_claim} menunjukkan bahwa konversi biomassa yang dilakukan dengan ragi meningkat tajam pada reaktor tertutup tanpa gangguan ({secret_author}, 2021).

# Daftar Pustaka

{secret_author}, D. (2021). {secret_title} {EN_TITLE}. Journal of Testing, 2(1), 1-9.
"""
    md_name = "rahasia_naskah_uji.md"
    md = _write_md(tmp_path, md_name, md_text)
    out = tmp_path / "priv.json"
    code = mm.main(
        ["--manuscript", str(md), "--eval-dir", str(tmp_path / "eval"), "--out", str(out)]
    )
    assert code == 0

    raw_json = out.read_text(encoding="utf-8")
    captured = capsys.readouterr()
    terminal = captured.out + captured.err

    for token in (secret_claim, secret_title, secret_author, secret_key):
        assert token.lower() not in raw_json.lower()
        assert token.lower() not in terminal.lower()
    assert md_name not in terminal


# ---- M6: kode keluar ----------------------------------------------------------------------------
def test_m6_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    eval_dir = tmp_path / "eval"
    out = tmp_path / "never.json"

    # Berkas tidak ada
    assert (
        mm.main(
            [
                "--manuscript",
                str(tmp_path / "hilang.md"),
                "--eval-dir",
                str(eval_dir),
                "--out",
                str(out),
            ]
        )
        == 2
    )
    assert capsys.readouterr().err.strip() != ""
    assert not out.exists()

    # Format tidak didukung (.txt dan .tex)
    for ext in (".txt", ".tex"):
        bad = tmp_path / f"doc{ext}"
        bad.write_text("isi", encoding="utf-8")
        assert (
            mm.main(["--manuscript", str(bad), "--eval-dir", str(eval_dir), "--out", str(out)]) == 2
        )
        assert capsys.readouterr().err.strip() != ""
        assert not out.exists()

    # primary-min-words di luar entry-min-words
    md = _write_md(tmp_path)
    assert (
        mm.main(
            [
                "--manuscript",
                str(md),
                "--entry-min-words",
                "1,2,3",
                "--primary-min-words",
                "5",
                "--eval-dir",
                str(eval_dir),
                "--out",
                str(out),
            ]
        )
        == 2
    )
    assert capsys.readouterr().err.strip() != ""
    assert not out.exists()

    # Satu naskah rusak + satu valid -> kode 0, error tercatat pada yang rusak
    broken_docx = tmp_path / "rusak.docx"
    broken_docx.write_bytes(b"bukan zip docx yang valid")
    out_ok = tmp_path / "partial.json"
    code = mm.main(
        [
            "--manuscript",
            str(broken_docx),
            "--manuscript",
            str(md),
            "--eval-dir",
            str(eval_dir),
            "--out",
            str(out_ok),
        ]
    )
    assert code == 0
    payload = json.loads(out_ok.read_text(encoding="utf-8"))
    assert payload["manuscripts"][0]["error"] is not None
    assert payload["manuscripts"][1]["error"] is None


# ---- M7: validasi PDF opsional ------------------------------------------------------------------
def test_m7_pdf_validation_conflict_and_refs_pdf_staging(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    md = _write_md(tmp_path)
    eval_base = tmp_path / "eval_base"
    out_base = tmp_path / "base.json"
    assert (
        mm.main(["--manuscript", str(md), "--eval-dir", str(eval_base), "--out", str(out_base)])
        == 0
    )
    base_data = json.loads(out_base.read_text(encoding="utf-8"))

    # Dua folder dengan PDF berbeda namun sama-sama cocok kunci andi2020 -> conflict >= 1
    dir1 = tmp_path / "refs1"
    dir2 = tmp_path / "refs2"
    write_text_pdf(
        dir1 / "andi-2020.pdf",
        [[EN_TITLE, EN_PDF_BODY, EN_PDF_BODY], [EN_PDF_BODY, EN_PDF_BODY]],
    )
    write_text_pdf(
        dir2 / "andi-2020.pdf",
        [[EN_TITLE, ID_PDF_BODY, ID_PDF_BODY], [ID_PDF_BODY, ID_PDF_BODY]],
    )
    # Dua PDF tunggal dengan basename sama -> measure_stage menyalin nama asli + akhiran -2
    single_a = tmp_path / "sub_a" / "extra.pdf"
    single_b = tmp_path / "sub_b" / "extra.pdf"
    write_text_pdf(
        single_a,
        [[ID_TITLE, ID_PDF_BODY, ID_PDF_BODY], [ID_PDF_BODY, ID_PDF_BODY]],
    )
    write_text_pdf(single_b, [[EN_TITLE, "Another extra pdf document text."]])

    eval_val = tmp_path / "eval_val"
    out_val = tmp_path / "val.json"
    capsys.readouterr()
    code = mm.main(
        [
            "--manuscript",
            str(md),
            "--refs-dir",
            str(dir1),
            "--refs-dir",
            str(dir2),
            "--refs-pdf",
            str(single_a),
            "--refs-pdf",
            str(single_b),
            "--eval-dir",
            str(eval_val),
            "--out",
            str(out_val),
        ]
    )
    assert code == 0
    val_data = json.loads(out_val.read_text(encoding="utf-8"))
    captured = capsys.readouterr().out
    assert "andi-2020.pdf" not in captured
    assert "extra.pdf" not in captured

    # Validasi tidak mengubah lower/upper
    assert val_data["aggregate"] == base_data["aggregate"]

    val = val_data["validation"]
    assert val is not None
    agg = val["aggregate"]
    assert agg["entri_dikutip"] == 3
    assert agg["terpetakan_ke_pdf"] == 2
    assert agg["coverage_count"] == "2/3"
    assert agg["agree"] == 2
    assert agg["disagree"] == 0
    assert agg["conflict"] == 1
    assert agg["matrix"]["en"]["en"] == 1
    assert agg["matrix"]["id"]["id"] == 1

    stage_files = sorted(p.name for p in (eval_val / "measure_stage").glob("*.pdf"))
    assert stage_files == ["extra-2.pdf", "extra.pdf"]


# ---- M8: penjaga impor & isolasi tulis (subprocess) ---------------------------------------------
def test_m8_import_guard_and_write_isolation(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    code = (
        "import importlib.util, sys;"
        f"spec = importlib.util.spec_from_file_location('measure_claim_markers', {str(SCRIPT)!r});"
        "mod = importlib.util.module_from_spec(spec);"
        "sys.modules['measure_claim_markers'] = mod;"
        "spec.loader.exec_module(mod);"
        "bad = [m for m in sys.modules if m.startswith('naskah_lint.llm') "
        "or m == 'naskah_lint.storage.semantic_cache'];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr

    md = _write_md(tmp_path)
    eval_dir = tmp_path / "eval"
    out = tmp_path / "out.json"
    cwd = tmp_path / "empty_cwd"
    cwd.mkdir()
    prev = Path.cwd()
    os.chdir(cwd)
    try:
        assert (
            mm.main(["--manuscript", str(md), "--eval-dir", str(eval_dir), "--out", str(out)]) == 0
        )
    finally:
        os.chdir(prev)
    assert list(cwd.rglob("*")) == []
    assert out.is_file()
