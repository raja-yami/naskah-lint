"""v0.2b Langkah 3: schema_meta, migrasi bertahap, dan tabel work_abstracts."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from naskah_lint.storage.cache import (
    DEFAULT_ABSTRACT_TTL_SECONDS,
    SCHEMA_VERSION,
    LocalCache,
    WorkAbstract,
    build_work_key,
    migrate,
    read_schema_version,
)


def _make_v1_db(path: Path) -> None:
    """Berkas cache gaya v0.1/v0.2a: hanya metadata_cache, tanpa schema_meta."""
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE metadata_cache (cache_key TEXT PRIMARY KEY, payload_json TEXT NOT NULL, "
        "created_at REAL NOT NULL, expires_at REAL NOT NULL)"
    )
    conn.execute(
        "INSERT INTO metadata_cache VALUES (?, ?, ?, ?)",
        ("doi:10.1/lama", json.dumps({"title": "Judul Lama"}), time.time(), time.time() + 3600),
    )
    conn.commit()
    conn.close()


def _tables(path: Path) -> set[str]:
    conn = sqlite3.connect(path)
    try:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()


def test_v1_file_is_migrated_and_old_data_kept(tmp_path: Path) -> None:
    db = tmp_path / "lama.sqlite3"
    _make_v1_db(db)
    cache = LocalCache(db)
    assert cache.get_metadata("doi:10.1/lama") == {"title": "Judul Lama"}
    assert cache.schema_version() == SCHEMA_VERSION == 2
    assert {"schema_meta", "metadata_cache", "work_abstracts"} <= _tables(db)
    assert "source_docs" not in _tables(db) and "source_chunks" not in _tables(db)


def test_migration_is_idempotent(tmp_path: Path) -> None:
    db = tmp_path / "lama.sqlite3"
    _make_v1_db(db)
    for _ in range(3):
        conn = sqlite3.connect(db)
        assert migrate(conn) == SCHEMA_VERSION
        conn.close()
    conn = sqlite3.connect(db)
    rows = conn.execute("SELECT key, value FROM schema_meta").fetchall()
    count = conn.execute("SELECT COUNT(*) FROM metadata_cache").fetchone()[0]
    conn.close()
    assert rows == [("schema_version", str(SCHEMA_VERSION))]
    assert count == 1
    assert LocalCache(db).get_metadata("doi:10.1/lama") == {"title": "Judul Lama"}


def test_newer_schema_version_is_never_downgraded(tmp_path: Path) -> None:
    db = tmp_path / "baru.sqlite3"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute("INSERT INTO schema_meta VALUES ('schema_version', '9')")
    conn.commit()
    assert migrate(conn) == 9
    assert read_schema_version(conn) == 9
    conn.close()


def test_fresh_file_starts_at_current_version(tmp_path: Path) -> None:
    cache = LocalCache(tmp_path / "sub" / "c.sqlite3")
    cache.set_metadata("k", {"a": 1})
    assert cache.schema_version() == SCHEMA_VERSION


def test_abstract_roundtrip_ttl_and_unavailable_marker(tmp_path: Path) -> None:
    cache = LocalCache(tmp_path / "c.sqlite3")
    assert cache.abstract_ttl_seconds == DEFAULT_ABSTRACT_TTL_SECONDS == 30 * 24 * 3600
    key = build_work_key(doi="https://doi.org/10.5555/ABC.")
    assert key == "doi:10.5555/abc"
    stored = cache.set_abstract(
        WorkAbstract(
            work_key=key,
            doi="10.5555/abc",
            openalex_id="W123",
            title="Judul Sintetis",
            abstract="Abstrak sintetis pendek.",
            language="en",
            topics=["Topik A", "Topik B"],
            source="openalex",
        )
    )
    assert stored.expires_at - stored.fetched_at == DEFAULT_ABSTRACT_TTL_SECONDS
    loaded = cache.get_abstract(key)
    assert loaded is not None and loaded.topics == ["Topik A", "Topik B"]
    assert loaded.abstract == "Abstrak sintetis pendek."

    missing = build_work_key(openalex_id="https://openalex.org/W999")
    assert missing == "openalex:W999"
    cache.set_abstract(WorkAbstract(work_key=missing, source="none"))
    none_record = cache.get_abstract(missing)
    assert none_record is not None and none_record.abstract is None

    cache.set_abstract(WorkAbstract(work_key="doi:10.1/kedaluwarsa"), ttl_seconds=0)
    assert cache.get_abstract("doi:10.1/kedaluwarsa") is None


def test_configurable_abstract_ttl(tmp_path: Path) -> None:
    cache = LocalCache(tmp_path / "c.sqlite3", abstract_ttl_seconds=60)
    stored = cache.set_abstract(WorkAbstract(work_key="doi:10.1/x"))
    assert stored.expires_at - stored.fetched_at == 60


def test_build_work_key_requires_identifier() -> None:
    assert build_work_key() is None
    assert build_work_key(openalex_id="bukan-id") is None
