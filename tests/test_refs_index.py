"""Langkah 5: skema ``refs.sqlite``, sinkronisasi FTS5, dan kontrak pencarian FTS5 vs BM25."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from naskah_lint.storage import refs_index
from naskah_lint.storage.cache import LocalCache
from naskah_lint.storage.refs_index import (
    REFS_SCHEMA_VERSION,
    ChunkRecord,
    RefsIndex,
    build_fts_query,
    fts5_available,
)
from naskah_lint.textutils import normalize_search_text, search_tokens

needs_fts5 = pytest.mark.skipif(not fts5_available(), reason="SQLite tanpa FTS5")

CORPUS: dict[str, list[str]] = {
    "a.pdf": [
        "Laju reaksi meningkat seiring kenaikan suhu menurut persamaan Arrhenius.",
        "Katalis heterogen menurunkan energi aktivasi tanpa ikut bereaksi.",
    ],
    "b.pdf": [
        "Pendidikan karakter di sekolah dasar membentuk kedisiplinan siswa.",
        "Kenaikan suhu kelas mengganggu konsentrasi belajar siswa di sekolah.",
        "Metode ceramah sering dipakai guru pada pembelajaran daring.",
    ],
}


def _chunks(texts: list[str]) -> list[ChunkRecord]:
    out, offset = [], 0
    for i, text in enumerate(texts):
        out.append(
            ChunkRecord(
                ord=i,
                page_start=i + 1,
                page_end=i + 1,
                char_start=offset,
                char_end=offset + len(text),
                text=text,
                text_norm=normalize_search_text(text),
                token_count=len(search_tokens(text)),
            )
        )
        offset += len(text) + 2
    return out


def _fill(index: RefsIndex) -> dict[str, int]:
    ids: dict[str, int] = {}
    for n, (path, texts) in enumerate(CORPUS.items()):
        ids[path] = index.replace_document(
            path=path,
            sha256=f"{n:064d}",
            size=10 + n,
            mtime_ns=1000 + n,
            page_count=len(texts),
            extractor="test",
            extractor_version="v1",
            status="ok",
            error=None,
            chunks=_chunks(texts),
        )
    return ids


def _tables(db: Path) -> set[str]:
    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'trigger')")
        return {r[0] for r in rows}


def test_schema_has_its_own_meta_and_is_separate_from_the_crossref_cache(tmp_path: Path) -> None:
    refs_db, cache_db = tmp_path / "refs.sqlite", tmp_path / "cache.sqlite3"
    index = RefsIndex(refs_db)
    assert index.schema_version() == REFS_SCHEMA_VERSION == 1
    LocalCache(cache_db).schema_version()
    refs_tables, cache_tables = _tables(refs_db), _tables(cache_db)
    assert {"schema_meta", "source_docs", "source_chunks"} <= refs_tables
    assert "metadata_cache" not in refs_tables and "work_abstracts" not in refs_tables
    assert "source_docs" not in cache_tables and "source_chunks" not in cache_tables
    with sqlite3.connect(refs_db) as conn:
        assert (
            conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]
            == "1"
        )
        cols = {r[1] for r in conn.execute("PRAGMA table_info(source_docs)")}
        assert {
            "doc_id", "path", "sha256", "size", "mtime_ns", "page_count", "extractor",
            "extractor_version", "status", "error", "indexed_at",
        } <= cols  # fmt: skip
        cols = {r[1] for r in conn.execute("PRAGMA table_info(source_chunks)")}
        assert {
            "chunk_id", "doc_id", "ord", "page_start", "page_end", "char_start", "char_end",
            "text", "text_norm", "token_count",
        } <= cols  # fmt: skip


def test_migration_is_idempotent_and_never_downgrades(tmp_path: Path) -> None:
    db = tmp_path / "refs.sqlite"
    RefsIndex(db).schema_version()
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE schema_meta SET value='99' WHERE key='schema_version'")
    assert RefsIndex(db).schema_version() == 99


@needs_fts5
def test_fts5_table_and_sync_triggers_exist_with_the_requested_tokenizer(tmp_path: Path) -> None:
    db = tmp_path / "refs.sqlite"
    index = RefsIndex(db)
    assert index.engine == "fts5"
    names = _tables(db)
    assert {
        "source_chunks_fts",
        "source_chunks_ai",
        "source_chunks_ad",
        "source_chunks_au",
    } <= names
    with sqlite3.connect(db) as conn:
        [(sql,)] = conn.execute("SELECT sql FROM sqlite_master WHERE name='source_chunks_fts'")
    assert "unicode61 remove_diacritics 2" in sql and "text_norm" in sql


@needs_fts5
def test_triggers_keep_fts_in_sync_on_insert_cascade_delete_and_update(tmp_path: Path) -> None:
    db = tmp_path / "refs.sqlite"
    index = RefsIndex(db)
    ids = _fill(index)
    assert [h.path for h in index.search("arrhenius")] == ["a.pdf"]
    assert index.delete_documents(["a.pdf"]) == 1
    assert index.search("arrhenius") == [], "cascade harus ikut membersihkan FTS"
    with sqlite3.connect(db) as conn:
        left = conn.execute("SELECT COUNT(*) FROM source_chunks WHERE doc_id=?", (ids["a.pdf"],))
        assert left.fetchone()[0] == 0
        conn.execute(
            "UPDATE source_chunks SET text_norm='zebra unik' WHERE doc_id=?", (ids["b.pdf"],)
        )
    assert RefsIndex(db).search("zebra")[0].path == "b.pdf"
    assert RefsIndex(db).search("ceramah") == []


@needs_fts5
def test_replace_document_swaps_old_chunks_and_fts_rows(tmp_path: Path) -> None:
    index = RefsIndex(tmp_path / "refs.sqlite")
    _fill(index)
    index.replace_document(
        path="a.pdf",
        sha256="f" * 64,
        size=1,
        mtime_ns=1,
        page_count=1,
        extractor="test",
        extractor_version="v2",
        status="ok",
        error=None,
        chunks=_chunks(["Isi baru tentang fotosintesis tumbuhan."]),
    )
    assert index.search("arrhenius") == []
    assert index.search("fotosintesis")[0].path == "a.pdf"
    [doc] = [d for d in index.list_docs() if d.path == "a.pdf"]
    assert doc.chunk_count == 1 and doc.extractor_version == "v2"


def test_search_contract_is_the_same_for_fts5_and_bm25_fallback(tmp_path: Path) -> None:
    engines = [False] + ([None] if fts5_available() else [])
    results = {}
    for use_fts in engines:
        index = RefsIndex(tmp_path / f"refs_{use_fts}.sqlite", use_fts=use_fts)
        ids = _fill(index)
        results[use_fts] = (index, ids)
    for use_fts, (index, ids) in results.items():
        expected = "bm25" if use_fts is False else "fts5"
        assert index.engine == expected
        hits = index.search("energi aktivasi katalis")
        assert hits and hits[0].path == "a.pdf" and hits[0].page_start == 2
        assert hits[0].engine == expected and hits[0].char_end > hits[0].char_start
        assert all(h.score == pytest.approx(h.score) for h in hits)
        assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)
        assert index.search("xyzzy tidak ada") == []
        assert index.search("") == [] and index.search("!!!") == []
        # hanya potongan yang cocok; batas limit dan filter dokumen
        assert {h.path for h in index.search("suhu")} == {"a.pdf", "b.pdf"}
        assert len(index.search("suhu", limit=1)) == 1
        only_b = index.search("suhu", doc_ids=[ids["b.pdf"]])
        assert {h.path for h in only_b} == {"b.pdf"}
        assert index.search("suhu", doc_ids=[]) == []
        # peka-aksen tidak berlaku: kueri dan teks dinormalisasi sama
        assert index.search("ARRHENIUS")[0].path == "a.pdf"
        assert index.search("Kenaikan suhu")[0].text.startswith(("Kenaikan", "Laju"))


def test_both_engines_rank_the_same_best_chunk_for_distinctive_queries(tmp_path: Path) -> None:
    if not fts5_available():
        pytest.skip("SQLite tanpa FTS5")
    fts, bm = RefsIndex(tmp_path / "f.sqlite"), RefsIndex(tmp_path / "b.sqlite", use_fts=False)
    _fill(fts)
    _fill(bm)
    for query in ["arrhenius", "ceramah guru daring", "kedisiplinan siswa", "energi aktivasi"]:
        assert fts.search(query)[0].chunk_id == bm.search(query)[0].chunk_id, query


def test_bm25_cache_is_refreshed_after_writes(tmp_path: Path) -> None:
    index = RefsIndex(tmp_path / "refs.sqlite", use_fts=False)
    _fill(index)
    assert index.search("zebra") == []
    index.replace_document(
        path="c.pdf",
        sha256="c" * 64,
        size=1,
        mtime_ns=1,
        page_count=1,
        extractor="t",
        extractor_version="v",
        status="ok",
        error=None,
        chunks=_chunks(["Zebra loreng hidup di sabana."]),
    )
    assert index.search("zebra")[0].path == "c.pdf"
    index.delete_documents(["c.pdf"])
    assert index.search("zebra") == []


def test_missing_fts5_module_falls_back_to_bm25_and_writes_still_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(refs_index, "fts5_available", lambda conn=None: False)
    db = tmp_path / "refs.sqlite"
    index = RefsIndex(db)
    _fill(index)
    assert index.engine == "bm25"
    assert index.search("arrhenius")[0].engine == "bm25"
    assert not {"source_chunks_ai", "source_chunks_fts"} & _tables(db)
    assert index.stats().engine == "bm25"
    with pytest.raises(RuntimeError, match="FTS5"):
        RefsIndex(tmp_path / "x.sqlite", use_fts=True).engine  # noqa: B018


@needs_fts5
def test_enabling_fts_later_rebuilds_the_index_from_existing_chunks(tmp_path: Path) -> None:
    db = tmp_path / "refs.sqlite"
    plain = RefsIndex(db, use_fts=False)
    _fill(plain)
    assert plain.search("arrhenius")[0].engine == "bm25"
    upgraded = RefsIndex(db)
    hits = upgraded.search("arrhenius")
    assert hits and hits[0].engine == "fts5" and hits[0].path == "a.pdf"
    upgraded.delete_documents(["a.pdf"])
    assert upgraded.search("arrhenius") == []


def test_fts_query_is_quoted_deduplicated_and_capped() -> None:
    assert build_fts_query(["a", "b", "a", "45,5"]) == '"a" OR "b" OR "45,5"'
    assert (
        build_fts_query([f"t{i}" for i in range(200)]).count("OR")
        == refs_index.MAX_QUERY_TOKENS - 1
    )


def test_stats_and_lookups(tmp_path: Path) -> None:
    index = RefsIndex(tmp_path / "refs.sqlite")
    ids = _fill(index)
    stats = index.stats()
    assert stats.docs_total == 2 and stats.chunks_total == 5 and stats.pages_total == 5
    assert stats.docs_by_status == {"ok": 2} and stats.size_bytes > 0
    doc = index.get_doc_by_path("b.pdf")
    assert doc is not None and doc.doc_id == ids["b.pdf"] and doc.chunk_count == 3
    assert index.get_doc_by_sha(f"{0:064d}") is not None
    assert index.get_doc_by_path("zzz.pdf") is None and index.get_doc_by_sha("0") is None
    front = index.front_matter(max_page=1)
    assert set(front) == {ids["a.pdf"], ids["b.pdf"]} and len(front[ids["b.pdf"]]) == 1
    stored = index.chunks_for_doc(ids["b.pdf"])
    assert [c.ord for c in stored] == [0, 1, 2] and stored[0].doc_id == ids["b.pdf"]
