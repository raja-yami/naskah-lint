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


def test_reporters_show_docx_tables_and_lexical_numbers_honestly(tmp_path: Path) -> None:
    report = AuditReport(
        document_path=tmp_path / "naskah.docx",
        metrics={
            "docx_tables": {
                "total": 3,
                "complete": 2,
                "partial": 1,
                "failed": 0,
                "cells_read": 14,
                "attention": [{"ordinal": 3, "reason": "nested_table"}],
            },
            "source_grounding_number_present_lexical": 2,
            "source_grounding_number_checked": 3,
            "source_grounding_number_flagged": 1,
        },
    )
    buf = io.StringIO()
    TerminalReporter(Console(file=buf, width=140, color_system=None)).render(report)
    term = buf.getvalue()
    html = HtmlReporter().render(report)

    expected = "Tabel DOCX: 2 dari 3 terbaca lengkap, 1 parsial, 0 gagal"
    assert expected in term
    assert "3" in term and "nested_table" in term
    assert "Angka ditemukan secara leksikal" in term
    assert "variabel" in term and "satuan" in term
    assert "diverifikasi" not in term.lower()

    assert "Tabel DOCX" in html
    assert "2 dari 3 terbaca lengkap, 1 parsial, 0 gagal" in html
    assert "3" in html and "nested_table" in html
    assert "Angka ditemukan secara leksikal" in html
    assert "variabel" in html and "satuan" in html


def test_reporters_hide_docx_tables_when_absent_and_escape_attention(tmp_path: Path) -> None:
    legacy = AuditReport(document_path=tmp_path / "lama.md")
    buf = io.StringIO()
    TerminalReporter(Console(file=buf, width=120, color_system=None)).render(legacy)
    assert "Tabel DOCX" not in buf.getvalue()
    assert "Angka ditemukan secara leksikal" not in buf.getvalue()
    legacy_html = HtmlReporter().render(legacy)
    assert "Tabel DOCX" not in legacy_html
    assert "Angka ditemukan secara leksikal" not in legacy_html

    crafted = AuditReport(
        document_path=tmp_path / "aman.docx",
        metrics={
            "docx_tables": {
                "total": 1,
                "complete": 0,
                "partial": 1,
                "failed": 0,
                "cells_read": 2,
                "attention": [{"ordinal": 1, "reason": "<script>alert(1)</script>[red]x[/red]"}],
            }
        },
    )
    html = HtmlReporter().render(crafted)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    buf2 = io.StringIO()
    TerminalReporter(Console(file=buf2, width=140, color_system=None)).render(crafted)
    assert "[red]x[/red]" in buf2.getvalue()


def _remote_footer_report(tmp_path: Path, remote: bool, lang: str) -> AuditReport:
    report = AuditReport(document_path=tmp_path / "x.md", report_lang=lang)
    report.metrics["semantic_remote"] = remote
    return report


def test_html_footer_local_only_when_semantic_not_remote(tmp_path: Path) -> None:
    id_html = HtmlReporter().render(_remote_footer_report(tmp_path, False, "id"))
    assert "tidak mengirim isi naskah ke mana pun" in id_html
    assert "model jarak jauh" not in id_html
    en_html = HtmlReporter().render(_remote_footer_report(tmp_path, False, "en"))
    assert "sends no manuscript text anywhere" in en_html
    assert "remote model" not in en_html


def test_html_footer_discloses_remote_excerpts_when_semantic_remote(tmp_path: Path) -> None:
    id_html = HtmlReporter().render(_remote_footer_report(tmp_path, True, "id"))
    assert "tidak mengirim isi naskah ke mana pun" not in id_html
    assert "kutipan naskah dan sumber telah dikirim" in id_html
    en_html = HtmlReporter().render(_remote_footer_report(tmp_path, True, "en"))
    assert "sends no manuscript text anywhere" not in en_html
    assert "excerpts were sent to that model provider" in en_html
