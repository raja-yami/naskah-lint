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


def test_check_tex_reports_not_implemented(tmp_path: Path) -> None:
    path = tmp_path / "a.tex"
    path.write_text("x", encoding="utf-8")
    result = runner.invoke(app, ["check", str(path)])
    assert result.exit_code == 2, result.output
    assert "Belum tersedia" in result.output


def test_stub_flags_warn_honestly(sample_md: Path, tmp_path: Path) -> None:
    cache_db = tmp_path / "cache.sqlite3"
    result = runner.invoke(
        app,
        ["check", str(sample_md), "--semantic", "--cache-db", str(cache_db)],
    )
    assert result.exit_code == 0
    assert "--semantic belum diimplementasikan" in result.output


def test_verify_refs_requires_manuscript_for_now_and_runs_with_cache(
    sample_md: Path,
    tmp_path: Path,
) -> None:
    without_ms = runner.invoke(app, ["verify-refs"])
    assert without_ms.exit_code == 2
    assert "--manuscript" in without_ms.output

    with_ms = runner.invoke(
        app,
        ["verify-refs", "--manuscript", str(sample_md), "--cache-db", str(tmp_path / "c.sqlite3")],
    )
    assert with_ms.exit_code == 0, with_ms.output
    assert "mode offline" in with_ms.output


def test_check_online_flag_invokes_bib_verifier(
    sample_md: Path,
    tmp_path: Path,
    monkeypatch: object,
) -> None:
    from naskah_lint.analyzers.bib_verifier import BibVerifier, VerificationResult

    called: list[bool] = []

    def fake_verify(
        self: BibVerifier,
        entries: list[object],
        *,
        online: bool = False,
    ) -> VerificationResult:
        called.append(online)
        return VerificationResult(checked_count=len(entries), network_queries=len(entries))

    monkeypatch.setattr(BibVerifier, "verify_with_result", fake_verify)  # type: ignore[attr-defined]
    result = runner.invoke(
        app,
        ["check", str(sample_md), "--online", "--cache-db", str(tmp_path / "c.sqlite3")],
    )
    assert result.exit_code == 0, result.output
    assert called == [True]


def test_init_creates_workspace(tmp_path: Path) -> None:
    result = runner.invoke(app, ["init", str(tmp_path)])
    assert result.exit_code == 0
    assert (tmp_path / "refs").is_dir() and (tmp_path / ".naskah-lint.yaml").is_file()


def test_check_runs_v02a_draft_audit_without_stub_notes(tmp_path: Path) -> None:
    corpus = Path(__file__).parent / "fixtures" / "corpus" / "kontrol_duplikasi.md"
    js = tmp_path / "laporan.json"
    html = tmp_path / "laporan.html"
    result = runner.invoke(
        app,
        [
            "check", str(corpus), "--profile", "skripsi", "--lang", "id",
            "--json", str(js), "--html", str(html), "--cache-db", str(tmp_path / "c.sqlite3"),
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert "SIM-001" in result.output and "GROUND-001" in result.output
    assert "belum tersedia" not in result.output  # source_grounding/similarity profil = false
    data = json.loads(js.read_text(encoding="utf-8"))
    assert data["metrics"]["duplicate_pairs"] == 1
    assert data["metrics"]["grounding_flagged"] == 1
    assert {"source_grounding", "similarity"} <= set(data["summary"]["by_category"])
    page = html.read_text(encoding="utf-8")
    assert "SIM-001" in page and "GROUND-001" in page


def test_refs_dir_help_points_to_v03() -> None:
    result = runner.invoke(app, ["check", "--help"])
    assert result.exit_code == 0
    assert "v0.3" in result.output


def test_cli_help_has_no_ansi_escapes() -> None:
    """--help must stay free of ANSI codes even when CI forces a color terminal."""
    result = runner.invoke(app, ["check", "--help"])
    assert result.exit_code == 0
    assert "\x1b" not in result.output


def test_handoff_usage(sample_md: Path, tmp_path: Path) -> None:
    dest = tmp_path / "package"
    export = ["--export-handoff", str(dest)]
    for args in (
        ["--strict-privacy"],
        ["--max-claims", "1"],
        [*export, "--online"],
        [*export, "--semantic"],
        [*export, "--max-claims", "-1"],
        [*export, "--json", str(dest / "report.json")],
    ):
        result = runner.invoke(app, ["check", str(sample_md), *args])
        assert result.exit_code == 2
        assert "No such option" not in result.output
        assert not dest.exists()
