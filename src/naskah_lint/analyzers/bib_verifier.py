"""Bibliography verifier querying open academic APIs (Crossref and OpenAlex)."""

from __future__ import annotations

import re
import ssl
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx
from rapidfuzz import fuzz

try:
    import truststore
except ImportError:  # pragma: no cover - optional fallback when truststore is absent
    truststore = None  # type: ignore[assignment]

from naskah_lint import __version__
from naskah_lint.models.schemas import Citation, Issue, IssueCategory, Severity
from naskah_lint.storage.cache import (
    LocalCache,
    build_metadata_cache_key,
    normalize_doi,
)

CROSSREF_API_BASE = "https://api.crossref.org/works"
OPENALEX_API_BASE = "https://api.openalex.org/works"

DEFAULT_USER_AGENT = (
    f"naskah-lint/{__version__} "
    "(https://github.com/naskah-lint/naskah-lint; mailto:maintainers@naskah-lint.org)"
)

_TITLE_MIN_CANDIDATE_SCORE = 55.0
_TITLE_MATCH_THRESHOLD = 75.0
_AUTHOR_MATCH_THRESHOLD = 75.0


def _build_ssl_context() -> ssl.SSLContext:
    """Create an SSL context using the OS CA store via truststore when available."""
    if truststore is not None:
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return ssl.create_default_context()


@dataclass
class VerificationResult:
    """Aggregated issues and operational notes from a bibliography verification run."""

    issues: list[Issue] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    checked_count: int = 0
    cache_hits: int = 0
    network_queries: int = 0
    network_errors: int = 0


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
    }


class BibVerifier:
    """Verifies DOI, title, author, and publication year via Crossref and OpenAlex."""

    def __init__(
        self,
        cache: LocalCache | None = None,
        client: httpx.Client | None = None,
        timeout: float = 8.0,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self.cache = cache if cache is not None else LocalCache()
        self._client = client
        self.timeout = timeout
        self.user_agent = user_agent
        self.last_notes: list[str] = []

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

        client = self._client
        owns_client = False
        if online and client is None:
            client = httpx.Client(
                timeout=self.timeout,
                headers={"User-Agent": self.user_agent},
                follow_redirects=True,
                verify=_build_ssl_context(),
            )
            owns_client = True

        try:
            for entry in entries:
                self._verify_single(entry, online=online, client=client, result=result)
        finally:
            if owns_client and client is not None:
                client.close()

        if result.network_errors > 0:
            result.notes.append(
                f"BibVerifier: {result.network_errors} entri gagal diverifikasi karena "
                "kendala jaringan/timeout/rate-limit (tidak di-cache)."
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

        result.network_queries += 1
        payload, error_msg = self._lookup_online(entry, client)
        if error_msg is not None:
            result.network_errors += 1
            result.issues.append(
                Issue(
                    rule_id="BIB-000",
                    category=IssueCategory.BIB_VERIFICATION,
                    severity=Severity.INFO,
                    message=f"Gagal menghubungi API referensi untuk entri ini: {error_msg}",
                    location=entry.location,
                    excerpt=entry.raw_text[:160],
                    suggestion="Periksa koneksi internet atau coba ulangi nanti.",
                )
            )
            return

        if payload is not None:
            self.cache.set_metadata(key, payload)
            result.checked_count += 1
            result.issues.extend(self._compare_entry_with_metadata(entry, payload))

    def _lookup_online(
        self,
        entry: Citation,
        client: httpx.Client,
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Query Crossref first, falling back to OpenAlex on miss or error."""
        crossref_payload, crossref_err = self._query_crossref(entry, client)
        if crossref_payload is not None and crossref_payload.get("status") == "found":
            return crossref_payload, None

        openalex_payload, openalex_err = self._query_openalex(entry, client)
        if openalex_payload is not None and openalex_payload.get("status") == "found":
            return openalex_payload, None

        if crossref_err is not None and openalex_err is not None:
            return None, f"Crossref ({crossref_err}); OpenAlex ({openalex_err})"
        if crossref_err is not None and openalex_payload is None:
            return None, crossref_err
        if openalex_err is not None and crossref_payload is None:
            return None, openalex_err

        return {
            "status": "not_found",
            "source": "crossref+openalex",
            "queried_doi": normalize_doi(entry.doi) if entry.doi else None,
        }, None

    def _query_crossref(
        self,
        entry: Citation,
        client: httpx.Client,
    ) -> tuple[dict[str, Any] | None, str | None]:
        try:
            if entry.doi:
                doi = normalize_doi(entry.doi)
                resp = client.get(f"{CROSSREF_API_BASE}/{quote(doi, safe='')}")
                if resp.status_code == 404:
                    return {"status": "not_found", "source": "crossref"}, None
                if resp.status_code == 429 or resp.status_code >= 500:
                    return None, f"HTTP {resp.status_code}"
                resp.raise_for_status()
                data = resp.json()
                msg = data.get("message")
                if isinstance(msg, dict):
                    return _normalize_crossref_work(msg), None
                return {"status": "not_found", "source": "crossref"}, None

            query_text = self._build_search_query(entry)
            if not query_text:
                return {"status": "not_found", "source": "crossref"}, None
            resp = client.get(
                CROSSREF_API_BASE,
                params={"query.bibliographic": query_text, "rows": 3},
            )
            if resp.status_code == 429 or resp.status_code >= 500:
                return None, f"HTTP {resp.status_code}"
            resp.raise_for_status()
            data = resp.json()
            items = data.get("message", {}).get("items", [])
            if not isinstance(items, list) or not items:
                return {"status": "not_found", "source": "crossref"}, None

            candidates = [_normalize_crossref_work(w) for w in items if isinstance(w, dict)]
            best = self._select_best_candidate(entry, candidates)
            if best is None:
                return {"status": "not_found", "source": "crossref"}, None
            return best, None
        except httpx.TimeoutException:
            return None, "timeout"
        except (httpx.RequestError, httpx.HTTPStatusError, ValueError) as exc:
            return None, str(exc)

    def _query_openalex(
        self,
        entry: Citation,
        client: httpx.Client,
    ) -> tuple[dict[str, Any] | None, str | None]:
        try:
            if entry.doi:
                doi = normalize_doi(entry.doi)
                url = f"{OPENALEX_API_BASE}/https://doi.org/{quote(doi, safe='')}"
                resp = client.get(url)
                if resp.status_code == 404:
                    return {"status": "not_found", "source": "openalex"}, None
                if resp.status_code == 429 or resp.status_code >= 500:
                    return None, f"HTTP {resp.status_code}"
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, dict) and data.get("id"):
                    return _normalize_openalex_work(data), None
                return {"status": "not_found", "source": "openalex"}, None

            query_text = self._build_search_query(entry)
            if not query_text:
                return {"status": "not_found", "source": "openalex"}, None
            resp = client.get(
                OPENALEX_API_BASE,
                params={"search": query_text, "per-page": 3},
            )
            if resp.status_code == 429 or resp.status_code >= 500:
                return None, f"HTTP {resp.status_code}"
            resp.raise_for_status()
            data = resp.json()
            items = data.get("results", [])
            if not isinstance(items, list) or not items:
                return {"status": "not_found", "source": "openalex"}, None

            candidates = [_normalize_openalex_work(w) for w in items if isinstance(w, dict)]
            best = self._select_best_candidate(entry, candidates)
            if best is None:
                return {"status": "not_found", "source": "openalex"}, None
            return best, None
        except httpx.TimeoutException:
            return None, "timeout"
        except (httpx.RequestError, httpx.HTTPStatusError, ValueError) as exc:
            return None, str(exc)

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
                            "(berpotensi sitasi fiktif atau salah ketik)."
                        ),
                        location=entry.location,
                        excerpt=entry.raw_text[:160],
                        suggestion="Periksa ulang nomor DOI pada artikel atau jurnal asli.",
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
