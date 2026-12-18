"""Tes cache semantik (v0.4 Fase 1): kunci, isolasi berkas, round-trip, dan migrasi."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path

from naskah_lint.storage.semantic_cache import (
    SEMANTIC_SCHEMA_VERSION,
    SemanticCache,
    VerdictKey,
    claim_hash,
    evidence_hash,
    migrate_semantic,
    read_semantic_schema_version,
)

KEY = VerdictKey(
    claim_hash=claim_hash("Kopi menurunkan risiko diabetes tipe 2 (Albina, 2020)."),
    source_sha256="a" * 64,
    evidence_hash=evidence_hash(["potongan satu", "potongan dua"]),
    model_id="llama3.1:8b@abc123",
    prompt_version="p1",
)


def test_claim_hash_normalizes_whitespace_and_case() -> None:
    assert claim_hash("Kopi  menurunkan\nrisiko") == claim_hash("kopi menurunkan risiko")
    assert claim_hash("kopi menurunkan risiko") != claim_hash("kopi meningkatkan risiko")


def test_evidence_hash_is_order_sensitive_and_content_sensitive() -> None:
    assert evidence_hash(["a", "b"]) != evidence_hash(["b", "a"])
    assert evidence_hash(["a", "b"]) != evidence_hash(["a", "c"])
    assert evidence_hash(["a", "b"]) == evidence_hash(["A", " b "])
    # penyambungan ambigu tidak boleh menyamakan ["ab"] dengan ["a", "b"]
    assert evidence_hash(["ab"]) != evidence_hash(["a", "b"])


def test_get_on_missing_file_returns_none_and_creates_nothing(tmp_path: Path) -> None:
    db = tmp_path / "sub" / "semantic.sqlite"
    cache = SemanticCache(db)
    assert cache.get_verdict(KEY) is None
    assert cache.get_query("x", "m", "p1") is None
    assert cache.stats() == {"schema_version": 0, "verdicts": 0, "queries": 0}
    assert not db.exists() and not db.parent.exists()


def test_verdict_round_trip_persists_across_instances(tmp_path: Path) -> None:
    db = tmp_path / "semantic.sqlite"
    raw = '{"verdict": "supported", "evidence_id": "C1"}'
    SemanticCache(db).put_verdict(KEY, raw)
    assert SemanticCache(db).get_verdict(KEY) == raw
    SemanticCache(db).put_verdict(KEY, '{"verdict": "unsupported"}')  # timpa
    cache = SemanticCache(db)
    assert cache.get_verdict(KEY) == '{"verdict": "unsupported"}'
    assert cache.stats()["verdicts"] == 1


def test_every_key_component_isolates_entries(tmp_path: Path) -> None:
    cache = SemanticCache(tmp_path / "semantic.sqlite")
    cache.put_verdict(KEY, "{}")
    for changed in (
        replace(KEY, claim_hash=claim_hash("klaim lain")),
        replace(KEY, source_sha256="b" * 64),
        replace(KEY, evidence_hash=evidence_hash(["potongan dua", "potongan satu"])),
        replace(KEY, model_id="qwen2.5:3b@zzz"),
        replace(KEY, prompt_version="p2"),
    ):
        assert cache.get_verdict(changed) is None


def test_query_round_trip_and_isolation(tmp_path: Path) -> None:
    cache = SemanticCache(tmp_path / "semantic.sqlite")
    cache.put_query(KEY.claim_hash, "m", "p1", "coffee diabetes risk")
    assert cache.get_query(KEY.claim_hash, "m", "p1") == "coffee diabetes risk"
    assert cache.get_query(KEY.claim_hash, "m2", "p1") is None
    assert cache.get_query(KEY.claim_hash, "m", "p2") is None
    assert cache.stats()["queries"] == 1


def test_claim_text_is_never_stored(tmp_path: Path) -> None:
    db = tmp_path / "semantic.sqlite"
    sentence = "Kalimat rahasia tentang naskah pengguna yang tidak boleh tersimpan."
    key = replace(KEY, claim_hash=claim_hash(sentence))
    SemanticCache(db).put_verdict(key, '{"verdict": "supported"}')
    assert b"rahasia" not in db.read_bytes()


def test_schema_meta_and_idempotent_migration(tmp_path: Path) -> None:
    db = tmp_path / "semantic.sqlite"
    cache = SemanticCache(db)
    cache.put_verdict(KEY, "{}")
    assert cache.stats()["schema_version"] == SEMANTIC_SCHEMA_VERSION == 1
    conn = sqlite3.connect(db)
    try:
        assert migrate_semantic(conn) == 1  # idempoten
        assert read_semantic_schema_version(conn) == 1
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()
    assert {"schema_meta", "semantic_verdicts", "semantic_queries"} <= tables
    assert not tables & {"source_docs", "source_chunks", "metadata_cache"}
