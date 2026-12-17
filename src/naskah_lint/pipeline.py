"""Orchestrates the offline v0.1 pipeline: parser -> analyzers -> AuditReport."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from naskah_lint import __version__
from naskah_lint.analyzers.citation_sync import CitationSyncAnalyzer
from naskah_lint.analyzers.slop_linter import SlopLinter
from naskah_lint.config import load_profile, resolve_rules_dir
from naskah_lint.models.schemas import AuditReport, Document, Issue
from naskah_lint.parsers.base import BaseParser
from naskah_lint.parsers.docx_parser import DocxParser
from naskah_lint.parsers.latex_parser import LatexParser
from naskah_lint.parsers.markdown_parser import MarkdownParser
from naskah_lint.parsers.pdf_parser import PdfParser

STUB_CHECKS: dict[str, str] = {
    "bib_verifier": "verifikasi DOI/judul via Crossref & OpenAlex (Tahap B, v0.1)",
    "source_grounding": "pencocokan kutipan/angka/rumus ke ./refs/ (v0.2)",
    "similarity": "kemiripan lokal terhadap ./refs/ (v0.2)",
    "claim_auditor": "audit klaim semantik (v0.3)",
}


class UnsupportedFormatError(ValueError):
    """Raised when no parser handles the file extension."""


def select_parser(path: Path) -> BaseParser:
    """Return the parser for `path`, or raise UnsupportedFormatError."""
    for parser in (MarkdownParser(), DocxParser(), PdfParser(), LatexParser()):
        if parser.can_parse(path):
            return parser
    raise UnsupportedFormatError(
        f"Format '{path.suffix or path.name}' tidak dikenali. Didukung: .md, .docx "
        "(.pdf dan .tex masih roadmap)."
    )


def run_check(
    path: Path,
    profile: str = "skripsi",
    rules_dir: Path | None = None,
    language: str = "auto",
) -> tuple[Document, AuditReport]:
    """Parse `path` and run all implemented offline analyzers for the given profile."""
    rules = resolve_rules_dir(rules_dir)
    config = load_profile(profile, rules)
    document = select_parser(path).parse(path, language)

    issues: list[Issue] = []
    notes: list[str] = []
    metrics: dict[str, Any] = {}

    if config.checks.get("slop_linter", True):
        linter = SlopLinter(rules)
        issues.extend(linter.analyze(document, config, language))
        metrics.update(linter.compute_metrics(document))
    if config.checks.get("citation_sync", True):
        issues.extend(CitationSyncAnalyzer().analyze(document))

    for name, label in STUB_CHECKS.items():
        if config.checks.get(name):
            notes.append(
                f"Pemeriksaan '{name}' aktif di profil tetapi belum tersedia, dilewati: {label}."
            )
    for warning in document.metadata.get("parse_warnings", []):
        notes.append(f"Parser: {warning}")

    report = AuditReport(
        tool_version=__version__,
        document_path=path,
        profile=config.name,
        issues=issues,
        notes=notes,
        metrics=metrics,
    )
    report.recompute_summary(document)
    return document, report
