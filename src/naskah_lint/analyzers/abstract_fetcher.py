"""Pengambilan abstrak/topics karya yang dikutip dari OpenAlex (fallback Crossref), opt-in online.

Privasi: permintaan HANYA berisi pengenal pustaka (DOI atau OpenAlex ID) dan parameter
identitas opsional (``mailto``, ``api_key``). Teks naskah tidak pernah dikirim. Entri tanpa DOI
hanya diproses bila BibVerifier sebelumnya sudah menyimpan kandidat berkeyakinan tinggi di
cache lokal; modul ini tidak pernah melakukan pencarian judul sendiri.

Hemat kuota: deduplikasi per karya, cache lokal ``work_abstracts`` lebih dulu (termasuk hasil
"tidak tersedia"), batas permintaan per run, timeout, dan backoff saat HTTP 429. Kegagalan
jaringan, 403, atau kuota habis tidak menggagalkan run; semuanya dicatat sebagai catatan.
"""

from __future__ import annotations

import html
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx
from rapidfuzz import fuzz

from naskah_lint import net
from naskah_lint.models.schemas import Citation
from naskah_lint.storage.cache import (
    LocalCache,
    WorkAbstract,
    build_metadata_cache_key,
    build_work_key,
    normalize_doi,
    normalize_openalex_id,
)

OPENALEX_WORKS = "https://api.openalex.org/works"
CROSSREF_WORKS = "https://api.crossref.org/works"
OPENALEX_SELECT = "id,doi,title,abstract_inverted_index,topics,language,open_access"
DEFAULT_MAX_REQUESTS = 60
DEFAULT_MAX_RETRIES = 2
# Kandidat tanpa DOI dari BibVerifier dipakai hanya bila judulnya hampir sama persis.
HIGH_CONFIDENCE_TITLE = 90.0
_HIGH_CONFIDENCE_AUTHOR = 80.0
_JATS_TAG = re.compile(r"<[^>]+>")
_JATS_TITLE = re.compile(r"<jats:title>\s*(?:abstract|abstrak)\s*</jats:title>", re.IGNORECASE)


def rebuild_abstract(inverted_index: Any) -> str | None:
    """Susun ulang teks abstrak dari ``abstract_inverted_index`` OpenAlex."""
    if not isinstance(inverted_index, dict) or not inverted_index:
        return None
    positions: dict[int, str] = {}
    for word, places in inverted_index.items():
        if not isinstance(places, list):
            continue
        for place in places:
            if isinstance(place, int) and place >= 0:
                positions[place] = str(word)
    if not positions:
        return None
    return " ".join(positions[i] for i in sorted(positions)).strip() or None


def strip_jats(text: Any) -> str | None:
    """Buang tag JATS/XML dari abstrak Crossref dan rapikan spasi."""
    if not isinstance(text, str) or not text.strip():
        return None
    without_title = _JATS_TITLE.sub(" ", text)
    cleaned = html.unescape(_JATS_TAG.sub(" ", without_title))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or None


def _surname(name: str) -> str:
    name = name.strip()
    if "," in name:
        return name.split(",", 1)[0].strip().lower()
    parts = name.split()
    return parts[-1].strip(".,").lower() if parts else ""


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower())).strip()


def is_high_confidence(entry: Citation, payload: dict[str, Any]) -> bool:
    """Kandidat BibVerifier (entri tanpa DOI) cukup yakin: judul >= 90, tahun & penulis cocok."""
    if payload.get("status") != "found" or not entry.title:
        return False
    title = str(payload.get("title") or "")
    if not title:
        return False
    if fuzz.token_sort_ratio(_clean(entry.title), _clean(title)) < HIGH_CONFIDENCE_TITLE:
        return False
    year = payload.get("year")
    if entry.year is not None and isinstance(year, int) and year != entry.year:
        return False
    authors = [str(a) for a in payload.get("authors") or []]
    if entry.authors and authors:
        ours = [_surname(a) for a in entry.authors if _surname(a)]
        theirs = [_surname(a) for a in authors if _surname(a)]
        if (
            ours
            and theirs
            and not any(fuzz.ratio(a, b) >= _HIGH_CONFIDENCE_AUTHOR for a in ours for b in theirs)
        ):
            return False
    return True


@dataclass
class FetchResult:
    """Hasil satu run pengambilan abstrak."""

    abstracts: dict[str, WorkAbstract] = field(default_factory=dict)
    """Kunci sitasi entri pustaka -> rekaman karya (abstrak bisa None bila tidak tersedia)."""
    notes: list[str] = field(default_factory=list)
    network_requests: int = 0
    cache_hits: int = 0
    fetched: int = 0
    unavailable: int = 0
    skipped_no_identifier: int = 0
    skipped_limit: int = 0
    errors: int = 0


@dataclass
class _Target:
    work_key: str
    doi: str | None
    openalex_id: str | None
    citation_keys: list[str]


class _StopNetwork(Exception):
    """Hentikan permintaan berikutnya pada run ini (403/401, 429 berulang)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class AbstractFetcher:
    """Mengambil abstrak karya pustaka ber-DOI dengan cache, batas laju, dan privasi ketat."""

    def __init__(
        self,
        cache: LocalCache,
        client: httpx.Client | None = None,
        *,
        timeout: float = net.DEFAULT_TIMEOUT,
        max_requests: int = DEFAULT_MAX_REQUESTS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.cache = cache
        self._client = client
        self.timeout = timeout
        self.max_requests = max(0, max_requests)
        self.max_retries = max(0, max_retries)
        self._sleep = sleep

    # ---- publik -----------------------------------------------------------------------

    def fetch(self, entries: list[Citation], *, online: bool) -> FetchResult:
        """Kembalikan abstrak untuk entri pustaka; online=False hanya membaca cache."""
        result = FetchResult()
        targets = self._targets(entries, result)
        pending: list[_Target] = []
        for target in targets:
            cached = self.cache.get_abstract(target.work_key)
            if cached is not None:
                result.cache_hits += 1
                self._assign(result, target, cached)
            else:
                pending.append(target)

        if pending and online:
            self._fetch_online(pending, result)
        elif pending:
            result.notes.append(
                f"Abstrak: {len(pending)} karya belum ada di cache lokal; jalankan dengan "
                "--online untuk mengambilnya (hanya DOI/ID yang dikirim, bukan teks naskah)."
            )

        result.unavailable = sum(1 for r in result.abstracts.values() if not r.abstract)
        if result.unavailable:
            result.notes.append(f"Abstrak: {result.unavailable} abstrak tidak tersedia.")
        if result.skipped_no_identifier:
            result.notes.append(
                f"Abstrak: {result.skipped_no_identifier} entri pustaka dilewati karena tidak "
                "ber-DOI dan belum punya kandidat berkeyakinan tinggi dari verifikasi pustaka."
            )
        return result

    # ---- internal ---------------------------------------------------------------------

    def _targets(self, entries: list[Citation], result: FetchResult) -> list[_Target]:
        by_key: dict[str, _Target] = {}
        for entry in entries:
            if not entry.citation_key:
                continue
            doi = normalize_doi(entry.doi) if entry.doi else None
            openalex_id: str | None = None
            if doi is None:
                payload = self.cache.get_metadata(
                    build_metadata_cache_key(
                        doi=None,
                        title=entry.title or entry.raw_text,
                        authors=entry.authors,
                        year=entry.year,
                    )
                )
                if payload is not None and is_high_confidence(entry, payload):
                    doi = normalize_doi(str(payload["doi"])) if payload.get("doi") else None
                    raw_id = payload.get("openalex_id")
                    openalex_id = normalize_openalex_id(str(raw_id)) if raw_id else None
            work_key = build_work_key(doi=doi, openalex_id=openalex_id)
            if work_key is None:
                result.skipped_no_identifier += 1
                continue
            target = by_key.setdefault(work_key, _Target(work_key, doi, openalex_id, []))
            if entry.citation_key not in target.citation_keys:
                target.citation_keys.append(entry.citation_key)
        return list(by_key.values())

    @staticmethod
    def _assign(result: FetchResult, target: _Target, record: WorkAbstract) -> None:
        for key in target.citation_keys:
            result.abstracts[key] = record

    def _fetch_online(self, pending: list[_Target], result: FetchResult) -> None:
        client = self._client
        owns = client is None
        if client is None:
            client = net.make_client(self.timeout)
        stopped: str | None = None
        try:
            for target in pending:
                if stopped is not None:
                    break
                if result.network_requests >= self.max_requests:
                    result.skipped_limit += 1
                    continue
                try:
                    record = self._fetch_one(client, target, result)
                except _StopNetwork as stop:
                    stopped = stop.reason
                    break
                if record is not None:
                    stored = self.cache.set_abstract(record)
                    result.fetched += 1
                    self._assign(result, target, stored)
        finally:
            if owns:
                client.close()
        if result.skipped_limit:
            result.notes.append(
                f"Abstrak: batas {self.max_requests} permintaan per run tercapai; "
                f"{result.skipped_limit} karya ditunda ke run berikutnya."
            )
        if stopped is not None:
            result.notes.append(f"Abstrak: pengambilan dihentikan, {stopped}.")
        if result.errors:
            result.notes.append(
                f"Abstrak: {result.errors} permintaan gagal (timeout/jaringan); tidak di-cache."
            )

    def _fetch_one(
        self, client: httpx.Client, target: _Target, result: FetchResult
    ) -> WorkAbstract | None:
        if target.doi:
            path = f"{OPENALEX_WORKS}/doi:{quote(target.doi, safe='/')}"
        else:
            path = f"{OPENALEX_WORKS}/{target.openalex_id}"
        data = self._get_json(
            client, path, {"select": OPENALEX_SELECT, **net.openalex_params()}, result, "OpenAlex"
        )
        if data is _FAILED:
            return None
        record = WorkAbstract(work_key=target.work_key, doi=target.doi, source="none")
        if isinstance(data, dict):
            record = self._from_openalex(target, data)
        if record.abstract is None and target.doi and result.network_requests < self.max_requests:
            crossref = self._get_json(
                client,
                f"{CROSSREF_WORKS}/{quote(target.doi, safe='')}",
                net.crossref_params(),
                result,
                "Crossref",
            )
            if isinstance(crossref, dict):
                message = crossref.get("message")
                abstract = (
                    strip_jats(message.get("abstract")) if isinstance(message, dict) else None
                )
                if abstract:
                    update: dict[str, Any] = {"abstract": abstract, "source": "crossref"}
                    if not record.title and isinstance(message, dict):
                        titles = message.get("title")
                        if isinstance(titles, list) and titles:
                            update["title"] = str(titles[0])
                    record = record.model_copy(update=update)
        return record

    @staticmethod
    def _from_openalex(target: _Target, data: dict[str, Any]) -> WorkAbstract:
        topics: list[str] = []
        for topic in data.get("topics") or []:
            if isinstance(topic, dict) and topic.get("display_name"):
                topics.append(str(topic["display_name"]))
        open_access = data.get("open_access")
        oa_url = open_access.get("oa_url") if isinstance(open_access, dict) else None
        raw_id = data.get("id")
        abstract = rebuild_abstract(data.get("abstract_inverted_index"))
        return WorkAbstract(
            work_key=target.work_key,
            doi=target.doi,
            openalex_id=normalize_openalex_id(str(raw_id)) if raw_id else target.openalex_id,
            title=str(data.get("title") or "") or None,
            abstract=abstract,
            language=str(data.get("language") or "") or None,
            topics=topics[:10],
            oa_url=str(oa_url) if oa_url else None,
            source="openalex" if abstract else "none",
        )

    def _get_json(
        self,
        client: httpx.Client,
        url: str,
        params: dict[str, str],
        result: FetchResult,
        service: str,
    ) -> Any:
        """GET dengan backoff 429. 404 -> None; galat lain -> _FAILED; 401/403 -> _StopNetwork."""
        attempt = 0
        while True:
            result.network_requests += 1
            try:
                response = client.get(url, params=params)
            except httpx.TimeoutException:
                result.errors += 1
                return _FAILED
            except httpx.RequestError:
                result.errors += 1
                return _FAILED
            status = response.status_code
            if status == 404:
                return None
            if status in {401, 403}:
                raise _StopNetwork(
                    f"{service} menolak akses (HTTP {status}; kunci API tidak sah atau kuota habis)"
                )
            if status == 429:
                if attempt >= self.max_retries or result.network_requests >= self.max_requests:
                    raise _StopNetwork(f"{service} membatasi laju (HTTP 429) setelah backoff")
                attempt += 1
                self._sleep(self._retry_after(response, attempt))
                continue
            if status >= 400:
                result.errors += 1
                return _FAILED
            try:
                return response.json()
            except ValueError:
                result.errors += 1
                return _FAILED

    @staticmethod
    def _retry_after(response: httpx.Response, attempt: int) -> float:
        header = response.headers.get("Retry-After", "")
        try:
            return min(30.0, max(0.0, float(header)))
        except ValueError:
            return float(2 ** (attempt - 1))


_FAILED = object()
