"""Local SQLite cache for Crossref/OpenAlex lookups and fetched abstracts.

Skema berversi lewat tabel ``schema_meta`` dan migrasi bertahap:

- v1: ``metadata_cache`` (hasil verifikasi Crossref/OpenAlex, TTL 7 hari).
- v2: ``work_abstracts`` (abstrak/topics OpenAlex atau Crossref per karya, TTL 30 hari).

Indeks teks PDF ``./refs/`` (``source_docs``/``source_chunks``) sengaja berada di berkas lain,
``refs.sqlite`` (lihat ``refs_index.py``), dengan ``schema_meta`` sendiri.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from naskah_lint.doi import normalize_doi

DEFAULT_CACHE_PATH = Path(".naskah-lint/cache.sqlite3")
DEFAULT_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days
DEFAULT_ABSTRACT_TTL_SECONDS = 30 * 24 * 60 * 60  # 30 days
SCHEMA_VERSION = 2

_OPENALEX_ID_RE = re.compile(r"^(?:https?://openalex\.org/)?(W\d+)$", re.IGNORECASE)


def normalize_openalex_id(openalex_id: str) -> str | None:
    """Return the short OpenAlex work ID ("W123") or None if the value is not one."""
    match = _OPENALEX_ID_RE.match(openalex_id.strip())
    return match.group(1).upper() if match else None


def build_metadata_cache_key(
    *,
    doi: str | None = None,
    title: str | None = None,
    authors: list[str] | None = None,
    year: int | None = None,
) -> str:
    """Build a deterministic cache key from DOI or normalized title+authors+year."""
    if doi and doi.strip():
        return f"doi:{normalize_doi(doi)}"

    norm_title = re.sub(r"\s+", " ", (title or "").strip().lower())
    norm_authors = "|".join(
        re.sub(r"\s+", " ", a.strip().lower()) for a in (authors or []) if a.strip()
    )
    norm_year = str(year) if year is not None else ""
    fingerprint = f"{norm_title}::{norm_authors}::{norm_year}"
    digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()
    # "ref2:" (v0.3): hasil pencarian judul v0.2 ("ref:") memakai ambang longgar dan bisa memuat
    # false match; ruang kunci baru membuatnya tidak pernah terbaca lagi (kedaluwarsa sendiri).
    return f"ref2:{digest}"


def build_work_key(*, doi: str | None = None, openalex_id: str | None = None) -> str | None:
    """Kunci ``work_abstracts``: DOI ternormalisasi bila ada, selain itu OpenAlex ID."""
    if doi and doi.strip():
        return f"doi:{normalize_doi(doi)}"
    if openalex_id:
        short = normalize_openalex_id(openalex_id)
        if short:
            return f"openalex:{short}"
    return None


class WorkAbstract(BaseModel):
    """Abstrak dan metadata ringkas satu karya yang di-cache secara lokal.

    ``abstract`` boleh ``None``: hasil "abstrak tidak tersedia" juga di-cache agar tidak
    meminta ulang ke jaringan sebelum TTL habis.
    """

    model_config = ConfigDict(extra="forbid")

    work_key: str = Field(min_length=3)
    doi: str | None = None
    openalex_id: str | None = None
    title: str | None = None
    abstract: str | None = None
    language: str | None = None
    topics: list[str] = Field(default_factory=list)
    oa_url: str | None = None
    source: str = "openalex"
    fetched_at: float = 0.0
    expires_at: float = 0.0


def _migrate_v1(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS metadata_cache (
            cache_key TEXT PRIMARY KEY,
            payload_json TEXT NOT NULL,
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL
        )
        """
    )


def _migrate_v2(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS work_abstracts (
            work_key TEXT PRIMARY KEY,
            doi TEXT,
            openalex_id TEXT,
            title TEXT,
            abstract TEXT,
            language TEXT,
            topics_json TEXT NOT NULL DEFAULT '[]',
            oa_url TEXT,
            source TEXT NOT NULL,
            fetched_at REAL NOT NULL,
            expires_at REAL NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_work_abstracts_oa ON work_abstracts(openalex_id)")


_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {1: _migrate_v1, 2: _migrate_v2}


def read_schema_version(conn: sqlite3.Connection) -> int:
    """Versi skema tersimpan; 0 bila ``schema_meta`` belum ada (berkas baru atau pra-v0.2b)."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_meta'"
    ).fetchone()
    if exists is None:
        return 0
    row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
    try:
        return int(row[0]) if row is not None else 0
    except (TypeError, ValueError):
        return 0


def migrate(conn: sqlite3.Connection) -> int:
    """Naikkan skema ke ``SCHEMA_VERSION`` secara bertahap dan idempoten.

    Berkas lama tanpa ``schema_meta`` (hanya ``metadata_cache``) dianggap v0 lalu dinaikkan;
    data ``metadata_cache`` tidak disentuh. Versi yang lebih baru dari yang dikenal dibiarkan
    apa adanya (tidak pernah diturunkan). Mengembalikan versi akhir.
    """
    with conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        version = read_schema_version(conn)
        for target in range(version + 1, SCHEMA_VERSION + 1):
            _MIGRATIONS[target](conn)
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('schema_version', ?)",
                (str(target),),
            )
            version = target
    return version


class LocalCache:
    """Manages local SQLite storage to avoid redundant API calls."""

    def __init__(
        self,
        db_path: Path = DEFAULT_CACHE_PATH,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        abstract_ttl_seconds: int = DEFAULT_ABSTRACT_TTL_SECONDS,
    ) -> None:
        self.db_path = db_path
        self.ttl_seconds = ttl_seconds
        self.abstract_ttl_seconds = abstract_ttl_seconds
        self._migrated = False

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        try:
            if not self._migrated:
                migrate(conn)
                self._migrated = True
            with conn:
                yield conn
        finally:
            conn.close()

    def schema_version(self) -> int:
        """Versi skema berkas cache (menjalankan migrasi bila perlu)."""
        with self._connect() as conn:
            return read_schema_version(conn)

    # ---- metadata_cache (v1) -----------------------------------------------------------

    def get_metadata(self, key: str) -> dict[str, Any] | None:
        """Retrieve cached bibliographic metadata by key if present and not expired."""
        if not self.db_path.exists():
            return None

        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, expires_at FROM metadata_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
            if row is None:
                return None

            payload_json, expires_at = row
            if float(expires_at) <= now:
                conn.execute("DELETE FROM metadata_cache WHERE cache_key = ?", (key,))
                return None

            try:
                loaded = json.loads(str(payload_json))
            except json.JSONDecodeError:
                conn.execute("DELETE FROM metadata_cache WHERE cache_key = ?", (key,))
                return None

            return loaded if isinstance(loaded, dict) else None

    def set_metadata(
        self,
        key: str,
        payload: dict[str, Any],
        ttl_seconds: int | None = None,
    ) -> None:
        """Persist bibliographic metadata payload into local SQLite cache with TTL."""
        now = time.time()
        ttl = self.ttl_seconds if ttl_seconds is None else ttl_seconds
        expires_at = now + max(0, ttl)
        serialized = json.dumps(payload, ensure_ascii=False)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO metadata_cache
                    (cache_key, payload_json, created_at, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (key, serialized, now, expires_at),
            )

    # ---- work_abstracts (v2) -----------------------------------------------------------

    def get_abstract(self, work_key: str) -> WorkAbstract | None:
        """Ambil abstrak ter-cache yang belum kedaluwarsa; entri kedaluwarsa dihapus."""
        if not self.db_path.exists():
            return None
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT work_key, doi, openalex_id, title, abstract, language, topics_json,
                       oa_url, source, fetched_at, expires_at
                FROM work_abstracts WHERE work_key = ?
                """,
                (work_key,),
            ).fetchone()
            if row is None:
                return None
            if float(row[10]) <= time.time():
                conn.execute("DELETE FROM work_abstracts WHERE work_key = ?", (work_key,))
                return None
            try:
                topics = json.loads(str(row[6]))
            except json.JSONDecodeError:
                topics = []
            return WorkAbstract(
                work_key=row[0],
                doi=row[1],
                openalex_id=row[2],
                title=row[3],
                abstract=row[4],
                language=row[5],
                topics=[str(t) for t in topics] if isinstance(topics, list) else [],
                oa_url=row[7],
                source=row[8],
                fetched_at=float(row[9]),
                expires_at=float(row[10]),
            )

    def set_abstract(self, record: WorkAbstract, ttl_seconds: int | None = None) -> WorkAbstract:
        """Simpan abstrak (atau hasil "tidak tersedia") dengan TTL; kembalikan rekaman tersimpan."""
        now = time.time()
        ttl = self.abstract_ttl_seconds if ttl_seconds is None else ttl_seconds
        stored = record.model_copy(update={"fetched_at": now, "expires_at": now + max(0, ttl)})
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO work_abstracts
                    (work_key, doi, openalex_id, title, abstract, language, topics_json,
                     oa_url, source, fetched_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    stored.work_key,
                    stored.doi,
                    stored.openalex_id,
                    stored.title,
                    stored.abstract,
                    stored.language,
                    json.dumps(stored.topics, ensure_ascii=False),
                    stored.oa_url,
                    stored.source,
                    stored.fetched_at,
                    stored.expires_at,
                ),
            )
        return stored
