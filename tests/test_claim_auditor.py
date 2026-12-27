"""``ClaimAuditor`` end-to-end (``--semantic``): vonis ke temuan ``CLAIM-*`` dan ABSTAIN Sokratik.

Seluruh tes memakai klien LLM tiruan atau ``httpx.MockTransport``; tidak ada jaringan, Ollama,
atau API key nyata.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from naskah_lint.cli import app
from naskah_lint.config import DEFAULT_SEMANTIC_DB_PATH, SemanticOptions
from naskah_lint.llm.client import LlmError, LlmHealth
from naskah_lint.llm.factory import build_client
from naskah_lint.models.schemas import AuditReport, Issue, IssueCategory, Severity
from naskah_lint.pipeline import SemanticConfigError, _build_semantic_client, run_check
from naskah_lint.storage.semantic_cache import DEFAULT_SEMANTIC_DB_PATH as CACHE_DB_PATH
from pdf_factory import write_text_pdf

runner = CliRunner()

ABSTAIN_LABEL = "ABSTAIN (Insufficient Evidence)"
SOURCE_P1 = (
    "Blood pressure and the drug. The authors report that the drug reduced systolic blood "
    "pressure by 12 mmHg in the treatment group after eight weeks of follow up in adults."
)
SOURCE_P2 = (
    "The effect was observed only in adults aged forty to sixty and the study did not examine "
    "children or older patients during the whole trial period."
)
BIBLIOGRAPHY = "Smith, A. (2020). Blood pressure and the drug. Journal of Medicine, 3(1), 1-10."
CONTRADICTED = (
    "Smith (2020) found that the drug increased systolic blood pressure by 12 mmHg in adults "
    "after eight weeks of treatment."
)
PARTIAL = (
    "Smith (2020) showed that the drug lowers blood pressure in every patient, including "
    "children and older patients, after eight weeks."
)
UNSUPPORTED = (
    "Smith (2020) demonstrated that the drug improves sleep quality among university students "
    "during examination periods after eight weeks."
)
SUPPORTED = (
    "Smith (2020) reported that the drug reduced systolic blood pressure by 12 mmHg in adults "
    "after eight weeks."
)


class ScriptedClient:
    """Klien LLM tiruan: ``rules`` memetakan potongan klaim ke vonis; sisanya insufficient."""

    provider = "fake"
    model = "fake-1"

    def __init__(
        self,
        rules: dict[str, tuple[str, str]] | None = None,
        *,
        usable: bool = True,
        error: Exception | None = None,
    ) -> None:
        self.rules = rules or {}
        self.usable = usable
        self.error = error
        self.calls = 0

    @property
    def model_id(self) -> str:
        return "fake-1"

    def health(self) -> LlmHealth:
        return LlmHealth(self.usable, self.usable, "fake-1", "" if self.usable else "mati")

    def chat_json(
        self, system: str, user: str, schema: dict[str, Any], *, max_tokens: int = 300
    ) -> str:
        self.calls += 1
        if self.error is not None:
            raise self.error
        claim = re.search(r"<claim>\n(.*?)\n</claim>", user, re.DOTALL)
        excerpt = re.search(r'<excerpt id="C1" pages="[^"]+">\n(.*?)\n</excerpt>', user, re.DOTALL)
        assert claim is not None and excerpt is not None
        verdict, issue_type = "insufficient_evidence", "none"
        for needle, (v, it) in self.rules.items():
            if needle in claim.group(1):
                verdict, issue_type = v, it
        if verdict in {"unsupported", "insufficient_evidence"}:
            payload = {
                "verdict": verdict,
                "evidence_id": "none",
                "evidence_quote": "",
                "issue_type": "none",
                "reason": "Bukti tidak cukup.",
            }
        else:
            quote = " ".join(excerpt.group(1).split()[:9])
            payload = {
                "verdict": verdict,
                "evidence_id": "C1",
                "evidence_quote": quote,
                "issue_type": issue_type,
                "reason": "Alasan singkat.",
            }
        return json.dumps(payload)


def _setup(tmp_path: Path, sentences: list[str]) -> tuple[Path, Path]:
    refs = tmp_path / "refs"
    write_text_pdf(refs / "smith-2020.pdf", [[SOURCE_P1], [SOURCE_P2]])
    body = "\n\n".join(sentences)
    manuscript = tmp_path / "paper.md"
    manuscript.write_text(
        f"# Introduction\n\n{body}\n\n# References\n\n{BIBLIOGRAPHY}\n", encoding="utf-8"
    )
    return manuscript, refs


def _run(
    tmp_path: Path,
    sentences: list[str],
    client: Any,
    **options: Any,
) -> AuditReport:
    manuscript, refs = _setup(tmp_path, sentences)
    _doc, report = run_check(
        manuscript,
        "makalah",
        None,
        "en",
        cache_db=tmp_path / "cache.sqlite3",
        refs_dir=refs,
        refs_index_db=tmp_path / "refs.sqlite",
        semantic=SemanticOptions(db_path=tmp_path / "semantic.sqlite", **options),
        llm_client=client,
        report_lang="en",
    )
    return report


def _claims(report: AuditReport) -> list[Issue]:
    return [i for i in report.issues if i.category == IssueCategory.CLAIM_AUDIT]


# ---- pemetaan vonis ke temuan ---------------------------------------------------------------


def test_contradicted_becomes_claim_001_warning_with_evidence_and_question(tmp_path: Path) -> None:
    client = ScriptedClient({"increased": ("contradicted", "direction")})
    report = _run(tmp_path, [CONTRADICTED], client)
    (issue,) = _claims(report)
    assert issue.rule_id == "CLAIM-001"
    assert issue.severity == Severity.WARNING
    ev = issue.evidence
    assert ev["verdict"] == "contradicted"
    assert ev["source_file"].endswith("smith-2020.pdf")
    assert ev["page_start"] == 1
    assert ev["quote"]
    assert "CONTRADICTED" in issue.message
    assert issue.suggestion == ev["socratic_question"]
    assert issue.suggestion is not None and "direction" in issue.suggestion
    assert issue.suggestion.count("?") <= 2
    assert report.metrics["semantic_contradicted"] == 1


def test_partially_supported_becomes_claim_003_info(tmp_path: Path) -> None:
    client = ScriptedClient({"every patient": ("partially_supported", "overgeneralization")})
    report = _run(tmp_path, [PARTIAL], client)
    (issue,) = _claims(report)
    assert issue.rule_id == "CLAIM-003"
    assert issue.severity == Severity.INFO
    assert "specific group or condition" in (issue.suggestion or "")


def test_unsupported_becomes_claim_002_info(tmp_path: Path) -> None:
    client = ScriptedClient({"sleep quality": ("unsupported", "none")})
    report = _run(tmp_path, [UNSUPPORTED], client)
    (issue,) = _claims(report)
    assert issue.rule_id == "CLAIM-002"
    assert issue.severity == Severity.INFO


def test_supported_claim_has_no_finding_but_is_counted(tmp_path: Path) -> None:
    client = ScriptedClient({"reduced": ("supported", "none")})
    report = _run(tmp_path, [SUPPORTED], client)
    assert _claims(report) == []
    assert report.metrics["semantic_supported"] == 1


def test_insufficient_evidence_maps_to_abstain_but_keeps_internal_enum(tmp_path: Path) -> None:
    report = _run(tmp_path, [UNSUPPORTED], ScriptedClient())  # tanpa aturan: insufficient
    (issue,) = _claims(report)
    assert issue.rule_id == "CLAIM-000"
    assert issue.severity == Severity.INFO
    assert ABSTAIN_LABEL in issue.message
    assert issue.evidence["status_label"] == ABSTAIN_LABEL
    assert issue.evidence["verdict"] == "insufficient_evidence"  # enum internal tidak berubah
    assert issue.suggestion and "?" in issue.suggestion
    assert report.metrics["semantic_abstained"] == 1


def test_claim_with_no_relevant_source_passage_abstains_with_reason(tmp_path: Path) -> None:
    off_topic = (
        "Smith (2020) argued that regular exercise improves mood among marathon runners "
        "who train every morning."
    )
    client = ScriptedClient()
    report = _run(tmp_path, [off_topic], client)
    (issue,) = _claims(report)
    assert issue.rule_id == "CLAIM-000"
    assert issue.evidence["abstain_reason"] == "no_evidence"
    assert client.calls == 0  # tanpa bukti, tidak ada panggilan LLM


def test_ambiguous_citation_key_abstains_with_disambiguation_question(tmp_path: Path) -> None:
    manuscript, refs = _setup(tmp_path, [CONTRADICTED])
    text = manuscript.read_text(encoding="utf-8")
    other = "Smith, B. (2020). Another study of the drug. Journal of Other, 1(1), 1-5."
    manuscript.write_text(text.rstrip("\n") + "\n" + other + "\n", encoding="utf-8")
    client = ScriptedClient({"increased": ("contradicted", "direction")})
    _doc, report = run_check(
        manuscript, "makalah", None, "en", cache_db=tmp_path / "c.sqlite3", refs_dir=refs,
        refs_index_db=tmp_path / "refs.sqlite", llm_client=client,
        semantic=SemanticOptions(db_path=tmp_path / "sem.sqlite"), report_lang="en",
    )  # fmt: skip
    (issue,) = _claims(report)
    assert issue.rule_id == "CLAIM-000"
    assert issue.evidence["abstain_reason"] == "ambiguous_source"
    assert "Two bibliography entries" in (issue.suggestion or "")
    assert client.calls == 0


def test_questions_are_socratic_and_never_rewrite_the_paragraph(tmp_path: Path) -> None:
    report = _run(tmp_path, [UNSUPPORTED], ScriptedClient())
    (issue,) = _claims(report)
    question = issue.suggestion or ""
    assert question.endswith("?")
    assert CONTRADICTED not in question and UNSUPPORTED not in question


# ---- timeout, endpoint gagal, dan kebijakan remote ------------------------------------------


def _timeout_client(calls: list[str]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "m"}]})
        raise httpx.ReadTimeout("terlalu lama", request=request)

    return build_client(
        "openai", "m", "http://localhost:1234/v1", transport=httpx.MockTransport(handler)
    )


def test_timeout_falls_back_to_abstain_without_crashing_and_hides_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NASKAH_LINT_LLM_API_KEY", "sk-rahasia-123")
    calls: list[str] = []
    client = _timeout_client(calls)
    report = _run(tmp_path, [CONTRADICTED, PARTIAL], client)
    issues = _claims(report)
    assert issues and all(i.rule_id == "CLAIM-000" for i in issues)
    assert {i.evidence["abstain_reason"] for i in issues} <= {"llm_timeout", "llm_unavailable"}
    assert "sk-rahasia-123" not in report.model_dump_json()
    assert report.metrics["semantic_abstained"] == len(issues)


def test_llm_error_becomes_abstain(tmp_path: Path) -> None:
    report = _run(tmp_path, [CONTRADICTED], ScriptedClient(error=LlmError("galat server")))
    (issue,) = _claims(report)
    assert issue.rule_id == "CLAIM-000"
    assert issue.evidence["abstain_reason"] == "llm_error"


def test_unhealthy_server_abstains_without_any_llm_call(tmp_path: Path) -> None:
    client = ScriptedClient(usable=False)
    report = _run(tmp_path, [CONTRADICTED], client)
    (issue,) = _claims(report)
    assert issue.rule_id == "CLAIM-000"
    assert issue.evidence["abstain_reason"] == "llm_unavailable"
    assert client.calls == 0
    assert any("could not be used" in n for n in report.notes)


def test_remote_endpoint_is_rejected_without_opt_in() -> None:
    options = SemanticOptions(provider="openai", model="m", base_url="https://api.example.com/v1")
    with pytest.raises(SemanticConfigError, match="--semantic-allow-remote"):
        _build_semantic_client(options)


def test_remote_endpoint_is_allowed_with_opt_in() -> None:
    options = SemanticOptions(
        provider="openai", model="m", base_url="https://api.example.com/v1", allow_remote=True
    )
    client = _build_semantic_client(options)
    assert client.gateway.is_local is False  # type: ignore[attr-defined]
    client.gateway.close()  # type: ignore[attr-defined]


def test_openai_provider_requires_a_model() -> None:
    with pytest.raises(SemanticConfigError, match="--semantic-model"):
        _build_semantic_client(SemanticOptions(provider="openai"))


def test_remote_run_check_fails_fast_before_reading_anything(tmp_path: Path) -> None:
    manuscript, refs = _setup(tmp_path, [CONTRADICTED])
    options = SemanticOptions(provider="openai", model="m", base_url="https://api.example.com/v1")
    with pytest.raises(SemanticConfigError):
        run_check(manuscript, "makalah", None, "en", refs_dir=refs, semantic=options,
                  refs_index_db=tmp_path / "refs.sqlite")
    assert not (tmp_path / "refs.sqlite").exists()  # tidak ada indeks yang dibuat


# ---- kuota, cache, dan jalur offline --------------------------------------------------------


def test_max_claims_limits_judged_claims(tmp_path: Path) -> None:
    client = ScriptedClient({"increased": ("contradicted", "direction")})
    report = _run(tmp_path, [CONTRADICTED, PARTIAL, UNSUPPORTED], client, max_claims=1)
    assert report.metrics["semantic_claims_selected"] == 1
    assert any("max_claims=1" in n for n in report.notes)


def test_second_run_uses_semantic_cache(tmp_path: Path) -> None:
    rules = {"increased": ("contradicted", "direction")}
    first = ScriptedClient(rules)
    _run(tmp_path, [CONTRADICTED], first)
    assert first.calls > 0
    second = ScriptedClient(rules)
    report = _run(tmp_path, [CONTRADICTED], second)
    assert second.calls == 0
    assert report.metrics["semantic_cache_hits"] >= 1


def test_default_path_constants_stay_in_sync() -> None:
    assert DEFAULT_SEMANTIC_DB_PATH == CACHE_DB_PATH


def test_check_without_semantic_makes_no_llm_call_and_imports_no_llm_module() -> None:
    root = Path(__file__).resolve().parents[1]
    code = (
        "import sys; from pathlib import Path; from naskah_lint.pipeline import run_check;"
        f"run_check(Path(r'{root / 'tests' / 'fixtures' / 'sample_slop.md'}'), 'skripsi');"
        "bad = [m for m in sys.modules if m.startswith('naskah_lint.llm') "
        "or m == 'naskah_lint.analyzers.claim_judge' "
        "or m == 'naskah_lint.storage.semantic_cache'];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


# ---- CLI ------------------------------------------------------------------------------------


def test_cli_semantic_without_refs_dir_warns_and_continues(tmp_path: Path) -> None:
    manuscript, _refs = _setup(tmp_path, [CONTRADICTED])
    result = runner.invoke(
        app, ["check", str(manuscript), "--semantic", "--cache-db", str(tmp_path / "c.sqlite3")]
    )
    assert result.exit_code == 0, result.output
    assert "--semantic butuh --refs-dir" in result.output


def test_cli_remote_without_opt_in_exits_with_clear_error(tmp_path: Path) -> None:
    manuscript, refs = _setup(tmp_path, [CONTRADICTED])
    result = runner.invoke(
        app,
        [
            "check", str(manuscript), "--semantic", "--refs-dir", str(refs),
            "--index-db", str(tmp_path / "refs.sqlite"),
            "--semantic-provider", "openai", "--semantic-model", "m",
            "--semantic-base-url", "https://api.example.com/v1",
        ],
    )  # fmt: skip
    assert result.exit_code == 1
    assert "--semantic-allow-remote" in result.output


def test_cli_rejects_unknown_provider(tmp_path: Path) -> None:
    manuscript, refs = _setup(tmp_path, [CONTRADICTED])
    result = runner.invoke(
        app,
        ["check", str(manuscript), "--semantic", "--refs-dir", str(refs),
         "--semantic-provider", "claude"],
    )  # fmt: skip
    assert result.exit_code == 1
    assert "--semantic-provider" in result.output


def test_cli_semantic_end_to_end_with_mock_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manuscript, refs = _setup(tmp_path, [CONTRADICTED, UNSUPPORTED])
    client = ScriptedClient({"increased": ("contradicted", "direction")})
    seen: dict[str, Any] = {}

    def fake_build(*args: Any, **kwargs: Any) -> ScriptedClient:
        seen["args"], seen["kwargs"] = args, kwargs
        return client

    monkeypatch.setattr("naskah_lint.llm.factory.build_client", fake_build)
    js = tmp_path / "out.json"
    result = runner.invoke(
        app,
        [
            "check", str(manuscript), "--profile", "makalah", "--lang", "en",
            "--semantic", "--refs-dir", str(refs), "--index-db", str(tmp_path / "refs.sqlite"),
            "--semantic-db", str(tmp_path / "sem.sqlite"), "--semantic-timeout", "12",
            "--max-claims", "5", "--json", str(js),
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert "CLAIM-001" in result.output and "CLAIM-000" in result.output
    assert ABSTAIN_LABEL in result.output
    assert seen["kwargs"]["timeout"] == 12.0
    assert seen["kwargs"]["allow_remote"] is False
    data = json.loads(js.read_text(encoding="utf-8"))
    rules = {i["rule_id"] for i in data["issues"]}
    assert {"CLAIM-001", "CLAIM-000"} <= rules
    assert data["metrics"]["semantic_remote"] is False


def test_cli_help_lists_semantic_flags() -> None:
    result = runner.invoke(app, ["check", "--help"], env={"COLUMNS": "200"})
    for flag in (
        "--semantic-provider", "--semantic-model", "--semantic-base-url",
        "--semantic-allow-remote", "--max-claims", "--semantic-timeout",
    ):  # fmt: skip
        assert flag in result.output

