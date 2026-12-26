"""Orchestrates the offline v0.1 pipeline: parser -> analyzers -> AuditReport."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from naskah_lint import __version__
from naskah_lint.analyzers.abstract_fetcher import DEFAULT_MAX_REQUESTS as DEFAULT_ABSTRACT_REQUESTS
from naskah_lint.analyzers.abstract_fetcher import AbstractFetcher
from naskah_lint.analyzers.abstract_grounding import AbstractGroundingAnalyzer
from naskah_lint.analyzers.bib_verifier import DEFAULT_MAX_TITLE_SEARCHES, BibVerifier
from naskah_lint.analyzers.citation_sync import CitationSyncAnalyzer
from naskah_lint.analyzers.internal_grounding import InternalGroundingAnalyzer
from naskah_lint.analyzers.internal_similarity import InternalDuplicationAnalyzer
from naskah_lint.analyzers.similarity import LocalSimilarityAnalyzer
from naskah_lint.analyzers.slop_linter import SlopLinter
from naskah_lint.analyzers.source_grounding import SourceGroundingAnalyzer
from naskah_lint.config import (
    ProfileConfig,
    load_grounding_patterns,
    load_profile,
    resolve_rules_dir,
)
from naskah_lint.models.schemas import AuditReport, Document, Issue
from naskah_lint.parsers.base import BaseParser
from naskah_lint.parsers.docx_parser import DocxParser
from naskah_lint.parsers.latex_parser import LatexParser
from naskah_lint.parsers.markdown_parser import MarkdownParser
from naskah_lint.parsers.pdf_parser import PdfParser
from naskah_lint.storage.cache import DEFAULT_CACHE_PATH, LocalCache
from naskah_lint.storage.refs_index import (
    DEFAULT_REFS_INDEX_PATH,
    IndexStats,
    RefsIndex,
    SourceDoc,
)
from naskah_lint.storage.refs_indexer import DiskDiff, ProgressCallback, RefsIndexer, SyncResult
from naskah_lint.storage.refs_resolver import RefsResolver, Resolution

STUB_CHECKS: dict[str, str] = {
    "claim_auditor": "audit klaim semantik (v0.4)",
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


@dataclass
class _ExportContext:
    index: RefsIndex | None = None
    resolver: RefsResolver | None = None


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
    refs_index_db: Path = DEFAULT_REFS_INDEX_PATH,
    on_refs_progress: ProgressCallback | None = None,
    export_handoff: Path | None = None,
    export_max_claims: int = 40,
    strict_privacy: bool = False,
) -> tuple[Document, AuditReport]:
    """Parse `path` and run all implemented analyzers for the given profile.

    ``refs_dir`` (``--refs-dir``) mengaktifkan ``source_grounding`` (``GROUND-003`` kutipan
    langsung, ``GROUND-004`` angka) dan ``similarity`` (``SIM-002`` kemiripan teks lokal):
    indeks ``refs_index_db`` disinkronkan sekali secara inkremental lebih dulu (berkas yang
    tidak berubah dilewati). Kutipan dan angka pada kalimat bersitasi dicocokkan ke PDF sumber
    yang terpetakan; kemiripan dihitung terhadap SEMUA PDF berstatus ``ok`` di indeks, disitir
    atau tidak. Tanpa ``refs_dir`` tidak ada berkas indeks yang disentuh.

    ``title_search=True`` (``--title-search``) menyalakan pencarian judul Crossref/OpenAlex
    untuk entri tanpa DOI pada run ini saja (butuh ``online``); profil YAML tidak diubah.
    Tanpa flag ini entri tanpa DOI tidak pernah dikirim ke jaringan.
    ``abstract_grounding=True`` mengaktifkan ``checks.abstract_grounding`` (GROUND-002) untuk
    run ini saja; berkas YAML profil tidak diubah. Tanpa ``online`` hanya abstrak yang sudah
    ada di cache lokal yang dipakai, dan tidak ada permintaan jaringan.
    """
    export = _ExportContext() if export_handoff is not None else None
    if export_handoff is not None:
        if online or export_max_claims < 0:
            raise ValueError("Ekspor harus offline dengan batas nonnegatif.")
        if export_handoff.exists() or export_handoff.is_symlink():
            raise ValueError("Tujuan handoff sudah ada.")
        if any(
            db.resolve().is_relative_to(export_handoff.resolve())
            for db in (cache_db, refs_index_db)
        ):
            raise ValueError("Cache dan indeks harus di luar paket.")
    rules = resolve_rules_dir(rules_dir)
    config = load_profile(profile, rules)
    document = select_parser(path).parse(path, language)

    issues: list[Issue] = []
    notes: list[str] = []
    metrics: dict[str, Any] = {}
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

    if refs_dir is not None:
        issues.extend(
            _run_refs_checks(
                document,
                config,
                refs_dir,
                refs_index_db,
                notes,
                metrics,
                on_progress=on_refs_progress,
                export=export,
            )
        )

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
    if export_handoff is not None and export is not None:
        from naskah_lint.reporters.handoff import write_handoff

        try:
            write_handoff(
                export_handoff,
                document,
                report,
                config,
                export.index,
                export.resolver,
                index_error=refs_dir is not None and export.index is None,
                max_claims=export_max_claims,
                strict_privacy=strict_privacy,
            )
        except OSError:
            raise ValueError("Gagal menulis paket handoff.") from None
    return document, report


def refs_dir_inactive_note(refs_dir: Path) -> str:
    """Catatan status ``--refs-dir`` pada ``verify-refs``: folder diterima tetapi TIDAK dibaca."""
    return (
        f"--refs-dir '{refs_dir}' belum aktif pada 'verify-refs': folder ini tidak dibaca. "
        "Pemeriksaan kutipan langsung, angka, dan kemiripan terhadap PDF sudah aktif di "
        "'check --refs-dir'; 'verify-refs' hanya memverifikasi metadata daftar pustaka."
    )


def _sync_summary(refs_dir: Path, result: SyncResult) -> str:
    parts = [
        f"{result.scanned} PDF dipindai",
        f"{result.added} baru",
        f"{result.updated} diperbarui",
        f"{result.renamed} diganti nama",
        f"{result.removed} dihapus dari indeks",
        f"{result.unchanged} tidak berubah (dilewati)",
    ]
    return f"Indeks ./refs/ disinkronkan dari '{refs_dir}': " + ", ".join(parts) + "."


def _run_refs_checks(
    document: Document,
    config: ProfileConfig,
    refs_dir: Path,
    index_db: Path,
    notes: list[str],
    metrics: dict[str, Any],
    *,
    on_progress: ProgressCallback | None,
    export: _ExportContext | None = None,
) -> list[Issue]:
    """Sinkronkan indeks ``refs_dir`` sekali, lalu jalankan ``source_grounding`` dan ``similarity``.

    Galat indeks ditulis ke notes dan tidak menghentikan audit.
    """
    if not refs_dir.is_dir():
        notes.append(
            f"--refs-dir '{refs_dir}' bukan folder yang ada: source_grounding dan similarity "
            "dilewati. Tidak ada berkas yang dibaca."
        )
        return []
    grounding_on = config.checks.get("source_grounding", True)
    similarity_on = config.checks.get("similarity", True)
    active: list[str] = []
    if grounding_on:
        active.append("source_grounding (GROUND-003 kutipan langsung, GROUND-004 angka)")
    if similarity_on:
        active.append("similarity (SIM-002 kemiripan teks lokal)")
    disabled = [
        f"{name} dinonaktifkan oleh profil"
        for name, on in (("source_grounding", grounding_on), ("similarity", similarity_on))
        if not on
    ]
    if active:
        status = "aktif untuk " + " dan ".join(active)
        if disabled:
            status += "; " + ", ".join(disabled)
    else:
        status = "tidak ada pemeriksaan yang aktif: " + ", ".join(disabled)
    notes.append(
        f"--refs-dir '{refs_dir}' {status}. Semuanya 100% lokal dan hanya petunjuk untuk "
        "ditinjau, bukan penilaian plagiarisme; alat ini tidak menggantikan Turnitin/iThenticate."
    )
    if not active and export is None:
        return []
    found: list[Issue] = []
    try:
        index = RefsIndex(index_db)
        # Indeks menyimpan path relatif. Nama, ukuran, dan mtime bisa sama di folder lain.
        sync = RefsIndexer(index).sync(refs_dir, force=export is not None, on_progress=on_progress)
        notes.append(_sync_summary(refs_dir, sync))
        notes.extend(sync.info_messages())
        metrics["refs_scanned"] = sync.scanned
        metrics["refs_reindexed"] = sync.added + sync.updated
        metrics["refs_unchanged"] = sync.unchanged
        resolver = RefsResolver(index, refs_dir)
        notes.extend(resolver.warnings)
        if grounding_on:
            grounding = SourceGroundingAnalyzer(index, resolver)
            found.extend(grounding.analyze(document, config))
            notes.extend(grounding.last_notes)
            metrics.update(grounding.last_metrics)
        if similarity_on:
            similarity = LocalSimilarityAnalyzer(index, resolver)
            found.extend(similarity.analyze(document, config))
            notes.extend(similarity.last_notes)
            metrics.update(similarity.last_metrics)
            metrics["similarity_engine"] = index.engine
        if export is not None:
            export.index, export.resolver = index, resolver
    except (sqlite3.Error, OSError) as exc:
        notes.append(
            f"source_grounding/similarity dilewati: indeks '{index_db}' tidak bisa dipakai "
            f"({exc}). Hapus berkas itu lalu jalankan 'naskah-lint index-refs' untuk "
            "membangun ulang."
        )
        return []
    return found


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


class MappingRow(BaseModel):
    """Satu entri pustaka naskah beserta hasil pemetaannya ke dokumen di indeks."""

    model_config = ConfigDict(extra="forbid")

    key: str | None
    title: str | None
    resolution: Resolution


class RefsStatus(BaseModel):
    """Keadaan indeks korpus ``./refs/`` (dibaca saja, tidak menulis indeks)."""

    model_config = ConfigDict(extra="forbid")

    index_path: Path
    refs_dir: Path
    stats: IndexStats
    docs: list[SourceDoc] = Field(default_factory=list)
    diff: DiskDiff | None = None
    mapping: list[MappingRow] | None = None
    warnings: list[str] = Field(default_factory=list)


def run_index_refs(
    refs_dir: Path = Path("refs"),
    index_db: Path = DEFAULT_REFS_INDEX_PATH,
    *,
    force: bool = False,
    on_progress: ProgressCallback | None = None,
    use_fts: bool | None = None,
) -> tuple[SyncResult, IndexStats]:
    """Bangun/perbarui indeks PDF lokal ``refs_dir`` (100% lokal, tanpa jaringan)."""
    index = RefsIndex(index_db, use_fts=use_fts)
    result = RefsIndexer(index).sync(refs_dir, force=force, on_progress=on_progress)
    return result, index.stats()


def run_refs_status(
    refs_dir: Path = Path("refs"),
    index_db: Path = DEFAULT_REFS_INDEX_PATH,
    *,
    manuscript: Path | None = None,
) -> RefsStatus:
    """Baca status indeks; dengan ``manuscript``, petakan entri pustakanya ke dokumen indeks.

    ``FileNotFoundError`` bila indeks belum ada (tidak pernah membuat berkas indeks baru).
    """
    index = RefsIndex(index_db)
    if not index.exists():
        raise FileNotFoundError(f"Indeks belum ada: {index_db}. Jalankan 'naskah-lint index-refs'.")
    warnings: list[str] = []
    diff: DiskDiff | None = None
    if refs_dir.is_dir():
        diff = RefsIndexer(index).diff(refs_dir)
    else:
        warnings.append(
            f"Folder referensi tidak ditemukan: {refs_dir}; selisih dengan disk dilewati."
        )
    mapping: list[MappingRow] | None = None
    if manuscript is not None:
        document = select_parser(manuscript).parse(manuscript, "auto")
        resolver = RefsResolver(index, refs_dir if refs_dir.is_dir() else None)
        warnings.extend(resolver.warnings)
        mapping = [
            MappingRow(key=entry.citation_key, title=entry.title, resolution=resolution)
            for entry, resolution in resolver.resolve_all(document.bibliography_entries)
        ]
    return RefsStatus(
        index_path=index_db,
        refs_dir=refs_dir,
        stats=index.stats(),
        docs=index.list_docs(),
        diff=diff,
        mapping=mapping,
        warnings=warnings,
    )
