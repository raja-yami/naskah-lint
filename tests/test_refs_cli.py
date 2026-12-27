"""Langkah 5: perintah ``index-refs`` / ``refs-status`` dan status ``--refs-dir`` tetap jujur."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from typer.testing import CliRunner

from naskah_lint.cli import app
from naskah_lint.pipeline import run_check, run_index_refs, run_refs_status
from pdf_factory import write_blank_pdf, write_text_pdf

runner = CliRunner()

MANUSCRIPT = (
    "# Pendahuluan\n\n"
    "Laju reaksi dipengaruhi suhu (Sari, 2020) dan katalis (Wijaya, 2018).\n\n"
    "## Daftar Pustaka\n\n"
    "Sari, D. (2020). Uji laju reaksi. Jurnal Kimia, 5(2), 10-20.\n\n"
    "Wijaya, B. (2018). Dasar kinetika kimia. Penerbit Contoh.\n"
)


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _make_refs(tmp_path: Path) -> Path:
    refs = tmp_path / "refs"
    write_text_pdf(
        refs / "sari-2020.pdf",
        [["Uji laju reaksi pada suhu tinggi.", "Persamaan Arrhenius menghubungkan suhu dan laju."]],
    )
    write_blank_pdf(refs / "pindai.pdf")
    return refs


def test_index_refs_builds_the_index_incrementally_and_reports_info(tmp_path: Path) -> None:
    refs = _make_refs(tmp_path)
    db = tmp_path / ".naskah-lint" / "refs.sqlite"
    args = ["index-refs", "--refs-dir", str(refs), "--index-db", str(db)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    out = _flat(result.output)
    assert "2 PDF dipindai, 2 baru" in out
    assert "INFO: 1 PDF tanpa lapisan teks" in out and "OCR belum didukung" in out
    assert "tidak ada data dikirim keluar" in out
    assert "dipakai oleh 'check --refs-dir'" in out and "belum oleh 'verify-refs'" in out
    assert db.is_file()

    again = _flat(runner.invoke(app, args).output)
    assert "0 baru, 0 diperbarui" in again and "2 tidak berubah" in again
    forced = _flat(runner.invoke(app, [*args, "--force"]).output)
    assert "2 diperbarui" in forced


def test_index_refs_fails_cleanly_when_folder_is_missing(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        [
            "index-refs",
            "--refs-dir",
            str(tmp_path / "tidak_ada"),
            "--index-db",
            str(tmp_path / "i"),
        ],
    )
    assert result.exit_code == 1
    assert "Folder referensi tidak ditemukan" in _flat(result.output)
    assert not (tmp_path / "i").exists(), "tidak boleh membuat indeks kosong"


def test_refs_status_requires_an_existing_index_and_never_creates_one(tmp_path: Path) -> None:
    db = tmp_path / "refs.sqlite"
    result = runner.invoke(app, ["refs-status", "--refs-dir", str(tmp_path), "--index-db", str(db)])
    assert result.exit_code == 1 and "index-refs" in _flat(result.output)
    assert not db.exists()


def test_refs_status_lists_documents_diff_and_maps_the_bibliography(tmp_path: Path) -> None:
    refs = _make_refs(tmp_path)
    db = tmp_path / "refs.sqlite"
    runner.invoke(app, ["index-refs", "--refs-dir", str(refs), "--index-db", str(db)])
    doc = tmp_path / "naskah.md"
    doc.write_text(MANUSCRIPT, encoding="utf-8")
    write_text_pdf(refs / "baru.pdf", [["Berkas baru setelah indeks dibuat."]])

    result = runner.invoke(
        app,
        [
            "refs-status",
            "--refs-dir",
            str(refs),
            "--index-db",
            str(db),
            "--manuscript",
            str(doc),
        ],  # fmt: skip
    )
    assert result.exit_code == 0, result.output
    out = _flat(result.output)
    assert "2 dokumen" in out and "ok=1" in out and "no_text=1" in out
    assert "Perlu 'index-refs': 1 baru" in out
    assert "sari-2020.pdf" in out and "tanpa teks (pindai; OCR belum didukung)" in out
    assert "Pemetaan daftar pustaka" in out and "nama berkas" in out
    assert "1 dari 2 entri terpetakan" in out


def test_run_refs_status_returns_mapping_rows_and_skips_the_disk_diff_when_folder_missing(
    tmp_path: Path,
) -> None:
    refs = _make_refs(tmp_path)
    db = tmp_path / "refs.sqlite"
    run_index_refs(refs, db)
    doc = tmp_path / "n.md"
    doc.write_text(MANUSCRIPT, encoding="utf-8")
    status = run_refs_status(refs, db, manuscript=doc)
    assert status.diff is not None and status.diff.up_to_date
    rows = {r.key: r.resolution for r in status.mapping or []}
    assert rows["sari2020"].path == "sari-2020.pdf" and rows["sari2020"].method == "filename"
    assert rows["wijaya2018"].status == "unmatched"

    gone = run_refs_status(tmp_path / "hilang", db)
    assert gone.diff is None and any("tidak ditemukan" in w for w in gone.warnings)


def test_bad_index_yaml_is_surfaced_as_a_warning_in_status(tmp_path: Path) -> None:
    refs = _make_refs(tmp_path)
    (refs / "index.yaml").write_text("map: 5\n", encoding="utf-8")
    db = tmp_path / "refs.sqlite"
    run_index_refs(refs, db)
    doc = tmp_path / "n.md"
    doc.write_text(MANUSCRIPT, encoding="utf-8")
    status = run_refs_status(refs, db, manuscript=doc)
    assert any("index.yaml" in w and "diabaikan" in w for w in status.warnings)


def test_refs_index_is_a_separate_file_from_the_crossref_cache(tmp_path: Path) -> None:
    refs = _make_refs(tmp_path)
    run_index_refs(refs, tmp_path / "refs.sqlite")
    with sqlite3.connect(tmp_path / "refs.sqlite") as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "metadata_cache" not in names and "source_docs" in names


def test_check_uses_the_index_only_with_refs_dir_and_verify_refs_stays_inactive(
    tmp_path: Path,
) -> None:
    refs = _make_refs(tmp_path)
    db = tmp_path / "idx.sqlite"
    doc = tmp_path / "naskah.md"
    doc.write_text(MANUSCRIPT, encoding="utf-8")
    _d, plain = run_check(doc, "makalah", refs_index_db=db)
    assert not any("--refs-dir" in n for n in plain.notes)
    assert not db.exists(), "tanpa --refs-dir, check tidak boleh membuat atau membaca indeks"
    _d, report = run_check(doc, "makalah", refs_dir=refs, refs_index_db=db)
    [note] = [n for n in report.notes if n.startswith("--refs-dir")]
    assert "aktif untuk source_grounding" in note and "similarity" in note
    assert "belum tersedia" not in note
    assert db.exists()
    out = _flat(runner.invoke(app, ["check", "--help"], env={"COLUMNS": "200"}).output)
    assert "Aktif untuk source_grounding dan" in out and "BELUM tersedia" not in out
    out = _flat(runner.invoke(app, ["verify-refs", "--help"]).output)
    assert "BELUM AKTIF" in out and "TIDAK dibaca" in out
    json_out = tmp_path / "r.json"
    res = runner.invoke(
        app,
        [
            "check",
            str(doc),
            "-p",
            "makalah",
            "--refs-dir",
            str(refs),
            "--index-db",
            str(db),
            "--json",
            str(json_out),
        ],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(json_out.read_text(encoding="utf-8"))
    assert any("aktif untuk source_grounding" in n for n in data["notes"])


def test_command_listing_mentions_the_new_commands() -> None:
    out = runner.invoke(app, ["--help"]).output
    assert "index-refs" in out and "refs-status" in out
