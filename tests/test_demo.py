"""Fixture ``demo/``: naskah Inggris, PDF sintetis, dan hasil audit yang bisa direproduksi."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest
from typer.testing import CliRunner

from naskah_lint.cli import app
from naskah_lint.config import SemanticOptions
from naskah_lint.pipeline import run_check
from test_claim_auditor import ScriptedClient

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "demo"
MANUSCRIPT = DEMO / "sample_paper_en.md"
REFS = DEMO / "refs"
runner = CliRunner()


def _generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("make_demo_pdfs", DEMO / "make_demo_pdfs.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _demo_client() -> ScriptedClient:
    return ScriptedClient(
        {"collected data": ("supported", "none"), "significantly improved": ("contradicted", "direction")}
    )


def test_demo_files_exist_and_pdfs_match_the_generator() -> None:
    generator = _generator()
    assert MANUSCRIPT.is_file()
    for name, pages in generator.PAPERS.items():
        on_disk = (REFS / name).read_bytes()
        assert on_disk == generator.build_pdf(pages), f"{name} tidak cocok dengan generator"
        assert len(on_disk) < 10_000  # ringan


def test_demo_manuscript_is_english_and_cites_both_sources() -> None:
    text = MANUSCRIPT.read_text(encoding="utf-8")
    for needle in ("Lee (2021)", "Park (2020)", "Nguyen, 2019", "# References"):
        assert needle in text


def test_demo_offline_run_has_citation_issue_and_makes_no_llm_call(tmp_path: Path) -> None:
    _doc, report = run_check(
        MANUSCRIPT, "makalah", None, "auto", cache_db=tmp_path / "c.sqlite3",
        refs_dir=REFS, refs_index_db=tmp_path / "idx.sqlite", report_lang="en",
    )  # fmt: skip
    rules = {i.rule_id for i in report.issues}
    assert "CITE-001" in rules
    assert not any(r.startswith("CLAIM-") for r in rules)
    assert "semantic_claims_selected" not in report.metrics
    # kutipan dan angka dari Lee (2021) ditemukan di PDF: tidak ada GROUND-003/004
    assert not rules & {"GROUND-003", "GROUND-004"}
    assert report.metrics["source_grounding_number_present_lexical"] == 2


def test_demo_semantic_run_with_mock_covers_all_four_cases(tmp_path: Path) -> None:
    client = _demo_client()
    _doc, report = run_check(
        MANUSCRIPT, "makalah", None, "auto", cache_db=tmp_path / "c.sqlite3",
        refs_dir=REFS, refs_index_db=tmp_path / "idx.sqlite",
        semantic=SemanticOptions(db_path=tmp_path / "sem.sqlite"), llm_client=client,
        report_lang="en",
    )  # fmt: skip
    by_rule = {i.rule_id: i for i in report.issues}
    assert set(by_rule) == {"CITE-001", "CLAIM-001", "CLAIM-000"}
    assert report.metrics["semantic_supported"] == 1  # klaim Lee (2021) terdukung
    contradicted = by_rule["CLAIM-001"]
    assert contradicted.evidence["source_file"].endswith("park-2020.pdf")
    assert contradicted.evidence["page_start"] == 1
    assert "Park (2020)" in (contradicted.excerpt or "")
    abstain = by_rule["CLAIM-000"]
    assert abstain.evidence["abstain_reason"] == "no_evidence"  # deterministik, tanpa LLM
    assert "remote tutoring" in (abstain.excerpt or "")
    assert 2 <= client.calls <= 3
    assert report.metrics["semantic_prompt_version"] == "cjv3-en"


def test_demo_cli_command_writes_english_html_and_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _demo_client()
    monkeypatch.setattr("naskah_lint.llm.factory.build_client", lambda *a, **k: client)
    html, js = tmp_path / "demo_report.html", tmp_path / "demo_report.json"
    result = runner.invoke(
        app,
        [
            "check", str(MANUSCRIPT), "--profile", "makalah", "--refs-dir", str(REFS),
            "--index-db", str(tmp_path / "idx.sqlite"), "--cache-db", str(tmp_path / "c.sqlite3"),
            "--semantic-db", str(tmp_path / "sem.sqlite"), "--semantic", "--report-lang", "en",
            "--html", str(html), "--json", str(js),
        ],
        env={"COLUMNS": "120"},
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    page = html.read_text(encoding="utf-8")
    assert '<html lang="en">' in page and "ABSTAIN (Insufficient Evidence)" in page
    assert "CLAIM-001" in page and "CITE-001" in page
    data = json.loads(js.read_text(encoding="utf-8"))
    assert data["metrics"]["semantic_contradicted"] == 1
    assert data["metrics"]["semantic_abstained"] == 1
