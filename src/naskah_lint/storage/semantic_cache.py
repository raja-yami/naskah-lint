"""Cache SQLite lokal untuk vonis ``claim_auditor`` (v0.4, Fase 1; belum dipakai analyzer).

Berkas terpisah ``.naskah-lint/semantic.sqlite`` dengan ``schema_meta`` sendiri: ``refs.sqlite``
adalah indeks korpus yang boleh dihapus lalu dibangun ulang, sedangkan ``cache.sqlite3`` memuat
metadata Crossref/OpenAlex. Vonis LLM yang mahal dihitung tidak boleh ikut hilang bersama
keduanya.

Skema (versi mulai 1):
- ``semantic_verdicts``: JSON mentah keluaran model per
  ``(claim_hash, source_sha256, evidence_hash, model_id, prompt_version)``. Yang disimpan adalah
  teks mentah, bukan vonis tervalidasi, supaya validator bisa diperbaiki dan dijalankan ulang
  tanpa memanggil model lagi.
- ``semantic_queries``: terjemahan kueri retrieval per ``(claim_hash, model_id, prompt_version)``.

Teks klaim tidak pernah disimpan, hanya hash-nya. Galat transport (timeout, server mati) tidak
boleh ditulis ke cache oleh pemanggil. ``get_*`` tidak membuat berkas bila belum ada.
"""

from __future__ import annotations

import hashlib
import sqlite3
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from naskah_lint.textutils import normalize_ws

DEFAULT_SEMANTIC_DB_PATH = Path(".naskah-lint/semantic.sqlite")
SEMANTIC_SCHEMA_VERSION = 1


def text_hash(text: str) -> str:
    """SHA-256 heksadesimal dari teks yang spasinya dinormalkan dan huruf kecilnya disamakan."""
    normalized = normalize_ws(text).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def claim_hash(sentence: str) -> str:
    """Hash klaim (kalimat bersitasi) untuk kunci cache."""
    return text_hash(sentence)


def evidence_hash(chunk_texts: Sequence[str]) -> str:
    """Hash potongan bukti yang disuapkan ke model, SENSITIF terhadap urutan.

    Urutan ikut menentukan keluaran model, jadi suara kedua (urutan potongan dibalik) otomatis
    mendapat kunci cache sendiri.
    """
    digests = "\n".join(text_hash(text) for text in chunk_texts)
    return hashlib.sha256(digests.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class VerdictKey:
    """Kunci satu vonis: klaim, sumber, bukti, model, dan versi prompt."""

    claim_hash: str
    source_sha256: str
    evidence_hash: str
    model_id: str
    prompt_version: str


def _migrate_v1(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS semantic_verdicts (
            claim_hash TEXT NOT NULL,
            source_sha256 TEXT NOT NULL,
            evidence_hash TEXT NOT NULL,
            model_id TEXT NOT NULL,
            prompt_version TEXT NOT NULL,
            raw_json TEXT NOT NULL,
            created_at REAL NOT NULL,
            PRIMARY KEY (claim_hash, source_sha256, evidence_hash, model_id, prompt_version)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS semantic_queries (
            claim_hash TEXT NOT NULL,
            model_id TEXT NOT NULL,
            prompt_version TEXT NOT NULL,
            query_text TEXT NOT NULL,
            created_at REAL NOT NULL,
            PRIMARY KEY (claim_hash, model_id, prompt_version)
        )
        """
    )


_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {1: _migrate_v1}


def read_semantic_schema_version(conn: sqlite3.Connection) -> int:
    """Versi skema tersimpan; 0 bila ``schema_meta`` belum ada."""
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


def migrate_semantic(conn: sqlite3.Connection) -> int:
    """Naikkan skema ke ``SEMANTIC_SCHEMA_VERSION`` secara bertahap dan idempoten."""
    with conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        version = read_semantic_schema_version(conn)
        for target in range(version + 1, SEMANTIC_SCHEMA_VERSION + 1):
            _MIGRATIONS[target](conn)
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('schema_version', ?)",
                (str(target),),
            )
            version = target
    return version


class SemanticCache:
    """Cache vonis dan terjemahan kueri ``claim_auditor``. Galat SQLite dilempar ke pemanggil."""

    def __init__(self, db_path: Path = DEFAULT_SEMANTIC_DB_PATH) -> None:
        self.db_path = db_path
        self._migrated = False

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        try:
            if not self._migrated:
                migrate_semantic(conn)
                self._migrated = True
            with conn:
                yield conn
        finally:
            conn.close()

    def get_verdict(self, key: VerdictKey) -> str | None:
        """JSON mentah tersimpan untuk ``key``, atau None (termasuk bila berkas belum ada)."""
        if not self.db_path.exists():
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT raw_json FROM semantic_verdicts WHERE claim_hash = ? AND source_sha256 = ? "
                "AND evidence_hash = ? AND model_id = ? AND prompt_version = ?",
                (
                    key.claim_hash,
                    key.source_sha256,
                    key.evidence_hash,
                    key.model_id,
                    key.prompt_version,
                ),
            ).fetchone()
        return str(row[0]) if row is not None else None

    def put_verdict(self, key: VerdictKey, raw_json: str) -> None:
        """Simpan (atau timpa) JSON mentah keluaran model untuk ``key``."""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO semantic_verdicts "
                "(claim_hash, source_sha256, evidence_hash, model_id, prompt_version, "
                "raw_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    key.claim_hash,
                    key.source_sha256,
                    key.evidence_hash,
                    key.model_id,
                    key.prompt_version,
                    raw_json,
                    time.time(),
                ),
            )

    def get_query(self, claim_key: str, model_id: str, prompt_version: str) -> str | None:
        """Kueri terjemahan tersimpan untuk ``claim_key`` (hasil ``claim_hash``), atau None."""
        if not self.db_path.exists():
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT query_text FROM semantic_queries "
                "WHERE claim_hash = ? AND model_id = ? AND prompt_version = ?",
                (claim_key, model_id, prompt_version),
            ).fetchone()
        return str(row[0]) if row is not None else None

    def put_query(
        self, claim_key: str, model_id: str, prompt_version: str, query_text: str
    ) -> None:
        """Simpan kueri terjemahan; ``claim_key`` adalah hasil ``claim_hash``."""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO semantic_queries "
                "(claim_hash, model_id, prompt_version, query_text, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (claim_key, model_id, prompt_version, query_text, time.time()),
            )

    def stats(self) -> dict[str, int]:
        """Jumlah baris per tabel dan versi skema; semua 0 bila berkas belum ada."""
        if not self.db_path.exists():
            return {"schema_version": 0, "verdicts": 0, "queries": 0}
        with self._connect() as conn:
            verdicts = conn.execute("SELECT COUNT(*) FROM semantic_verdicts").fetchone()[0]
            queries = conn.execute("SELECT COUNT(*) FROM semantic_queries").fetchone()[0]
            version = read_semantic_schema_version(conn)
        return {"schema_version": version, "verdicts": int(verdicts), "queries": int(queries)}
