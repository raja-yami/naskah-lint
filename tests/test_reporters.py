"""Reporter tests: terminal (Rich), standalone HTML, and JSON round-trip."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

from rich.console import Console

from naskah_lint.models.schemas import AuditReport
from naskah_lint.pipeline import run_check
from naskah_lint.reporters.html_report import HtmlReporter
from naskah_lint.reporters.json_report import JsonReporter
from naskah_lint.reporters.terminal import TerminalReporter


def make_report(sample_md: Path, rules_dir: Path) -> AuditReport:
    return run_check(sample_md, "skripsi", rules_dir)[1]


def test_terminal_reporter_output(sample_md: Path, rules_dir: Path) -> None:
    buffer = io.StringIO()
    report = make_report(sample_md, rules_dir)
    # Profil bawaan tidak lagi mengaktifkan pemeriksaan stub, jadi catatan ditambah manual.
    report.notes.append("Pemeriksaan 'contoh' belum tersedia, dilewati.")
    TerminalReporter(Console(file=buffer, width=120, color_system=None)).render(report)
    out = buffer.getvalue()
    assert "Total temuan" in out
    assert "CITE-001" in out and "ID-SLOP-001" in out
    assert "PERINGATAN" in out and "ERROR" in out
    assert "Saran:" in out
    assert "belum tersedia" in out  # catatan stub profil
    assert "bukan vonis" in out


def test_terminal_reporter_empty_report(tmp_path: Path) -> None:
    buffer = io.StringIO()
    report = AuditReport(document_path=tmp_path / "x.md")
    TerminalReporter(Console(file=buffer, width=100, color_system=None)).render(report)
    assert "Tidak ada temuan" in buffer.getvalue()


def test_html_report_is_self_contained(sample_md: Path, rules_dir: Path, tmp_path: Path) -> None:
    report = make_report(sample_md, rules_dir)
    out = HtmlReporter().write(report, tmp_path / "sub" / "laporan.html")
    html = out.read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>") and '<html lang="id">' in html
    assert "<style>" in html and "<mark>" in html
    assert not re.search(r"(?:src|href)=[\"']https?:", html), "tanpa aset eksternal"
    assert "<script" not in html and "@import" not in html
    assert html.count('class="issue"') == len(report.issues)
    assert "Saran:" in html and "CITE-001" in html


def test_html_report_escapes_user_text(tmp_path: Path) -> None:
    from naskah_lint.models.schemas import Issue, IssueCategory

    report = AuditReport(
        document_path=tmp_path / "<b>x</b>.md",
        issues=[
            Issue(
                rule_id="X-1",
                category=IssueCategory.SLOP,
                message="<script>alert(1)</script>",
                excerpt="a <img src=x onerror=1> b",
                evidence={"matched": "<img src=x onerror=1>"},
            )
        ],
    )
    html = HtmlReporter().render(report)
    assert "<script>alert" not in html and "<img src=x" not in html
    assert "&lt;script&gt;" in html and "<mark>&lt;img" in html


def test_json_report_roundtrip(sample_md: Path, rules_dir: Path, tmp_path: Path) -> None:
    report = make_report(sample_md, rules_dir)
    path = JsonReporter().write(report, tmp_path / "a" / "laporan.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["summary"]["total_issues"] == len(report.issues)
    assert data["metrics"]["sentence_length"]["document"]["sentences"] > 0
    restored = AuditReport.model_validate_json(path.read_text(encoding="utf-8"))
    assert restored.summary == report.summary
    assert [i.rule_id for i in restored.issues] == [i.rule_id for i in report.issues]
