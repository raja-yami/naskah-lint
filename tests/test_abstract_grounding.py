"""v0.2b Langkah 5: GROUND-002 (kalimat bersitasi vs abstrak sumber). Semua teks sintetis."""

from __future__ import annotations

import io
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from naskah_lint.analyzers.abstract_grounding import (
    AbstractGroundingAnalyzer,
    neutral_markers,
    numeric_conflict,
)
from naskah_lint.config import load_profile
from naskah_lint.models.schemas import Document, Severity
from naskah_lint.parsers.markdown_parser import MarkdownParser
from naskah_lint.pipeline import run_check
from naskah_lint.reporters.html_report import HtmlReporter
from naskah_lint.reporters.json_report import JsonReporter
from naskah_lint.reporters.terminal import TerminalReporter
from naskah_lint.storage.cache import LocalCache, WorkAbstract

ABSTRACT_EN = (
    "Hydrogen blending in gas turbine combustors reduces carbon dioxide emissions. "
    "Combustor tests show flashback risk rises with hydrogen fraction. "
    "Efficiency of the turbine reached 38 % at full load in the CCGT plant."
)
UNIQUE_ABSTRACT_PHRASE = "flashback risk rises with hydrogen fraction"
BIB = (
    "## Daftar Pustaka\n\n"
    "Sari, D. (2020). Hydrogen gas turbines. Energy Journal. https://doi.org/10.1234/h2\n"
)


def _doc(body: str, lang: str = "en", heading: str = "Pembahasan") -> Document:
    """Bahasa dokumen ditetapkan seperti hasil deteksi pada naskah utuh atau --lang."""
    source = f"# T\n\n## {heading}\n\n{body}\n\n{BIB}"
    return MarkdownParser().parse_text(source, Path("n.md"), lang)


def _record(abstract: str = ABSTRACT_EN, language: str = "en") -> WorkAbstract:
    return WorkAbstract(
        work_key="doi:10.1234/h2",
        doi="10.1234/h2",
        openalex_id="W77",
        title="Hydrogen gas turbines",
        abstract=abstract,
        language=language,
        topics=["Combustion", "Gas Turbines"],
        source="openalex",
    )


def _run(doc: Document, record: WorkAbstract | None = None, rules: Path | None = None):
    profile = load_profile("skripsi", rules or Path("rules"))
    analyzer = AbstractGroundingAnalyzer()
    return analyzer.analyze(doc, profile, {"sari2020": record or _record()}), analyzer


@pytest.fixture
def rules(rules_dir: Path) -> Path:
    return rules_dir


def test_relevant_same_language_sentence_has_no_finding(rules: Path) -> None:
    doc = _doc(
        "Hydrogen blending in gas turbine combustors reduces carbon dioxide emissions but "
        "raises flashback risk in the combustor (Sari, 2020)."
    )
    issues, analyzer = _run(doc, rules=rules)
    assert issues == []
    assert analyzer.last_metrics["abstract_grounding_same_language"] == 1


def test_unrelated_same_language_sentence_is_info(rules: Path) -> None:
    doc = _doc(
        "Students who read printed novels every evening report better sleep and calmer "
        "family dinners overall (Sari, 2020)."
    )
    issues, _a = _run(doc, rules=rules)
    assert [i.rule_id for i in issues] == ["GROUND-002"]
    issue = issues[0]
    assert issue.severity == Severity.INFO
    assert issue.evidence["mode"] == "lexical"
    assert issue.evidence["score"] < issue.evidence["threshold"]
    assert issue.evidence["doi"] == "10.1234/h2" and issue.evidence["openalex_id"] == "W77"
    assert issue.evidence["numeric_conflict"] is False


def test_cross_language_without_neutral_markers_never_flags(rules: Path) -> None:
    doc = _doc(
        "Pencampuran bahan bakar ini membuat ruang bakar lebih bersih dan tetap aman bagi "
        "para operator yang bekerja setiap hari di lapangan (Sari, 2020).",
        lang="id",
    )
    issues, analyzer = _run(doc, rules=rules)
    assert issues == []
    assert analyzer.last_metrics["abstract_grounding_cross_language"] == 1


def test_cross_language_with_shared_number_is_not_flagged(rules: Path) -> None:
    doc = _doc(
        "Efisiensi pembangkit CCGT ini mencapai 38 % pada beban penuh menurut pengujian "
        "yang dilakukan di lapangan (Sari, 2020).",
        lang="id",
    )
    issues, _a = _run(doc, rules=rules)
    assert issues == []


def test_cross_language_with_unmatched_markers_is_info(rules: Path) -> None:
    doc = _doc(
        "Pembangkit PLTU Suralaya mencatat efisiensi 61 % dan emisi 412 ton per hari "
        "selama musim kemarau di wilayah tersebut (Sari, 2020).",
        lang="id",
    )
    issues, _a = _run(doc, rules=rules)
    assert len(issues) == 1
    assert issues[0].severity == Severity.INFO
    assert issues[0].evidence["mode"] == "neutral_markers"
    assert issues[0].evidence["numeric_conflict"] is False


def test_numeric_conflict_same_language_is_info_with_flag(rules: Path) -> None:
    doc = _doc(
        "Hydrogen blending in gas turbine combustors reduces emissions, and the efficiency "
        "of the turbine reached 45 % at full load in the CCGT plant (Sari, 2020)."
    )
    issues, _a = _run(doc, rules=rules)
    assert len(issues) == 1
    issue = issues[0]
    assert issue.severity == Severity.INFO
    assert issue.evidence["numeric_conflict"] is True
    assert issue.evidence["conflict"]["sentence_value"] == 45
    assert issue.evidence["conflict"]["source_value"] == 38
    assert issue.evidence["conflict"]["unit"] == "%"


def test_numeric_conflict_requires_shared_term_and_unit() -> None:
    assert numeric_conflict("Efficiency reached 45 % here.", "Efficiency reached 38 % there.")
    assert numeric_conflict("Efficiency reached 45 % here.", "Moisture reached 38 % there.") is None
    assert (
        numeric_conflict("Efficiency reached 45 MW here.", "Efficiency reached 38 % there.") is None
    )
    assert numeric_conflict("Efficiency 38 % or 45 %.", "Efficiency reached 38 % there.") is None


def test_neutral_markers_ignore_years_and_excluded_names() -> None:
    markers = neutral_markers("Data dari CO2 dan Suralaya tahun 2020 serta 3,5 kali.", {"Sari"})
    assert "num:3.5" in markers and "acr:co2" in markers and "name:suralaya" in markers
    assert not any(m == "num:2020" for m in markers)


def test_entries_without_abstract_or_footnote_citations_are_skipped(rules: Path) -> None:
    doc = _doc("Students read printed novels every evening for better sleep (Sari, 2020).")
    profile = load_profile("skripsi", rules)
    empty = _record()
    empty = empty.model_copy(update={"abstract": None})
    assert AbstractGroundingAnalyzer().analyze(doc, profile, {"sari2020": empty}) == []


def test_issue_cap_adds_note(rules: Path) -> None:
    sentence = "Students who read printed novels every evening report calmer dinners (Sari, 2020)."
    doc = _doc("\n\n".join([sentence] * 4))
    profile = load_profile("skripsi", rules)
    profile.thresholds["abstract_grounding_max_issues"] = 2
    analyzer = AbstractGroundingAnalyzer()
    issues = analyzer.analyze(doc, profile, {"sari2020": _record()})
    assert len(issues) == 2
    assert any("2 kalimat lain" in n for n in analyzer.last_notes)


def test_abstract_text_never_reaches_reports(rules: Path, tmp_path: Path) -> None:
    """Pipeline offline dengan abstrak di cache; teks abstrak tidak boleh muncul di laporan."""
    local_rules = tmp_path / "rules"
    shutil.copytree(rules, local_rules)
    profile_path = local_rules / "profiles" / "skripsi.yaml"
    profile_path.write_text(
        profile_path.read_text(encoding="utf8").replace(
            "abstract_grounding: false", "abstract_grounding: true"
        ),
        encoding="utf8",
    )
    manuscript = tmp_path / "n.md"
    manuscript.write_text(
        "# T\n\n## Pembahasan\n\n"
        "Students who read printed novels every evening report calmer dinners (Sari, 2020).\n\n"
        "Hydrogen blending in gas turbine combustors reduces emissions, and the efficiency "
        "of the turbine reached 45 % at full load in the CCGT plant (Sari, 2020).\n\n" + BIB,
        encoding="utf8",
    )
    cache_db = tmp_path / "c.sqlite3"
    LocalCache(cache_db).set_abstract(_record())
    _doc_, report = run_check(manuscript, "skripsi", local_rules, "en", cache_db=cache_db)
    ground = [i for i in report.issues if i.rule_id == "GROUND-002"]
    assert len(ground) == 2 and {i.severity for i in ground} == {Severity.INFO}
    assert report.metrics["abstract_network_requests"] == 0

    buffer = io.StringIO()
    TerminalReporter(Console(file=buffer, width=200, color_system=None)).render(report)
    outputs = [JsonReporter().to_json(report), HtmlReporter().render(report), buffer.getvalue()]
    for output in outputs:
        assert UNIQUE_ABSTRACT_PHRASE not in output
        assert "carbon dioxide emissions" not in output


def test_flag_is_off_by_default_in_all_profiles(rules: Path) -> None:
    for name in ("skripsi", "makalah", "laporan_praktikum"):
        assert load_profile(name, rules).checks.get("abstract_grounding") is False


def test_multi_source_sentence_is_not_flagged_as_unrelated(rules: Path) -> None:
    source = (
        "# T\n\n## Pembahasan\n\nStudents who read printed novels every evening report calmer "
        "dinners (Sari, 2020; Putra, 2019).\n\n"
        + BIB
        + "Putra, B. (2019). Reading habits. Journal. https://doi.org/10.1234/rd\n"
    )
    doc = MarkdownParser().parse_text(source, Path("n.md"), "en")
    issues, _a = _run(doc, rules=rules)
    assert issues == []


def test_sentence_sharing_several_content_terms_is_not_flagged(rules: Path) -> None:
    doc = _doc(
        "Operators of every hydrogen turbine site should schedule combustor inspections "
        "with written checklists and careful oversight (Sari, 2020)."
    )
    issues, _a = _run(doc, rules=rules)
    assert issues == []


def test_uncertain_document_and_sentence_language_never_gets_lexical_score(rules: Path) -> None:
    doc = _doc(
        "Students who read printed novels every evening report calmer dinners (Sari, 2020).",
        lang="auto",
    )
    issues, analyzer = _run(doc, rules=rules)
    assert issues == []
    assert analyzer.last_metrics["abstract_grounding_same_language"] == 0


# ---- v0.2.1: flag CLI --abstract-grounding -------------------------------------------------

_FLAG_BODY = (
    "# T\n\n## Pembahasan\n\n"
    "Students who read printed novels every evening report calmer dinners (Sari, 2020).\n\n" + BIB
)


def _flag_cli(tmp_path: Path, rules: Path, cache_db: Path, *extra: str) -> dict[str, Any]:
    from typer.testing import CliRunner

    from naskah_lint.cli import app

    manuscript = tmp_path / "n.md"
    manuscript.write_text(_FLAG_BODY, encoding="utf8")
    out = tmp_path / "r.json"
    result = CliRunner().invoke(
        app,
        [
            "check", str(manuscript), "--profile", "skripsi", "--lang", "en",
            "--rules-dir", str(rules), "--cache-db", str(cache_db), "--json", str(out), *extra,
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    report: dict[str, Any] = json.loads(out.read_text(encoding="utf8"))
    return report


def test_cli_flag_enables_ground_002_without_touching_profile(rules: Path, tmp_path: Path) -> None:
    profile_path = rules / "profiles" / "skripsi.yaml"
    before = profile_path.read_bytes()
    cache_db = tmp_path / "c.sqlite3"
    LocalCache(cache_db).set_abstract(_record())

    without = _flag_cli(tmp_path, rules, cache_db)
    assert not [i for i in without["issues"] if i["rule_id"] == "GROUND-002"]

    report = _flag_cli(tmp_path, rules, cache_db, "--abstract-grounding")
    ground = [i for i in report["issues"] if i["rule_id"] == "GROUND-002"]
    assert ground and {i["severity"] for i in ground} == {"info"}
    assert report["metrics"]["abstract_network_requests"] == 0
    assert any("--abstract-grounding" in n for n in report["notes"])
    assert any("tanpa --online" in n for n in report["notes"])
    assert profile_path.read_bytes() == before
    assert load_profile("skripsi", rules).checks.get("abstract_grounding") is False


def test_cli_flag_offline_with_empty_cache_is_safe(rules: Path, tmp_path: Path) -> None:
    report = _flag_cli(tmp_path, rules, tmp_path / "kosong.sqlite3", "--abstract-grounding")
    assert not [i for i in report["issues"] if i["rule_id"] == "GROUND-002"]
    assert report["metrics"]["abstract_network_requests"] == 0
    assert report["metrics"]["abstracts_available"] == 0
    assert any("belum ada di cache lokal" in n for n in report["notes"])


def test_cli_help_lists_abstract_grounding_flag() -> None:
    from typer.testing import CliRunner

    from naskah_lint.cli import app

    result = CliRunner().invoke(app, ["check", "--help"], env={"COLUMNS": "200"})
    assert result.exit_code == 0
    assert "--abstract-grounding" in result.output


# ---- Langkah 4.5: nama penulis sitasi sendiri bukan penanda netral -----------------------


def test_neutral_markers_drop_compound_accented_and_institution_author_words() -> None:
    text = "Oktori Ayunku dan Agénor serta Dewan Energi Nasional menemukan CO2 sebesar 61 ton."
    names = {"Oktori", "Ayunku", "Agénor", "Dewan Energi Nasional"}
    markers = neutral_markers(text, names)
    assert not any(m.startswith("name:") for m in markers)  # semua nama penulis tersaring
    assert {"acr:co2", "num:61"} <= markers
    # tanpa pengecualian, nama majemuk dihitung sebagai penanda
    assert any(m.startswith("name:") for m in neutral_markers(text))


def test_neutral_markers_keep_names_that_are_not_authors() -> None:
    markers = neutral_markers("Menurut Handoyo, PLTU Suralaya efisien.", {"Handoyo"})
    assert "name:suralaya" in markers and "name:handoyo" not in markers


def test_author_names_of_every_citation_in_sentence_are_excluded(rules: Path) -> None:
    # Hanya nama penulis (dua sitasi) yang tidak ada di abstrak; sisanya tidak ada penanda netral.
    doc = _doc(
        "Penelitian Handoyo et al. (2024) dan Oktori & Ayunku (2020) membuktikan bahwa "
        "pengaruh tersebut sangat kuat pada banyak wilayah (Sari, 2020).",
        lang="id",
    )
    issues, _a = _run(doc, rules=rules)
    assert issues == []  # < 2 penanda netral setelah nama penulis disaring
