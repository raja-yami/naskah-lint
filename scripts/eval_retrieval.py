"""Harness evaluasi recall@k untuk ``LexicalRetriever`` pada "gold" buatan pengguna.

Mengukur kualitas retrieval saja (tanpa LLM, tanpa jaringan, tanpa telemetri), bukan kebenaran
vonis. Skrip ini belum terhubung ke CLI/pipeline. ``run_config`` menerima hook opsional
``translator`` dan ``label`` untuk skrip evaluasi eksternal sementara modul ini sendiri tetap bebas
LLM. Gold ditulis manusia dan bersifat privat: PDF
dan gold nyata jangan di-commit (``drafts/`` dan ``*.pdf`` sudah di-.gitignore).

Contoh::

    python scripts/eval_retrieval.py --gold drafts/eval_gold.yaml
    python scripts/eval_retrieval.py --gold drafts/eval_gold.yaml --diagnose
    python scripts/eval_retrieval.py --gold drafts/eval_gold.yaml --sweep --check
    python scripts/eval_retrieval.py --gold drafts/eval_gold.yaml --validate-only
    python scripts/eval_retrieval.py --gold drafts/eval_gold.yaml --emit-translation-template t.yaml

Skema gold (YAML, lihat ``scripts/eval_retrieval.example.yaml``): ``version: 1``; ``notes``
opsional; ``items`` tidak kosong, tiap item berisi ``id`` (unik), ``pair`` (``id-id`` | ``en-en`` |
``id-en`` | ``en-id``, bahasa klaim-sumber), ``claim``, ``pdf`` (relatif ke ``--base-dir`` atau
absolut), ``keys`` opsional, serta minimal satu dari ``gold_pages`` (bilangan bulat >= 1, unik)
dan ``gold_anchor`` (>= 3 token setelah ``normalize_search_text``).

Berkas yang ditulis hanya di bawah ``--eval-dir`` (bawaan ``.naskah-lint/eval/``), ``--index-db``
(bawaan ``<eval-dir>/refs_eval.sqlite``), dan ``--out``: salinan PDF gold di ``<eval-dir>/stage/``
(hanya PDF yang dirujuk gold yang diindeks; PDF stale di ``stage/`` dihapus), indeks, dan JSON.
Indeks referensi pengguna (``.naskah-lint/refs.sqlite``) tidak pernah dipakai.

Definisi hit untuk evidence dokumen target (``top_k=8``; rank = posisi evidence, mulai 1):

* ``strict``: bila item punya ``gold_anchor`` yang ditemukan di sumber, anchor (ternormalisasi)
  harus menjadi substring teks jendela evidence; tanpa anchor, rentang halaman evidence harus
  beririsan dengan ``gold_pages``.
* ``page``: hanya item ber-``gold_pages``; rentang halaman evidence beririsan dengan ``gold_pages``.

Item yang sumbernya tidak terindeks (``source_not_indexed``) keluar dari semua penyebut; item
dengan anchor yang tidak ditemukan keluar dari penyebut ``strict`` saja (dan dilaporkan).

Kunci JSON keluaran:

* ``version``, ``generated_utc``, ``gold_file``, ``notes``, ``n_items``.
* ``configs``: daftar ``{penalty, use_anchor, translation ("none"|"recorded"), is_default,
  metrics: {grup: metrik}, items: [...]}``. Grup: ``all``, tiap pair, dan ``<pair>/neutral`` serta
  ``<pair>/no-neutral`` untuk ``id-en``/``en-id``. Metrik: ``n``, ``n_items``, ``n_page``,
  ``small_n``, ``recall@{1,3,5,8}`` (+ ``_count`` "k/n"), ``mrr``, ``recall@5_page`` (+ ``_count``),
  ``backmatter_share@5``, ``empty``, ``empty_reasons``.
* ``pairs`` dan ``items``: metrik dan hasil per item konfigurasi bawaan (penalti 0.3, anchor
  aktif, tanpa terjemahan). Item: ``id, pair, n_neutral, claim_lang, claim_lang_detected,
  claim_lang_hint, doc_lang, n_queries, n_warnings, rank_strict, rank_page, status, reason,
  page_start, page_end, flags, top5_n, top5_flagged, top, gold_checks`` (+ penanda penyebut
  internal). ``claim_lang`` adalah bahasa efektif (hasil deteksi, atau ``claim_lang_hint`` dari
  ``item.pair`` bila deteksi ``"auto"``), ``claim_lang_detected`` adalah hasil deteksi mentah, dan
  ``claim_lang_hint`` adalah hint dari ``item.pair``; ``--diagnose`` menampilkan bahasa efektif
  ``claim_lang/doc_lang``. ``top`` berisi maks 5 entri
  ``{rank, page_start, page_end, flags, hit_strict, hit_page}`` tanpa teks. Bila
  ``gold_checks.anchor_found`` bernilai ``False``, ``gold_checks.anchor_nearest`` memuat
  ``{score, page_start, page_end}`` potongan terdekat (atau ``null`` bila tanpa potongan);
  cuplikan teks hanya dicetak di terminal, tidak pernah masuk JSON. JSON tidak memuat teks
  klaim, teks bukti, maupun cuplikan PDF.
* ``anchor_report``: per PDF target ``{n_chunks, anchor_ord, anchor_fraction, anchor_heading,
  flagged_chunks, reference_like_chunks, doc_lang}``.
* ``gold_warnings``: daftar peringatan ``"<id>: <jenis>"``.
* ``check`` (hanya dengan ``--check``): ``{provisional, thresholds, passed, failures}``.

Kode keluar: 0 sukses; 2 masukan tidak valid; 1 hanya bila ``--check`` dan ambang gagal.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    ValidationError,
    field_validator,
    model_validator,
)
from rapidfuzz import fuzz

from naskah_lint.analyzers.abstract_grounding import neutral_markers
from naskah_lint.analyzers.claim_retrieval import (
    Evidence,
    LexicalRetriever,
    detect_document_language,
    find_back_matter_heading,
    reference_density,
)
from naskah_lint.analyzers.claim_triage import ClaimCandidate
from naskah_lint.analyzers.similarity import merge_chunk_texts
from naskah_lint.langdetect import AUTO, detect_language
from naskah_lint.storage.refs_index import RefsIndex, StoredChunk
from naskah_lint.storage.refs_indexer import RefsIndexer
from naskah_lint.textutils import normalize_search_text

TOP_K = 8
KS = (1, 3, 5, 8)
SMALL_N = 8
MIN_ANCHOR_TOKENS = 3
ANCHOR_MIN_FRACTION = 0.4
REF_DENSITY_THRESHOLD = 6.0
DEFAULT_PENALTY = 0.3
SWEEP_PENALTIES = (1.0, 0.5, 0.3, 0.1)
PAIRS = ("id-id", "en-en", "id-en", "en-id")
CROSS_PAIRS = ("id-en", "en-id")
SAME_PAIRS = ("id-id", "en-en")
DEFAULT_EVAL_DIR = Path(".naskah-lint/eval")
CLAIM_LANG_MIN_WORDS = 4
ANCHOR_SNIPPET_MAX_CHARS = 120
_FLAG_CODES: dict[str, str] = {"back_matter": "BM", "reference_like": "RL"}
_SAFE_YAML_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")
_YAML_KEYWORDS = frozenset({"true", "false", "null", "yes", "no", "on", "off"})

# SEMENTARA (provisional): ambang --check belum dikalibrasi pada gold nyata.
THRESHOLDS: dict[str, float] = {
    "recall5_same": 0.8,
    "recall5_cross_none": 0.6,
    "recall5_cross_recorded": 0.8,
    "backmatter_share_max": 0.05,
}

Pair = Literal["id-id", "en-en", "id-en", "en-id"]


class GoldError(ValueError):
    """Gold/terjemahan tidak valid atau berkas tidak ditemukan."""


class GoldItem(BaseModel):
    """Satu butir gold: klaim, PDF sumber, dan lokasi bukti yang benar."""

    model_config = ConfigDict(extra="forbid")

    id: str
    pair: Pair
    claim: str
    pdf: str
    keys: list[str] = Field(default_factory=list)
    gold_pages: list[StrictInt] | None = None
    gold_anchor: str | None = None

    @field_validator("id", "pdf")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("tidak boleh kosong")
        return value.strip()

    @field_validator("claim")
    @classmethod
    def _claim_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("klaim kosong setelah strip")
        return value.strip()

    @field_validator("gold_pages")
    @classmethod
    def _pages_valid(cls, value: list[int] | None) -> list[int] | None:
        if value is None:
            return None
        if not value:
            raise ValueError("gold_pages tidak boleh kosong bila diberikan")
        if any(page < 1 for page in value):
            raise ValueError("gold_pages harus bilangan bulat >= 1")
        if len(set(value)) != len(value):
            raise ValueError("gold_pages tidak boleh berisi halaman ganda")
        return value

    @field_validator("gold_anchor")
    @classmethod
    def _anchor_valid(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if len(normalize_search_text(value).split()) < MIN_ANCHOR_TOKENS:
            raise ValueError(f"gold_anchor harus memuat >= {MIN_ANCHOR_TOKENS} token")
        return value

    @model_validator(mode="after")
    def _has_gold(self) -> GoldItem:
        if self.gold_pages is None and self.gold_anchor is None:
            raise ValueError("wajib ada minimal satu dari gold_pages / gold_anchor")
        return self


class GoldFile(BaseModel):
    """Berkas gold: versi, catatan opsional, dan daftar butir."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    notes: str | None = None
    items: list[GoldItem] = Field(min_length=1)


def resolve_pdf(pdf: str, base_dir: Path | None) -> Path:
    """Path PDF gold: absolut apa adanya, relatif terhadap ``base_dir`` (atau direktori kerja)."""
    path = Path(pdf)
    if path.is_absolute():
        return path
    return (base_dir if base_dir is not None else Path.cwd()) / path


def _format_validation_error(exc: ValidationError, raw: Any) -> str:
    raw_items = raw.get("items") if isinstance(raw, dict) else None
    lines: list[str] = []
    for err in exc.errors():
        loc = err["loc"]
        if len(loc) >= 2 and loc[0] == "items" and isinstance(loc[1], int):
            item_id = "?"
            if isinstance(raw_items, list) and loc[1] < len(raw_items):
                entry = raw_items[loc[1]]
                if isinstance(entry, dict) and entry.get("id") is not None:
                    item_id = str(entry["id"])
            field = ".".join(str(part) for part in loc[2:]) or "(butir)"
            lines.append(f"item '{item_id}' (indeks {loc[1]}), bidang '{field}': {err['msg']}")
        else:
            field = ".".join(str(part) for part in loc) or "(berkas)"
            lines.append(f"bidang '{field}': {err['msg']}")
    return "; ".join(lines)


def load_gold(path: Path, base_dir: Path | None = None) -> GoldFile:
    """Muat dan validasi gold; bila ``base_dir`` diberikan, setiap PDF harus ada."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GoldError(f"gold tidak dapat dibaca: {path} ({exc})") from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise GoldError(f"gold bukan YAML valid: {exc}") from exc
    if not isinstance(raw, dict):
        raise GoldError("gold harus berupa pemetaan YAML dengan 'version' dan 'items'")
    try:
        gold = GoldFile.model_validate(raw)
    except ValidationError as exc:
        raise GoldError(_format_validation_error(exc, raw)) from exc
    seen: set[str] = set()
    for item in gold.items:
        if item.id in seen:
            raise GoldError(f"item '{item.id}', bidang 'id': id ganda")
        seen.add(item.id)
    if base_dir is not None:
        for item in gold.items:
            pdf = resolve_pdf(item.pdf, base_dir)
            if not pdf.is_file():
                raise GoldError(f"item '{item.id}', bidang 'pdf': berkas tidak ditemukan: {pdf}")
    return gold


def load_translations(path: Path, gold: GoldFile) -> dict[str, str]:
    """Muat pemetaan id item -> teks kueri terjemahan (format datar atau templat)."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise GoldError(f"terjemahan tidak dapat dibaca: {path} ({exc})") from exc
    if not isinstance(raw, dict):
        raise GoldError("terjemahan harus berupa pemetaan YAML id -> teks atau templat")

    is_template = "translations" in raw and (
        isinstance(raw["translations"], dict) or raw["translations"] is None
    )
    if is_template:
        extra = set(raw) - {"version", "translations"}
        if extra:
            raise GoldError(f"terjemahan: bidang tidak dikenal: {', '.join(sorted(extra))}")
        if "version" in raw and raw["version"] != 1:
            raise GoldError("terjemahan: version harus 1")
        mapping: dict[Any, Any] = raw["translations"] or {}
    else:
        if not raw:
            raise GoldError("terjemahan harus berupa pemetaan YAML id -> teks (tidak kosong)")
        mapping = raw

    known = {item.id for item in gold.items}
    result: dict[str, str] = {}
    skipped_empty = 0
    for key, value in mapping.items():
        key_str = str(key)
        if key_str not in known:
            raise GoldError(f"terjemahan: id tidak dikenal '{key}'")
        if value is None or (isinstance(value, str) and not value.strip()):
            skipped_empty += 1
            continue
        if not isinstance(value, str):
            raise GoldError(f"terjemahan '{key}': teks harus string")
        result[key_str] = value.strip()
    if skipped_empty:
        print(f"peringatan: {skipped_empty} terjemahan kosong dilewati")
    return result


def _yaml_key(key: str) -> str:
    if _SAFE_YAML_KEY.match(key) and key.lower() not in _YAML_KEYWORDS:
        return key
    return json.dumps(key, ensure_ascii=False)


def emit_translation_template(gold: GoldFile, path: Path, *, force: bool = False) -> int:
    """Tulis templat YAML terjemahan kueri untuk semua item lintas bahasa pada ``gold``."""
    if path.exists() and not force:
        raise GoldError(
            f"berkas templat sudah ada: {path} (gunakan --force-template untuk menimpa)"
        )
    cross_items = [item for item in gold.items if item.pair in CROSS_PAIRS]
    lines = [
        "# Templat terjemahan kueri untuk scripts/eval_retrieval.py (berkas lokal/privat).",
        "# Isi dengan terjemahan kueri (bahasa sumber PDF); nilai kosong = dilewati.",
        "# Jangan commit berkas ini karena komentar di bawah memuat teks klaim Anda.",
        "version: 1",
    ]
    if not cross_items:
        lines.append("translations: {}")
    else:
        lines.append("translations:")
        for item in cross_items:
            claim_line = " ".join(item.claim.split())
            lines.append(f"  # [{item.pair}] {claim_line}")
            lines.append(f'  {_yaml_key(item.id)}: ""')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(cross_items)


class RecordedTranslator:
    """``QueryTranslator`` rekaman: mengembalikan terjemahan item aktif (single-thread)."""

    def __init__(self, translations: dict[str, str]) -> None:
        self.translations = translations
        self.active: str | None = None

    def translate(self, text: str, target_lang: str) -> str | None:
        """Terjemahan item aktif, atau ``None`` bila tidak ada."""
        return None if self.active is None else self.translations.get(self.active)


# ---- staging & pemeriksaan gold ---------------------------------------------------------------
def _staged_name(order: int, pdf: Path) -> str:
    stem = re.sub(r"[^A-Za-z0-9_-]", "", pdf.stem)[:40] or "doc"
    return f"{order:02d}-{stem}.pdf"


def stage_pdfs(gold: GoldFile, base_dir: Path, eval_dir: Path) -> dict[str, str]:
    """Salin PDF gold ke ``<eval_dir>/stage/``; kembalikan {id item: nama berkas staged}."""
    stage = eval_dir / "stage"
    stage.mkdir(parents=True, exist_ok=True)
    by_source: dict[str, str] = {}
    by_item: dict[str, str] = {}
    for item in gold.items:
        source = resolve_pdf(item.pdf, base_dir)
        key = str(source.resolve())
        if key not in by_source:
            name = _staged_name(len(by_source) + 1, source)
            by_source[key] = name
            target = stage / name
            if not target.exists() or target.stat().st_size != source.stat().st_size:
                shutil.copyfile(source, target)
        by_item[item.id] = by_source[key]
    keep = set(by_source.values())
    for existing in stage.glob("*.pdf"):
        if existing.name not in keep:
            existing.unlink()
    return by_item


class _DocData:
    """Potongan dokumen dan teks ternormalisasinya (cache untuk pemeriksaan gold)."""

    def __init__(self, chunks: list[StoredChunk], page_count: int) -> None:
        self.chunks = chunks
        self.page_count = page_count
        self.merged_norm = normalize_search_text(merge_chunk_texts(chunks))
        self.chunk_norm = [normalize_search_text(c.text) for c in chunks]


def _chunk_pages(chunk: StoredChunk) -> set[int]:
    if chunk.page_start is None:
        return set()
    end = chunk.page_end if chunk.page_end is not None else chunk.page_start
    return set(range(chunk.page_start, end + 1))


def _format_pages(page_start: int | None, page_end: int | None) -> str:
    if page_start is None:
        return "?"
    if page_end is not None and page_end != page_start:
        return f"{page_start}-{page_end}"
    return str(page_start)


def _find_anchor_nearest(anchor: str, data: _DocData) -> tuple[dict[str, Any] | None, str]:
    """Potongan terbaik untuk anchor yang tidak ditemukan beserta cuplikan terminal."""
    if not data.chunks:
        return None, ""
    best_chunk: StoredChunk | None = None
    best_norm = ""
    best_score = -1.0
    for chunk, norm in zip(data.chunks, data.chunk_norm, strict=True):
        score = float(fuzz.partial_ratio(anchor, norm))
        if (
            best_chunk is None
            or score > best_score
            or (score == best_score and chunk.ord < best_chunk.ord)
        ):
            best_score = score
            best_chunk = chunk
            best_norm = norm
    assert best_chunk is not None
    nearest: dict[str, Any] = {
        "score": round(best_score, 2),
        "page_start": best_chunk.page_start,
        "page_end": best_chunk.page_end,
    }
    snippet = ""
    if best_norm:
        alignment = fuzz.partial_ratio_alignment(anchor, best_norm)
        if alignment is not None:
            snippet = best_norm[alignment.dest_start : alignment.dest_end].strip()
            if len(snippet) > ANCHOR_SNIPPET_MAX_CHARS:
                snippet = snippet[: ANCHOR_SNIPPET_MAX_CHARS - 3] + "..."
    return nearest, snippet


def _format_anchor_hint(nearest: dict[str, Any], snippet: str) -> str:
    pages = _format_pages(nearest["page_start"], nearest["page_end"])
    return f"terdekat skor {round(nearest['score'])} hlm {pages}: '{snippet}'"


def check_gold_item(item: GoldItem, data: _DocData | None) -> dict[str, Any]:
    """Pemeriksaan gold satu butir (``doc_indexed``, halaman, anchor)."""
    checks: dict[str, Any] = {
        "doc_indexed": data is not None,
        "error": None if data is not None else "source_not_indexed",
        "pages_in_range": None,
        "anchor_found": None,
        "anchor_pages": [],
        "pages_consistent": None,
    }
    if data is None:
        return checks
    if item.gold_pages is not None:
        checks["pages_in_range"] = max(item.gold_pages) <= data.page_count
    if item.gold_anchor is not None:
        anchor = normalize_search_text(item.gold_anchor)
        checks["anchor_found"] = anchor in data.merged_norm
        pages: set[int] = set()
        for chunk, norm in zip(data.chunks, data.chunk_norm, strict=True):
            if anchor in norm:
                pages |= _chunk_pages(chunk)
        checks["anchor_pages"] = sorted(pages)
        if checks["anchor_found"] is False:
            nearest, _ = _find_anchor_nearest(anchor, data)
            checks["anchor_nearest"] = nearest
        if item.gold_pages is not None and pages:
            checks["pages_consistent"] = bool(pages & set(item.gold_pages))
    return checks


def gold_warnings(items: Sequence[GoldItem], checks: dict[str, dict[str, Any]]) -> list[str]:
    """Daftar peringatan ``"<id>: <jenis>"`` dari hasil pemeriksaan gold."""
    warnings: list[str] = []
    for item in items:
        check = checks[item.id]
        if not check["doc_indexed"]:
            warnings.append(f"{item.id}: source_not_indexed")
            continue
        if check["pages_in_range"] is False:
            warnings.append(f"{item.id}: pages_out_of_range")
        if check["anchor_found"] is False:
            warnings.append(f"{item.id}: anchor_not_found")
        if check["pages_consistent"] is False:
            warnings.append(f"{item.id}: pages_inconsistent_with_anchor")
    return warnings


# ---- evaluasi ---------------------------------------------------------------------------------
def _overlaps(evidence: Evidence, pages: set[int]) -> bool:
    if evidence.page_start is None:
        return False
    end = evidence.page_end if evidence.page_end is not None else evidence.page_start
    return any(page in pages for page in range(evidence.page_start, end + 1))


def detect_doc_languages(index: RefsIndex, doc_ids: Sequence[int]) -> dict[int, str]:
    """Deteksi bahasa dokumen lewat ``detect_document_language`` (sama dengan retriever)."""
    return {
        doc_id: detect_document_language(index.chunks_for_doc(doc_id))
        for doc_id in sorted(set(doc_ids))
    }


def evaluate_item(
    retriever: LexicalRetriever,
    translator: Any,
    item: GoldItem,
    doc_id: int | None,
    check: dict[str, Any],
    anchor_ord: int | None = None,
    doc_lang: str | None = None,
) -> dict[str, Any]:
    """Jalankan retrieval untuk satu butir dan hitung rank strict/page serta diagnostik."""
    indexed = bool(check["doc_indexed"]) and doc_id is not None
    anchor_ok = item.gold_anchor is None or check["anchor_found"] is True
    claim_lang_hint = item.pair.split("-")[0]
    claim_lang_detected = detect_language(item.claim, min_words=CLAIM_LANG_MIN_WORDS)
    claim_lang = (
        claim_lang_hint
        if claim_lang_detected == AUTO and claim_lang_hint in {"id", "en"}
        else claim_lang_detected
    )
    if doc_lang is None:
        resolved_doc_lang = (
            detect_doc_languages(retriever.index, [doc_id]).get(doc_id, "auto")
            if indexed and doc_id is not None
            else "auto"
        )
    else:
        resolved_doc_lang = doc_lang
    result: dict[str, Any] = {
        "id": item.id,
        "pair": item.pair,
        "n_neutral": len(neutral_markers(item.claim)),
        "claim_lang": claim_lang,
        "claim_lang_detected": claim_lang_detected,
        "claim_lang_hint": claim_lang_hint,
        "doc_lang": resolved_doc_lang,
        "n_queries": 0,
        "n_warnings": 0,
        "indexed": indexed,
        "strict_eligible": indexed and anchor_ok,
        "page_eligible": indexed and item.gold_pages is not None,
        "rank_strict": None,
        "rank_page": None,
        "status": "skipped",
        "reason": "source_not_indexed",
        "page_start": None,
        "page_end": None,
        "flags": [],
        "top5_n": 0,
        "top5_flagged": 0,
        "top": [],
        "gold_checks": check,
    }
    if not indexed or doc_id is None:
        return result
    claim = ClaimCandidate(
        paragraph_index=0,
        char_start=0,
        text=item.claim,
        keys=tuple(item.keys),
        doc_ids=(doc_id,),
        section="",
        score=0,
        signals=(),
        lang=claim_lang_hint,
    )
    has_active = translator is not None and hasattr(translator, "active")
    if has_active:
        translator.active = item.id
    try:
        outcome = retriever.retrieve(claim, [doc_id], top_k=TOP_K)
    finally:
        if has_active:
            translator.active = None
    evidence = [e for e in outcome.evidence if e.doc_id == doc_id]
    result["status"] = outcome.status
    result["reason"] = outcome.reason
    result["n_queries"] = len(outcome.queries)
    result["n_warnings"] = len(outcome.warnings)
    if evidence:
        result["page_start"] = evidence[0].page_start
        result["page_end"] = evidence[0].page_end
        result["flags"] = list(evidence[0].flags)
        top5 = evidence[:5]
        result["top5_n"] = len(top5)
        # back matter diukur independen dari konfigurasi: flag retriever ATAU ord >= anchor dokumen
        result["top5_flagged"] = sum(
            1 for e in top5 if e.flags or (anchor_ord is not None and e.ord >= anchor_ord)
        )
    pages = set(item.gold_pages or [])
    anchor = (
        normalize_search_text(item.gold_anchor)
        if item.gold_anchor is not None and check["anchor_found"] is True
        else None
    )
    top: list[dict[str, Any]] = []
    for position, ev in enumerate(evidence, start=1):
        if not result["strict_eligible"]:
            hit_strict = False
        elif anchor is not None:
            hit_strict = anchor in normalize_search_text(ev.text)
        else:
            hit_strict = _overlaps(ev, pages)
        hit_page = _overlaps(ev, pages) if item.gold_pages is not None else False
        if result["strict_eligible"] and result["rank_strict"] is None and hit_strict:
            result["rank_strict"] = position
        if result["page_eligible"] and result["rank_page"] is None and hit_page:
            result["rank_page"] = position
        if position <= 5:
            top.append(
                {
                    "rank": position,
                    "page_start": ev.page_start,
                    "page_end": ev.page_end,
                    "flags": list(ev.flags),
                    "hit_strict": hit_strict,
                    "hit_page": hit_page,
                }
            )
    result["top"] = top
    return result


def compute_metrics(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Metrik retrieval untuk sekumpulan hasil item."""
    indexed = [r for r in results if r["indexed"]]
    strict = [r for r in indexed if r["strict_eligible"]]
    paged = [r for r in indexed if r["page_eligible"]]
    n = len(strict)
    metrics: dict[str, Any] = {
        "n": n,
        "n_items": len(indexed),
        "n_page": len(paged),
        "small_n": n < SMALL_N,
    }
    for k in KS:
        hits = sum(1 for r in strict if r["rank_strict"] is not None and r["rank_strict"] <= k)
        metrics[f"recall@{k}"] = hits / n if n else None
        metrics[f"recall@{k}_count"] = f"{hits}/{n}"
    metrics["mrr"] = (
        sum(1.0 / r["rank_strict"] for r in strict if r["rank_strict"]) / n if n else None
    )
    page_hits = sum(1 for r in paged if r["rank_page"] is not None and r["rank_page"] <= 5)
    metrics["recall@5_page"] = page_hits / len(paged) if paged else None
    metrics["recall@5_page_count"] = f"{page_hits}/{len(paged)}"
    top5_total = sum(r["top5_n"] for r in indexed)
    metrics["backmatter_share@5"] = (
        sum(r["top5_flagged"] for r in indexed) / top5_total if top5_total else None
    )
    empties = [r for r in indexed if r["status"] != "ok"]
    metrics["empty"] = len(empties)
    metrics["empty_reasons"] = dict(sorted(Counter(r["reason"] for r in empties).items()))
    return metrics


def group_metrics(results: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Metrik per grup: ``all``, tiap pair, dan pecahan neutral/no-neutral untuk lintas bahasa."""
    groups: dict[str, dict[str, Any]] = {"all": compute_metrics(results)}
    for pair in PAIRS:
        subset = [r for r in results if r["pair"] == pair]
        if not subset:
            continue
        groups[pair] = compute_metrics(subset)
        if pair in CROSS_PAIRS:
            neutral = [r for r in subset if r["n_neutral"] > 0]
            plain = [r for r in subset if r["n_neutral"] == 0]
            groups[f"{pair}/neutral"] = compute_metrics(neutral)
            groups[f"{pair}/no-neutral"] = compute_metrics(plain)
    return groups


def run_config(
    index: RefsIndex,
    gold: GoldFile,
    doc_ids: dict[str, int | None],
    checks: dict[str, dict[str, Any]],
    anchors: dict[int, int | None],
    *,
    penalty: float,
    use_anchor: bool,
    translations: dict[str, str] | None,
    doc_langs: dict[int, str] | None = None,
    translator: Any = None,
    label: str | None = None,
) -> dict[str, Any]:
    """Jalankan satu konfigurasi retriever pada seluruh butir gold."""
    if (translator is None) != (label is None):
        raise ValueError("translator dan label harus diberikan bersamaan")
    if label is not None and not label.strip():
        raise ValueError("label tidak boleh kosong")
    if doc_langs is None:
        doc_langs = detect_doc_languages(
            index, [doc_id for doc_id in doc_ids.values() if doc_id is not None]
        )
    if translator is not None:
        active_translator: Any = translator
        translation_label = label
    else:
        active_translator = RecordedTranslator(translations) if translations is not None else None
        translation_label = "recorded" if translations is not None else "none"
    retriever = LexicalRetriever(
        index, translator=active_translator, back_matter_penalty=penalty, use_anchor=use_anchor
    )
    items = [
        evaluate_item(
            retriever,
            active_translator,
            item,
            doc_ids[item.id],
            checks[item.id],
            anchors.get(doc_ids[item.id] or -1),
            doc_lang=(
                doc_langs.get(doc_ids[item.id], "auto") if doc_ids[item.id] is not None else "auto"
            ),
        )
        for item in gold.items
    ]
    return {
        "penalty": penalty,
        "use_anchor": use_anchor,
        "translation": translation_label,
        "is_default": penalty == DEFAULT_PENALTY and use_anchor,
        "metrics": group_metrics(items),
        "items": items,
    }


def build_anchor_report(
    index: RefsIndex, doc_ids: dict[str, int | None], names: dict[str, str]
) -> dict[str, dict[str, Any]]:
    """Ringkasan back matter per PDF target (nama berkas staged)."""
    report: dict[str, dict[str, Any]] = {}
    for item_id, doc_id in doc_ids.items():
        name = names[item_id]
        if doc_id is None or name in report:
            continue
        chunks = index.chunks_for_doc(doc_id)
        found = find_back_matter_heading(chunks, min_fraction=ANCHOR_MIN_FRACTION)
        dense = [c for c in chunks if reference_density(c.text) >= REF_DENSITY_THRESHOLD]
        entry: dict[str, Any] = {
            "n_chunks": len(chunks),
            "anchor_ord": None,
            "anchor_fraction": None,
            "anchor_heading": None,
            "flagged_chunks": len(dense),
            "reference_like_chunks": len(dense),
            "doc_lang": detect_document_language(chunks),
        }
        if found is not None:
            anchor_ord, heading = found
            position = next((i for i, c in enumerate(chunks) if c.ord == anchor_ord), 0)
            entry["anchor_ord"] = anchor_ord
            entry["anchor_fraction"] = position / len(chunks) if chunks else None
            entry["anchor_heading"] = heading
            entry["flagged_chunks"] = sum(1 for c in chunks if c.ord >= anchor_ord)
            entry["reference_like_chunks"] = 0
        report[name] = entry
    return report


# ---- --check ----------------------------------------------------------------------------------
def evaluate_check(configs: Sequence[dict[str, Any]]) -> tuple[bool, list[str], list[str]]:
    """Terapkan ``THRESHOLDS`` (sementara); kembalikan (lulus, kegagalan, peringatan)."""
    failures: list[str] = []
    notes: list[str] = []
    default = {c["translation"]: c["metrics"] for c in configs if c["is_default"]}

    def judge(label: str, metrics: dict[str, Any], threshold: float) -> None:
        if metrics["n"] == 0:
            return
        value = metrics["recall@5"]
        if metrics["small_n"]:
            notes.append(f"{label}: n kecil ({metrics['n']}), hasil kurang andal")
        if value < threshold:
            failures.append(f"{label}: recall@5 {value:.3f} < {threshold:.2f}")

    none = default.get("none", {})
    for pair in SAME_PAIRS:
        if pair in none:
            judge(pair, none[pair], THRESHOLDS["recall5_same"])
    for pair in CROSS_PAIRS:
        if pair in none:
            judge(f"{pair} (tanpa terjemahan)", none[pair], THRESHOLDS["recall5_cross_none"])
    for pair in CROSS_PAIRS:
        if pair in default.get("recorded", {}):
            judge(
                f"{pair} (terjemahan rekaman)",
                default["recorded"][pair],
                THRESHOLDS["recall5_cross_recorded"],
            )
    share = none.get("all", {}).get("backmatter_share@5")
    if share is not None and share > THRESHOLDS["backmatter_share_max"]:
        failures.append(
            f"backmatter_share@5 {share:.3f} > {THRESHOLDS['backmatter_share_max']:.2f}"
        )
    return not failures, failures, notes


# ---- keluaran terminal ------------------------------------------------------------------------
def _frac(value: float | None, digits: int = 3) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def format_table(groups: dict[str, dict[str, Any]]) -> list[str]:
    """Tabel teks polos: pair, n, R@1/3/5/8 ("k/n"), MRR, R@5page, BM@5, empty."""
    header = ["pair", "n", "R@1", "R@3", "R@5", "R@8", "MRR", "R@5page", "BM@5", "empty"]
    rows = [header]
    for label, m in groups.items():
        name = f"{label} (n kecil)" if m["small_n"] else label
        rows.append(
            [
                name,
                str(m["n"]),
                *(m[f"recall@{k}_count"] for k in KS),
                _frac(m["mrr"]),
                m["recall@5_page_count"],
                _frac(m["backmatter_share@5"], 2),
                str(m["empty"]),
            ]
        )
    widths = [max(len(row[i]) for row in rows) for i in range(len(header))]
    return ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in rows]


def _config_label(config: dict[str, Any]) -> str:
    anchor = "on" if config["use_anchor"] else "off"
    return f"penalti={config['penalty']} anchor={anchor} terjemahan={config['translation']}"


def print_report(
    gold: GoldFile,
    configs: list[dict[str, Any]],
    warnings: list[str],
    anchor_report: dict[str, dict[str, Any]],
    out_path: Path,
    *,
    sweep: bool,
    anchor_hints: dict[str, str] | None = None,
) -> None:
    """Cetak ringkasan ke stdout (tanpa klaim penuh)."""
    claims = {item.id: item.claim for item in gold.items}
    for config in (c for c in configs if c["is_default"]):
        print(f"== Konfigurasi bawaan ({_config_label(config)}) ==")
        print("\n".join(format_table(config["metrics"])))
        misses = [r for r in config["items"] if r["strict_eligible"] and (r["rank_strict"] is None)]
        if misses:
            print("Miss (tidak ada hit strict di top-8):")
            for r in misses:
                print(
                    f"  {r['id']} [{r['pair']}] ({r['reason'] or 'tanpa hit'}) "
                    f"{claims[r['id']][:80]}"
                )
        print()
    if sweep:
        print("== Ringkasan sweep (grup 'all') ==")
        for config in configs:
            m = config["metrics"]["all"]
            print(
                f"{_config_label(config)}  R@5={m['recall@5_count']} MRR={_frac(m['mrr'])} "
                f"BM@5={_frac(m['backmatter_share@5'], 2)}"
            )
        print()
    if warnings:
        print("== Peringatan gold_checks ==")
        for warning in warnings:
            if anchor_hints and warning.endswith(": anchor_not_found"):
                item_id = warning.removesuffix(": anchor_not_found")
                hint = anchor_hints.get(item_id)
                if hint:
                    print(f"  {warning}; {hint}")
                    continue
            print(f"  {warning}")
        print()
    print("== anchor_report ==")
    for name, entry in anchor_report.items():
        print(
            f"  {name}: chunks={entry['n_chunks']} anchor_ord={entry['anchor_ord']} "
            f"fraksi={_frac(entry['anchor_fraction'], 2)} judul={entry['anchor_heading']!r} "
            f"flagged={entry['flagged_chunks']} reference_like={entry['reference_like_chunks']}"
        )
    print(f"\nJSON: {out_path}")


def _format_top5(top: Sequence[dict[str, Any]]) -> str:
    if not top:
        return "-"
    parts: list[str] = []
    for entry in top[:5]:
        pages = _format_pages(entry["page_start"], entry["page_end"])
        flags = entry["flags"]
        flag_str = "+".join(_FLAG_CODES.get(f, f) for f in flags) if flags else "-"
        parts.append(f"{pages}:{flag_str}")
    return ", ".join(parts)


def format_diagnose(config: dict[str, Any]) -> list[str]:
    """Baris diagnostik (tanpa klaim) untuk item miss/empty/error (claim_lang/doc_lang efektif)."""
    lines = [f"== Diagnostik ({_config_label(config)}) =="]
    rows = [
        r for r in config["items"] if r["rank_strict"] is None or r["status"] in ("empty", "error")
    ]
    if not rows:
        lines.append("  (tidak ada item miss/empty/error)")
        return lines
    for r in rows:
        reason = r["reason"] or "-"
        lines.append(
            f"  {r['id']} [{r['pair']}] {r['claim_lang']}/{r['doc_lang']} "
            f"neutral={r['n_neutral']} {r['status']}/{reason} "
            f"q={r['n_queries']} top5=[{_format_top5(r['top'])}]"
        )
    return lines


def print_diagnose(configs: Sequence[dict[str, Any]]) -> None:
    """Cetak diagnostik untuk konfigurasi bawaan tanpa mencetak teks klaim."""
    for config in configs:
        if config["is_default"]:
            print()
            print("\n".join(format_diagnose(config)))


# ---- CLI --------------------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    """Parser argumen CLI."""
    parser = argparse.ArgumentParser(
        prog="eval_retrieval", description="Evaluasi recall@k LexicalRetriever pada gold."
    )
    parser.add_argument("--gold", type=Path, required=True, help="berkas gold YAML")
    parser.add_argument("--base-dir", type=Path, default=None, help="dasar path pdf (bawaan cwd)")
    parser.add_argument("--eval-dir", type=Path, default=DEFAULT_EVAL_DIR)
    parser.add_argument("--index-db", type=Path, default=None)
    parser.add_argument("--translations", type=Path, default=None, help="YAML id -> kueri")
    parser.add_argument("--sweep", action="store_true", help="grid penalti x anchor")
    parser.add_argument("--out", type=Path, default=None, help="berkas JSON keluaran")
    parser.add_argument("--check", action="store_true", help="terapkan ambang PROVISIONAL")
    parser.add_argument("--validate-only", action="store_true", help="validasi gold lalu keluar")
    parser.add_argument(
        "--diagnose",
        action="store_true",
        help="cetak diagnostik item miss/empty/error (tanpa teks klaim)",
    )
    parser.add_argument(
        "--emit-translation-template",
        type=Path,
        default=None,
        help="tulis templat YAML terjemahan untuk item lintas bahasa lalu keluar",
    )
    parser.add_argument(
        "--force-template",
        action="store_true",
        help="timpa berkas yang ada saat memakai --emit-translation-template",
    )
    return parser


def _grid(sweep: bool) -> list[tuple[float, bool]]:
    if not sweep:
        return [(DEFAULT_PENALTY, True)]
    return [(p, a) for p in SWEEP_PENALTIES for a in (True, False)]


def main(argv: Sequence[str] | None = None) -> int:
    """Titik masuk CLI; kode keluar 0, 1 (``--check`` gagal), atau 2 (masukan tidak valid)."""
    args = build_parser().parse_args(argv)
    if args.emit_translation_template is not None:
        try:
            gold = load_gold(args.gold)
            count = emit_translation_template(
                gold, args.emit_translation_template, force=args.force_template
            )
        except (GoldError, OSError) as exc:
            print(f"galat: {exc}", file=sys.stderr)
            return 2
        print(f"OK: {count} item lintas bahasa ditulis ke {args.emit_translation_template}")
        return 0

    base_dir: Path = args.base_dir if args.base_dir is not None else Path.cwd()
    try:
        gold = load_gold(args.gold, base_dir)
        translations = (
            load_translations(args.translations, gold) if args.translations is not None else None
        )
    except GoldError as exc:
        print(f"galat: {exc}", file=sys.stderr)
        return 2
    if args.validate_only:
        print(f"OK: {len(gold.items)} item valid")
        return 0

    eval_dir: Path = args.eval_dir
    index_db: Path = args.index_db if args.index_db is not None else eval_dir / "refs_eval.sqlite"
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    out_path: Path = args.out if args.out is not None else eval_dir / f"retrieval_{stamp}.json"
    try:
        names = stage_pdfs(gold, base_dir, eval_dir)
        index_db.parent.mkdir(parents=True, exist_ok=True)
        index = RefsIndex(index_db)
        RefsIndexer(index).sync(eval_dir / "stage")
    except OSError as exc:
        print(f"galat: staging/indeks gagal: {exc}", file=sys.stderr)
        return 2

    data: dict[int, _DocData] = {}
    doc_ids: dict[str, int | None] = {}
    checks: dict[str, dict[str, Any]] = {}
    anchor_hints: dict[str, str] = {}
    for item in gold.items:
        doc = index.get_doc_by_path(names[item.id])
        doc_id: int | None = None
        if doc is not None and doc.status == "ok":
            doc_id = doc.doc_id
            if doc_id not in data:
                data[doc_id] = _DocData(index.chunks_for_doc(doc_id), doc.page_count)
        doc_ids[item.id] = doc_id
        doc_data = data.get(doc_id) if doc_id is not None else None
        checks[item.id] = check_gold_item(item, doc_data)
        if (
            checks[item.id]["anchor_found"] is False
            and checks[item.id].get("anchor_nearest") is not None
            and item.gold_anchor is not None
            and doc_data is not None
        ):
            nearest, snippet = _find_anchor_nearest(
                normalize_search_text(item.gold_anchor), doc_data
            )
            if nearest is not None:
                anchor_hints[item.id] = _format_anchor_hint(nearest, snippet)
    warnings = gold_warnings(gold.items, checks)
    anchors: dict[int, int | None] = {}
    for doc_id, doc_data in data.items():
        found = find_back_matter_heading(doc_data.chunks, min_fraction=ANCHOR_MIN_FRACTION)
        anchors[doc_id] = None if found is None else found[0]
    doc_langs = detect_doc_languages(index, [d for d in doc_ids.values() if d is not None])

    configs: list[dict[str, Any]] = []
    for penalty, use_anchor in _grid(args.sweep):
        variants: list[dict[str, str] | None] = [None]
        if translations is not None:
            variants.append(translations)
        for variant in variants:
            configs.append(
                run_config(
                    index,
                    gold,
                    doc_ids,
                    checks,
                    anchors,
                    penalty=penalty,
                    use_anchor=use_anchor,
                    translations=variant,
                    doc_langs=doc_langs,
                )
            )
    anchor_report = build_anchor_report(index, doc_ids, names)
    default = next(c for c in configs if c["is_default"] and c["translation"] == "none")

    payload: dict[str, Any] = {
        "version": 1,
        "generated_utc": stamp,
        "gold_file": args.gold.name,
        "notes": gold.notes,
        "n_items": len(gold.items),
        "configs": configs,
        "pairs": default["metrics"],
        "items": default["items"],
        "anchor_report": anchor_report,
        "gold_warnings": warnings,
    }
    passed = True
    failures: list[str] = []
    notes: list[str] = []
    if args.check:
        passed, failures, notes = evaluate_check(configs)
        payload["check"] = {
            "provisional": True,
            "thresholds": dict(THRESHOLDS),
            "passed": passed,
            "failures": failures,
        }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print_report(
        gold,
        configs,
        warnings,
        anchor_report,
        out_path,
        sweep=args.sweep,
        anchor_hints=anchor_hints,
    )
    if args.diagnose:
        print_diagnose(configs)
    if args.check:
        print("== --check (ambang PROVISIONAL, belum dikalibrasi) ==")
        for note in notes:
            print(f"  peringatan: {note}")
        for failure in failures:
            print(f"  GAGAL: {failure}")
        print("  LULUS" if passed else "  TIDAK LULUS")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
