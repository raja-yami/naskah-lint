"""CLI smoke tests (end-to-end through Typer's CliRunner)."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from naskah_lint.cli import app

runner = CliRunner()


def test_help_and_version() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "check" in result.output and "verify-refs" in result.output
    version = runner.invoke(app, ["--version"])
    assert version.exit_code == 0 and "naskah-lint v" in version.output


def test_check_end_to_end_markdown(sample_md: Path, tmp_path: Path) -> None:
    html = tmp_path / "out" / "laporan.html"
    js = tmp_path / "out" / "laporan.json"
    result = runner.invoke(
        app,
        ["check", str(sample_md), "--profile", "skripsi", "--html", str(html), "--json", str(js)],
    )
    assert result.exit_code == 0, result.output
    assert "Total temuan" in result.output and "CITE-001" in result.output
    assert html.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
    assert json.loads(js.read_text(encoding="utf-8"))["profile"] == "skripsi"


def test_check_docx(sample_docx: Path) -> None:
    result = runner.invoke(app, ["check", str(sample_docx), "--profile", "makalah"])
    assert result.exit_code == 0, result.output
    assert "ID-SLOP-001" in result.output and "CITE-001" in result.output


def test_check_errors(tmp_path: Path, sample_md: Path) -> None:
    missing = runner.invoke(app, ["check", str(tmp_path / "tidak_ada.md")])
    assert missing.exit_code == 1 and "tidak ditemukan" in missing.output

    bad_profile = runner.invoke(app, ["check", str(sample_md), "--profile", "ngawur"])
    assert bad_profile.exit_code == 1 and "Profil tersedia" in bad_profile.output

    unknown = tmp_path / "a.xyz"
    unknown.write_text("x", encoding="utf-8")
    assert runner.invoke(app, ["check", str(unknown)]).exit_code == 1

    bad_lang = runner.invoke(app, ["check", str(sample_md), "--lang", "fr"])
    assert bad_lang.exit_code == 1


def test_check_pdf_and_tex_report_not_implemented(tmp_path: Path) -> None:
    for name in ("a.pdf", "a.tex"):
        path = tmp_path / name
        path.write_text("x", encoding="utf-8")
        result = runner.invoke(app, ["check", str(path)])
        assert result.exit_code == 2, result.output
        assert "Belum tersedia" in result.output


def test_stub_flags_warn_honestly(sample_md: Path) -> None:
    result = runner.invoke(app, ["check", str(sample_md), "--online", "--semantic"])
    assert result.exit_code == 0
    assert "--online belum diimplementasikan" in result.output
    assert "--semantic belum diimplementasikan" in result.output


def test_verify_refs_is_an_honest_stub() -> None:
    result = runner.invoke(app, ["verify-refs"])
    assert result.exit_code == 2
    assert "belum diimplementasikan" in result.output


def test_init_creates_workspace(tmp_path: Path) -> None:
    result = runner.invoke(app, ["init", str(tmp_path)])
    assert result.exit_code == 0
    assert (tmp_path / "refs").is_dir() and (tmp_path / ".naskah-lint.yaml").is_file()
