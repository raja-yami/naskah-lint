"""Orchestrates the offline v0.1 pipeline: parser -> analyzers -> AuditReport."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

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
    SemanticOptions,
    load_grounding_patterns,
    load_profile,
    resolve_rules_dir,
)
from naskah_lint.models.schemas import AuditReport, Document, DocumentFormat, Issue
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

if TYPE_CHECKING:  # tidak diimpor saat runtime: jalur offline tidak boleh memuat modul LLM
    from naskah_lint.llm.client import LlmClient

STUB_CHECKS: dict[str, str] = {
    "claim_auditor": "audit klaim semantik (v0.4)",
}


class UnsupportedFormatError(ValueError):
    """Raised when no parser handles the file extension."""


class SemanticConfigError(ValueError):
    """Konfigurasi ``--semantic`` ditolak (mis. endpoint remote tanpa opt-in, model kurang)."""


def select_parser(path: Path) -> BaseParser:
    """Return the parser for `path`, or raise UnsupportedFormatError."""
    for parser in (MarkdownParser(), DocxParser(), PdfParser(), LatexParser()):
        if parser.can_parse(path):
            return parser
    raise UnsupportedFormatError(
        f"Format '{path.suffix or path.name}' tidak dikenali. Didukung: .md, .docx, .pdf "
        "(.tex masih roadmap)."
    )


def _summarize_docx_tables(tables: list[dict[str, Any]]) -> dict[str, Any]:
    """Build privacy-safe structural coverage metrics for extracted DOCX body tables."""
    complete = 0
    partial = 0
    failed = 0
    cells_read = 0
    attention: list[dict[str, Any]] = []
    for table in tables:
        status = str(table.get("status", "failed"))
        if status == "complete":
            complete += 1
        elif status == "partial":
            partial += 1
        else:
            failed += 1
        for row in table.get("rows", []):
            for cell in row:
                if cell is not None:
                    cells_read += 1
        if status != "complete":
            attention.append(
                {
                    "ordinal": int(table.get("ordinal", 0)),
                    "reason": str(table.get("reason") or status),
                }
            )
    return {
        "total": len(tables),
        "complete": complete,
        "partial": partial,
        "failed": failed,
        "cells_read": cells_read,
        "attention": attention,
    }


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
    semantic: SemanticOptions | None = None,
    llm_client: LlmClient | None = None,
    report_lang: str = "id",
) -> tuple[Document, AuditReport]:
    """Parse `path` and run all implemented analyzers for the given profile.

    ``semantic`` (``--semantic``) menambahkan audit klaim via LLM (``CLAIM-*``) dan butuh
    ``refs_dir``. Tanpa ``semantic`` tidak ada modul LLM yang diimpor dan tidak ada panggilan
    LLM. Klien dibangun di awal run, sehingga endpoint non-localhost tanpa
    ``allow_remote`` ditolak sebelum pekerjaan lain berjalan (``SemanticConfigError``).
    ``llm_client`` menyuntikkan klien siap pakai (tes); klien itu tidak ditutup di sini.
    ``report_lang`` (``--report-lang``, ``id``/``en``) mengatur bahasa tampilan temuan ``CLAIM-*``
    dan varian prompt penilai (``cjv3`` atau ``cjv3-en``); reporter memakainya untuk UI.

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
    # Gagal cepat: endpoint remote tanpa opt-in ditolak sebelum parsing atau indeks apa pun.
    # ``semantic`` tanpa ``refs_dir`` tidak membangun klien (tidak ada bukti untuk dinilai).
    semantic_client: LlmClient | None = None
    built_here = False
    if semantic is not None and refs_dir is not None:
        semantic_client = llm_client
        if semantic_client is None:
            semantic_client = _build_semantic_client(semantic)
            built_here = True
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
            )
        )

    semantic_ran = False
    if semantic is not None and refs_dir is None:
        notes.append(_semantic_needs_refs_note(report_lang))
    elif semantic is not None and semantic_client is not None and refs_dir is not None:
        try:
            issues.extend(
                _run_semantic_checks(
                    document, config, refs_dir, refs_index_db, semantic, semantic_client,
                    notes, metrics, report_lang,
                )
            )
            semantic_ran = True
        finally:
            if built_here:
                _close_client(semantic_client)
    for name, label in STUB_CHECKS.items():
        if name == "claim_auditor" and semantic_ran:
            continue
        if config.checks.get(name):
            notes.append(
                f"Pemeriksaan '{name}' aktif di profil tetapi belum tersedia, dilewati: {label}."
            )
    if document.format == DocumentFormat.DOCX:
        metrics["docx_tables"] = _summarize_docx_tables(document.metadata.get("tables", []))

    for warning in document.metadata.get("parse_warnings", []):
        notes.append(f"Parser: {warning}")

    report = AuditReport(
        tool_version=__version__,
        document_path=path,
        profile=config.name,
        report_lang="en" if report_lang == "en" else "id",
        issues=issues,
        notes=notes,
        metrics=metrics,
    )
    report.recompute_summary(document)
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
    if not active:
        return []
    found: list[Issue] = []
    try:
        index = RefsIndex(index_db)
        sync = RefsIndexer(index).sync(refs_dir, on_progress=on_progress)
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
    except (sqlite3.Error, OSError) as exc:
        notes.append(
            f"source_grounding/similarity dilewati: indeks '{index_db}' tidak bisa dipakai "
            f"({exc}). Hapus berkas itu lalu jalankan 'naskah-lint index-refs' untuk "
            "membangun ulang."
        )
        return []
    return found


def _semantic_needs_refs_note(lang: str) -> str:
    if lang == "en":
        return (
            "--semantic needs --refs-dir (a folder of source PDFs): the claim audit was skipped "
            "and no LLM call was made."
        )
    return (
        "--semantic butuh --refs-dir (folder PDF sumber): audit klaim dilewati dan tidak ada "
        "panggilan LLM yang dibuat."
    )


def _semantic_active_note(
    lang: str, client: LlmClient, options: SemanticOptions, host: str, is_local: bool
) -> str:
    if lang == "en":
        where = (
            "local (no manuscript text or PDF content leaves this machine)"
            if is_local
            else f"REMOTE at {host} (claim sentences and PDF excerpts are sent to that server)"
        )
        return (
            f"--semantic active: model '{client.model}' ({client.provider}), {where}. Max "
            f"{options.max_claims} claims, {options.timeout:g} s time limit per call. CLAIM-* "
            "findings are questions that help you check the source yourself, not verdicts; "
            "ABSTAIN means the checker chose not to judge."
        )
    where = (
        "lokal (tidak ada data naskah atau PDF yang keluar dari mesin ini)"
        if is_local
        else f"REMOTE di {host} (kalimat klaim dan potongan PDF sumber dikirim ke server itu)"
    )
    return (
        f"--semantic aktif: model '{client.model}' ({client.provider}), {where}. Maks. "
        f"{options.max_claims} klaim, batas waktu {options.timeout:g} detik per panggilan. "
        "Temuan CLAIM-* adalah pertanyaan untuk memeriksa sumber sendiri, bukan vonis; "
        "ABSTAIN berarti alat memilih tidak menilai."
    )


def _semantic_unavailable_note(lang: str, detail: str) -> str:
    extra = f": {detail}" if detail else ""
    if lang == "en":
        return (
            f"The LLM server or model could not be used{extra}. Every claim with retrieved "
            "evidence is reported as ABSTAIN without any LLM call."
        )
    return (
        f"Server atau model LLM tidak bisa dipakai{extra}. Semua klaim berbukti dilaporkan "
        "ABSTAIN tanpa panggilan LLM."
    )


def _build_semantic_client(options: SemanticOptions) -> LlmClient:
    """Bangun klien LLM dari ``options`` (impor malas); remote butuh ``allow_remote``.

    Kunci API hanya dibaca dari env ``NASKAH_LINT_LLM_API_KEY`` oleh ``build_client``.
    """
    from naskah_lint.llm.client import LlmError
    from naskah_lint.llm.factory import DEFAULT_MODEL, build_client

    model = options.model
    if model is None:
        if options.provider == "openai":
            raise SemanticConfigError(
                "--semantic-model wajib diisi untuk --semantic-provider openai "
                "(mis. nama model di server Anda)."
            )
        model = DEFAULT_MODEL
    try:
        return build_client(
            options.provider,
            model,
            options.base_url,
            allow_remote=options.allow_remote,
            timeout=options.timeout,
        )
    except LlmError as exc:
        raise SemanticConfigError(str(exc)) from exc


def _close_client(client: LlmClient) -> None:
    """Tutup koneksi HTTP klien bawaan factory (klien tiruan tidak punya gateway)."""
    gateway = getattr(client, "gateway", None)
    close = getattr(gateway, "close", None)
    if callable(close):
        close()


def _client_host(client: LlmClient) -> tuple[str, bool]:
    """Host endpoint klien dan apakah itu loopback; klien tanpa gateway dianggap lokal."""
    gateway = getattr(client, "gateway", None)
    base_url = getattr(gateway, "base_url", None)
    if not isinstance(base_url, str):
        return "-", True
    return urlsplit(base_url).hostname or "-", bool(getattr(gateway, "is_local", True))


def _run_semantic_checks(
    document: Document,
    config: ProfileConfig,
    refs_dir: Path,
    index_db: Path,
    options: SemanticOptions,
    client: LlmClient,
    notes: list[str],
    metrics: dict[str, Any],
    report_lang: str = "id",
) -> list[Issue]:
    """Jalankan ``ClaimAuditor`` (``CLAIM-*``) atas indeks ``refs_dir`` (impor LLM malas di sini).

    Retrieval bukti memakai indeks lokal yang sama dengan ``source_grounding``. Galat indeks atau
    server LLM yang tak terjangkau dicatat di notes dan tidak menghentikan audit.
    """
    from naskah_lint.analyzers.claim_auditor import ClaimAuditor
    from naskah_lint.analyzers.claim_judge import ClaimJudge
    from naskah_lint.analyzers.claim_retrieval import LexicalRetriever
    from naskah_lint.analyzers.claim_translate import LlmQueryTranslator
    from naskah_lint.storage.semantic_cache import SemanticCache

    if not refs_dir.is_dir():
        notes.append(f"--semantic dilewati: folder referensi '{refs_dir}' tidak ada.")
        return []
    try:
        index = RefsIndex(index_db)
        RefsIndexer(index).sync(refs_dir)  # inkremental: berkas tak berubah dilewati
        resolver = RefsResolver(index, refs_dir)
    except (sqlite3.Error, OSError) as exc:
        notes.append(
            f"--semantic dilewati: indeks '{index_db}' tidak bisa dipakai ({exc}). Hapus berkas "
            "itu lalu jalankan 'naskah-lint index-refs' untuk membangun ulang."
        )
        return []

    host, is_local = _client_host(client)
    notes.append(_semantic_active_note(report_lang, client, options, host, is_local))

    health = client.health()
    llm_available = health.usable
    if not llm_available:
        notes.append(_semantic_unavailable_note(report_lang, health.detail))

    lang = "en" if report_lang == "en" else "id"
    cache = SemanticCache(options.db_path)
    translator = LlmQueryTranslator(client, cache)
    retriever = LexicalRetriever(index, translator=translator)
    judge = ClaimJudge(client, cache, reason_lang=lang)
    auditor = ClaimAuditor(index, resolver, retriever, judge, report_lang=lang)
    found = auditor.analyze(
        document, config, max_claims=options.max_claims, llm_available=llm_available
    )
    notes.extend(auditor.last_notes)
    metrics.update(auditor.last_metrics)
    metrics["semantic_model"] = client.model_id
    metrics["semantic_remote"] = not is_local
    metrics["semantic_translate_calls"] = translator.stats["llm_calls"]
    metrics["semantic_prompt_version"] = judge.prompt_version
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
