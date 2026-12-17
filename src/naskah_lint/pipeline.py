"""Orchestrates the offline v0.1 pipeline: parser -> analyzers -> AuditReport."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from naskah_lint import __version__
from naskah_lint.analyzers.abstract_fetcher import DEFAULT_MAX_REQUESTS as DEFAULT_ABSTRACT_REQUESTS
from naskah_lint.analyzers.abstract_fetcher import AbstractFetcher
from naskah_lint.analyzers.abstract_grounding import AbstractGroundingAnalyzer
from naskah_lint.analyzers.bib_verifier import DEFAULT_MAX_TITLE_SEARCHES, BibVerifier
from naskah_lint.analyzers.citation_sync import CitationSyncAnalyzer
from naskah_lint.analyzers.internal_grounding import InternalGroundingAnalyzer
from naskah_lint.analyzers.internal_similarity import InternalDuplicationAnalyzer
from naskah_lint.analyzers.slop_linter import SlopLinter
from naskah_lint.config import load_grounding_patterns, load_profile, resolve_rules_dir
from naskah_lint.models.schemas import AuditReport, Document, Issue
from naskah_lint.parsers.base import BaseParser
from naskah_lint.parsers.docx_parser import DocxParser
from naskah_lint.parsers.latex_parser import LatexParser
from naskah_lint.parsers.markdown_parser import MarkdownParser
from naskah_lint.parsers.pdf_parser import PdfParser
from naskah_lint.storage.cache import DEFAULT_CACHE_PATH, LocalCache

STUB_CHECKS: dict[str, str] = {
    "source_grounding": "pencocokan kutipan/angka/rumus ke ./refs/ (v0.3)",
    "similarity": "kemiripan lokal terhadap ./refs/ (v0.3)",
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
        f"Format '{path.suffix or path.name}' tidak dikenali. Didukung: .md, .docx, .pdf "
        "(.tex masih roadmap)."
    )


def run_check(
    path: Path,
    profile: str = "skripsi",
    rules_dir: Path | None = None,
    language: str = "auto",
    *,
    online: bool = False,
    cache_db: Path = DEFAULT_CACHE_PATH,
    abstract_grounding: bool = False,
    title_search: bool = False,
    refs_dir: Path | None = None,
) -> tuple[Document, AuditReport]:
    """Parse `path` and run all implemented analyzers for the given profile.

    ``refs_dir`` (``--refs-dir``) BELUM AKTIF: folder tidak dibaca; bila diisi, laporan
    memuat catatan status yang jujur (pemeriksaan isi PDF/kemiripan belum ada).

    ``title_search=True`` (``--title-search``) menyalakan pencarian judul Crossref/OpenAlex
    untuk entri tanpa DOI pada run ini saja (butuh ``online``); profil YAML tidak diubah.
    Tanpa flag ini entri tanpa DOI tidak pernah dikirim ke jaringan.
    ``abstract_grounding=True`` mengaktifkan ``checks.abstract_grounding`` (GROUND-002) untuk
    run ini saja; berkas YAML profil tidak diubah. Tanpa ``online`` hanya abstrak yang sudah
    ada di cache lokal yang dipakai, dan tidak ada permintaan jaringan.
    """
    rules = resolve_rules_dir(rules_dir)
    config = load_profile(profile, rules)
    document = select_parser(path).parse(path, language)

    issues: list[Issue] = []
    notes: list[str] = []
    metrics: dict[str, Any] = {}
    if refs_dir is not None:
        notes.append(refs_dir_inactive_note(refs_dir))
    if abstract_grounding:
        config.checks["abstract_grounding"] = True
        notes.append(
            "GROUND-002 diaktifkan lewat --abstract-grounding untuk run ini (profil tidak "
            "diubah). Tahap kalibrasi: semua temuan INFO; hanya entri ber-DOI yang punya abstrak."
        )
        if not online:
            notes.append(
                "GROUND-002 tanpa --online: hanya abstrak yang sudah ada di cache lokal yang "
                "dipakai; tidak ada permintaan jaringan."
            )
    # "auto": pakai bahasa yang terdeteksi parser (aturan ID-* tidak jalan pada naskah Inggris);
    # bila detektor ragu, tetap "auto" (semua aturan bahasa, perilaku lama).
    if language in {"auto", ""} and document.language in {"id", "en"}:
        language = document.language
        notes.append(
            f"Bahasa naskah terdeteksi otomatis: {language}. "
            "Gunakan --lang untuk menimpa deteksi ini."
        )

    if config.checks.get("slop_linter", True):
        linter = SlopLinter(rules)
        issues.extend(linter.analyze(document, config, language))
        metrics.update(linter.compute_metrics(document))
    if config.checks.get("citation_sync", True):
        issues.extend(CitationSyncAnalyzer().analyze(document))
    if config.checks.get("grounding_internal", False) or config.checks.get(
        "duplication_internal", False
    ):
        patterns = load_grounding_patterns(config, rules, language)
        if config.checks.get("grounding_internal", False):
            grounding = InternalGroundingAnalyzer(patterns)
            grounding_issues = grounding.analyze(document, config)
            issues.extend(grounding_issues)
            notes.extend(grounding.last_notes)
            metrics["grounding_flagged"] = len(grounding_issues)
        if config.checks.get("duplication_internal", False):
            duplication = InternalDuplicationAnalyzer(patterns)
            duplication_issues = duplication.analyze(document, config)
            issues.extend(duplication_issues)
            notes.extend(duplication.last_notes)
            metrics["duplicate_pairs"] = len(duplication_issues)
    if title_search and not online:
        notes.append(
            "--title-search tanpa --online diabaikan: tidak ada permintaan jaringan; "
            "hanya hasil pencarian judul yang sudah ada di cache lokal yang dipakai."
        )
    if online or config.checks.get("bib_verifier", False):
        verifier = BibVerifier(
            cache=LocalCache(cache_db),
            title_search=title_search and online,
            max_title_searches=int(
                config.thresholds.get("title_search_max_searches", DEFAULT_MAX_TITLE_SEARCHES)
            ),
        )
        bib_result = verifier.verify_with_result(document.bibliography_entries, online=online)
        issues.extend(bib_result.issues)
        notes.extend(bib_result.notes)
        metrics["bib_checked"] = bib_result.checked_count
        metrics["bib_cache_hits"] = bib_result.cache_hits
        metrics["bib_network_queries"] = bib_result.network_queries
        metrics["bib_title_searches"] = bib_result.title_searches
        metrics["bib_title_search_skipped"] = bib_result.title_search_skipped
    if config.checks.get("abstract_grounding", False):
        # Setelah BibVerifier: kandidat berkeyakinan tinggi untuk entri tanpa DOI sudah di-cache.
        # Offline: hanya abstrak yang sudah ada di cache lokal yang dipakai.
        fetcher = AbstractFetcher(
            LocalCache(cache_db),
            max_requests=int(
                config.thresholds.get("abstract_max_requests", DEFAULT_ABSTRACT_REQUESTS)
            ),
        )
        fetched = fetcher.fetch(document.bibliography_entries, online=online)
        grounding_analyzer = AbstractGroundingAnalyzer()
        issues.extend(grounding_analyzer.analyze(document, config, fetched.abstracts))
        notes.extend(fetched.notes)
        notes.extend(grounding_analyzer.last_notes)
        metrics.update(grounding_analyzer.last_metrics)
        metrics["abstracts_available"] = sum(1 for r in fetched.abstracts.values() if r.abstract)
        metrics["abstracts_unavailable"] = fetched.unavailable
        metrics["abstract_cache_hits"] = fetched.cache_hits
        metrics["abstract_network_requests"] = fetched.network_requests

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


def refs_dir_inactive_note(refs_dir: Path) -> str:
    """Catatan status ``--refs-dir``: folder diterima tetapi TIDAK dibaca (belum aktif)."""
    return (
        f"--refs-dir '{refs_dir}' belum aktif: folder ini tidak dibaca. Pemeriksaan isi "
        "sumber (kutipan, angka, rumus) dan kemiripan terhadap PDF belum tersedia "
        "(roadmap v0.3); GROUND-001 hanya memeriksa pola di dalam naskah ini."
    )


def run_verify_refs(
    manuscript: Path,
    *,
    online: bool = False,
    cache_db: Path = DEFAULT_CACHE_PATH,
    refs_dir: Path | None = None,
    title_search: bool = False,
) -> tuple[Document, AuditReport]:
    """Verify bibliography entries in `manuscript` against local cache and Crossref/OpenAlex."""
    document = select_parser(manuscript).parse(manuscript, "auto")
    verifier = BibVerifier(cache=LocalCache(cache_db), title_search=title_search and online)
    bib_result = verifier.verify_with_result(document.bibliography_entries, online=online)
    notes = list(bib_result.notes)
    if title_search and not online:
        notes.append(
            "--title-search tanpa --online diabaikan: tidak ada permintaan jaringan; "
            "hanya hasil pencarian judul yang sudah ada di cache lokal yang dipakai."
        )
    if refs_dir is not None and (refs_dir != Path("refs") or refs_dir.exists()):
        notes.append(refs_dir_inactive_note(refs_dir))
    for warning in document.metadata.get("parse_warnings", []):
        notes.append(f"Parser: {warning}")

    report = AuditReport(
        tool_version=__version__,
        document_path=manuscript,
        profile="verify-refs",
        issues=bib_result.issues,
        notes=notes,
        metrics={
            "bib_checked": bib_result.checked_count,
            "bib_cache_hits": bib_result.cache_hits,
            "bib_network_queries": bib_result.network_queries,
            "bib_network_errors": bib_result.network_errors,
            "bib_title_searches": bib_result.title_searches,
            "bib_title_search_skipped": bib_result.title_search_skipped,
        },
    )
    report.recompute_summary(document)
    return document, report
