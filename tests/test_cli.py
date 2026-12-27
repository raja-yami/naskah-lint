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


def test_semantic_without_refs_dir_warns_honestly(sample_md: Path, tmp_path: Path) -> None:
    cache_db = tmp_path / "cache.sqlite3"
    result = runner.invoke(
        app,
        ["check", str(sample_md), "--semantic", "--cache-db", str(cache_db)],
    )
    assert result.exit_code == 0
    assert "--semantic butuh --refs-dir" in result.output
    assert "belum diimplementasikan" not in result.output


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


# ---- Checkpoint 1B: R1–R3 (offline, spasi + non-ASCII) ---------------------------------------


def _block_network(monkeypatch: object) -> None:
    import socket

    def _deny(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Akses jaringan dilarang saat tes offline")

    monkeypatch.setattr(socket.socket, "connect", _deny)  # type: ignore[attr-defined]
    monkeypatch.setattr(socket, "create_connection", _deny)  # type: ignore[attr-defined]


def test_r1_docx_two_complete_one_partial_reports_match(
    tmp_path: Path, monkeypatch: object
) -> None:
    from docx import Document as new_docx

    from pdf_factory import write_text_pdf

    _block_network(monkeypatch)
    base = tmp_path / "uji spasi — naskah café"
    base.mkdir()
    doc = new_docx()
    doc.add_heading("Pendahuluan", level=1)
    doc.add_paragraph("Nilai efisiensi sebesar 75% tercatat dalam laporan ini (Sari, 2020).")
    t1 = doc.add_table(rows=2, cols=2)
    t1.cell(0, 0).text = "RAHASIA_SEL_1"
    t1.cell(0, 1).text = "Kolom B"
    t1.cell(1, 0).text = "1"
    t1.cell(1, 1).text = "2"
    t2 = doc.add_table(rows=1, cols=2)
    t2.cell(0, 0).text = "A"
    t2.cell(0, 1).text = "B"
    t3 = doc.add_table(rows=1, cols=1)
    t3.cell(0, 0).text = "Induk"
    t3.cell(0, 0).add_table(rows=1, cols=1).cell(0, 0).text = "Anak"
    doc.add_heading("Daftar Pustaka", level=1)
    doc.add_paragraph("Sari, D. (2020). Studi Efisiensi Energi. Jurnal Uji, 1(1), 1-10.")
    docx_path = base / "draf r1.docx"
    doc.save(str(docx_path))

    refs = base / "refs lokal"
    write_text_pdf(
        refs / "sari-2020.pdf",
        [["Studi Efisiensi Energi melibatkan 75 peserta dengan efisiensi 12%."]],
    )
    index_db = base / "indeks lokal.sqlite"
    js = base / "laporan r1.json"
    html = base / "laporan r1.html"

    # Tanpa --refs-dir
    plain = runner.invoke(
        app, ["check", str(docx_path), "--json", str(js), "--html", str(html)]
    )
    assert plain.exit_code == 0, plain.output
    data = json.loads(js.read_text(encoding="utf-8"))
    dt = data["metrics"]["docx_tables"]
    assert dt["total"] == 3
    assert dt["total"] == dt["complete"] + dt["partial"] + dt["failed"]
    assert dt["complete"] == 2 and dt["partial"] == 1 and dt["failed"] == 0
    assert dt["cells_read"] == 7
    assert dt["attention"] == [{"ordinal": 3, "reason": "nested_table"}]
    assert "RAHASIA_SEL_1" not in json.dumps(dt)
    assert "Tabel DOCX: 2 dari 3 terbaca lengkap, 1 parsial, 0 gagal" in plain.output
    html_text = html.read_text(encoding="utf-8")
    assert "2 dari 3 terbaca lengkap, 1 parsial, 0 gagal" in html_text
    assert "nested_table" in html_text
    assert "source_grounding_number_verified" not in data["metrics"]

    # Dengan --refs-dir + --index-db
    js_refs = base / "laporan r1 refs.json"
    html_refs = base / "laporan r1 refs.html"
    with_refs = runner.invoke(
        app,
        [
            "check",
            str(docx_path),
            "--refs-dir",
            str(refs),
            "--index-db",
            str(index_db),
            "--json",
            str(js_refs),
            "--html",
            str(html_refs),
        ],
    )
    assert with_refs.exit_code == 0, with_refs.output
    data_refs = json.loads(js_refs.read_text(encoding="utf-8"))
    assert "source_grounding_number_verified" not in data_refs["metrics"]
    assert data_refs["metrics"]["source_grounding_number_present_lexical"] == 1
    assert "Angka ditemukan secara leksikal" in with_refs.output
    assert "Angka ditemukan secara leksikal" in html_refs.read_text(encoding="utf-8")


def test_r2_md_pdf_and_tableless_docx_with_and_without_refs(
    tmp_path: Path, monkeypatch: object
) -> None:
    from docx import Document as new_docx

    from pdf_factory import write_text_pdf

    _block_network(monkeypatch)
    base = tmp_path / "r2 spasi — café"
    base.mkdir()
    md_path = base / "naskah.md"
    md_path.write_text(
        "# Pendahuluan\n\nEfisiensi sebesar 75% tercatat (Sari, 2020).\n\n"
        "# Daftar Pustaka\n\nSari, D. (2020). Studi Efisiensi. Jurnal, 1(1), 1-5.\n",
        encoding="utf-8",
    )
    pdf_path = write_text_pdf(
        base / "naskah.pdf",
        [["Pendahuluan", "Efisiensi sebesar 75% tercatat (Sari, 2020)."]],
    )
    docx_obj = new_docx()
    docx_obj.add_heading("Pendahuluan", level=1)
    docx_obj.add_paragraph("Efisiensi sebesar 75% tercatat (Sari, 2020).")
    docx_path = base / "tanpa tabel.docx"
    docx_obj.save(str(docx_path))

    refs = base / "refs"
    write_text_pdf(refs / "sari-2020.pdf", [["Studi Efisiensi melibatkan 75 peserta."]])
    db = base / "r2.sqlite"

    for label, target, expect_docx in (
        ("md", md_path, False),
        ("pdf", pdf_path, False),
        ("docx", docx_path, True),
    ):
        for use_refs in (False, True):
            js = base / f"{label}_{int(use_refs)}.json"
            html = base / f"{label}_{int(use_refs)}.html"
            args = ["check", str(target), "--json", str(js), "--html", str(html)]
            if use_refs:
                args += ["--refs-dir", str(refs), "--index-db", str(db)]
            res = runner.invoke(app, args)
            assert res.exit_code == 0, res.output
            data = json.loads(js.read_text(encoding="utf-8"))
            assert "source_grounding_number_verified" not in data["metrics"]
            if expect_docx:
                assert data["metrics"]["docx_tables"]["total"] == 0
                assert "Tabel DOCX" in res.output
            else:
                assert "docx_tables" not in data["metrics"]
                assert "Tabel DOCX" not in res.output
                assert "Tabel DOCX" not in html.read_text(encoding="utf-8")


def test_r3_scanned_pdf_html_in_cell_and_legacy_report(
    tmp_path: Path, monkeypatch: object
) -> None:
    import io

    from docx import Document as new_docx
    from rich.console import Console

    from naskah_lint.models.schemas import AuditReport
    from naskah_lint.reporters.html_report import HtmlReporter
    from naskah_lint.reporters.terminal import TerminalReporter
    from pdf_factory import write_blank_pdf

    _block_network(monkeypatch)
    base = tmp_path / "r3 spasi — café"
    base.mkdir()

    scan_pdf = write_blank_pdf(base / "scan kosong.pdf", page_count=2)
    js_scan = base / "scan.json"
    res_scan = runner.invoke(app, ["check", str(scan_pdf), "--json", str(js_scan)])
    assert res_scan.exit_code == 0, res_scan.output
    scan_data = json.loads(js_scan.read_text(encoding="utf-8"))
    assert "docx_tables" not in scan_data["metrics"]
    assert "ocr belum didukung" in " ".join(scan_data["notes"]).lower()

    doc = new_docx()
    doc.add_paragraph("Pengantar aman.")
    t = doc.add_table(rows=1, cols=1)
    t.cell(0, 0).text = "<script>alert(1)</script> [red]injeksi[/red]"
    docx_path = base / "markup.docx"
    doc.save(str(docx_path))
    html_out = base / "markup.html"
    js_out = base / "markup.json"
    res_mk = runner.invoke(
        app, ["check", str(docx_path), "--html", str(html_out), "--json", str(js_out)]
    )
    assert res_mk.exit_code == 0, res_mk.output
    html_text = html_out.read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in html_text
    assert "injeksi" not in html_text

    legacy_json = json.dumps({"document_path": str(base / "lama.md"), "profile": "skripsi"})
    legacy_report = AuditReport.model_validate_json(legacy_json)
    buf = io.StringIO()
    TerminalReporter(Console(file=buf, width=120, color_system=None)).render(legacy_report)
    assert "Tabel DOCX" not in buf.getvalue()
    assert "Tabel DOCX" not in HtmlReporter().render(legacy_report)
