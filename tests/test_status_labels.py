"""Langkah 4.5: status jujur untuk fitur yang belum aktif (--refs-dir) dan GROUND-001."""

from __future__ import annotations

import json
import re
from pathlib import Path

from typer.testing import CliRunner

from naskah_lint.cli import app
from naskah_lint.pipeline import run_check

runner = CliRunner()

_DOC = (
    "# Judul\n\n## Pembahasan\n\n"
    "Penelitian menunjukkan bahwa penggunaan metode ini meningkatkan hasil sebesar 45 persen "
    "pada seluruh sampel yang diuji dalam studi tersebut.\n"
)


_GROUNDED_DOC = (
    "# Pendahuluan\n\n"
    "Teori dasar tentang laju reaksi dijelaskan secara rinci dalam literatur (Sari, 2020).\n\n"
    "Berbagai penelitian menunjukkan bahwa penggunaan media sosial meningkatkan keterlibatan "
    "siswa sebesar 45 persen di banyak sekolah menengah.\n\n"
    "## Daftar Pustaka\n\nSari, D. (2020). Uji laju reaksi. Jurnal Kimia.\n"
)


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_check_help_labels_refs_dir_honestly_and_verify_refs_stays_inactive() -> None:
    out = _flat(runner.invoke(app, ["check", "--help"], env={"COLUMNS": "200"}).output)
    assert "Aktif untuk source_grounding dan" in out and "BELUM tersedia" not in out
    out = _flat(runner.invoke(app, ["verify-refs", "--help"]).output)
    assert "BELUM AKTIF" in out and "TIDAK dibaca" in out


def test_report_notes_state_what_refs_dir_does_and_does_not_do(tmp_path: Path) -> None:
    doc = tmp_path / "n.md"
    doc.write_text(_DOC, encoding="utf-8")
    refs = tmp_path / "pdf_saya"
    refs.mkdir()
    _d, report = run_check(doc, "makalah", refs_dir=refs, refs_index_db=tmp_path / "i.sqlite")
    [note] = [n for n in report.notes if n.startswith("--refs-dir")]
    assert "aktif untuk source_grounding" in note and "GROUND-003" in note
    assert "similarity" in note and "SIM-002" in note and "belum tersedia" not in note
    _d, plain = run_check(doc, "makalah")
    assert not any("--refs-dir" in n for n in plain.notes)


def test_cli_run_with_refs_dir_puts_the_status_note_into_the_json_report(
    tmp_path: Path,
) -> None:
    doc = tmp_path / "n.md"
    doc.write_text(_DOC, encoding="utf-8")
    refs = tmp_path / "pdf_saya"
    refs.mkdir()
    out = tmp_path / "r.json"
    result = runner.invoke(
        app,
        [
            "check",
            str(doc),
            "--profile",
            "makalah",
            "--refs-dir",
            str(refs),
            "--index-db",
            str(tmp_path / "i.sqlite"),
            "--json",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    data = json.loads(out.read_text(encoding="utf-8"))
    assert any("--refs-dir" in n and "similarity" in n for n in data["notes"])


def test_ground_001_message_is_honest_heuristic_not_source_verification(tmp_path: Path) -> None:
    doc = tmp_path / "n.md"
    doc.write_text(_GROUNDED_DOC, encoding="utf-8")
    _d, report = run_check(doc, "makalah")
    issues = [i for i in report.issues if i.rule_id == "GROUND-001"]
    assert issues, "pola studi + angka harus terdeteksi"
    issue = issues[0]
    assert "Heuristik pola" in issue.message and "bukan verifikasi sumber" in issue.message
    assert "di paragraf yang sama" in issue.message
    assert issue.evidence["scope"] == "paragraph"
    assert issue.evidence["basis"] == "heuristic_pattern"
