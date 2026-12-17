"""Local SQLite cache for Crossref/OpenAlex lookups and parsed ./refs/ PDFs."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

DEFAULT_CACHE_PATH = Path(".naskah-lint/cache.sqlite3")
DEFAULT_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days

_DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)


def normalize_doi(doi: str) -> str:
    """Normalize a DOI string by stripping URL prefixes and whitespace."""
    cleaned = _DOI_PREFIX_RE.sub("", doi.strip())
    return cleaned.rstrip(".").lower()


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
    return f"ref:{digest}"


class LocalCache:
    """Manages local SQLite storage to avoid redundant API calls and PDF re-parsing."""

    def __init__(
        self,
        db_path: Path = DEFAULT_CACHE_PATH,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> None:
        self.db_path = db_path
        self.ttl_seconds = ttl_seconds

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        try:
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
            with conn:
                yield conn
        finally:
            conn.close()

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
