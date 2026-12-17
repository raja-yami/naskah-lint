"""Bibliography verifier querying open academic APIs (Crossref and OpenAlex)."""

from __future__ import annotations

import re
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx
from rapidfuzz import fuzz

from naskah_lint import net
from naskah_lint.doi import normalize_doi
from naskah_lint.models.schemas import Citation, Issue, IssueCategory, Severity
from naskah_lint.storage.cache import LocalCache, build_metadata_cache_key

CROSSREF_API_BASE = "https://api.crossref.org/works"
OPENALEX_API_BASE = "https://api.openalex.org/works"

# Bawaan tanpa email; NASKAH_LINT_MAILTO (env) menambahkan "mailto:" saat klien dibuat.
DEFAULT_USER_AGENT = net.user_agent()

# Kebijakan HTTP (v0.3): 4 permintaan/detik/layanan di bawah batas publik Crossref dan OpenAlex.
DEFAULT_MAX_REQUESTS = 300
DEFAULT_MIN_INTERVAL = 0.25
DEFAULT_MAX_RETRIES = 2
RETRY_STATUSES = frozenset({429, 502, 503, 504})

_TITLE_MIN_CANDIDATE_SCORE = 55.0
_TITLE_MATCH_THRESHOLD = 75.0
_AUTHOR_MATCH_THRESHOLD = 75.0


def _build_ssl_context() -> ssl.SSLContext:
    """Create an SSL context using the OS CA store via truststore when available."""
    return net.build_ssl_context()


@dataclass
class VerificationResult:
    """Aggregated issues and operational notes from a bibliography verification run."""

    issues: list[Issue] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    checked_count: int = 0
    cache_hits: int = 0
    network_queries: int = 0
    network_errors: int = 0
    unverified: int = 0  # dihentikan breaker/anggaran (bagian dari network_errors)
    budget_skipped: int = 0


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower())).strip()


def _extract_surname(author: str) -> str:
    cleaned = author.strip()
    if not cleaned:
        return ""
    if "," in cleaned:
        return cleaned.split(",", 1)[0].strip().lower()
    parts = cleaned.split()
    return parts[-1].strip(".,").lower() if parts else ""


def _extract_crossref_year(work: dict[str, Any]) -> int | None:
    for field_name in ("published-print", "published-online", "issued", "created"):
        block = work.get(field_name)
        if not isinstance(block, dict):
            continue
        date_parts = block.get("date-parts")
        if (
            isinstance(date_parts, list)
            and date_parts
            and isinstance(date_parts[0], list)
            and date_parts[0]
        ):
            year_val = date_parts[0][0]
            if isinstance(year_val, int):
                return year_val
    return None


def _extract_crossref_authors(work: dict[str, Any]) -> list[str]:
    authors: list[str] = []
    raw_authors = work.get("author")
    if not isinstance(raw_authors, list):
        return authors
    for item in raw_authors:
        if not isinstance(item, dict):
            continue
        family = str(item.get("family") or "").strip()
        given = str(item.get("given") or "").strip()
        name = str(item.get("name") or "").strip()
        if family and given:
            authors.append(f"{given} {family}")
        elif family:
            authors.append(family)
        elif name:
            authors.append(name)
    return authors


def _normalize_crossref_work(work: dict[str, Any]) -> dict[str, Any]:
    raw_titles = work.get("title")
    title = ""
    if isinstance(raw_titles, list) and raw_titles:
        title = str(raw_titles[0]).strip()
    elif isinstance(raw_titles, str):
        title = raw_titles.strip()

    doi_raw = work.get("DOI")
    doi = normalize_doi(str(doi_raw)) if doi_raw else None
    return {
        "status": "found",
        "source": "crossref",
        "title": title or None,
        "authors": _extract_crossref_authors(work),
        "year": _extract_crossref_year(work),
        "doi": doi,
    }


def _normalize_openalex_work(work: dict[str, Any]) -> dict[str, Any]:
    title_raw = work.get("title") or work.get("display_name")
    title = str(title_raw).strip() if title_raw else None

    doi_raw = work.get("doi")
    doi = normalize_doi(str(doi_raw)) if doi_raw else None

    year_raw = work.get("publication_year")
    year = int(year_raw) if isinstance(year_raw, int) else None

    authors: list[str] = []
    authorships = work.get("authorships")
    if isinstance(authorships, list):
        for item in authorships:
            if not isinstance(item, dict):
                continue
            author_obj = item.get("author")
            if isinstance(author_obj, dict):
                display_name = str(author_obj.get("display_name") or "").strip()
                if display_name:
                    authors.append(display_name)

    return {
        "status": "found",
        "source": "openalex",
        "title": title,
        "authors": authors,
        "year": year,
        "doi": doi,
        "openalex_id": str(work.get("id") or "") or None,
    }


@dataclass
class _Probe:
    """Jawaban satu layanan: ``payload`` (found/not_found) atau ``error`` (belum terverifikasi)."""

    payload: dict[str, Any] | None = None
    error: str | None = None
    stopped: bool = False  # True bila dihentikan breaker/anggaran, bukan galat sesaat

    @property
    def found(self) -> bool:
        return self.payload is not None and self.payload.get("status") == "found"

    @property
    def not_found(self) -> bool:
        return self.payload is not None and self.payload.get("status") == "not_found"


def default_policy(
    *,
    max_requests: int | None = DEFAULT_MAX_REQUESTS,
    min_interval: float = DEFAULT_MIN_INTERVAL,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> net.HttpPolicy:
    """Kebijakan HTTP BibVerifier: retry 429/502/503/504, jitter, throttle, dan anggaran."""
    return net.HttpPolicy(
        max_retries=max(0, max_retries),
        base_delay=1.0,
        max_delay=30.0,
        jitter=0.25,
        min_interval=max(0.0, min_interval),
        max_requests=max_requests,
        retry_statuses=RETRY_STATUSES,
    )


class BibVerifier:
    """Verifies DOI, title, author, and publication year via Crossref and OpenAlex.

    Semua permintaan HTTP lewat ``net.HttpGateway`` (backoff, throttle, anggaran, dan circuit
    breaker per layanan). Entri yang tidak sempat diverifikasi karena layanan dihentikan atau
    anggaran habis dilaporkan sebagai ``BIB-000`` (INFO) dan tidak di-cache.
    """

    def __init__(
        self,
        cache: LocalCache | None = None,
        client: httpx.Client | None = None,
        timeout: float = net.DEFAULT_TIMEOUT,
        user_agent: str | None = None,
        *,
        max_requests: int | None = DEFAULT_MAX_REQUESTS,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        max_retries: int = DEFAULT_MAX_RETRIES,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cache = cache if cache is not None else LocalCache()
        self._client = client
        self.timeout = timeout
        self.user_agent = user_agent or net.user_agent()
        self.last_notes: list[str] = []
        self._policy = default_policy(
            max_requests=max_requests, min_interval=min_interval, max_retries=max_retries
        )
        self._sleep = sleep
        self._clock = clock
        self._gateway = self._new_gateway()

    def _new_gateway(self) -> net.HttpGateway:
        return net.HttpGateway(self._policy, sleep=self._sleep, clock=self._clock)

    def verify_entries(
        self,
        entries: list[Citation],
        *,
        online: bool = False,
    ) -> list[Issue]:
        """Check bibliography entries against cached or live Crossref/OpenAlex metadata."""
        result = self.verify_with_result(entries, online=online)
        return result.issues

    def verify_with_result(
        self,
        entries: list[Citation],
        *,
        online: bool = False,
    ) -> VerificationResult:
        """Check bibliography entries and return both issues and operational notes."""
        result = VerificationResult()
        if not entries:
            self.last_notes = []
            return result

        self._gateway = self._new_gateway()  # anggaran dan breaker berlaku per run
        client = self._client
        owns_client = False
        if online and client is None:
            client = net.make_client(self.timeout, self.user_agent)
            owns_client = True

        try:
            for entry in entries:
                self._verify_single(entry, online=online, client=client, result=result)
        finally:
            if owns_client and client is not None:
                client.close()

        stopped = dict(self._gateway.stopped)
        if result.network_errors > 0:
            result.notes.append(
                f"BibVerifier: {result.network_errors} entri tidak terverifikasi karena "
                "kendala jaringan/timeout/rate-limit/layanan dihentikan (tidak di-cache)."
            )
        for reason in stopped.values():
            result.notes.append(f"BibVerifier: {reason}; sisa entri tidak dicek ke layanan itu.")
        if result.budget_skipped:
            result.notes.append(
                f"BibVerifier: anggaran {self._policy.max_requests} permintaan per run habis; "
                f"{result.budget_skipped} entri ditunda ke run berikutnya (hasil cache dipakai)."
            )
        if not online and result.checked_count < len(entries):
            skipped = len(entries) - result.checked_count
            result.notes.append(
                f"BibVerifier (mode offline): {skipped} dari {len(entries)} entri daftar pustaka "
                "belum ada di cache lokal. Jalankan dengan --online untuk mengecek "
                "Crossref/OpenAlex."
            )

        self.last_notes = list(result.notes)
        return result

    def _verify_single(
        self,
        entry: Citation,
        *,
        online: bool,
        client: httpx.Client | None,
        result: VerificationResult,
    ) -> None:
        key = build_metadata_cache_key(
            doi=entry.doi,
            title=entry.title or entry.raw_text,
            authors=entry.authors,
            year=entry.year,
        )
        cached = self.cache.get_metadata(key)
        if cached is not None:
            result.cache_hits += 1
            result.checked_count += 1
            result.issues.extend(self._compare_entry_with_metadata(entry, cached))
            return

        if not online or client is None:
            return

        if not entry.doi and not entry.title and len(entry.raw_text.strip()) < 15:
            return

        if self._gateway.budget_exhausted:
            result.budget_skipped += 1
            result.network_errors += 1
            result.unverified += 1
            result.issues.append(
                self._unverified_issue(
                    entry,
                    f"anggaran {self._policy.max_requests} permintaan per run habis",
                    stopped=True,
                )
            )
            return

        before = self._gateway.requests
        probe = self._lookup_online(entry, client)
        if self._gateway.requests > before:
            result.network_queries += 1
        if probe.error is not None:
            result.network_errors += 1
            if probe.stopped:
                result.unverified += 1
            result.issues.append(self._unverified_issue(entry, probe.error, stopped=probe.stopped))
            return

        if probe.payload is not None:
            self.cache.set_metadata(key, probe.payload)
            result.checked_count += 1
            result.issues.extend(self._compare_entry_with_metadata(entry, probe.payload))

    @staticmethod
    def _unverified_issue(entry: Citation, reason: str, *, stopped: bool) -> Issue:
        """BIB-000 (INFO) untuk entri yang tidak bisa diverifikasi; tidak pernah di-cache."""
        if stopped:
            message = f"Tidak terverifikasi: {reason}."
            suggestion = (
                "Layanan membatasi laju, menolak akses, atau anggaran run habis. Ulangi nanti "
                "(hasil tidak disimpan di cache) atau periksa entri ini secara manual."
            )
        else:
            message = f"Gagal menghubungi API referensi untuk entri ini: {reason}"
            suggestion = "Periksa koneksi internet atau coba ulangi nanti."
        return Issue(
            rule_id="BIB-000",
            category=IssueCategory.BIB_VERIFICATION,
            severity=Severity.INFO,
            message=message,
            location=entry.location,
            excerpt=entry.raw_text[:160],
            suggestion=suggestion,
        )

    def _lookup_online(self, entry: Citation, client: httpx.Client) -> _Probe:
        """Query Crossref first, falling back to OpenAlex on miss or error.

        ``not_found`` hanya dikembalikan bila KEDUA layanan menjawab not_found. Bila salah satu
        gagal atau dihentikan, hasilnya "tidak terverifikasi" (tidak boleh jadi "tidak ada").
        """
        crossref = self._query_crossref(entry, client)
        if crossref.found:
            return crossref
        openalex = self._query_openalex(entry, client)
        if openalex.found:
            return openalex

        failed = [p for p in (crossref, openalex) if p.error is not None]
        if failed:
            return _Probe(
                error="; ".join(str(p.error) for p in failed),
                stopped=any(p.stopped for p in failed),
            )
        return _Probe(
            payload={
                "status": "not_found",
                "source": "crossref+openalex",
                "queried_doi": normalize_doi(entry.doi) if entry.doi else None,
            }
        )

    def _error_probe(self, service: str) -> _Probe:
        return _Probe(error=f"{service}: {self._gateway.last_error or 'galat tak dikenal'}")

    def _query_crossref(self, entry: Citation, client: httpx.Client) -> _Probe:
        gateway = self._gateway
        not_found = _Probe(payload={"status": "not_found", "source": "crossref"})
        try:
            if entry.doi:
                doi = normalize_doi(entry.doi)
                data = gateway.get_json(
                    client,
                    f"{CROSSREF_API_BASE}/{quote(doi, safe='')}",
                    net.crossref_params(),
                    "Crossref",
                )
                if data is None:
                    return not_found
                if data is net.FAILED:
                    return self._error_probe("Crossref")
                msg = data.get("message") if isinstance(data, dict) else None
                if isinstance(msg, dict):
                    return _Probe(payload=_normalize_crossref_work(msg))
                return not_found

            query_text = self._build_search_query(entry)
            if not query_text:
                return not_found
            data = gateway.get_json(
                client,
                CROSSREF_API_BASE,
                {"query.bibliographic": query_text, "rows": "3", **net.crossref_params()},
                "Crossref",
            )
            if data is None:
                return not_found
            if data is net.FAILED:
                return self._error_probe("Crossref")
            message = data.get("message") if isinstance(data, dict) else None
            items = message.get("items", []) if isinstance(message, dict) else []
            if not isinstance(items, list) or not items:
                return not_found
            candidates = [_normalize_crossref_work(w) for w in items if isinstance(w, dict)]
            best = self._select_best_candidate(entry, candidates)
            return _Probe(payload=best) if best is not None else not_found
        except net.ServiceStopped as stop:
            return _Probe(error=stop.reason, stopped=True)

    def _query_openalex(self, entry: Citation, client: httpx.Client) -> _Probe:
        gateway = self._gateway
        not_found = _Probe(payload={"status": "not_found", "source": "openalex"})
        try:
            if entry.doi:
                doi = normalize_doi(entry.doi)
                data = gateway.get_json(
                    client,
                    f"{OPENALEX_API_BASE}/https://doi.org/{quote(doi, safe='')}",
                    net.openalex_params(),
                    "OpenAlex",
                )
                if data is None:
                    return not_found
                if data is net.FAILED:
                    return self._error_probe("OpenAlex")
                if isinstance(data, dict) and data.get("id"):
                    return _Probe(payload=_normalize_openalex_work(data))
                return not_found

            query_text = self._build_search_query(entry)
            if not query_text:
                return not_found
            data = gateway.get_json(
                client,
                OPENALEX_API_BASE,
                {"search": query_text, "per-page": "3", **net.openalex_params()},
                "OpenAlex",
            )
            if data is None:
                return not_found
            if data is net.FAILED:
                return self._error_probe("OpenAlex")
            items = data.get("results", []) if isinstance(data, dict) else []
            if not isinstance(items, list) or not items:
                return not_found
            candidates = [_normalize_openalex_work(w) for w in items if isinstance(w, dict)]
            best = self._select_best_candidate(entry, candidates)
            return _Probe(payload=best) if best is not None else not_found
        except net.ServiceStopped as stop:
            return _Probe(error=stop.reason, stopped=True)

    def _build_search_query(self, entry: Citation) -> str:
        parts: list[str] = []
        if entry.title:
            parts.append(entry.title.strip())
        elif entry.raw_text:
            parts.append(entry.raw_text.strip())
        if entry.authors:
            parts.append(_extract_surname(entry.authors[0]))
        if entry.year is not None:
            parts.append(str(entry.year))
        return " ".join(p for p in parts if p).strip()

    def _select_best_candidate(
        self,
        entry: Citation,
        candidates: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        target = _clean_text(entry.title or entry.raw_text)
        if not target:
            return None

        best_candidate: dict[str, Any] | None = None
        best_score = 0.0
        for candidate in candidates:
            cand_title = _clean_text(str(candidate.get("title") or ""))
            if not cand_title:
                continue
            score = (
                fuzz.token_sort_ratio(target, cand_title)
                if entry.title
                else fuzz.token_set_ratio(target, cand_title)
            )
            if score > best_score:
                best_score = float(score)
                best_candidate = candidate

        if best_candidate is not None and best_score >= _TITLE_MIN_CANDIDATE_SCORE:
            return best_candidate
        return None

    def _compare_entry_with_metadata(
        self,
        entry: Citation,
        metadata: dict[str, Any],
    ) -> list[Issue]:
        issues: list[Issue] = []
        status = metadata.get("status")

        if status == "not_found":
            if entry.doi:
                issues.append(
                    Issue(
                        rule_id="BIB-001",
                        category=IssueCategory.BIB_VERIFICATION,
                        severity=Severity.ERROR,
                        message=(
                            f"DOI '{entry.doi}' tidak ditemukan di Crossref maupun OpenAlex "
                            "(berpotensi sitasi fiktif, salah ketik, atau terdaftar di "
                            "agensi DOI lain seperti DataCite)."
                        ),
                        location=entry.location,
                        excerpt=entry.raw_text[:160],
                        suggestion=(
                            f"Periksa manual lewat https://doi.org/{entry.doi}. Bila halaman itu "
                            "terbuka, DOI sah dan hanya tidak terindeks di dua layanan ini; "
                            "jika tidak, periksa ulang nomor DOI pada artikel atau jurnal asli."
                        ),
                        evidence={"doi": entry.doi},
                    )
                )
            else:
                issues.append(
                    Issue(
                        rule_id="BIB-001",
                        category=IssueCategory.BIB_VERIFICATION,
                        severity=Severity.WARNING,
                        message=(
                            "Referensi tidak ditemukan di Crossref maupun OpenAlex. "
                            "Pastikan judul, penulis, dan tahun bukan sitasi fiktif "
                            "(abaikan jika ini dokumen lokal/internal non-DOI)."
                        ),
                        location=entry.location,
                        excerpt=entry.raw_text[:160],
                        suggestion="Verifikasi judul dan penulis langsung ke berkas sumber asli.",
                    )
                )
            return issues

        if status != "found":
            return issues

        source = str(metadata.get("source") or "api")
        api_year = metadata.get("year")
        if entry.year is not None and isinstance(api_year, int) and entry.year != api_year:
            issues.append(
                Issue(
                    rule_id="BIB-002",
                    category=IssueCategory.BIB_VERIFICATION,
                    severity=Severity.WARNING,
                    message=(
                        f"Tahun terbit tidak cocok dengan metadata {source}: "
                        f"tertulis {entry.year}, tercatat {api_year}."
                    ),
                    location=entry.location,
                    excerpt=entry.raw_text[:160],
                    suggestion=f"Periksa apakah tahun terbit seharusnya {api_year}.",
                    evidence={
                        "expected_year": entry.year,
                        "actual_year": api_year,
                        "source": source,
                    },
                )
            )

        api_title = metadata.get("title")
        if entry.title and isinstance(api_title, str) and api_title.strip():
            score = float(fuzz.token_sort_ratio(_clean_text(entry.title), _clean_text(api_title)))
            if score < _TITLE_MATCH_THRESHOLD:
                severity = Severity.ERROR if entry.doi else Severity.WARNING
                issues.append(
                    Issue(
                        rule_id="BIB-003",
                        category=IssueCategory.BIB_VERIFICATION,
                        severity=severity,
                        message=(
                            f"Judul referensi tidak cocok dengan metadata {source} "
                            f"(kemiripan {score:.0f}%): tercatat '{api_title}'."
                        ),
                        location=entry.location,
                        excerpt=entry.raw_text[:160],
                        suggestion="Pastikan DOI dan judul merujuk pada publikasi yang sama.",
                        evidence={
                            "expected_title": entry.title,
                            "actual_title": api_title,
                            "similarity": round(score, 1),
                            "source": source,
                        },
                    )
                )

        api_authors = metadata.get("authors")
        if entry.authors and isinstance(api_authors, list) and api_authors:
            entry_surnames = [_extract_surname(a) for a in entry.authors if _extract_surname(a)]
            api_surnames = [
                _extract_surname(str(a)) for a in api_authors if _extract_surname(str(a))
            ]
            if entry_surnames and api_surnames:
                matched = any(
                    fuzz.ratio(e_sur, a_sur) >= _AUTHOR_MATCH_THRESHOLD
                    for e_sur in entry_surnames
                    for a_sur in api_surnames
                )
                if not matched:
                    issues.append(
                        Issue(
                            rule_id="BIB-004",
                            category=IssueCategory.BIB_VERIFICATION,
                            severity=Severity.WARNING,
                            message=(
                                f"Nama penulis tidak cocok dengan metadata {source}: "
                                f"tercatat {', '.join(str(a) for a in api_authors[:3])}."
                            ),
                            location=entry.location,
                            excerpt=entry.raw_text[:160],
                            suggestion="Periksa daftar penulis pada sumber asli.",
                            evidence={
                                "expected_authors": entry.authors,
                                "actual_authors": api_authors[:5],
                                "source": source,
                            },
                        )
                    )

        return issues
