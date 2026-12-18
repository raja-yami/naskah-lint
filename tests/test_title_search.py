"""Tes pencarian judul opt-in (--title-search) untuk entri tanpa DOI (tanpa jaringan)."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx
from typer.testing import CliRunner

from naskah_lint.analyzers.bib_verifier import (
    TITLE_NOT_FOUND_TTL_SECONDS,
    BibVerifier,
    select_title_candidate,
)
from naskah_lint.cli import app
from naskah_lint.models.schemas import Citation, Severity
from naskah_lint.pipeline import run_check
from naskah_lint.storage.cache import (
    DEFAULT_TTL_SECONDS,
    LocalCache,
    build_metadata_cache_key,
)

TITLE = "Uji Kinerja Sistem Terdistribusi pada Jaringan Pedesaan"


def _entry(
    title: str | None = TITLE,
    *,
    authors: list[str] | None = None,
    year: int | None = 2024,
    doi: str | None = None,
) -> Citation:
    return Citation(
        raw_text=f"Sari, D. ({year}). {title}. Jurnal Informatika.",
        title=title,
        authors=["Sari, D."] if authors is None else authors,
        year=year,
        doi=doi,
        is_bibliography_entry=True,
    )


def _crossref_item(title: str = TITLE, family: str = "Sari", year: int = 2024) -> dict[str, Any]:
    return {
        "DOI": "10.1000/found",
        "title": [title],
        "author": [{"given": "Dewi", "family": family}],
        "issued": {"date-parts": [[year]]},
    }


def _openalex_item(title: str = TITLE, name: str = "Dewi Sari", year: int = 2024) -> dict[str, Any]:
    return {
        "id": "https://openalex.org/W9",
        "title": title,
        "publication_year": year,
        "authorships": [{"author": {"display_name": name}}],
    }


class Net:
    """MockTransport yang mencatat permintaan dan menjawab sesuai host."""

    def __init__(
        self,
        crossref_items: list[dict[str, Any]] | None = None,
        openalex_items: list[dict[str, Any]] | None = None,
        *,
        crossref_status: int = 200,
        openalex_status: int = 200,
    ) -> None:
        self.crossref_items = crossref_items or []
        self.openalex_items = openalex_items or []
        self.crossref_status = crossref_status
        self.openalex_status = openalex_status
        self.requests: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        if "crossref" in request.url.host:
            if self.crossref_status != 200:
                return httpx.Response(self.crossref_status)
            return httpx.Response(
                200, json={"status": "ok", "message": {"items": self.crossref_items}}
            )
        if self.openalex_status != 200:
            return httpx.Response(self.openalex_status)
        return httpx.Response(200, json={"results": self.openalex_items})


def _rank(severity: Severity) -> int:
    return [Severity.INFO, Severity.WARNING, Severity.ERROR, Severity.CRITICAL].index(severity)


def _verifier(tmp_path: Path, net: Net, **kwargs: Any) -> BibVerifier:
    kwargs.setdefault("min_interval", 0.0)
    kwargs.setdefault("max_retries", 0)
    return BibVerifier(
        cache=LocalCache(db_path=tmp_path / "c.sqlite3"),
        client=httpx.Client(transport=httpx.MockTransport(net)),
        sleep=lambda _s: None,
        **kwargs,
    )


# ---- bawaan: pencarian judul mati -------------------------------------------------------


def test_default_sends_no_network_request_for_non_doi_entries(tmp_path: Path) -> None:
    net = Net(crossref_items=[_crossref_item()])
    verifier = _verifier(tmp_path, net)
    entries = [_entry(), _entry("Studi Lain tentang Sistem Terdistribusi Modern")]
    result = verifier.verify_with_result(entries, online=True)
    assert net.requests == []
    assert result.issues == []  # tidak ada satu INFO per entri
    assert result.title_search_skipped == 2
    [note] = [n for n in result.notes if "tanpa DOI" in n]
    assert "2 entri tanpa DOI dilewati" in note and "--title-search" in note


def test_default_still_verifies_doi_entries_and_skips_only_non_doi(tmp_path: Path) -> None:
    net = Net()

    def handler(request: httpx.Request) -> httpx.Response:
        net.requests.append(str(request.url))
        return httpx.Response(200, json={"message": _crossref_item()})

    verifier = BibVerifier(
        cache=LocalCache(db_path=tmp_path / "c.sqlite3"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        min_interval=0.0,
    )
    result = verifier.verify_with_result([_entry(doi="10.1000/found"), _entry()], online=True)
    assert len(net.requests) == 1 and "10.1000%2Ffound" in net.requests[0]
    assert result.checked_count == 1 and result.title_search_skipped == 1


def test_cache_key_namespace_ignores_v02_title_cache(tmp_path: Path) -> None:
    entry = _entry()
    key = build_metadata_cache_key(title=entry.title, authors=entry.authors, year=entry.year)
    assert key.startswith("ref2:")
    legacy = key.replace("ref2:", "ref:")
    cache = LocalCache(db_path=tmp_path / "c.sqlite3")
    # false match v0.2 di cache lama: judul jauh berbeda; tidak boleh muncul sebagai BIB-003.
    cache.set_metadata(
        legacy,
        {"status": "found", "source": "crossref", "title": "Judul Lain Sama Sekali", "year": 1999},
    )
    net = Net()
    verifier = BibVerifier(
        cache=cache, client=httpx.Client(transport=httpx.MockTransport(net)), min_interval=0.0
    )
    result = verifier.verify_with_result([entry], online=True)
    assert result.issues == [] and net.requests == [] and result.cache_hits == 0


def test_default_ignores_cache_from_previous_title_search_run(tmp_path: Path) -> None:
    """Regresi: cache title-search lama tidak boleh dibaca saat --title-search mati."""
    net = Net(crossref_items=[_crossref_item(year=2021)])
    verifier = _verifier(tmp_path, net, title_search=True)
    first = verifier.verify_with_result([_entry()], online=True)
    assert [i.rule_id for i in first.issues] == ["BIB-002"]
    before = len(net.requests)

    for online in (True, False):
        off = BibVerifier(cache=verifier.cache, client=verifier._client, min_interval=0.0)
        assert off.title_search is False
        again = off.verify_with_result([_entry()], online=online)
        assert len(net.requests) == before  # tanpa jaringan
        assert again.issues == []
        assert again.cache_hits == 0 and again.checked_count == 0
        assert again.title_search_skipped == 1

    # title_search=True kembali boleh memakai cache tanpa jaringan.
    on = BibVerifier(
        cache=verifier.cache, client=verifier._client, min_interval=0.0, title_search=True
    )
    cached = on.verify_with_result([_entry()], online=False)
    assert [i.rule_id for i in cached.issues] == ["BIB-002"] and cached.cache_hits == 1
    assert len(net.requests) == before


def test_default_offline_still_reads_doi_cache(tmp_path: Path) -> None:
    entry = _entry(doi="10.1000/found")
    cache = LocalCache(db_path=tmp_path / "c.sqlite3")
    key = build_metadata_cache_key(doi=entry.doi, title=entry.title, authors=entry.authors)
    cache.set_metadata(
        key, {"status": "found", "source": "crossref", "title": "Judul Lain", "year": 1990}
    )
    result = BibVerifier(cache=cache).verify_with_result([entry], online=False)
    assert result.cache_hits == 1 and result.checked_count == 1


# ---- --title-search aktif ----------------------------------------------------------------


def test_title_search_accepts_strong_candidate_and_caches_it(tmp_path: Path) -> None:
    net = Net(crossref_items=[_crossref_item()])
    verifier = _verifier(tmp_path, net, title_search=True)
    result = verifier.verify_with_result([_entry()], online=True)
    assert result.issues == []
    assert result.title_searches == 1 and result.checked_count == 1
    assert any("query.bibliographic" in u for u in net.requests)
    entry = _entry()
    cached = verifier.cache.get_metadata(
        build_metadata_cache_key(title=entry.title, authors=entry.authors, year=entry.year)
    )
    assert cached is not None and cached["match_via"] == "title_search"
    assert set(cached["match_evidence"]) == {"tahun", "penulis"}


def test_year_mismatch_with_author_evidence_is_warning_not_error(tmp_path: Path) -> None:
    net = Net(crossref_items=[_crossref_item(year=2019)])
    verifier = _verifier(tmp_path, net, title_search=True)
    result = verifier.verify_with_result([_entry()], online=True)
    [issue] = result.issues
    assert issue.rule_id == "BIB-002" and issue.severity == Severity.WARNING
    assert issue.evidence["via"] == "title_search"


def test_falls_back_to_openalex_when_crossref_has_no_strong_candidate(tmp_path: Path) -> None:
    net = Net(
        crossref_items=[_crossref_item(title="Artikel Tidak Terkait Sama Sekali")],
        openalex_items=[_openalex_item()],
    )
    verifier = _verifier(tmp_path, net, title_search=True)
    result = verifier.verify_with_result([_entry()], online=True)
    assert result.issues == [] and result.checked_count == 1
    assert any("openalex" in u for u in net.requests)


def test_title_search_without_title_or_with_short_title_is_not_sent(tmp_path: Path) -> None:
    net = Net(crossref_items=[_crossref_item()])
    verifier = _verifier(tmp_path, net, title_search=True)
    entries = [_entry(title=None), _entry(title="Pendahuluan Singkat")]
    result = verifier.verify_with_result(entries, online=True)
    assert net.requests == [] and result.issues == []
    assert result.title_search_no_title == 2
    assert any("judulnya tidak terbaca atau terlalu pendek" in n for n in result.notes)


# ---- anggaran pencarian judul ------------------------------------------------------------


def test_title_search_budget_is_separate_and_defers_the_rest(tmp_path: Path) -> None:
    net = Net(crossref_items=[_crossref_item()])
    verifier = _verifier(tmp_path, net, title_search=True, max_title_searches=2)
    entries = [_entry(f"Judul Penelitian Nomor {n} tentang Sistem Terdistribusi") for n in range(4)]
    result = verifier.verify_with_result(entries, online=True)
    assert result.title_searches == 2 and result.title_search_deferred == 2
    assert any("batas 2 pencarian judul per run" in n for n in result.notes)
    assert not any(i.rule_id == "BIB-000" for i in result.issues)  # tanpa INFO per entri


def test_title_budget_does_not_block_doi_entries(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/works/10." in str(request.url) or "%2F" in str(request.url):
            return httpx.Response(200, json={"message": _crossref_item()})
        return httpx.Response(200, json={"status": "ok", "message": {"items": []}})

    verifier = BibVerifier(
        cache=LocalCache(db_path=tmp_path / "c.sqlite3"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        min_interval=0.0,
        title_search=True,
        max_title_searches=0,
    )
    result = verifier.verify_with_result(
        [_entry("Judul Panjang Tanpa DOI untuk Uji Anggaran"), _entry(doi="10.1000/found")],
        online=True,
    )
    assert result.title_search_deferred == 1 and result.checked_count == 1


# ---- cache negatif -----------------------------------------------------------------------


def _expiry_horizon(db: Path, key_prefix: str) -> float:
    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "SELECT expires_at FROM metadata_cache WHERE cache_key LIKE ?", (key_prefix + "%",)
        ).fetchone()
    assert row is not None
    return float(row[0]) - time.time()


def test_not_found_is_cached_with_short_ttl_only_when_both_services_answer(
    tmp_path: Path,
) -> None:
    net = Net()  # kedua layanan menjawab 200 dengan hasil kosong
    verifier = _verifier(tmp_path, net, title_search=True)
    result = verifier.verify_with_result([_entry()], online=True)
    assert [i.rule_id for i in result.issues] == ["BIB-001"]
    assert result.issues[0].severity == Severity.WARNING
    horizon = _expiry_horizon(tmp_path / "c.sqlite3", "ref2:")
    assert horizon <= TITLE_NOT_FOUND_TTL_SECONDS + 5
    assert TITLE_NOT_FOUND_TTL_SECONDS < DEFAULT_TTL_SECONDS
    # run berikutnya dengan --title-search memakai cache negatif tanpa jaringan
    n_before = len(net.requests)
    again = BibVerifier(
        cache=verifier.cache, client=verifier._client, min_interval=0.0, title_search=True
    )
    second = again.verify_with_result([_entry()], online=True)
    assert len(net.requests) == n_before and second.cache_hits == 1


def test_not_found_is_not_cached_when_one_service_fails(tmp_path: Path) -> None:
    net = Net(openalex_status=503)
    verifier = _verifier(tmp_path, net, title_search=True)
    result = verifier.verify_with_result([_entry()], online=True)
    assert [i.rule_id for i in result.issues] == ["BIB-000"]
    assert result.issues[0].severity == Severity.INFO
    entry = _entry()
    key = build_metadata_cache_key(title=entry.title, authors=entry.authors, year=entry.year)
    assert verifier.cache.get_metadata(key) is None


# ---- penolakan kandidat lemah ------------------------------------------------------------


def test_weak_candidate_does_not_trigger_bib_002_003_004(tmp_path: Path) -> None:
    far = "Sistem Terdistribusi dan Jaringan Pedesaan di Asia"  # mirip sebagian, bukan judulnya
    net = Net(crossref_items=[_crossref_item(title=far, family="Lain", year=2010)])
    verifier = _verifier(tmp_path, net, title_search=True)
    result = verifier.verify_with_result([_entry()], online=True)
    assert [i.rule_id for i in result.issues] == ["BIB-001"]
    assert result.issues[0].severity == Severity.WARNING
    assert result.issues[0].evidence["best_rejected"]["reason"] == "judul kurang mirip"


def test_journal_name_match_is_rejected(tmp_path: Path) -> None:
    entry = _entry("Jurnal Teknologi Informasi dan Komputer Nusantara", year=2022)
    # kandidat adalah entri tingkat jurnal/judul yang meleset: mirip nama jurnal, bukan artikel
    net = Net(
        crossref_items=[_crossref_item(title="Jurnal Teknologi Informasi", family="Redaksi")],
        openalex_items=[_openalex_item(title="Jurnal Teknologi Informasi", name="Redaksi")],
    )
    verifier = _verifier(tmp_path, net, title_search=True)
    result = verifier.verify_with_result([entry], online=True)
    assert {i.rule_id for i in result.issues} == {"BIB-001"}
    assert all(_rank(i.severity) <= 1 for i in result.issues)


def test_no_error_severity_ever_from_non_doi_path(tmp_path: Path) -> None:
    scenarios = [
        Net(crossref_items=[_crossref_item(year=2000)]),  # tahun jauh beda, penulis cocok
        Net(crossref_items=[_crossref_item(family="Beda")]),  # penulis berbeda
        Net(openalex_items=[_openalex_item(year=1990)]),
        Net(),
    ]
    for i, net in enumerate(scenarios):
        sub = tmp_path / f"s{i}"
        sub.mkdir()
        verifier = _verifier(sub, net, title_search=True)
        result = verifier.verify_with_result([_entry()], online=True)
        assert all(_rank(x.severity) <= 1 for x in result.issues), result.issues


def test_cached_found_payload_for_non_doi_is_capped_at_warning(tmp_path: Path) -> None:
    entry = _entry()
    cache = LocalCache(db_path=tmp_path / "c.sqlite3")
    key = build_metadata_cache_key(title=entry.title, authors=entry.authors, year=entry.year)
    cache.set_metadata(
        key,
        {
            "status": "found",
            "source": "crossref",
            "title": "Judul Sangat Berbeda dari Entri Ini",
            "authors": ["Orang Lain"],
            "year": 1990,
        },
    )
    verifier = BibVerifier(cache=cache, min_interval=0.0, title_search=True)
    result = verifier.verify_with_result([entry], online=False)
    assert result.issues and all(_rank(i.severity) <= 1 for i in result.issues)


# ---- unit: aturan penerimaan kandidat ----------------------------------------------------


def _cand(title: str = TITLE, authors: list[str] | None = None, year: int | None = 2024) -> Any:
    return {
        "title": title,
        "authors": authors if authors is not None else ["Dewi Sari"],
        "year": year,
    }


def test_select_title_candidate_rules() -> None:
    entry = _entry()
    ok, _ = select_title_candidate(entry, [_cand()])
    assert ok is not None and ok["match_via"] == "title_search"

    # judul kurang mirip -> tolak, dengan alasan
    ok, rej = select_title_candidate(entry, [_cand("Uji Kinerja Sistem Terdistribusi di Asia")])
    assert ok is None and rej is not None and rej["reason"] == "judul kurang mirip"

    # penulis bertentangan -> tolak walau tahun sama
    ok, rej = select_title_candidate(entry, [_cand(authors=["Budi Hartono"])])
    assert ok is None and rej is not None and rej["reason"] == "penulis berbeda"

    # tanpa penulis & tahun di entri -> tidak ada bukti pendukung
    bare = _entry(authors=[], year=None)
    ok, rej = select_title_candidate(bare, [_cand()])
    assert ok is None and rej is not None and "bukti" in rej["reason"]

    # kandidat tanpa daftar penulis: tahun sama cukup; tahun beda -> tolak
    ok, _ = select_title_candidate(entry, [_cand(authors=[], year=2024)])
    assert ok is not None
    ok, rej = select_title_candidate(entry, [_cand(authors=[], year=2020)])
    assert ok is None and rej is not None

    # tahun beda tetapi penulis cocok -> diterima (nanti BIB-002 WARNING)
    ok, _ = select_title_candidate(entry, [_cand(year=2020)])
    assert ok is not None

    # judul pendek / kosong tidak dicari
    assert select_title_candidate(_entry("Pendahuluan"), [_cand("Pendahuluan")]) == (None, None)
    assert select_title_candidate(_entry(title=None), [_cand()]) == (None, None)


def test_select_title_candidate_prefers_highest_title_score() -> None:
    entry = _entry()
    near = _cand(TITLE + " Studi Kasus")
    exact = _cand(TITLE)
    ok, _ = select_title_candidate(entry, [near, exact])
    assert ok is not None and ok["title"] == TITLE


# ---- pipeline & CLI ----------------------------------------------------------------------


def test_cli_lists_title_search_flag_for_check_and_verify_refs() -> None:
    runner = CliRunner()
    for command in ("check", "verify-refs"):
        out = runner.invoke(app, [command, "--help"]).output
        assert "--title-search" in out


def test_run_check_title_search_without_online_notes_and_sends_nothing(tmp_path: Path) -> None:
    doc = tmp_path / "n.md"
    doc.write_text(
        "# Judul\n\nIsi naskah singkat (Sari, 2024).\n\n## Daftar Pustaka\n\n"
        f"Sari, D. (2024). {TITLE}. Jurnal Informatika.\n",
        encoding="utf-8",
    )
    _document, report = run_check(
        doc, "makalah", online=False, cache_db=tmp_path / "c.sqlite3", title_search=True
    )
    assert any("--title-search tanpa --online diabaikan" in n for n in report.notes)
    assert report.metrics.get("bib_title_searches", 0) == 0
