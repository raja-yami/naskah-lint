"""Unit tests for LocalCache, BibVerifier, and JsonReporter (no live network calls)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from naskah_lint.analyzers.bib_verifier import BibVerifier
from naskah_lint.models.schemas import AuditReport, Citation, IssueCategory, Severity
from naskah_lint.reporters.json_report import JsonReporter
from naskah_lint.storage.cache import LocalCache, build_metadata_cache_key


def _make_entry(
    *,
    raw_text: str = "Sari, D. (2024). Uji Kinerja Sistem. Jurnal Informatika.",
    title: str | None = "Uji Kinerja Sistem",
    authors: list[str] | None = None,
    year: int | None = 2024,
    doi: str | None = None,
) -> Citation:
    return Citation(
        raw_text=raw_text,
        title=title,
        authors=["Sari, D."] if authors is None else authors,
        year=year,
        doi=doi,
        is_bibliography_entry=True,
    )


def test_local_cache_hit_miss_and_ttl(tmp_path: Path) -> None:
    db_path = tmp_path / "cache" / "bib.sqlite3"
    cache = LocalCache(db_path=db_path, ttl_seconds=60)

    key = build_metadata_cache_key(doi="https://doi.org/10.1234/ABC.1")
    assert key == "doi:10.1234/abc.1"
    assert cache.get_metadata(key) is None

    payload = {"status": "found", "title": "Uji Kinerja Sistem", "year": 2024}
    cache.set_metadata(key, payload)
    assert cache.get_metadata(key) == payload

    # Expired entry returns None and is purged
    short_key = build_metadata_cache_key(title="Expired Paper", authors=["Budi"], year=2020)
    cache.set_metadata(short_key, {"status": "found"}, ttl_seconds=0)
    time.sleep(0.02)
    assert cache.get_metadata(short_key) is None


def test_bib_verifier_uses_cache_hit_without_network(tmp_path: Path) -> None:
    cache = LocalCache(db_path=tmp_path / "cache.sqlite3")
    entry = _make_entry(doi="10.1000/test-doi")
    key = build_metadata_cache_key(doi=entry.doi)
    cache.set_metadata(
        key,
        {
            "status": "found",
            "source": "crossref",
            "title": "Uji Kinerja Sistem",
            "authors": ["Dewi Sari"],
            "year": 2024,
            "doi": "10.1000/test-doi",
        },
    )

    def fail_if_called(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Network should not be called on cache hit: {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(fail_if_called))
    verifier = BibVerifier(cache=cache, client=client)
    result = verifier.verify_with_result([entry], online=True)

    assert result.cache_hits == 1
    assert result.network_queries == 0
    assert result.issues == []


def test_bib_verifier_offline_cache_miss_reports_note(tmp_path: Path) -> None:
    cache = LocalCache(db_path=tmp_path / "cache.sqlite3")
    verifier = BibVerifier(cache=cache)
    entry = _make_entry(doi="10.1000/offline")

    result = verifier.verify_with_result([entry], online=False)
    assert result.checked_count == 0
    assert result.network_queries == 0
    assert result.issues == []
    assert any("mode offline" in note for note in result.notes)


def test_bib_verifier_crossref_doi_match(tmp_path: Path) -> None:
    cache = LocalCache(db_path=tmp_path / "cache.sqlite3")
    entry = _make_entry(doi="10.1000/valid")

    def handler(request: httpx.Request) -> httpx.Response:
        assert "api.crossref.org/works/10.1000%2Fvalid" in str(request.url)
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "message": {
                    "DOI": "10.1000/valid",
                    "title": ["Uji Kinerja Sistem"],
                    "author": [{"given": "Dewi", "family": "Sari"}],
                    "issued": {"date-parts": [[2024, 5, 1]]},
                },
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    verifier = BibVerifier(cache=cache, client=client)
    result = verifier.verify_with_result([entry], online=True)

    assert result.network_queries == 1
    assert result.issues == []
    cached = cache.get_metadata(build_metadata_cache_key(doi="10.1000/valid"))
    assert cached is not None and cached["status"] == "found"


def test_bib_verifier_falls_back_to_openalex_and_detects_mismatches(tmp_path: Path) -> None:
    cache = LocalCache(db_path=tmp_path / "cache.sqlite3")
    entry = _make_entry(
        doi="10.1000/openalex-only",
        title="Judul Palsu Karangan AI",
        authors=["Penulis Salah"],
        year=2024,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.crossref.org" in url:
            return httpx.Response(404)
        if "api.openalex.org" in url:
            return httpx.Response(
                200,
                json={
                    "id": "https://openalex.org/W123",
                    "doi": "https://doi.org/10.1000/openalex-only",
                    "title": "Studi Empiris Pengolahan Citra Medis",
                    "publication_year": 2021,
                    "authorships": [{"author": {"display_name": "Budi Santoso"}}],
                },
            )
        raise AssertionError(f"Unexpected URL: {url}")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    verifier = BibVerifier(cache=cache, client=client)
    issues = verifier.verify_entries([entry], online=True)

    rule_ids = {issue.rule_id for issue in issues}
    assert "BIB-002" in rule_ids  # year mismatch (2024 vs 2021)
    assert "BIB-003" in rule_ids  # title mismatch
    assert "BIB-004" in rule_ids  # author mismatch
    title_issue = next(i for i in issues if i.rule_id == "BIB-003")
    assert title_issue.severity == Severity.ERROR


def test_bib_verifier_not_found_in_both_apis(tmp_path: Path) -> None:
    cache = LocalCache(db_path=tmp_path / "cache.sqlite3")
    doi_entry = _make_entry(doi="10.9999/fiktif")
    title_entry = _make_entry(title="Makalah Fiktif Tidak Terindeks", doi=None)

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.crossref.org" in url:
            if "10.9999" in url:
                return httpx.Response(404)
            return httpx.Response(200, json={"status": "ok", "message": {"items": []}})
        if "api.openalex.org" in url:
            if "10.9999" in url:
                return httpx.Response(404)
            return httpx.Response(200, json={"results": []})
        raise AssertionError(f"Unexpected URL: {url}")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    verifier = BibVerifier(cache=cache, client=client, title_search=True)
    issues = verifier.verify_entries([doi_entry, title_entry], online=True)

    assert len(issues) == 2
    assert issues[0].rule_id == "BIB-001"
    assert issues[0].severity == Severity.ERROR
    assert issues[1].rule_id == "BIB-001"
    assert issues[1].severity == Severity.WARNING


@pytest.mark.parametrize("mode", ["timeout", "rate_limit"])
def test_bib_verifier_handles_network_errors_without_crashing(
    tmp_path: Path,
    mode: str,
) -> None:
    cache = LocalCache(db_path=tmp_path / "cache.sqlite3")
    entry = _make_entry(doi="10.1000/flaky")

    def handler(request: httpx.Request) -> httpx.Response:
        if mode == "timeout":
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(429, request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    verifier = BibVerifier(cache=cache, client=client, sleep=lambda _s: None)
    result = verifier.verify_with_result([entry], online=True)

    assert result.network_errors == 1
    assert len(result.issues) == 1
    assert result.issues[0].rule_id == "BIB-000"
    assert result.issues[0].category == IssueCategory.BIB_VERIFICATION
    assert result.issues[0].severity == Severity.INFO
    assert any("rate-limit" in n or "jaringan" in n for n in result.notes)
    # Transient error must NOT be cached
    assert cache.get_metadata(build_metadata_cache_key(doi="10.1000/flaky")) is None


def test_json_reporter_serializes_audit_report() -> None:
    report = AuditReport(document_path=Path("makalah.docx"), profile="makalah")
    payload: dict[str, Any] = json.loads(JsonReporter().to_json(report))
    assert payload["profile"] == "makalah"
    assert payload["summary"]["total_issues"] == 0


def test_build_ssl_context_respects_truststore_and_never_disables_verify(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ssl

    from naskah_lint import net
    from naskah_lint.analyzers import bib_verifier

    ctx = bib_verifier._build_ssl_context()
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode != ssl.CERT_NONE

    # v0.2b: konfigurasi SSL dipindah ke modul bersama naskah_lint.net.
    monkeypatch.setattr(net, "truststore", None)
    fallback_ctx = bib_verifier._build_ssl_context()
    assert isinstance(fallback_ctx, ssl.SSLContext)
    assert fallback_ctx.verify_mode != ssl.CERT_NONE
