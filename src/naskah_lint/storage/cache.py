"""Local SQLite cache for Crossref/OpenAlex lookups and parsed ./refs/ PDFs."""

from __future__ import annotations

from pathlib import Path
from typing import Any


class LocalCache:
    """Manages local SQLite storage to avoid redundant API calls and PDF re-parsing."""

    def __init__(self, db_path: Path = Path(".naskah-lint/cache.sqlite3")) -> None:
        self.db_path = db_path

    def get_metadata(self, key: str) -> dict[str, Any] | None:
        """Retrieve cached bibliographic metadata by DOI or normalized title key.

        Status: Stub awal (v0.1-alpha).
        """
        raise NotImplementedError("LocalCache.get_metadata belum diimplementasikan.")

    def set_metadata(self, key: str, payload: dict[str, Any]) -> None:
        """Persist bibliographic metadata payload into local SQLite cache.

        Status: Stub awal (v0.1-alpha).
        """
        raise NotImplementedError("LocalCache.set_metadata belum diimplementasikan.")
