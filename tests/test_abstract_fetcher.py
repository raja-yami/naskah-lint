"""v0.2b Langkah 4: AbstractFetcher dan konfigurasi jaringan bersama (httpx.MockTransport)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from naskah_lint import net
from naskah_lint.analyzers.abstract_fetcher import (
    AbstractFetcher,
    rebuild_abstract,
    strip_jats,
)
from naskah_lint.analyzers.bib_verifier import BibVerifier
from naskah_lint.models.schemas import Citation
from naskah_lint.parsers.markdown_parser import MarkdownParser
from naskah_lint.storage.cache import LocalCache, WorkAbstract, build_metadata_cache_key

SECRET = "rahasia-kunci-123"
PROSE = "Kalimat naskah sintetis yang sangat rahasia tentang efisiensi turbin."


def _entry(key: str, doi: str | None = None, title: str = "Judul Sintetis") -> Citation:
    return Citation(
        raw_text=f"Penulis, A. (2020). {title}.",
        citation_key=key,
        authors=["Penulis, A."],
        year=2020,
        title=title,
        doi=doi,
        is_bibliography_entry=True,
    )


def _work(abstract: bool = True) -> dict[str, object]:
    return {
        "id": "https://openalex.org/W42",
        "doi": "https://doi.org/10.1/a",
        "title": "Judul Sintetis",
        "abstract_inverted_index": {"turbine": [0], "efficiency": [1], "improves": [2]}
        if abstract
        else None,
        "topics": [{"display_name": "Gas Turbines"}],
        "language": "en",
        "open_access": {"oa_url": "https://contoh.example/a.pdf"},
    }


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(net.MAILTO_ENV, raising=False)
    monkeypatch.delenv(net.OPENALEX_KEY_ENV, raising=False)


# ---- helper -----------------------------------------------------------------------------


def test_rebuild_abstract_and_strip_jats() -> None:
    assert rebuild_abstract({"b": [1], "a": [0], "c": [2, 3]}) == "a b c c"
    assert rebuild_abstract(None) is None
    jats = "<jats:title>Abstract</jats:title><jats:p>Uji &amp; hasil <jats:italic>x</jats:italic></jats:p>"
    assert strip_jats(jats) == "Uji & hasil x"


# ---- User-Agent dan kredensial ------------------------------------------------------------


def test_user_agent_has_no_email_by_default() -> None:
    agent = net.user_agent()
    assert agent.startswith("naskah-lint/") and net.REPO_URL in agent
    assert "@" not in agent and "maintainers@naskah-lint.org" not in agent
    assert net.openalex_params() == {} and net.crossref_params() == {}


def test_mailto_env_adds_user_agent_and_params(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(net.MAILTO_ENV, "bos@contoh.example")
    assert net.user_agent().endswith("; mailto:bos@contoh.example)")
    assert net.crossref_params() == {"mailto": "bos@contoh.example"}
    monkeypatch.setenv(net.MAILTO_ENV, "bukan email")
    assert "mailto" not in net.user_agent()


def test_bib_verifier_default_user_agent_has_no_email() -> None:
    assert "@" not in BibVerifier(cache=LocalCache(Path("unused.sqlite3"))).user_agent


# ---- alur pengambilan ---------------------------------------------------------------------


def test_doi_entry_fetches_openalex_once_and_caches(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_work())

    cache = LocalCache(tmp_path / "c.sqlite3")
    entries = [_entry("a2020", doi="10.1/A"), _entry("b2020", doi="https://doi.org/10.1/a")]
    fetcher = AbstractFetcher(cache, _client(handler))
    first = fetcher.fetch(entries, online=True)
    assert len(seen) == 1  # dedup: dua entri, satu karya
    assert seen[0].url.path == "/works/doi:10.1/a"
    assert "abstract_inverted_index" in seen[0].url.params["select"]
    assert first.abstracts["a2020"].abstract == "turbine efficiency improves"
    assert first.abstracts["b2020"].topics == ["Gas Turbines"]
    assert first.fetched == 1 and first.network_requests == 1

    second = AbstractFetcher(cache, _client(handler)).fetch(entries, online=True)
    assert len(seen) == 1 and second.cache_hits == 1  # cache dulu
    offline = AbstractFetcher(cache).fetch(entries, online=False)
    assert offline.abstracts["a2020"].abstract == "turbine efficiency improves"


def test_crossref_jats_fallback_when_openalex_has_no_abstract(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.openalex.org":
            return httpx.Response(200, json=_work(abstract=False))
        return httpx.Response(200, json={"message": {"abstract": "<jats:p>Abstrak JATS.</jats:p>"}})

    result = AbstractFetcher(LocalCache(tmp_path / "c.sqlite3"), _client(handler)).fetch(
        [_entry("a2020", doi="10.1/a")], online=True
    )
    record = result.abstracts["a2020"]
    assert record.abstract == "Abstrak JATS." and record.source == "crossref"


def test_unavailable_abstract_is_cached_and_reported(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        return httpx.Response(404)

    cache = LocalCache(tmp_path / "c.sqlite3")
    result = AbstractFetcher(cache, _client(handler)).fetch(
        [_entry("a2020", "10.1/a")], online=True
    )
    assert result.unavailable == 1
    assert any("1 abstrak tidak tersedia" in n for n in result.notes)
    AbstractFetcher(cache, _client(handler)).fetch([_entry("a2020", "10.1/a")], online=True)
    assert calls == ["api.openalex.org", "api.crossref.org"]  # run kedua dari cache


def test_entry_without_doi_needs_high_confidence_candidate(tmp_path: Path) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json=_work())

    cache = LocalCache(tmp_path / "c.sqlite3")
    strong, weak, none = (
        _entry("s2020"),
        _entry("w2020", title="Judul Lain Sekali"),
        _entry("n2020", title="Tak Ada"),
    )
    for entry, title in ((strong, "Judul Sintetis"), (weak, "Judul Yang Berbeda Jauh")):
        cache.set_metadata(
            build_metadata_cache_key(title=entry.title, authors=entry.authors, year=entry.year),
            {
                "status": "found",
                "title": title,
                "authors": ["A. Penulis"],
                "year": 2020,
                "doi": "10.9/kuat" if entry is strong else "10.9/lemah",
            },
        )
    result = AbstractFetcher(cache, _client(handler)).fetch([strong, weak, none], online=True)
    assert seen == ["/works/doi:10.9/kuat"]
    assert set(result.abstracts) == {"s2020"}
    assert result.skipped_no_identifier == 2


def test_request_limit_and_429_backoff(tmp_path: Path) -> None:
    sleeps: list[float] = []
    responses = iter(
        [httpx.Response(429, headers={"Retry-After": "1"}), httpx.Response(200, json=_work())]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return next(responses, httpx.Response(200, json=_work()))

    cache = LocalCache(tmp_path / "c.sqlite3")
    entries = [_entry(f"k{i}2020", doi=f"10.1/{i}") for i in range(3)]
    result = AbstractFetcher(cache, _client(handler), max_requests=3, sleep=sleeps.append).fetch(
        entries, online=True
    )
    assert sleeps == [1.0]
    assert result.network_requests == 3 and result.fetched == 2 and result.skipped_limit == 1
    assert any("batas 3 permintaan" in n for n in result.notes)


def test_persistent_429_stops_without_crash(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429)

    result = AbstractFetcher(
        LocalCache(tmp_path / "c.sqlite3"), _client(handler), max_retries=1, sleep=lambda _s: None
    ).fetch([_entry("a2020", "10.1/a"), _entry("b2020", "10.1/b")], online=True)
    assert result.network_requests == 2 and result.fetched == 0
    assert any("HTTP 429" in n for n in result.notes)


def test_403_is_a_note_and_never_leaks_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(net.OPENALEX_KEY_ENV, SECRET)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(403, text=f"invalid key {SECRET}")

    cache = LocalCache(tmp_path / "c.sqlite3")
    result = AbstractFetcher(cache, _client(handler)).fetch(
        [_entry("a2020", "10.1/a"), _entry("b2020", "10.1/b")], online=True
    )
    assert len(seen) == 1 and seen[0].url.params["api_key"] == SECRET  # dikirim hanya ke OpenAlex
    assert any("HTTP 403" in n for n in result.notes)
    assert all(SECRET not in n for n in result.notes)
    db = tmp_path / "c.sqlite3"
    assert not db.exists() or SECRET not in db.read_bytes().decode("latin-1")
    assert net.redact(f"https://api.openalex.org/x?api_key={SECRET}&a=1") == (
        "https://api.openalex.org/x?api_key=***&a=1"
    )


def test_api_key_is_not_sent_to_crossref(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(net.OPENALEX_KEY_ENV, SECRET)
    monkeypatch.setenv(net.MAILTO_ENV, "bos@contoh.example")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json=_work(abstract=False)
            if request.url.host == "api.openalex.org"
            else {"message": {}},
        )

    AbstractFetcher(LocalCache(tmp_path / "c.sqlite3"), _client(handler)).fetch(
        [_entry("a2020", "10.1/a")], online=True
    )
    crossref = [r for r in seen if r.url.host == "api.crossref.org"]
    assert crossref and "api_key" not in crossref[0].url.params
    assert crossref[0].url.params["mailto"] == "bos@contoh.example"


def test_requests_never_contain_manuscript_text(tmp_path: Path) -> None:
    source = (
        f"# Pendahuluan\n\n{PROSE} (Penulis, 2020).\n\n## Daftar Pustaka\n\n"
        "Penulis, A. (2020). Judul Sintetis. Jurnal Uji. https://doi.org/10.1234/abcd\n"
    )
    doc = MarkdownParser().parse_text(source, Path("n.md"))
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_work(abstract=False))

    cache = LocalCache(tmp_path / "c.sqlite3")
    assert doc.bibliography_entries[0].doi == "10.1234/abcd"
    AbstractFetcher(cache, _client(handler)).fetch(doc.bibliography_entries, online=True)
    assert seen
    for request in seen:
        blob = (str(request.url) + request.content.decode() + str(dict(request.headers))).lower()
        for word in ("rahasia", "efisiensi", "kalimat naskah"):
            assert word not in blob


def test_network_errors_are_counted_not_cached(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("gagal", request=request)

    cache = LocalCache(tmp_path / "c.sqlite3")
    result = AbstractFetcher(cache, _client(handler)).fetch(
        [_entry("a2020", "10.1/a")], online=True
    )
    assert result.errors == 1 and result.abstracts == {}
    assert cache.get_abstract("doi:10.1/a") is None


def test_offline_mode_never_touches_network(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - harus tak dipanggil
        raise AssertionError("jaringan dipakai")

    cache = LocalCache(tmp_path / "c.sqlite3")
    cache.set_abstract(WorkAbstract(work_key="doi:10.1/a", abstract="Abstrak lokal."))
    result = AbstractFetcher(cache, _client(handler)).fetch(
        [_entry("a2020", "10.1/a"), _entry("b2020", "10.1/b")], online=False
    )
    assert result.abstracts["a2020"].abstract == "Abstrak lokal."
    assert any("--online" in n for n in result.notes)
