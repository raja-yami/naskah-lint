"""Indeks korpus lokal PDF ``./refs/`` di ``.naskah-lint/refs.sqlite``.

Berkas ini sengaja terpisah dari cache Crossref/OpenAlex (``cache.sqlite3``): isinya diturunkan
dari PDF milik pengguna, dapat dibangun ulang kapan saja, dan tidak pernah memakai jaringan.

Skema (``schema_meta`` sendiri, versi mulai 1):

- ``source_docs``: satu baris per PDF (``sha256`` unik, status ``ok`` | ``no_text`` | ``error``).
- ``source_chunks``: potongan teks per dokumen dengan rentang halaman dan posisi karakter.
- ``source_chunks_fts``: indeks FTS5 (``external content``) pada ``text_norm``, disinkronkan
  trigger ``source_chunks_ai/ad/au``. Bila SQLite tidak punya FTS5, pencarian jatuh ke BM25
  di memori (``rank-bm25``) dengan kontrak hasil yang sama (``search`` mengembalikan ``ChunkHit``).
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from rank_bm25 import BM25Okapi

from naskah_lint.textutils import search_tokens

DEFAULT_REFS_INDEX_PATH = Path(".naskah-lint/refs.sqlite")
REFS_SCHEMA_VERSION = 1
MAX_QUERY_TOKENS = 64
FTS_TOKENIZE = "unicode61 remove_diacritics 2"

DocStatus = Literal["ok", "no_text", "error"]
SearchEngine = Literal["fts5", "bm25"]


class SourceDoc(BaseModel):
    """Satu baris ``source_docs`` (``chunk_count`` dihitung saat dibaca)."""

    model_config = ConfigDict(extra="forbid")

    doc_id: int
    path: str
    sha256: str
    size: int
    mtime_ns: int
    page_count: int = 0
    extractor: str
    extractor_version: str
    status: DocStatus
    error: str | None = None
    indexed_at: float = 0.0
    chunk_count: int = 0


class ChunkRecord(BaseModel):
    """Potongan teks siap simpan. Posisi karakter menunjuk ke teks kanonik dokumen."""

    model_config = ConfigDict(extra="forbid")

    ord: int = Field(ge=0)
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    text: str
    text_norm: str
    token_count: int = Field(ge=0)


class StoredChunk(ChunkRecord):
    """Potongan yang sudah tersimpan."""

    chunk_id: int
    doc_id: int


class ChunkHit(BaseModel):
    """Hasil pencarian: skor lebih besar berarti lebih relevan (urutan, bukan nilai mutlak)."""

    model_config = ConfigDict(extra="forbid")

    chunk_id: int
    doc_id: int
    path: str
    ord: int
    page_start: int | None
    page_end: int | None
    char_start: int
    char_end: int
    text: str
    score: float
    engine: SearchEngine


class IndexStats(BaseModel):
    """Ringkasan isi indeks."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int
    engine: SearchEngine
    docs_total: int = 0
    docs_by_status: dict[str, int] = Field(default_factory=dict)
    chunks_total: int = 0
    pages_total: int = 0
    size_bytes: int = 0


def fts5_available(conn: sqlite3.Connection | None = None) -> bool:
    """True bila build SQLite ini mendukung FTS5 (dicoba langsung, bukan ditebak)."""
    probe = conn if conn is not None else sqlite3.connect(":memory:")
    try:
        probe.execute("CREATE VIRTUAL TABLE temp.__naskah_fts5_probe USING fts5(x)")
        probe.execute("DROP TABLE temp.__naskah_fts5_probe")
        return True
    except sqlite3.Error:
        return False
    finally:
        if conn is None:
            probe.close()


def _migrate_v1(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS source_docs (
            doc_id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL UNIQUE,
            sha256 TEXT NOT NULL UNIQUE,
            size INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            page_count INTEGER NOT NULL DEFAULT 0,
            extractor TEXT NOT NULL,
            extractor_version TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('ok', 'no_text', 'error')),
            error TEXT,
            indexed_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS source_chunks (
            chunk_id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id INTEGER NOT NULL REFERENCES source_docs(doc_id) ON DELETE CASCADE,
            ord INTEGER NOT NULL,
            page_start INTEGER,
            page_end INTEGER,
            char_start INTEGER NOT NULL,
            char_end INTEGER NOT NULL,
            text TEXT NOT NULL,
            text_norm TEXT NOT NULL,
            token_count INTEGER NOT NULL,
            UNIQUE (doc_id, ord)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_source_chunks_page ON source_chunks(page_start, doc_id)"
    )


_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {1: _migrate_v1}

_FTS_TABLE_SQL = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS source_chunks_fts USING fts5("
    f"text_norm, content='source_chunks', content_rowid='chunk_id', tokenize='{FTS_TOKENIZE}')"
)
_FTS_TRIGGERS: dict[str, str] = {
    "source_chunks_ai": """
        CREATE TRIGGER IF NOT EXISTS source_chunks_ai AFTER INSERT ON source_chunks BEGIN
            INSERT INTO source_chunks_fts(rowid, text_norm) VALUES (new.chunk_id, new.text_norm);
        END
    """,
    "source_chunks_ad": """
        CREATE TRIGGER IF NOT EXISTS source_chunks_ad AFTER DELETE ON source_chunks BEGIN
            INSERT INTO source_chunks_fts(source_chunks_fts, rowid, text_norm)
            VALUES ('delete', old.chunk_id, old.text_norm);
        END
    """,
    "source_chunks_au": """
        CREATE TRIGGER IF NOT EXISTS source_chunks_au AFTER UPDATE ON source_chunks BEGIN
            INSERT INTO source_chunks_fts(source_chunks_fts, rowid, text_norm)
            VALUES ('delete', old.chunk_id, old.text_norm);
            INSERT INTO source_chunks_fts(rowid, text_norm) VALUES (new.chunk_id, new.text_norm);
        END
    """,
}


def read_refs_schema_version(conn: sqlite3.Connection) -> int:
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


def migrate_refs(conn: sqlite3.Connection) -> int:
    """Naikkan skema ``refs.sqlite`` secara bertahap dan idempoten; mengembalikan versi akhir."""
    with conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        version = read_refs_schema_version(conn)
        for target in range(version + 1, REFS_SCHEMA_VERSION + 1):
            _MIGRATIONS[target](conn)
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('schema_version', ?)",
                (str(target),),
            )
            version = target
    return version


def _meta_get(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM schema_meta WHERE key = ?", (key,)).fetchone()
    return str(row[0]) if row is not None else None


def _meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO schema_meta (key, value) VALUES (?, ?)", (key, value))


def build_fts_query(tokens: Sequence[str]) -> str:
    """Kueri FTS5 OR dari token (tiap token dikutip, jadi aman dari sintaks FTS)."""
    unique = list(dict.fromkeys(t for t in tokens if t))[:MAX_QUERY_TOKENS]
    return " OR ".join(f'"{t}"' for t in unique)


_ROW_COLUMNS = (
    "c.chunk_id, c.doc_id, d.path, c.ord, c.page_start, c.page_end, c.char_start, c.char_end, "
    "c.text"
)


class RefsIndex:
    """Akses ke ``refs.sqlite``: skema, tulis dokumen/potongan, dan pencarian.

    ``use_fts``: ``None`` = otomatis (FTS5 bila tersedia), ``False`` = paksa jalur BM25 memori,
    ``True`` = wajib FTS5 (galat bila tidak tersedia).
    """

    def __init__(
        self, db_path: Path = DEFAULT_REFS_INDEX_PATH, *, use_fts: bool | None = None
    ) -> None:
        self.db_path = db_path
        self._requested_fts = use_fts
        self._prepared = False
        self._fts_on = False
        self._bm25_cache: tuple[tuple[int, int], BM25Okapi, list[tuple[int, int, int]]] | None = (
            None
        )

    # ---- koneksi dan skema -------------------------------------------------------------

    def exists(self) -> bool:
        """True bila berkas indeks sudah ada di disk."""
        return self.db_path.is_file()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            if not self._prepared:
                migrate_refs(conn)
                self._prepare_fts(conn)
                self._prepared = True
            with conn:
                yield conn
        finally:
            conn.close()

    def _prepare_fts(self, conn: sqlite3.Connection) -> None:
        """Pasang atau lepas objek FTS5 sesuai ketersediaan dan permintaan; isi ulang bila perlu."""
        available = fts5_available(conn)
        if self._requested_fts is True and not available:
            raise RuntimeError("SQLite pada sistem ini tidak mendukung FTS5.")
        want = available if self._requested_fts is None else (self._requested_fts and available)
        with conn:
            if want:
                conn.execute(_FTS_TABLE_SQL)
                if _meta_get(conn, "fts_synced") != "1":
                    conn.execute(
                        "INSERT INTO source_chunks_fts(source_chunks_fts) VALUES('rebuild')"
                    )
                for sql in _FTS_TRIGGERS.values():
                    conn.execute(sql)
                _meta_set(conn, "fts_synced", "1")
            else:
                for name in _FTS_TRIGGERS:
                    conn.execute(f"DROP TRIGGER IF EXISTS {name}")
                _meta_set(conn, "fts_synced", "0")
        self._fts_on = want

    @property
    def engine(self) -> SearchEngine:
        """Mesin pencarian aktif (membuka berkas bila perlu)."""
        with self._connect():
            pass
        return "fts5" if self._fts_on else "bm25"

    def schema_version(self) -> int:
        """Versi skema berkas indeks (menjalankan migrasi bila perlu)."""
        with self._connect() as conn:
            return read_refs_schema_version(conn)

    # ---- dokumen -----------------------------------------------------------------------

    @staticmethod
    def _doc_from_row(row: Sequence[Any]) -> SourceDoc:
        return SourceDoc(
            doc_id=row[0],
            path=row[1],
            sha256=row[2],
            size=row[3],
            mtime_ns=row[4],
            page_count=row[5],
            extractor=row[6],
            extractor_version=row[7],
            status=row[8],
            error=row[9],
            indexed_at=row[10],
            chunk_count=row[11],
        )

    _DOC_SELECT = (
        "SELECT d.doc_id, d.path, d.sha256, d.size, d.mtime_ns, d.page_count, d.extractor, "
        "d.extractor_version, d.status, d.error, d.indexed_at, "
        "(SELECT COUNT(*) FROM source_chunks c WHERE c.doc_id = d.doc_id) FROM source_docs d"
    )

    def list_docs(self) -> list[SourceDoc]:
        """Semua dokumen terindeks, terurut menurut path."""
        with self._connect() as conn:
            rows = conn.execute(f"{self._DOC_SELECT} ORDER BY d.path").fetchall()
        return [self._doc_from_row(r) for r in rows]

    def get_doc_by_path(self, path: str) -> SourceDoc | None:
        """Dokumen menurut path relatif (posix), atau ``None``."""
        with self._connect() as conn:
            row = conn.execute(f"{self._DOC_SELECT} WHERE d.path = ?", (path,)).fetchone()
        return self._doc_from_row(row) if row is not None else None

    def get_doc_by_sha(self, sha256: str) -> SourceDoc | None:
        """Dokumen menurut hash isi, atau ``None``."""
        with self._connect() as conn:
            row = conn.execute(f"{self._DOC_SELECT} WHERE d.sha256 = ?", (sha256,)).fetchone()
        return self._doc_from_row(row) if row is not None else None

    def replace_document(
        self,
        *,
        path: str,
        sha256: str,
        size: int,
        mtime_ns: int,
        page_count: int,
        extractor: str,
        extractor_version: str,
        status: DocStatus,
        error: str | None,
        chunks: Iterable[ChunkRecord],
    ) -> int:
        """Ganti dokumen di ``path`` (beserta potongannya) secara atomik; kembalikan ``doc_id``."""
        with self._connect() as conn:
            conn.execute("DELETE FROM source_docs WHERE path = ?", (path,))
            cursor = conn.execute(
                """
                INSERT INTO source_docs
                    (path, sha256, size, mtime_ns, page_count, extractor, extractor_version,
                     status, error, indexed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    path,
                    sha256,
                    size,
                    mtime_ns,
                    page_count,
                    extractor,
                    extractor_version,
                    status,
                    error,
                    time.time(),
                ),
            )
            doc_id = int(cursor.lastrowid or 0)
            conn.executemany(
                """
                INSERT INTO source_chunks
                    (doc_id, ord, page_start, page_end, char_start, char_end, text, text_norm,
                     token_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    (
                        doc_id,
                        c.ord,
                        c.page_start,
                        c.page_end,
                        c.char_start,
                        c.char_end,
                        c.text,
                        c.text_norm,
                        c.token_count,
                    )
                    for c in chunks
                ),
            )
        return doc_id

    def touch_document(self, doc_id: int, *, size: int, mtime_ns: int) -> None:
        """Perbarui ukuran/mtime tanpa mengindeks ulang (isi sama, hanya cap waktu berubah)."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE source_docs SET size = ?, mtime_ns = ? WHERE doc_id = ?",
                (size, mtime_ns, doc_id),
            )

    def rename_document(self, doc_id: int, *, path: str, size: int, mtime_ns: int) -> None:
        """Pindahkan dokumen ke path baru (berkas diganti nama; isi dan potongan dipertahankan)."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE source_docs SET path = ?, size = ?, mtime_ns = ? WHERE doc_id = ?",
                (path, size, mtime_ns, doc_id),
            )

    def delete_documents(self, paths: Iterable[str]) -> int:
        """Hapus dokumen menurut path; potongan ikut terhapus (cascade). Mengembalikan jumlahnya."""
        removed = 0
        with self._connect() as conn:
            for path in paths:
                removed += conn.execute("DELETE FROM source_docs WHERE path = ?", (path,)).rowcount
        return removed

    # ---- potongan ----------------------------------------------------------------------

    def chunks_for_doc(self, doc_id: int) -> list[StoredChunk]:
        """Semua potongan satu dokumen menurut urutan."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT chunk_id, doc_id, ord, page_start, page_end, char_start, char_end, "
                "text, text_norm, token_count FROM source_chunks WHERE doc_id = ? ORDER BY ord",
                (doc_id,),
            ).fetchall()
        return [self._stored_chunk(r) for r in rows]

    @staticmethod
    def _stored_chunk(r: Sequence[Any]) -> StoredChunk:
        return StoredChunk(
            chunk_id=r[0],
            doc_id=r[1],
            ord=r[2],
            page_start=r[3],
            page_end=r[4],
            char_start=r[5],
            char_end=r[6],
            text=r[7],
            text_norm=r[8],
            token_count=r[9],
        )

    def chunk_window(self, doc_id: int, ord_: int, radius: int = 1) -> list[StoredChunk]:
        """Potongan ``ord_`` beserta tetangganya (``ord_ - radius`` .. ``ord_ + radius``).

        Hanya potongan yang diminta yang dibaca, jadi pemakaian memori tidak bergantung pada
        ukuran dokumen. Berguna untuk mengevaluasi teks yang melintasi batas potongan.
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT chunk_id, doc_id, ord, page_start, page_end, char_start, char_end, "
                "text, text_norm, token_count FROM source_chunks "
                "WHERE doc_id = ? AND ord BETWEEN ? AND ? ORDER BY ord",
                (doc_id, max(0, ord_ - radius), ord_ + radius),
            ).fetchall()
        return [self._stored_chunk(r) for r in rows]

    def front_matter(self, max_page: int = 2) -> dict[int, list[tuple[str, str]]]:
        """Teks asli dan ternormalisasi potongan halaman awal, per ``doc_id`` (untuk pemetaan).

        Hanya potongan yang seluruhnya berada dalam ``max_page`` halaman pertama; potongan yang
        melewati batas itu dilewati supaya teks halaman berikutnya tidak dianggap halaman awal.
        """
        result: dict[int, list[tuple[str, str]]] = {}
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT doc_id, text, text_norm FROM source_chunks "
                "WHERE page_end IS NOT NULL AND page_end <= ? ORDER BY doc_id, ord",
                (max_page,),
            )
            for doc_id, text, text_norm in rows:
                result.setdefault(int(doc_id), []).append((str(text), str(text_norm)))
        return result

    def stats(self) -> IndexStats:
        """Ringkasan isi indeks."""
        with self._connect() as conn:
            by_status = {
                str(s): int(n)
                for s, n in conn.execute("SELECT status, COUNT(*) FROM source_docs GROUP BY status")
            }
            chunks = int(conn.execute("SELECT COUNT(*) FROM source_chunks").fetchone()[0])
            pages = int(
                conn.execute("SELECT COALESCE(SUM(page_count), 0) FROM source_docs").fetchone()[0]
            )
            version = read_refs_schema_version(conn)
        return IndexStats(
            schema_version=version,
            engine="fts5" if self._fts_on else "bm25",
            docs_total=sum(by_status.values()),
            docs_by_status=by_status,
            chunks_total=chunks,
            pages_total=pages,
            size_bytes=self.db_path.stat().st_size if self.db_path.exists() else 0,
        )

    # ---- pencarian ---------------------------------------------------------------------

    def search(
        self, query: str, *, limit: int = 10, doc_ids: Sequence[int] | None = None
    ) -> list[ChunkHit]:
        """Cari potongan yang memuat minimal satu token ``query``; skor terbesar lebih dulu.

        Kontrak sama untuk FTS5 dan BM25 memori: hanya potongan yang cocok yang dikembalikan,
        terurut menurut skor menurun lalu ``chunk_id``. Nilai skor dari dua mesin tidak
        sebanding secara numerik (hanya urutannya yang bermakna). ``doc_ids`` membatasi dokumen.
        """
        tokens = list(dict.fromkeys(search_tokens(query)))[:MAX_QUERY_TOKENS]
        if not tokens or limit <= 0:
            return []
        with self._connect() as conn:
            if self._fts_on:
                return self._search_fts(conn, tokens, limit, doc_ids)
            return self._search_bm25(conn, tokens, limit, doc_ids)

    @staticmethod
    def _hit(row: Sequence[Any], score: float, engine: SearchEngine) -> ChunkHit:
        return ChunkHit(
            chunk_id=row[0],
            doc_id=row[1],
            path=row[2],
            ord=row[3],
            page_start=row[4],
            page_end=row[5],
            char_start=row[6],
            char_end=row[7],
            text=row[8],
            score=score,
            engine=engine,
        )

    def _search_fts(
        self,
        conn: sqlite3.Connection,
        tokens: Sequence[str],
        limit: int,
        doc_ids: Sequence[int] | None,
    ) -> list[ChunkHit]:
        params: list[Any] = [build_fts_query(tokens)]
        doc_filter = ""
        if doc_ids is not None:
            if not doc_ids:
                return []
            doc_filter = f" AND c.doc_id IN ({','.join('?' * len(doc_ids))})"
            params.extend(doc_ids)
        params.append(limit)
        rows = conn.execute(
            f"SELECT {_ROW_COLUMNS}, bm25(source_chunks_fts) AS rank "
            "FROM source_chunks_fts "
            "JOIN source_chunks c ON c.chunk_id = source_chunks_fts.rowid "
            "JOIN source_docs d ON d.doc_id = c.doc_id "
            f"WHERE source_chunks_fts MATCH ?{doc_filter} "
            "ORDER BY rank, c.chunk_id LIMIT ?",
            params,
        ).fetchall()
        return [self._hit(r, -float(r[9]), "fts5") for r in rows]

    def _load_bm25(
        self, conn: sqlite3.Connection
    ) -> tuple[BM25Okapi, list[tuple[int, int, int]]] | None:
        """Bangun (atau pakai ulang) BM25 seluruh korpus; kunci cache berubah tiap tulis."""
        stamp_row = conn.execute("SELECT COUNT(*), COALESCE(MAX(chunk_id), 0) FROM source_chunks")
        count, max_id = stamp_row.fetchone()
        stamp = (int(count), int(max_id))
        if self._bm25_cache is not None and self._bm25_cache[0] == stamp:
            return self._bm25_cache[1], self._bm25_cache[2]
        if stamp[0] == 0:
            return None
        corpus: list[list[str]] = []
        index: list[tuple[int, int, int]] = []  # (chunk_id, doc_id, ord)
        for chunk_id, doc_id, ord_, text_norm in conn.execute(
            "SELECT chunk_id, doc_id, ord, text_norm FROM source_chunks ORDER BY chunk_id"
        ):
            corpus.append(str(text_norm).split())
            index.append((int(chunk_id), int(doc_id), int(ord_)))
        model = BM25Okapi(corpus)
        self._bm25_cache = (stamp, model, index)
        return model, index

    def _search_bm25(
        self,
        conn: sqlite3.Connection,
        tokens: Sequence[str],
        limit: int,
        doc_ids: Sequence[int] | None,
    ) -> list[ChunkHit]:
        loaded = self._load_bm25(conn)
        if loaded is None:
            return []
        model, index = loaded
        allowed = set(doc_ids) if doc_ids is not None else None
        scores = model.get_scores(list(tokens))
        ranked: list[tuple[float, int]] = []
        for position, (chunk_id, doc_id, _ord) in enumerate(index):
            if allowed is not None and doc_id not in allowed:
                continue
            freqs = model.doc_freqs[position]
            if any(t in freqs for t in tokens):
                ranked.append((float(scores[position]), chunk_id))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        top = ranked[:limit]
        if not top:
            return []
        score_by_id = {chunk_id: score for score, chunk_id in top}
        rows = conn.execute(
            f"SELECT {_ROW_COLUMNS} FROM source_chunks c JOIN source_docs d ON d.doc_id = c.doc_id "
            f"WHERE c.chunk_id IN ({','.join('?' * len(score_by_id))})",
            list(score_by_id),
        ).fetchall()
        by_id = {int(r[0]): r for r in rows}
        return [self._hit(by_id[cid], score, "bm25") for score, cid in top if cid in by_id]
