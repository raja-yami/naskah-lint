"""``--report-lang``: UI dua bahasa di terminal dan HTML, badge ABSTAIN, dan kartu ``CLAIM-*``."""
from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from naskah_lint.cli import app
from naskah_lint.config import SemanticOptions
from naskah_lint.models.schemas import AuditReport, Issue, IssueCategory, Severity
from naskah_lint.pipeline import run_check
from naskah_lint.reporters.html_report import HtmlReporter
from naskah_lint.reporters.i18n import localize_issue, localize_note
from naskah_lint.reporters.terminal import TerminalReporter
from test_claim_auditor import (
    ABSTAIN_LABEL,
    CONTRADICTED,
    UNSUPPORTED,
    ScriptedClient,
    _setup,
)

runner = CliRunner()
EN_REASON = "The source reports the opposite direction."


class EnglishReasonClient(ScriptedClient):
    """Seperti ``ScriptedClient`` tetapi ``reason`` berbahasa Inggris (meniru ``cjv3-en``)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.systems: list[str] = []

    def chat_json(
        self, system: str, user: str, schema: dict[str, Any], *, max_tokens: int = 300
    ) -> str:
        self.systems.append(system)
        payload = json.loads(super().chat_json(system, user, schema, max_tokens=max_tokens))
        payload["reason"] = EN_REASON
        return json.dumps(payload)


def _report(tmp_path: Path, lang: str, client: ScriptedClient | None = None) -> AuditReport:
    manuscript, refs = _setup(tmp_path, [CONTRADICTED, UNSUPPORTED])
    chosen = client or EnglishReasonClient({"increased": ("contradicted", "direction")})
    _doc, report = run_check(
        manuscript, "makalah", None, "en",
        cache_db=tmp_path / "c.sqlite3", refs_dir=refs, refs_index_db=tmp_path / "refs.sqlite",
        semantic=SemanticOptions(db_path=tmp_path / "sem.sqlite"), llm_client=chosen,
        report_lang=lang,
    )  # fmt: skip
    return report


def _terminal(report: AuditReport) -> str:
    buffer = io.StringIO()
    TerminalReporter(Console(file=buffer, width=120, color_system=None)).render(report)
    return buffer.getvalue()


# ---- terminal -------------------------------------------------------------------------------


def test_english_terminal_report_has_english_ui_and_abstain_badge(tmp_path: Path) -> None:
    out = _terminal(_report(tmp_path, "en"))
    for text in ("Findings", "# / Level", "Rule / location", "Excerpt:", "Suggestion:", "Notes"):
        assert text in out
    assert "ABSTAIN" in out and ABSTAIN_LABEL in out
    assert "Claim audit:" in out
    for indonesian in ("Temuan dan saran", "Cuplikan:", "Saran:", "Catatan", "Total temuan"):
        assert indonesian not in out


def test_indonesian_stays_default_for_the_same_findings(tmp_path: Path) -> None:
    report = _report(tmp_path, "id")
    assert report.report_lang == "id"
    out = _terminal(report)
    for text in ("Temuan dan saran", "Cuplikan:", "Saran:", "Catatan", "Total temuan"):
        assert text in out
    assert "ABSTAIN" in out  # label badge sama di kedua bahasa


def test_abstain_is_not_double_counted_as_info(tmp_path: Path) -> None:
    report = _report(tmp_path, "en", ScriptedClient())  # semua klaim ABSTAIN
    abstain = [i for i in report.issues if i.rule_id == "CLAIM-000"]
    assert abstain
    out = _terminal(report)
    info_lines = [ln for ln in out.splitlines() if ln.strip().startswith("INFO ")]
    assert not info_lines or all(not ln.strip().endswith(str(len(abstain))) for ln in info_lines)
    assert f"ABSTAIN    {len(abstain)}" in out


def test_english_reason_from_model_is_shown_with_pages_and_question(tmp_path: Path) -> None:
    report = _report(tmp_path, "en")
    contradicted = next(i for i in report.issues if i.rule_id == "CLAIM-001")
    assert EN_REASON in contradicted.message
    assert "smith-2020.pdf" in contradicted.message and "pp." in contradicted.message
    assert contradicted.suggestion and contradicted.suggestion.endswith("?")
    assert report.metrics["semantic_prompt_version"] == "cjv3-en"


def test_default_language_keeps_prompt_cjv3(tmp_path: Path) -> None:
    report = _report(tmp_path, "id")
    assert report.metrics["semantic_prompt_version"] == "cjv3"


def test_english_report_uses_english_system_prompt(tmp_path: Path) -> None:
    client = EnglishReasonClient({"increased": ("contradicted", "direction")})
    _report(tmp_path, "en", client)
    assert client.systems
    assert all("one short sentence in English" in s for s in client.systems)
    assert not any("in Indonesian" in s for s in client.systems)


# ---- HTML -----------------------------------------------------------------------------------


def test_english_html_has_lang_attribute_cards_and_abstain_badge(tmp_path: Path) -> None:
    report = _report(tmp_path, "en")
    html = HtmlReporter().render(report)
    assert '<html lang="en">' in html
    assert "Manuscript audit report" in html and "Your sentence" in html
    assert "Source evidence" in html and "Question for you" in html
    assert 'class="badge sev-abstain">ABSTAIN</span>' in html
    assert 'data-verdict="contradicted"' in html and 'data-verdict="insufficient_evidence"' in html
    assert html.count('class="issue"') == len(report.issues)
    assert EN_REASON in html
    assert "<script" not in html and "Kalimat Anda" not in html


def test_indonesian_html_cards_use_indonesian_labels(tmp_path: Path) -> None:
    html = HtmlReporter().render(_report(tmp_path, "id"))
    assert '<html lang="id">' in html
    assert "Kalimat Anda" in html and "Pertanyaan untuk Anda" in html
    assert "Laporan audit naskah" in html


def test_html_claim_card_escapes_model_and_user_text(tmp_path: Path) -> None:
    issue = Issue(
        rule_id="CLAIM-001",
        category=IssueCategory.CLAIM_AUDIT,
        severity=Severity.WARNING,
        message="x",
        excerpt="<img src=x onerror=1>",
        evidence={
            "verdict": "contradicted",
            "status_label": "CONTRADICTED by source",
            "source_file": "<b>a</b>.pdf",
            "quote": "<script>alert(1)</script>",
            "reason": "<i>why</i>",
            "socratic_question": "<u>q</u>?",
        },
    )
    html = HtmlReporter().render(
        AuditReport(document_path=tmp_path / "x.md", report_lang="en", issues=[issue])
    )
    assert "<script>alert" not in html and "<img src=x" not in html and "<b>a</b>" not in html
    assert "&lt;script&gt;" in html and "&lt;i&gt;why" in html


# ---- lokalisasi pesan analyzer --------------------------------------------------------------


def _cite_issue(rule: str, **evidence: object) -> Issue:
    return Issue(
        rule_id=rule,
        category=IssueCategory.CITATION_SYNC,
        severity=Severity.ERROR,
        message="pesan indonesia",
        excerpt="Nguyen, 2019",
        suggestion="saran indonesia",
        evidence=dict(evidence),
    )


def test_cite_messages_are_localized_only_for_english() -> None:
    issue = _cite_issue("CITE-001", key="nguyen2019", occurrences=2, matched="Nguyen, 2019")
    assert localize_issue(issue, "id") == ("pesan indonesia", "saran indonesia")
    message, suggestion = localize_issue(issue, "en")
    assert "Nguyen, 2019" in message and "cited 2 times" in message
    assert suggestion and "bibliography" in suggestion
    typo = _cite_issue(
        "CITE-001", occurrences=1, did_you_mean=[{"key": "k", "reference": "Nguyen (2018)"}]
    )
    assert "Did you mean: Nguyen (2018)?" in (localize_issue(typo, "en")[1] or "")
    assert "ambiguous" in localize_issue(_cite_issue("CITE-003", entries=2), "en")[0]
    other = _cite_issue("GROUND-001")
    assert localize_issue(other, "en") == ("pesan indonesia", "saran indonesia")


def test_known_notes_are_translated_and_unknown_notes_pass_through() -> None:
    note = "Bahasa naskah terdeteksi otomatis: en. Gunakan --lang untuk menimpa deteksi ini."
    assert localize_note(note, "en").startswith("Manuscript language auto-detected: en")
    assert localize_note(note, "id") == note
    unknown = "Catatan lain yang tidak dikenal."
    assert localize_note(unknown, "en") == unknown
    sync = (
        "Indeks ./refs/ disinkronkan dari 'demo': 2 PDF dipindai, 2 baru, 0 diperbarui, "
        "0 diganti nama, 0 dihapus dari indeks, 0 tidak berubah (dilewati)."
    )
    assert "2 PDFs scanned, 2 new" in localize_note(sync, "en")


# ---- CLI ------------------------------------------------------------------------------------


def test_cli_report_lang_en_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manuscript, refs = _setup(tmp_path, [CONTRADICTED, UNSUPPORTED])
    client = EnglishReasonClient({"increased": ("contradicted", "direction")})
    monkeypatch.setattr("naskah_lint.llm.factory.build_client", lambda *a, **k: client)
    html, js = tmp_path / "r.html", tmp_path / "r.json"
    result = runner.invoke(
        app,
        [
            "check", str(manuscript), "--profile", "makalah", "--refs-dir", str(refs),
            "--index-db", str(tmp_path / "refs.sqlite"), "--semantic",
            "--semantic-db", str(tmp_path / "sem.sqlite"), "--report-lang", "en",
            "--html", str(html), "--json", str(js),
        ],
        env={"COLUMNS": "120"},
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert "Findings" in result.output and "HTML report saved to" in result.output
    assert '<html lang="en">' in html.read_text(encoding="utf-8")
    assert json.loads(js.read_text(encoding="utf-8"))["report_lang"] == "en"


def test_cli_rejects_unknown_report_lang(tmp_path: Path) -> None:
    manuscript, _refs = _setup(tmp_path, [CONTRADICTED])
    result = runner.invoke(app, ["check", str(manuscript), "--report-lang", "fr"])
    assert result.exit_code == 1
    assert "--report-lang" in result.output


def test_cli_help_lists_report_lang() -> None:
    result = runner.invoke(app, ["check", "--help"], env={"COLUMNS": "200"})
    assert "--report-lang" in result.output
