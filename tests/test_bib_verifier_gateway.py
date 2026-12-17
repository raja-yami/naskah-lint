"""Tes BibVerifier di atas HttpGateway: backoff, anggaran, circuit breaker (tanpa jaringan)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from naskah_lint.analyzers.bib_verifier import BibVerifier, default_policy
from naskah_lint.models.schemas import Citation, Severity
from naskah_lint.storage.cache import LocalCache, build_metadata_cache_key

CROSSREF_OK = {
    "status": "ok",
    "message": {
        "DOI": "10.1000/valid",
        "title": ["Uji Kinerja Sistem"],
        "author": [{"given": "Dewi", "family": "Sari"}],
        "issued": {"date-parts": [[2024]]},
    },
}
OPENALEX_OK = {
    "id": "https://openalex.org/W1",
    "doi": "https://doi.org/10.1000/valid",
    "title": "Uji Kinerja Sistem",
    "publication_year": 2024,
    "authorships": [{"author": {"display_name": "Dewi Sari"}}],
}


def _entry(doi: str | None = "10.1000/valid", **kwargs: Any) -> Citation:
    return Citation(
        raw_text=kwargs.pop("raw_text", "Sari, D. (2024). Uji Kinerja Sistem. Jurnal."),
        title=kwargs.pop("title", "Uji Kinerja Sistem"),
        authors=["Sari, D."],
        year=2024,
        doi=doi,
        is_bibliography_entry=True,
        **kwargs,
    )


def _verifier(tmp_path: Path, handler: Any, **kwargs: Any) -> tuple[BibVerifier, list[float]]:
    sleeps: list[float] = []
    kwargs.setdefault("min_interval", 0.0)
    verifier = BibVerifier(
        cache=LocalCache(db_path=tmp_path / "c.sqlite3"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=sleeps.append,
        **kwargs,
    )
    return verifier, sleeps


def test_default_policy_retries_transient_statuses_with_throttle_and_budget() -> None:
    policy = default_policy()
    assert policy.retry_statuses == frozenset({429, 502, 503, 504})
    assert policy.min_interval > 0 and policy.max_requests is not None and policy.jitter > 0


def test_429_then_200_honors_retry_after_and_caches(tmp_path: Path) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "4"})
        return httpx.Response(200, json=CROSSREF_OK)

    verifier, sleeps = _verifier(tmp_path, handler)
    result = verifier.verify_with_result([_entry()], online=True)
    assert len(sleeps) == 1 and 4.0 <= sleeps[0] <= 5.0  # Retry-After + jitter, tak pernah kurang
    assert result.issues == [] and result.network_errors == 0
    assert result.network_queries == 1
    cached = verifier.cache.get_metadata(build_metadata_cache_key(doi="10.1000/valid"))
    assert cached is not None and cached["status"] == "found"


def test_503_then_200_uses_jittered_exponential_backoff(tmp_path: Path) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] == 1 else httpx.Response(200, json=CROSSREF_OK)

    verifier, sleeps = _verifier(tmp_path, handler)
    result = verifier.verify_with_result([_entry()], online=True)
    assert result.issues == []
    assert len(sleeps) == 1 and 1.0 <= sleeps[0] <= 1.25


def test_retry_exhausted_trips_one_service_while_the_other_continues(tmp_path: Path) -> None:
    hits = {"crossref": 0, "openalex": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if "crossref" in request.url.host:
            hits["crossref"] += 1
            return httpx.Response(503)
        hits["openalex"] += 1
        return httpx.Response(200, json=OPENALEX_OK)

    verifier, sleeps = _verifier(tmp_path, handler, max_retries=2)
    result = verifier.verify_with_result([_entry(), _entry("10.1000/valid2")], online=True)
    # Crossref: 1 + 2 retry lalu breaker; entri ke-2 tidak lagi menyentuh Crossref.
    assert hits["crossref"] == 3
    assert hits["openalex"] == 2
    assert len(sleeps) == 2
    assert result.checked_count == 2 and result.network_errors == 0
    assert any("Crossref" in n and "setelah backoff" in n for n in result.notes)


def test_both_services_limited_reports_info_unverified_and_not_cached(tmp_path: Path) -> None:
    hits = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        hits["n"] += 1
        return httpx.Response(429)

    verifier, _ = _verifier(tmp_path, handler, max_retries=1)
    entries = [_entry("10.1000/a"), _entry("10.1000/b")]
    result = verifier.verify_with_result(entries, online=True)
    assert [i.rule_id for i in result.issues] == ["BIB-000", "BIB-000"]
    assert all(i.severity == Severity.INFO for i in result.issues)
    assert all("Tidak terverifikasi" in i.message for i in result.issues)
    assert result.unverified == 2 and result.network_errors == 2
    assert hits["n"] == 4  # 2 layanan x (1 + 1 retry); entri ke-2 tidak mengirim apa pun
    for doi in ("10.1000/a", "10.1000/b"):
        assert verifier.cache.get_metadata(build_metadata_cache_key(doi=doi)) is None


def test_not_found_on_one_service_and_failure_on_other_is_not_a_missing_doi(
    tmp_path: Path,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "crossref" in request.url.host:
            return httpx.Response(404)
        return httpx.Response(503)

    verifier, _ = _verifier(tmp_path, handler, max_retries=0)
    result = verifier.verify_with_result([_entry("10.1000/x")], online=True)
    assert [i.rule_id for i in result.issues] == ["BIB-000"]  # bukan BIB-001 ERROR
    assert verifier.cache.get_metadata(build_metadata_cache_key(doi="10.1000/x")) is None


def test_request_budget_exhausted_defers_remaining_entries(tmp_path: Path) -> None:
    hits = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        hits["n"] += 1
        return httpx.Response(200, json=CROSSREF_OK)

    verifier, _ = _verifier(tmp_path, handler, max_requests=2)
    entries = [_entry(f"10.1000/e{i}") for i in range(4)]
    result = verifier.verify_with_result(entries, online=True)
    assert hits["n"] == 2
    assert result.checked_count == 2
    assert result.budget_skipped == 2 and result.unverified == 2
    info = [i for i in result.issues if i.rule_id == "BIB-000"]
    assert len(info) == 2 and all(i.severity == Severity.INFO for i in info)
    assert any("anggaran 2 permintaan" in n for n in result.notes)
    assert verifier.cache.get_metadata(build_metadata_cache_key(doi="10.1000/e3")) is None


def test_budget_does_not_set_a_service_breaker(tmp_path: Path) -> None:
    verifier, _ = _verifier(
        tmp_path, lambda r: httpx.Response(200, json=CROSSREF_OK), max_requests=1
    )
    verifier.verify_with_result([_entry("10.1000/e1"), _entry("10.1000/e2")], online=True)
    assert verifier._gateway.stopped == {}


def test_breaker_and_budget_reset_on_next_run(tmp_path: Path) -> None:
    state = {"limited": True}

    def handler(request: httpx.Request) -> httpx.Response:
        if state["limited"]:
            return httpx.Response(429)
        return httpx.Response(200, json=CROSSREF_OK)

    verifier, _ = _verifier(tmp_path, handler, max_retries=0)
    first = verifier.verify_with_result([_entry()], online=True)
    assert first.unverified == 1
    state["limited"] = False
    second = verifier.verify_with_result([_entry()], online=True)
    assert second.unverified == 0 and second.checked_count == 1


def test_doi_with_trailing_artifact_is_cleaned_before_request(tmp_path: Path) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.raw_path.decode())
        return httpx.Response(200, json=CROSSREF_OK)

    verifier, _ = _verifier(tmp_path, handler)
    verifier.verify_with_result([_entry("10.1016/j.jimonfin.2021.102395ï.")], online=True)
    assert seen[0].startswith("/works/10.1016%2Fj.jimonfin.2021.102395")
    assert "%C3" not in seen[0] and not seen[0].split("?")[0].endswith(".")


def test_doi_not_found_in_both_suggests_manual_doi_org_check(tmp_path: Path) -> None:
    verifier, _ = _verifier(tmp_path, lambda r: httpx.Response(404))
    result = verifier.verify_with_result([_entry("10.55927/crypto.v1i1.1915")], online=True)
    [issue] = result.issues
    assert issue.rule_id == "BIB-001" and issue.severity == Severity.ERROR
    assert "agensi DOI lain" in issue.message
    assert "https://doi.org/10.55927/crypto.v1i1.1915" in (issue.suggestion or "")
    cached = verifier.cache.get_metadata(build_metadata_cache_key(doi="10.55927/crypto.v1i1.1915"))
    assert cached is not None and cached["status"] == "not_found"


def test_title_search_path_also_goes_through_gateway_backoff(tmp_path: Path) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(502)
        items = [CROSSREF_OK["message"]]
        return httpx.Response(200, json={"status": "ok", "message": {"items": items}})

    verifier, sleeps = _verifier(tmp_path, handler, title_search=True)
    result = verifier.verify_with_result([_entry(doi=None)], online=True)
    assert len(sleeps) == 1
    assert result.checked_count == 1 and result.network_errors == 0


def test_min_interval_throttles_requests_per_service(tmp_path: Path) -> None:
    ticks = {"t": 0.0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=CROSSREF_OK)

    verifier = BibVerifier(
        cache=LocalCache(db_path=tmp_path / "c.sqlite3"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        min_interval=0.5,
        sleep=sleeps.append,
        clock=lambda: ticks["t"],
    )
    verifier.verify_with_result([_entry("10.1000/t1"), _entry("10.1000/t2")], online=True)
    assert sleeps == [0.5]
