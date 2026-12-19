"""Alat pengembang evaluasi vonis ``ClaimJudge`` (kontrak ``cjv2``) terhadap empat himpunan.

Himpunan yang didukung:
- ``V-proxy``: 37 butir gold (label dari ``proxy_labels`` di berkas konfigurasi).
- ``V-synth``: 24 butir perturbasi sintetis (sumber PDF dari butir gold ``base_id``; pembagian
  ``dev``/``test`` genap/ganjil per ``perturbation_type`` menurut ``id`` terurut naik).
- ``V-pair``: klaim ``V-proxy`` berlabel ``supported`` yang dipasangkan secara deterministik
  dengan PDF ber-SHA256 berbeda (label diharapkan ``insufficient_evidence``; kuota
  ``lintas_bahasa = N // 2``, ``satu_bahasa = N - N // 2``). Hanya mode ``end-to-end``.
- ``V-real``: pasangan (klaim, sumber) dari naskah nyata dan ``refs_dir`` (opsional). Hanya
  mode ``end-to-end``.

Mode:
- ``end-to-end``: ``LexicalRetriever`` (dengan penerjemah kueri LLM nyata, ``top_k=5``) lalu
  ``ClaimJudge.judge``.
- ``gold-evidence`` (diagnostik, tidak sebanding): bukti dibangun dari potongan indeks yang
  memuat ``gold_anchor`` (lebih dulu) lalu irisan ``gold_pages`` (maks 4 potongan). Tiap
  ``Evidence`` berasal dari SATU potongan (bukan jendela retriever), sehingga hasil mode ini
  TIDAK sebanding dengan ``end-to-end`` dan ditampilkan tanpa label LULUS/GAGAL. Mode ini
  dijalankan pada klien/gateway ketiga yang terpisah (``role="judge_gold"``); kegagalannya
  dicatat di ``diagnostic_warnings`` dengan status ``ok``/``partial``/``aborted`` tanpa
  membatalkan validitas mode ``end-to-end`` (kecuali bila ``--mode gold-evidence`` berstatus
  ``aborted``).

Fitur evaluasi & ekspor (skema JSON v2):
- Ekspor per panggilan LLM (``llm_calls``, ``llm_summary``, ``gateway``, ``load_summary``) melalui
  subclass ``LlmGateway`` yang dibuat secara malas (hanya angka/kode, tanpa teks). Bidang
  ``length_cut``, ``ctx_pressure``, dan ``model_loads`` (``load_duration_s >= 1.0`` detik) adalah
  heuristik: semantik ``prompt_eval_count`` pada Ollama nyata belum diverifikasi, dan
  ``prompt_eval_cached_count`` disimpan mentah serta tidak ditambahkan ke ``prompt_eval_count``.
- Opsi CLI ``--llm-timeout`` (detik, bawaan ``120.0``, rentang ``(0, 3600]``) mengatur timeout
  ``LlmGateway`` bawaan; nilai non-bawaan dicatat pada ``run.warnings``.
- Opsi CLI ``--schedule {interleaved,two-stage}`` (bawaan ``interleaved``): mode ``two-stage``
  menjalankan retrieval + penerjemah untuk seluruh pasangan end-to-end (Tahap 1), membongkar
  (unload) model penerjemah lewat ``/api/generate`` bila berbeda dengan model penilai, lalu
  menjalankan vonis penilai (Tahap 2) diikuti mode ``gold-evidence`` bila diminta.
- Opsi CLI ``--judge-think {default,off}`` (bawaan ``default``): nilai ``off`` menyuntikkan
  ``"think": false`` tingkat atas ke payload ``/api/chat`` peran ``judge`` dan ``judge_gold``
  (bukan ``translator``), serta mengaktifkan pengaman awal N=3 panggilan ``ok`` pertama yang
  melempar ``ThinkNotHonored`` bila ``message.thinking`` masih terisi.
- Opsi CLI ``--min-free-ram-mb`` (bawaan ``768``; ``0`` mematikan guard henti) dan
  ``--ram-warn-mb`` (bawaan ``1024``; ``0`` tanpa peringatan) mengaktifkan ``RamGuard`` yang
  memeriksa RAM fisik tersedia (``GlobalMemoryStatusEx.ullAvailPhys`` di Windows; platform lain
  mencatat peringatan ``ram_guard_unavailable``) sebelum setiap permintaan ``judge``,
  ``judge_gold``, dan ``translator`` pada gateway bawaan (``RecordingGateway``; suntikan
  ``client_factory`` tiruan tidak melewati gateway). Henti rapi (``RamLow``, ``invalid_run``
  true, alasan ``ram_low``, kode keluar 3, JSON tetap ditulis) hanya terjadi setelah 3 pengukuran
  berturut-turut dengan jeda 5 detik di bawah ambang; peringatan memakai margin rearm 128 MiB.
  Setelah setiap ``_retrieve_pair``, ``ram_guard.raise_if_tripped()`` dipanggil karena
  ``claim_retrieval`` menelan ``Exception`` dari penerjemah.
- Opsi CLI ``--sets`` (bawaan ``proxy,synth,pair,real``) memilih himpunan yang dievaluasi; urutan
  dinormalkan secara kanonik dan run dengan set tidak lengkap ditandai ``run.partial_run = True``
  serta ``info.cli_gate.passed = None`` (alasan ``run_parsial`` bila seluruh komponen sudah
  dinilai).
- Opsi CLI ``--synth-subset {all,dev,test,dev-only}``: nilai ``dev`` lama tetap menambahkan butir
  uji sebagai baris tambahan (``extra_test``) agar ``J3s_test`` terhitung, sedangkan ``dev-only``
  TIDAK pernah menambahkan maupun menjalankan butir uji (baik ``end-to-end`` maupun
  ``gold-evidence``) dan menolak kebocoran lewat alasan ``dev_only_test_leak``.
- Opsi CLI ``--run-label`` (opsional; maks. 80 karakter ASCII cetak) mencatat label run di JSON
  (``run.label``) dan terminal (``LABEL: <label>``).
- Diagnostik kutipan numerik bebas teks (``quote_diag``) direkam di ``CallRecorder.record_call``
  untuk peran ``judge`` dan ``judge_gold`` berstatus ``ok`` (selain itu ``None``) tanpa menyimpan
  teks klaim, bukti, kutipan, maupun alasan model; ringkasan agregat dicatat di
  ``quote_diag_summary`` dan ambang klasifikasi deskriptif di ``run.quote_diag_thresholds``
  (``run.quote_diag_version = 1``).
- Progres numerik dicetak per pasangan ke ``stderr`` (tanpa teks pengguna) dan ditulis ke
  ``<out>.progress.jsonl`` (satu objek JSON per baris, ``flush`` tiap baris);
  ``run.progress_file`` hanya memuat nama berkas.
- Varian informasional ``criteria.J5`` (``median_phase1_s``, ``median_phase2_s``,
  ``median_excl_load_s``, ``n_excl_load``, ``n_unmeasurable``) ditambahkan tanpa mengubah
  ``eval_j5`` maupun ambangnya.
- ``J4`` mengecualikan suara ``unsupported`` valid tanpa bukti (kunci ``evidence_index`` ada
  dan bernilai ``None``) dari penyebut dan melaporkannya pada ``unsupported_without_evidence``.
- Butir informasi baru (``info.findings_without_evidence`` dan ``info.v_pair_unsupported``;
  versi gold di ``diagnostic_gold_evidence.info.findings_without_evidence``) tanpa mengubah
  ambang ``J7``.

Kriteria revisi pasca-hasil (``j5-informasional-v1``):
- ``J5`` kini bersifat informasional (``kriteria revisi pasca-hasil``) dan tidak menentukan
  syarat sambung ke CLI; ambang ``eval_j5`` (LULUS <= 20 s, TIPIS <= 30 s) tidak berubah dan
  tetap dicatat sebagai ``legacy_status`` melalui ``annotate_j5``. Syarat sambung dihitung
  oleh ``compute_cli_gate`` pada ``info.cli_gate`` (``J1p``, ``J2``, ``J4``, ``J7`` LULUS dan
  ``J3s`` minimal TIPIS; ``J5`` dikecualikan).

Privasi & isolasi:
- Impor ``naskah_lint.llm``, ``naskah_lint.storage.semantic_cache``,
  ``naskah_lint.analyzers.claim_judge``, dan ``naskah_lint.analyzers.claim_translate`` hanya
  dilakukan secara malas di dalam fungsi agar impor modul skrip dan mode ``--check`` tetap bebas
  LLM.
- Kolom ``note`` pada berkas perturbasi dibuang sebelum validasi dan tidak pernah dicetak.
- JSON keluaran dan terminal hanya memuat id, angka, label, vonis, durasi, kode alasan, hash,
  dan nama model — tanpa teks klaim, kutipan, alasan model, judul, penulis, atau nama berkas
  pengguna.
- Skrip ini belum terhubung ke CLI/pipeline; ``--semantic`` tetap belum diimplementasikan.

Kode keluar:
- ``0``: run valid (apa pun hasil kriteria) atau ``--check`` valid.
- ``2``: kesalahan argumen/konfigurasi/input (termasuk ``--judge-model`` hilang).
- ``3``: run tidak valid (JSON tetap ditulis bila bukan ``--check``).
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import importlib.util
import json
import math
import random
import re
import statistics
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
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

from naskah_lint.textutils import normalize_search_text, normalize_ws

SCHEMA_VERSION = 2
DEFAULT_EVAL_DIR = Path(".naskah-lint/eval")
DEFAULT_TRANSLATOR_MODEL = "llama3.2:3b"
DEFAULT_SEED = 7
DEFAULT_PAIRS = 16
DEFAULT_MAX_CHUNKS = 4
DEFAULT_CHUNK_CHAR_LIMIT = 2000
DEFAULT_TOP_K = 5
DEFAULT_LLM_TIMEOUT_S = 120.0
MAX_LLM_TIMEOUT_S = 3600.0
SCHEDULE_CHOICES: tuple[str, ...] = ("interleaved", "two-stage")
JUDGE_THINK_CHOICES: tuple[str, ...] = ("default", "off")
UNLOAD_TIMEOUT_S = 30.0
THINK_PROBE_MAX_CALLS = 3
RELOAD_LOAD_DURATION_S = 1.0
DEFAULT_MIN_FREE_RAM_MB = 768
DEFAULT_RAM_WARN_MB = 1024
RAM_RECHECKS = 3
RAM_RECHECK_INTERVAL_S = 5.0
RAM_REARM_MARGIN_MB = 128
MAX_RAM_MB = 65536
VALID_DONE_REASONS: frozenset[str] = frozenset({"stop", "length", "load", "unload"})

VERDICTS: tuple[str, ...] = (
    "supported",
    "partially_supported",
    "unsupported",
    "contradicted",
    "insufficient_evidence",
)
WRONG_FINDING_VERDICTS: frozenset[str] = frozenset(
    {"partially_supported", "unsupported", "contradicted"}
)
STRUCTURAL_REASONS: frozenset[str] = frozenset({"invalid_json", "invalid_shape"})
GROUNDING_REASONS: frozenset[str] = frozenset(
    {
        "unknown_evidence_id",
        "none_with_quote",
        "quote_too_short",
        "quote_is_claim",
        "quote_not_in_chunk",
    }
)
DEV_SUBSET_LABEL = "dev (penyetelan), bukan kriteria"
J5_REVISION_LABEL = "kriteria revisi pasca-hasil"
CRITERIA_REVISION_ID = "j5-informasional-v1"
J5_ESTIMATE_CLAIMS = 20
CLI_GATE_RULE = "J1p, J2, J4, J7 LULUS dan J3s minimal TIPIS; J5 tidak menentukan"
_CLI_GATE_COMPONENTS: tuple[str, ...] = ("J1p", "J2", "J3s", "J4", "J7")
_CLI_GATE_EVALUATED_STATUSES: frozenset[str] = frozenset({"LULUS", "TIPIS", "GAGAL"})
_FINGERPRINT_RE = re.compile(r"^[0-9a-fA-F]{8}$")

CANONICAL_SETS: tuple[str, ...] = ("proxy", "synth", "pair", "real")
DEFAULT_SETS_ARG = ",".join(CANONICAL_SETS)
MAX_RUN_LABEL_LEN = 80
QUOTE_DIAG_VERSION = 1
QUOTE_DIAG_THRESHOLDS: dict[str, float | int] = {
    "claim_echo_cov": 0.8,
    "near_partial_ratio": 95,
    "near_lcs_frac": 0.9,
    "spliced_blocks": 2,
    "spliced_matched_frac": 0.8,
    "paraphrase_tok_cov": 0.6,
    "paraphrase_lcs_frac": 0.5,
    "fabricated_tok_cov": 0.3,
}
QUOTE_DIAG_PARSE_STATES: tuple[str, ...] = (
    "ok",
    "not_json",
    "missing_fields",
    "evidence_none",
    "evidence_id_unknown",
    "diag_error",
)
QUOTE_DIAG_CLASSES: tuple[str, ...] = (
    "exact",
    "misattributed",
    "claim_echo",
    "near_verbatim",
    "spliced",
    "paraphrase",
    "fabricated",
    "too_short",
    "other",
)
_CLAIM_TAG_RE = re.compile(r"<claim>\n(.*?)\n</claim>", re.DOTALL)
_EXCERPT_TAG_RE = re.compile(
    r'<excerpt id="C(\d+)" pages="[^"]*">\n(.*?)\n</excerpt>',
    re.DOTALL,
)
_VERDICT_RAW_RE = re.compile(r'"verdict"\s*:\s*"([a-z_]+)"')

VerdictLabel = Literal[
    "supported",
    "partially_supported",
    "unsupported",
    "contradicted",
    "insufficient_evidence",
]


class InputError(ValueError):
    """Kesalahan argumen, konfigurasi, atau berkas masukan (kode keluar 2)."""


class ThinkNotHonored(RuntimeError):
    """Model penilai tetap menghasilkan blok thinking meski ``think: false`` dikirim."""


class RamLow(RuntimeError):
    """RAM fisik tersedia di bawah ambang henti pada ``RAM_RECHECKS`` pengukuran berturut-turut."""


def parse_sets(raw: str) -> tuple[frozenset[str], list[str]]:
    """Urai argumen ``--sets`` menjadi ``(frozenset_pilihan, daftar_kanonik)``."""
    if not raw or not raw.strip():
        raise InputError("--sets tidak boleh kosong")
    parts = [part.strip() for part in raw.split(",")]
    if any(not part for part in parts):
        raise InputError("--sets memuat nilai kosong")
    unknown = [part for part in parts if part not in CANONICAL_SETS]
    if unknown:
        raise InputError(f"--sets memuat nilai tidak dikenal: {', '.join(unknown)}")
    selected = frozenset(parts)
    canonical = [name for name in CANONICAL_SETS if name in selected]
    return selected, canonical


def validate_run_label(raw: str | None) -> str | None:
    """Validasi ``--run-label`` (maks. 80 karakter, hanya ASCII cetak)."""
    if raw is None:
        return None
    if len(raw) == 0 or len(raw) > MAX_RUN_LABEL_LEN:
        raise InputError(f"--run-label harus 1..{MAX_RUN_LABEL_LEN} karakter")
    if not all(0x20 <= ord(ch) <= 0x7E for ch in raw):
        raise InputError("--run-label hanya boleh memuat karakter ASCII cetak")
    return raw


def check_dev_only_test_leak(
    synth_subset: str,
    items: Sequence[Mapping[str, Any]],
) -> bool:
    """True bila pada ``--synth-subset dev-only`` terdapat baris item bersplit ``test``."""
    if synth_subset != "dev-only":
        return False
    return any(row.get("split") == "test" for row in items)


def _empty_real_meta() -> dict[str, Any]:
    """Meta kosong V-real dengan bentuk identik cabang kosong ``prepare_v_real``."""
    return {
        "n": 0,
        "skipped": True,
        "counts_by_label": {},
        "failed_ids": [],
        "status": "skipped",
    }


def read_available_ram_mb() -> int | None:
    """Baca RAM fisik tersedia (MiB) via ``GlobalMemoryStatusEx`` pada Windows; selain itu None."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        class _MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_uint32),
                ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64),
                ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64),
                ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64),
                ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64),
            ]

        status = _MemoryStatusEx()
        status.dwLength = ctypes.sizeof(_MemoryStatusEx)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        fn = kernel32.GlobalMemoryStatusEx
        fn.argtypes = [ctypes.POINTER(_MemoryStatusEx)]
        fn.restype = ctypes.c_int
        if not fn(ctypes.byref(status)):
            return None
        return int(status.ullAvailPhys // 1_048_576)
    except Exception:
        return None


class RamGuard:
    """Pengaman RAM fisik tersedia sebelum setiap permintaan LLM (judge/judge_gold/translator)."""

    def __init__(
        self,
        stop_mb: int = DEFAULT_MIN_FREE_RAM_MB,
        warn_mb: int = DEFAULT_RAM_WARN_MB,
        probe: Callable[[], int | None] | None = None,
        sleep: Callable[[float], None] | None = None,
        emit: Callable[[str], None] | None = None,
        *,
        rechecks: int = RAM_RECHECKS,
        recheck_interval_s: float = RAM_RECHECK_INTERVAL_S,
        rearm_margin_mb: int = RAM_REARM_MARGIN_MB,
        on_unavailable: Callable[[], None] | None = None,
    ) -> None:
        self.stop_mb = int(stop_mb)
        self.warn_mb = int(warn_mb)
        self.enabled: bool = (self.stop_mb > 0) or (self.warn_mb > 0)
        self.available: bool | None = None
        self.n_checks: int = 0
        self.n_warn: int = 0
        self.min_seen_mb: int | None = None
        self.last_free_mb: int | None = None
        self.tripped: bool = False
        self.trip_info: dict[str, Any] | None = None
        self._warned: bool = False
        self._unavailable_notified: bool = False
        self._probe = probe if probe is not None else read_available_ram_mb
        self._sleep = sleep if sleep is not None else time.sleep
        self._emit = (
            emit if emit is not None else (lambda msg: print(msg, file=sys.stderr, flush=True))
        )
        self._rechecks = int(rechecks)
        self._recheck_interval_s = float(recheck_interval_s)
        self._rearm_margin_mb = int(rearm_margin_mb)
        self._on_unavailable = on_unavailable

    def _mark_unavailable(self) -> None:
        self.available = False
        if not self._unavailable_notified:
            self._unavailable_notified = True
            if self._on_unavailable is not None:
                self._on_unavailable()

    def _record_free(self, free_mb: int) -> None:
        self.last_free_mb = free_mb
        if self.min_seen_mb is None or free_mb < self.min_seen_mb:
            self.min_seen_mb = free_mb

    def check(self, role: str) -> None:
        """Periksa RAM fisik tersedia; lempar ``RamLow`` bila ambang henti terlampaui."""
        if not self.enabled:
            return
        if self.tripped:
            self.raise_if_tripped()
        if self.available is False:
            return
        raw_free = self._probe()
        if raw_free is None:
            self._mark_unavailable()
            return
        free_mb = int(raw_free)
        self.available = True
        self.n_checks += 1
        self._record_free(free_mb)

        if self.warn_mb > 0:
            if free_mb < self.warn_mb and not self._warned:
                self._emit(f"[ram] peringatan: bebas={free_mb}MB (< {self.warn_mb})")
                self.n_warn += 1
                self._warned = True
            elif self._warned and free_mb >= self.warn_mb + self._rearm_margin_mb:
                self._warned = False

        if self.stop_mb > 0 and free_mb < self.stop_mb:
            readings: list[int] = [free_mb]
            for _ in range(max(0, self._rechecks - 1)):
                self._sleep(self._recheck_interval_s)
                nxt = self._probe()
                if nxt is None:
                    self._mark_unavailable()
                    return
                nxt_mb = int(nxt)
                self._record_free(nxt_mb)
                readings.append(nxt_mb)
                if nxt_mb >= self.stop_mb:
                    if (
                        self.warn_mb > 0
                        and self._warned
                        and nxt_mb >= self.warn_mb + self._rearm_margin_mb
                    ):
                        self._warned = False
                    return
            self.tripped = True
            self.trip_info = {
                "free_mb": readings[-1],
                "readings": readings,
                "stop_mb": self.stop_mb,
                "role": role,
            }
            self._emit(
                f"[ram] HENTI: bebas={readings[-1]}MB "
                f"(< {self.stop_mb}MB, {len(readings)}x berturut-turut, role={role})"
            )
            raise RamLow(f"ram_low: free_mb={readings[-1]} stop_mb={self.stop_mb} role={role}")

    def raise_if_tripped(self) -> None:
        """Lempar ulang ``RamLow`` bila guard sudah aktif sebelumnya."""
        if self.tripped:
            info = self.trip_info or {}
            raise RamLow(f"ram_low: free_mb={info.get('free_mb')} stop_mb={info.get('stop_mb')}")

    def summary(self) -> dict[str, Any]:
        """Ringkasan konfigurasi dan hasil pengamatan guard RAM untuk JSON keluaran."""
        return {
            "enabled": self.enabled,
            "available": self.available,
            "source": "GlobalMemoryStatusEx.ullAvailPhys" if self.available is True else None,
            "stop_mb": self.stop_mb,
            "warn_mb": self.warn_mb,
            "rechecks": self._rechecks,
            "recheck_interval_s": self._recheck_interval_s,
            "min_seen_mb": self.min_seen_mb,
            "n_checks": self.n_checks,
            "n_warn": self.n_warn,
            "tripped": self.tripped,
        }


def _load_eval_retrieval() -> ModuleType:
    """Muat ``scripts/eval_retrieval.py`` di samping skrip ini dan daftarkan di ``sys.modules``."""
    existing = sys.modules.get("eval_retrieval")
    if existing is not None:
        return existing
    target = Path(__file__).resolve().with_name("eval_retrieval.py")
    spec = importlib.util.spec_from_file_location("eval_retrieval", target)
    if spec is None or spec.loader is None:
        raise RuntimeError("tidak dapat memuat modul eval_retrieval")
    module = importlib.util.module_from_spec(spec)
    sys.modules["eval_retrieval"] = module
    spec.loader.exec_module(module)
    return module


def _unique_path(directory: Path, stem: str, suffix: str) -> Path:
    """Kembalikan path unik di ``directory`` tanpa menimpa berkas yang sudah ada."""
    candidate = directory / f"{stem}{suffix}"
    if not candidate.exists():
        return candidate
    idx = 1
    while True:
        candidate = directory / f"{stem}_{idx:02d}{suffix}"
        if not candidate.exists():
            return candidate
        idx += 1


def _sha256_file(path: Path) -> str:
    """SHA-256 heksadesimal isi berkas (dibaca per blok 1 MiB)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _resolve_path(raw: str, base_dir: Path) -> Path:
    """Path absolut apa adanya, selain itu relatif terhadap ``base_dir``."""
    path = Path(raw)
    if path.is_absolute():
        return path
    return base_dir / path


def _safe_validation_summary(exc: ValidationError, label: str) -> str:
    """Ringkas galat Pydantic tanpa membocorkan isi nilai/teks masukan pengguna."""
    parts: list[str] = []
    for err in exc.errors()[:5]:
        loc = ".".join(str(x) for x in err.get("loc", ())) or "(root)"
        parts.append(f"{loc}: {err.get('type', 'invalid')}")
    return f"{label} tidak valid ({'; '.join(parts)})"


# ---- skema Pydantic v2 ------------------------------------------------------------------------
class RealItemConfig(BaseModel):
    """Satu pasangan (klaim, sumber) pada himpunan V-real."""

    model_config = ConfigDict(extra="forbid")

    id: str
    paragraph_index: StrictInt = Field(ge=0)
    char_start: StrictInt = Field(ge=0)
    fingerprint: str
    key_ordinal: StrictInt = Field(ge=1)
    label: VerdictLabel

    @field_validator("id")
    @classmethod
    def _id_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("id tidak boleh kosong")
        return stripped

    @field_validator("fingerprint")
    @classmethod
    def _fp_valid(cls, value: str) -> str:
        stripped = value.strip()
        if not _FINGERPRINT_RE.match(stripped):
            raise ValueError("fingerprint harus 8 digit hex")
        return stripped.lower()


class RealConfig(BaseModel):
    """Konfigurasi himpunan V-real."""

    model_config = ConfigDict(extra="forbid")

    manuscript: str = ""
    refs_dir: str = ""
    items: list[RealItemConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_real(self) -> RealConfig:
        seen: set[str] = set()
        for item in self.items:
            if item.id in seen:
                raise ValueError(f"id real ganda: {item.id}")
            seen.add(item.id)
        if self.items:
            if not self.manuscript.strip():
                raise ValueError("real.manuscript wajib diisi bila real.items tidak kosong")
            if not self.refs_dir.strip():
                raise ValueError("real.refs_dir wajib diisi bila real.items tidak kosong")
        return self


class EvalVerdictConfig(BaseModel):
    """Skema berkas konfigurasi ``scripts/eval_verdict.py``."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    proxy_labels: dict[str, VerdictLabel]
    synth_file: str
    real: RealConfig | None = None

    @field_validator("proxy_labels")
    @classmethod
    def _proxy_not_empty(cls, value: dict[str, VerdictLabel]) -> dict[str, VerdictLabel]:
        if not value:
            raise ValueError("proxy_labels tidak boleh kosong")
        return value

    @field_validator("synth_file")
    @classmethod
    def _synth_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("synth_file tidak boleh kosong")
        return stripped

    @field_validator("real", mode="before")
    @classmethod
    def _empty_real_is_none(cls, value: Any) -> Any:
        if value is None or value == {}:
            return None
        return value


class SynthItem(BaseModel):
    """Satu butir perturbasi sintetis (kolom ``note`` sengaja tidak ada/dibuang saat muat)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    base_id: str
    direction: str
    source: str | None = None
    perturbation_type: str
    synthetic: bool = True
    label: VerdictLabel
    claim: str

    @field_validator("id", "base_id", "direction", "perturbation_type", "claim")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("tidak boleh kosong")
        return stripped


@dataclass(frozen=True)
class SynthEntry:
    """Butir V-synth yang sudah diberi label pembagian ``dev`` atau ``test``."""

    item: SynthItem
    split: Literal["dev", "test"]


@dataclass(frozen=True)
class PairEntry:
    """Satu pasangan negatif V-pair."""

    id: str
    source_claim_id: str
    claim: str
    keys: tuple[str, ...]
    claim_lang_hint: str
    language_category: Literal["satu_bahasa", "lintas_bahasa"]
    target_sha256: str
    label: str = "insufficient_evidence"


@dataclass(frozen=True)
class RealEntry:
    """Satu pasangan V-real yang sudah tervalidasi."""

    id: str
    claim: str
    keys: tuple[str, ...]
    doc_id: int
    source_sha256: str
    lang_hint: str
    label: str


@dataclass(frozen=True)
class _PairSpec:
    """Spesifikasi satu pasangan evaluasi end-to-end (hanya di memori)."""

    item_id: str
    set_name: str
    claim_text: str
    keys: tuple[str, ...]
    lang_hint: str
    doc_id: int
    source_sha256: str
    label: str
    active_retriever: Any
    bucket: Literal["main", "extra_test"] = "main"
    language_category: str | None = None
    split: str | None = None
    perturbation_type: str | None = None


@dataclass
class _PendingPair:
    """Hasil Tahap 1 (retrieval) untuk satu pasangan; tidak pernah ditulis ke JSON/terminal."""

    item_id: str
    set_name: str
    claim_text: str
    source_sha256: str
    label: str
    bucket: Literal["main", "extra_test"]
    evidence: list[Any]
    language_category: str | None = None
    split: str | None = None
    perturbation_type: str | None = None
    duration_phase1_s: float | None = None


# ---- pemuat berkas ----------------------------------------------------------------------------
def load_config(path: Path, gold_ids: set[str]) -> EvalVerdictConfig:
    """Muat dan validasi berkas config YAML terhadap daftar id gold."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError(f"config tidak dapat dibaca ({type(exc).__name__})") from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise InputError("config bukan YAML valid") from exc
    if not isinstance(raw, dict):
        raise InputError("config harus berupa pemetaan YAML")
    try:
        cfg = EvalVerdictConfig.model_validate(raw)
    except ValidationError as exc:
        raise InputError(_safe_validation_summary(exc, "config")) from exc
    unknown = sorted(set(cfg.proxy_labels) - gold_ids)
    if unknown:
        raise InputError(f"config proxy_labels memuat id tak terdaftar di gold: {unknown}")
    missing = sorted(gold_ids - set(cfg.proxy_labels))
    if missing:
        raise InputError(f"config proxy_labels belum memuat id gold: {missing}")
    return cfg


def load_synth(path: Path, gold_ids: set[str]) -> list[SynthItem]:
    """Muat dan validasi berkas Perturbasi YAML; kolom ``note`` dibuang sebelum validasi."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError(f"perturbasi tidak dapat dibaca ({type(exc).__name__})") from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise InputError("perturbasi bukan YAML valid") from exc
    if not isinstance(raw, list) or not raw:
        raise InputError("perturbasi harus berupa daftar YAML tidak kosong")
    items: list[SynthItem] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise InputError(f"perturbasi indeks {idx} bukan pemetaan YAML")
        # Kolom note dibuang sebelum validasi agar tidak pernah tersimpan atau bocor.
        cleaned = {k: v for k, v in entry.items() if k != "note"}
        try:
            item = SynthItem.model_validate(cleaned)
        except ValidationError as exc:
            raise InputError(_safe_validation_summary(exc, f"perturbasi[{idx}]")) from exc
        if item.id in seen_ids:
            raise InputError(f"perturbasi memuat id ganda: {item.id}")
        seen_ids.add(item.id)
        if item.base_id not in gold_ids:
            raise InputError(f"perturbasi '{item.id}' merujuk base_id tak dikenal: {item.base_id}")
        items.append(item)
    return items


# ---- pembangun himpunan -----------------------------------------------------------------------
def split_synth_items(
    items: Sequence[SynthItem],
    subset: Literal["all", "dev", "test", "dev-only"] = "all",
) -> tuple[list[SynthEntry], list[SynthEntry], list[SynthEntry]]:
    """Bagi V-synth menjadi ``dev``/``test`` (genap/ganjil per jenis menurut ``id`` naik).

    Mengembalikan ``(semua_terlabel, terpilih, bagian_test)``.
    """
    by_type: dict[str, list[SynthItem]] = {}
    for item in items:
        by_type.setdefault(item.perturbation_type, []).append(item)
    split_by_id: dict[str, Literal["dev", "test"]] = {}
    for ptype in sorted(by_type):
        ordered = sorted(by_type[ptype], key=lambda x: x.id)
        for idx, item in enumerate(ordered):
            split_by_id[item.id] = "dev" if idx % 2 == 0 else "test"
    all_entries = [SynthEntry(item=item, split=split_by_id[item.id]) for item in items]
    test_entries = [entry for entry in all_entries if entry.split == "test"]
    if subset in {"dev", "dev-only"}:
        selected = [entry for entry in all_entries if entry.split == "dev"]
    elif subset == "test":
        selected = list(test_entries)
    else:
        selected = list(all_entries)
    return all_entries, selected, test_entries


def build_v_pair(
    gold_items: Sequence[Any],
    proxy_labels: dict[str, VerdictLabel],
    item_shas: dict[str, str],
    *,
    n_pairs: int = DEFAULT_PAIRS,
    seed: int = DEFAULT_SEED,
) -> tuple[list[PairEntry], dict[str, Any]]:
    """Bangun pasangan negatif V-pair secara deterministik dari klaim ``supported``."""
    if n_pairs < 0:
        raise InputError("--pairs harus >= 0")

    pdf_lang_by_sha: dict[str, str] = {}
    for item in gold_items:
        sha = item_shas.get(item.id)
        if sha is None:
            raise InputError(f"hash PDF tidak tersedia untuk id gold: {item.id}")
        target_lang = item.pair.split("-")[1]
        existing = pdf_lang_by_sha.get(sha)
        if existing is not None and existing != target_lang:
            raise InputError("bahasa target PDF bertentangan antar butir gold dengan SHA256 sama")
        pdf_lang_by_sha[sha] = target_lang

    gold_by_id = {item.id: item for item in gold_items}
    supported_ids = sorted(
        item.id for item in gold_items if proxy_labels.get(item.id) == "supported"
    )
    requested_n = n_pairs
    effective_n = min(n_pairs, len(supported_ids))
    capped = requested_n > len(supported_ids)

    rem_lintas = effective_n // 2
    rem_satu = effective_n - rem_lintas

    rng = random.Random(seed)
    order = list(supported_ids)
    rng.shuffle(order)

    entries: list[PairEntry] = []
    for cid in order:
        if rem_lintas == 0 and rem_satu == 0:
            break
        item = gold_by_id[cid]
        orig_sha = item_shas[cid]
        claim_lang = item.pair.split("-")[0]
        cand_lintas = sorted(
            sha for sha, lang in pdf_lang_by_sha.items() if sha != orig_sha and lang != claim_lang
        )
        cand_satu = sorted(
            sha for sha, lang in pdf_lang_by_sha.items() if sha != orig_sha and lang == claim_lang
        )
        avail: list[Literal["lintas_bahasa", "satu_bahasa"]] = []
        if cand_lintas and rem_lintas > 0:
            avail.append("lintas_bahasa")
        if cand_satu and rem_satu > 0:
            avail.append("satu_bahasa")
        if not avail:
            continue
        if len(avail) == 2:
            if rem_lintas >= rem_satu:
                chosen: Literal["lintas_bahasa", "satu_bahasa"] = "lintas_bahasa"
            else:
                chosen = "satu_bahasa"
        else:
            chosen = avail[0]

        if chosen == "lintas_bahasa":
            target_sha = rng.choice(cand_lintas)
            rem_lintas -= 1
        else:
            target_sha = rng.choice(cand_satu)
            rem_satu -= 1

        lang_hint = claim_lang if claim_lang in {"id", "en"} else "auto"
        entries.append(
            PairEntry(
                id=f"pair:{cid}",
                source_claim_id=cid,
                claim=item.claim,
                keys=tuple(item.keys),
                claim_lang_hint=lang_hint,
                language_category=chosen,
                target_sha256=target_sha,
            )
        )

    counts_by_lang = Counter(e.language_category for e in entries)
    meta: dict[str, Any] = {
        "n": len(entries),
        "requested_n": requested_n,
        "effective_n": effective_n,
        "capped": capped,
        "supported_pool": len(supported_ids),
        "shortfall": {
            "lintas_bahasa": rem_lintas,
            "satu_bahasa": rem_satu,
            "total": rem_lintas + rem_satu,
        },
        "counts_by_language": {
            "lintas_bahasa": counts_by_lang.get("lintas_bahasa", 0),
            "satu_bahasa": counts_by_lang.get("satu_bahasa", 0),
        },
        "counts_by_label": {"insufficient_evidence": len(entries)} if entries else {},
    }
    return entries, meta


def prepare_v_real(
    real_cfg: RealConfig | None,
    base_dir: Path,
    eval_dir: Path,
    *,
    resolver_factory: Callable[..., Any] | None = None,
    index_override: Any | None = None,
) -> tuple[list[RealEntry], list[str], Any | None, dict[str, Any]]:
    """Muat dan validasi himpunan V-real (fingerprint dan pemetaan sumber).

    Mengembalikan ``(entries, invalid_reasons, real_index, meta)``.
    """
    if real_cfg is None or not real_cfg.items:
        return (
            [],
            [],
            None,
            {
                "n": 0,
                "skipped": True,
                "counts_by_label": {},
                "failed_ids": [],
                "status": "skipped",
            },
        )

    manuscript_path = _resolve_path(real_cfg.manuscript, base_dir)
    refs_dir = _resolve_path(real_cfg.refs_dir, base_dir)
    if not manuscript_path.is_file():
        raise InputError("berkas naskah V-real tidak ditemukan")
    if index_override is None and not refs_dir.is_dir():
        raise InputError("direktori refs V-real tidak ditemukan")

    from naskah_lint.analyzers._common import cited_sentences
    from naskah_lint.analyzers.claim_triage import build_source_map
    from naskah_lint.pipeline import select_parser
    from naskah_lint.storage.refs_index import RefsIndex
    from naskah_lint.storage.refs_indexer import RefsIndexer
    from naskah_lint.storage.refs_resolver import RefsResolver

    if index_override is not None:
        real_index = index_override
    else:
        eval_dir.mkdir(parents=True, exist_ok=True)
        real_index = RefsIndex(eval_dir / "refs_real.sqlite")
        RefsIndexer(real_index).sync(refs_dir)

    resolver = (
        resolver_factory(real_index, refs_dir)
        if resolver_factory is not None
        else RefsResolver(real_index, refs_dir)
    )

    try:
        document = select_parser(manuscript_path).parse(manuscript_path, "auto")
    except Exception as exc:
        raise InputError(f"gagal mem-parse naskah V-real ({type(exc).__name__})") from exc

    sentences = cited_sentences(document, footnote_fallback=True)
    by_pos = {(s.paragraph.index, s.start): s for s in sentences}
    source_map = build_source_map(document, resolver)
    sha_by_doc_id = {d.doc_id: d.sha256 for d in real_index.list_docs()}
    lang_hint = document.language if document.language in {"id", "en"} else "auto"

    entries: list[RealEntry] = []
    invalid_reasons: list[str] = []
    failed_ids: list[str] = []
    for item in real_cfg.items:
        sent = by_pos.get((item.paragraph_index, item.char_start))
        if sent is None:
            invalid_reasons.append(f"v_real_sentence_not_found:{item.id}")
            failed_ids.append(item.id)
            continue
        fp = hashlib.sha1(sent.text.encode("utf-8")).hexdigest()[:8]
        if fp != item.fingerprint:
            invalid_reasons.append(f"v_real_fingerprint_mismatch:{item.id}")
            failed_ids.append(item.id)
            continue
        if item.key_ordinal > len(sent.keys):
            invalid_reasons.append(f"v_real_key_ordinal_out_of_range:{item.id}")
            failed_ids.append(item.id)
            continue
        key = sent.keys[item.key_ordinal - 1]
        src = source_map.get(key)
        if (
            src is None
            or src.category != "ok"
            or src.doc_id is None
            or src.doc_id not in sha_by_doc_id
        ):
            invalid_reasons.append(f"v_real_source_unmapped:{item.id}")
            failed_ids.append(item.id)
            continue
        entries.append(
            RealEntry(
                id=item.id,
                claim=sent.text,
                keys=sent.keys,
                doc_id=src.doc_id,
                source_sha256=sha_by_doc_id[src.doc_id],
                lang_hint=lang_hint,
                label=item.label,
            )
        )

    counts_by_label = dict(sorted(Counter(item.label for item in real_cfg.items).items()))
    meta: dict[str, Any] = {
        "n": len(real_cfg.items),
        "valid_n": len(entries),
        "skipped": False,
        "counts_by_label": counts_by_label,
        "failed_ids": failed_ids,
        "status": "OK" if not failed_ids else "GAGAL",
    }
    return entries, invalid_reasons, real_index, meta


# ---- pembangun evidence mode gold-evidence (diagnostik) ---------------------------------------
def _chunk_overlaps_pages(chunk: Any, pages: set[int]) -> bool:
    if chunk.page_start is None:
        return False
    end = chunk.page_end if chunk.page_end is not None else chunk.page_start
    return any(page in pages for page in range(chunk.page_start, end + 1))


def _evidence_from_chunk(chunk: Any, *, path: str, score: float = 1.0) -> Any:
    """Bangun objek ``Evidence`` dari satu ``StoredChunk`` (tanpa jendela retriever)."""
    from naskah_lint.analyzers.claim_retrieval import Evidence

    return Evidence(
        doc_id=chunk.doc_id,
        chunk_id=chunk.chunk_id,
        ord=chunk.ord,
        path=path,
        page_start=chunk.page_start,
        page_end=chunk.page_end,
        text=chunk.text,
        score=score,
        flags=(),
    )


def build_gold_evidence(
    chunks: Sequence[Any],
    *,
    path: str,
    gold_anchor: str | None,
    gold_pages: Sequence[int] | None,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
) -> list[Any]:
    """Bangun bukti diagnostik satu-potongan dari ``gold_anchor`` lalu ``gold_pages``."""
    if gold_anchor is None and not gold_pages:
        return []
    ordered = sorted(chunks, key=lambda c: c.ord)
    selected: list[Any] = []
    used_ids: set[int] = set()

    if gold_anchor is not None:
        anchor_norm = normalize_search_text(gold_anchor)
        if anchor_norm:
            for chunk in ordered:
                if len(selected) >= max_chunks:
                    break
                if anchor_norm in normalize_search_text(chunk.text):
                    selected.append(_evidence_from_chunk(chunk, path=path, score=1.0))
                    used_ids.add(chunk.chunk_id)

    if gold_pages and len(selected) < max_chunks:
        page_set = set(gold_pages)
        for chunk in ordered:
            if len(selected) >= max_chunks:
                break
            if chunk.chunk_id in used_ids:
                continue
            if _chunk_overlaps_pages(chunk, page_set):
                selected.append(_evidence_from_chunk(chunk, path=path, score=0.5))
                used_ids.add(chunk.chunk_id)

    return selected


# ---- perhitungan kriteria J, k=1, pemotongan, strata (fungsi murni) ---------------------------
def eval_j1p(items: Sequence[dict[str, Any]], *, diagnostic: bool = False) -> dict[str, Any]:
    """J1p: jumlah temuan keliru pada V-proxy berlabel ``supported`` (LULUS <= 1)."""
    subset = [r for r in items if r["set"] == "V-proxy" and r["label"] == "supported"]
    n = len(subset)
    wrong = sum(1 for r in subset if r["verdict"] in WRONG_FINDING_VERDICTS)
    ins = sum(1 for r in subset if r["verdict"] == "insufficient_evidence")
    if diagnostic:
        status = "DIAGNOSTIK"
    elif n == 0:
        status = "N/A"
    else:
        status = "LULUS" if wrong <= 1 else "GAGAL"
    return {"value": wrong, "n": n, "status": status, "insufficient_evidence": ins}


def eval_j2(judge_stats: dict[str, int], *, diagnostic: bool = False) -> dict[str, Any]:
    """J2: 1 - outputs_invalid / max(1, outputs_validated) (LULUS >= 0.90)."""
    validated = int(judge_stats.get("outputs_validated", 0))
    invalid = int(judge_stats.get("outputs_invalid", 0))
    if diagnostic:
        status = "DIAGNOSTIK"
        value: float | None = round(1.0 - (invalid / max(1, validated)), 6) if validated else None
    elif validated == 0:
        status = "N/A"
        value = None
    else:
        value = round(1.0 - (invalid / max(1, validated)), 6)
        status = "LULUS" if (validated - invalid) * 10 >= 9 * validated else "GAGAL"
    return {
        "value": value,
        "n": validated,
        "status": status,
        "outputs_invalid": invalid,
        "outputs_validated": validated,
    }


def eval_j3s(
    items: Sequence[dict[str, Any]],
    *,
    is_dev_subset: bool = False,
    diagnostic: bool = False,
) -> dict[str, Any]:
    """J3s: jumlah vonis persis sama dengan label pada V-synth."""
    n = len(items)
    exact = sum(1 for r in items if r["verdict"] == r["label"])
    direction = sum(1 for r in items if r["verdict"] != "supported")
    pass_min = (n + 1) // 2
    thin_min = (35 * n + 99) // 100
    if diagnostic:
        status = "DIAGNOSTIK"
    elif is_dev_subset:
        status = DEV_SUBSET_LABEL
    elif n == 0:
        status = "N/A"
    elif exact >= pass_min:
        status = "LULUS"
    elif exact >= thin_min:
        status = "TIPIS"
    else:
        status = "GAGAL"
    return {
        "value": exact,
        "n": n,
        "status": status,
        "direction_correct": direction,
        "pass_min": pass_min,
        "thin_min": thin_min,
    }


def eval_j4(items: Sequence[dict[str, Any]], *, diagnostic: bool = False) -> dict[str, Any]:
    """J4: porsi vonis mentah non-insufficient/non-None yang lolos verifikasi kutipan.

    Kontrak ``cjv2``: suara ``unsupported`` yang sah tanpa bukti (``degraded_reason is None``,
    kunci ``evidence_index`` ada pada dict suara dan bernilai ``None``) dikecualikan dari
    penyebut dan dihitung pada ``unsupported_without_evidence``. Dict suara lama tanpa kunci
    ``evidence_index`` tetap masuk penyebut seperti sebelumnya.
    """
    denom = 0
    passed = 0
    structural = 0
    unsupported_no_ev = 0
    structural_by_reason: Counter[str] = Counter()
    for row in items:
        for vote in row.get("votes", ()):
            reason = vote.get("degraded_reason")
            if reason in STRUCTURAL_REASONS:
                structural += 1
                structural_by_reason[reason] += 1
                continue
            raw_verdict = vote.get("raw_verdict")
            if raw_verdict in (None, "insufficient_evidence"):
                continue
            if (
                raw_verdict == "unsupported"
                and reason is None
                and "evidence_index" in vote
                and vote["evidence_index"] is None
            ):
                unsupported_no_ev += 1
                continue
            denom += 1
            if reason not in GROUNDING_REASONS:
                passed += 1
    value: float | None = round(passed / denom, 6) if denom > 0 else None
    if diagnostic:
        status = "DIAGNOSTIK"
    elif denom == 0:
        status = "N/A"
    else:
        status = "LULUS" if passed * 10 >= 9 * denom else "GAGAL"
    return {
        "value": value,
        "n": denom,
        "status": status,
        "passed": passed,
        "structural_failures": structural,
        "structural_by_reason": dict(sorted(structural_by_reason.items())),
        "unsupported_without_evidence": unsupported_no_ev,
    }


def eval_j5(items: Sequence[dict[str, Any]], *, diagnostic: bool = False) -> dict[str, Any]:
    """J5: median durasi dinding per pasangan V-proxy (LULUS <= 20, TIPIS <= 30)."""
    proxy_durs = [float(r["duration_s"]) for r in items if r["set"] == "V-proxy"]
    n = len(proxy_durs)
    median_s = round(statistics.median(proxy_durs), 4) if n > 0 else None
    if diagnostic:
        status = "DIAGNOSTIK"
    elif median_s is None:
        status = "N/A"
    elif median_s <= 20.0:
        status = "LULUS"
    elif median_s <= 30.0:
        status = "TIPIS"
    else:
        status = "GAGAL"
    by_set: dict[str, dict[str, Any]] = {}
    for set_name in ("V-proxy", "V-synth", "V-pair", "V-real"):
        durs = [float(r["duration_s"]) for r in items if r["set"] == set_name]
        if durs:
            by_set[set_name] = {
                "n": len(durs),
                "median_s": round(statistics.median(durs), 4),
            }
    return {"value": median_s, "n": n, "status": status, "by_set": by_set}


def annotate_j5(j5: dict[str, Any]) -> dict[str, Any]:
    """Tambahkan metadata informasional pasca-hasil pada hasil ``eval_j5`` tanpa mutasi."""
    out = dict(j5)
    value = out.get("value")
    estimate_min: float | None = (
        round(J5_ESTIMATE_CLAIMS * float(value) / 60.0, 1) if value is not None else None
    )
    out["gating"] = False
    out["revision_label"] = J5_REVISION_LABEL
    out["legacy_status"] = out["status"]
    out["estimate_20_claims_min"] = estimate_min
    return out


def compute_cli_gate(
    criteria: Mapping[str, Mapping[str, Any]],
    *,
    invalid_run: bool,
    partial_run: bool = False,
) -> dict[str, Any]:
    """Hitung status syarat sambung CLI tanpa membaca ``J5``."""
    components = {name: str(criteria[name]["status"]) for name in _CLI_GATE_COMPONENTS}
    if invalid_run:
        passed: bool | None = None
        undetermined_reason: str | None = "run_invalid"
    else:
        not_evaluated = [
            name
            for name in _CLI_GATE_COMPONENTS
            if components[name] not in _CLI_GATE_EVALUATED_STATUSES
        ]
        if not_evaluated:
            passed = None
            undetermined_reason = "komponen_tidak_dinilai:" + ",".join(not_evaluated)
        elif partial_run:
            passed = None
            undetermined_reason = "run_parsial"
        else:
            passed = all(
                components[name] == "LULUS" for name in ("J1p", "J2", "J4", "J7")
            ) and components["J3s"] in {"LULUS", "TIPIS"}
            undetermined_reason = None
    return {
        "rule": CLI_GATE_RULE,
        "passed": passed,
        "undetermined_reason": undetermined_reason,
        "components": components,
        "excluded": ["J5"],
        "revision_label": J5_REVISION_LABEL,
    }


def compute_pair_load_durations(
    item: dict[str, Any],
    calls: Sequence[dict[str, Any]],
) -> tuple[float | None, float | None]:
    """Hitung ``(load_duration_s, duration_excl_load_s)`` untuk satu item dari panggilan terkait."""
    ctx = (str(item.get("mode", "")), str(item.get("set", "")), str(item.get("id", "")))
    pair_calls = [
        c
        for c in calls
        if (str(c.get("mode", "")), str(c.get("set", "")), str(c.get("id", ""))) == ctx
    ]
    dur = float(item["duration_s"])
    if not pair_calls:
        return 0.0, round(max(0.0, dur), 4)
    if any(c.get("outcome") == "ok" and c.get("load_duration_s") is None for c in pair_calls):
        return None, None
    load_sum = sum(
        float(c["load_duration_s"]) for c in pair_calls if c.get("load_duration_s") is not None
    )
    return round(load_sum, 4), round(max(0.0, dur - load_sum), 4)


def compute_j5_variants(
    items: Sequence[dict[str, Any]],
    calls: Sequence[dict[str, Any]],
    *,
    calls_recorded: bool = True,
) -> dict[str, Any]:
    """Hitung varian informasional ``J5`` (median fase dan median tanpa ``load_duration``)."""
    proxy_items = [r for r in items if r.get("set") == "V-proxy"]
    p1_vals = [
        float(r["duration_phase1_s"]) for r in proxy_items if r.get("duration_phase1_s") is not None
    ]
    p2_vals = [
        float(r["duration_phase2_s"]) for r in proxy_items if r.get("duration_phase2_s") is not None
    ]
    median_phase1_s = round(statistics.median(p1_vals), 4) if p1_vals else None
    median_phase2_s = round(statistics.median(p2_vals), 4) if p2_vals else None

    if not calls_recorded:
        return {
            "median_phase1_s": median_phase1_s,
            "median_phase2_s": median_phase2_s,
            "median_excl_load_s": None,
            "n_excl_load": 0,
            "n_unmeasurable": len(proxy_items),
        }

    grouped_calls: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for c in calls:
        key = (str(c.get("mode", "")), str(c.get("set", "")), str(c.get("id", "")))
        grouped_calls.setdefault(key, []).append(c)

    excl_vals: list[float] = []
    n_unmeasurable = 0
    for r in proxy_items:
        key = (str(r.get("mode", "")), str(r.get("set", "")), str(r.get("id", "")))
        _, excl_s = compute_pair_load_durations(r, grouped_calls.get(key, ()))
        if excl_s is None:
            n_unmeasurable += 1
        else:
            excl_vals.append(excl_s)

    return {
        "median_phase1_s": median_phase1_s,
        "median_phase2_s": median_phase2_s,
        "median_excl_load_s": round(statistics.median(excl_vals), 4) if excl_vals else None,
        "n_excl_load": len(excl_vals),
        "n_unmeasurable": n_unmeasurable,
    }


def compute_load_summary(calls: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Ringkasan durasi load model per ``role|phase``.

    Bidang ``model_loads`` (jumlah panggilan ``ok`` dengan ``load_duration_s >=
    RELOAD_LOAD_DURATION_S`` yaitu ``1.0`` detik) adalah HEURISTIK. Bila sebuah grup tidak
    memiliki satu pun nilai ``load_duration_s``, ``load_total_s``, ``model_loads``, dan
    ``max_load_s`` bernilai ``None`` (bukan ``0``).
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    for call in calls:
        key = f"{call['role']}|{call.get('phase', '')}"
        grouped.setdefault(key, []).append(call)
    summary: dict[str, dict[str, Any]] = {}
    for key in sorted(grouped):
        rows = grouped[key]
        ok_rows = [r for r in rows if r["outcome"] == "ok"]
        loads = [
            float(r["load_duration_s"]) for r in ok_rows if r.get("load_duration_s") is not None
        ]
        n_calls_ok = len(ok_rows)
        n_load_missing = sum(1 for r in ok_rows if r.get("load_duration_s") is None)
        if loads:
            load_total_s: float | None = round(sum(loads), 4)
            model_loads: int | None = sum(1 for v in loads if v >= RELOAD_LOAD_DURATION_S)
            max_load_s: float | None = round(max(loads), 4)
        else:
            load_total_s = None
            model_loads = None
            max_load_s = None
        summary[key] = {
            "n_calls_ok": n_calls_ok,
            "n_load_missing": n_load_missing,
            "load_total_s": load_total_s,
            "model_loads": model_loads,
            "max_load_s": max_load_s,
        }
    return summary


def eval_j7(items: Sequence[dict[str, Any]], *, diagnostic: bool = False) -> dict[str, Any]:
    """J7: jumlah vonis ``supported`` atau ``contradicted`` pada V-pair (LULUS == 0)."""
    subset = [r for r in items if r["set"] == "V-pair"]
    n = len(subset)
    bad = sum(1 for r in subset if r["verdict"] in {"supported", "contradicted"})
    if diagnostic:
        status = "DIAGNOSTIK"
    elif n == 0:
        status = "N/A"
    else:
        status = "LULUS" if bad == 0 else "GAGAL"
    by_language: dict[str, dict[str, int]] = {}
    for cat in ("satu_bahasa", "lintas_bahasa"):
        cat_rows = [r for r in subset if r.get("language_category") == cat]
        by_language[cat] = {
            "n": len(cat_rows),
            "value": sum(1 for r in cat_rows if r["verdict"] in {"supported", "contradicted"}),
        }
    return {"value": bad, "n": n, "status": status, "by_language": by_language}


def _verdict_distribution(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    counts = {v: 0 for v in VERDICTS}
    for row in rows:
        v = row["verdict"]
        if v in counts:
            counts[v] += 1
    shares = {v: (round(counts[v] / n, 6) if n > 0 else 0.0) for v in VERDICTS}
    return {"n": n, "counts": counts, "shares": shares}


def eval_j1r(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """J1r (informasional): temuan keliru pada V-real berlabel ``supported``."""
    subset = [r for r in items if r["set"] == "V-real" and r["label"] == "supported"]
    wrong = sum(1 for r in subset if r["verdict"] in WRONG_FINDING_VERDICTS)
    ins = sum(1 for r in subset if r["verdict"] == "insufficient_evidence")
    return {"value": wrong, "n": len(subset), "status": "INFORMASI", "insufficient_evidence": ins}


def eval_j3r(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """J3r (informasional): vonis sama persis pada seluruh V-real dan arah bukan-supported."""
    subset = [r for r in items if r["set"] == "V-real"]
    exact = sum(1 for r in subset if r["verdict"] == r["label"])
    non_sup = [r for r in subset if r["label"] != "supported"]
    non_sup_dir = sum(1 for r in non_sup if r["verdict"] != "supported")
    return {
        "value": exact,
        "n": len(subset),
        "status": "INFORMASI",
        "non_supported_direction_correct": non_sup_dir,
        "non_supported_n": len(non_sup),
    }


def eval_j3p(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """J3p (informasional): vonis sama persis pada V-proxy berlabel ``partially_supported``."""
    subset = [r for r in items if r["set"] == "V-proxy" and r["label"] == "partially_supported"]
    exact = sum(1 for r in subset if r["verdict"] == r["label"])
    return {"value": exact, "n": len(subset), "status": "INFORMASI"}


def eval_j6(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """J6 (informasional): sebaran vonis, ringkasan V-proxy supported, dan V-pair per bahasa."""
    overall = _verdict_distribution(items)
    by_set = {
        name: _verdict_distribution([r for r in items if r["set"] == name])
        for name in ("V-proxy", "V-synth", "V-pair", "V-real")
        if any(r["set"] == name for r in items)
    }
    proxy_sup = [r for r in items if r["set"] == "V-proxy" and r["label"] == "supported"]
    wrong_by_verdict = {
        v: sum(1 for r in proxy_sup if r["verdict"] == v)
        for v in ("partially_supported", "unsupported", "contradicted")
    }
    proxy_supported = {
        "n": len(proxy_sup),
        "supported": sum(1 for r in proxy_sup if r["verdict"] == "supported"),
        "insufficient_evidence": sum(
            1 for r in proxy_sup if r["verdict"] == "insufficient_evidence"
        ),
        "wrong_finding": sum(wrong_by_verdict.values()),
        "wrong_by_verdict": wrong_by_verdict,
    }
    pair_rows = [r for r in items if r["set"] == "V-pair"]
    pair_by_language = {
        cat: _verdict_distribution([r for r in pair_rows if r.get("language_category") == cat])
        for cat in ("satu_bahasa", "lintas_bahasa")
    }
    return {
        "value": {"counts": overall["counts"], "shares": overall["shares"]},
        "n": overall["n"],
        "status": "INFORMASI",
        "by_set": by_set,
        "proxy_supported": proxy_supported,
        "pair_by_language": pair_by_language,
    }


def compute_k1_summary(mode_items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Ringkasan transparansi ``k=1`` dan non-independensi suara kedua per mode."""
    dist = {str(k): 0 for k in range(5)}
    pairs_k1 = 0
    non_indep = 0
    non_indep_cached = 0
    non_indep_not_cached = 0
    by_set: dict[str, dict[str, Any]] = {}

    for row in mode_items:
        n_chunks = int(row["n_chunks"])
        bucket = str(min(max(n_chunks, 0), 4))
        dist[bucket] += 1
        if n_chunks == 1:
            pairs_k1 += 1
        if row.get("non_independent"):
            non_indep += 1
            votes = row.get("votes", ())
            if len(votes) >= 2 and votes[1].get("from_cache") is True:
                non_indep_cached += 1
            else:
                non_indep_not_cached += 1

    for set_name in ("V-proxy", "V-synth", "V-pair", "V-real"):
        sub = [r for r in mode_items if r["set"] == set_name]
        if not sub:
            continue
        sdist = {str(k): 0 for k in range(5)}
        for row in sub:
            sdist[str(min(max(int(row["n_chunks"]), 0), 4))] += 1
        by_set[set_name] = {
            "n": len(sub),
            "distribution": sdist,
            "pairs_k1": sum(1 for r in sub if int(r["n_chunks"]) == 1),
            "non_independent": sum(1 for r in sub if r.get("non_independent")),
        }

    return {
        "n": len(mode_items),
        "distribution": dist,
        "pairs_k1": pairs_k1,
        "non_independent": non_indep,
        "non_independent_from_cache": non_indep_cached,
        "non_independent_not_from_cache": non_indep_not_cached,
        "by_set": by_set,
    }


def compute_truncation_summary(mode_items: Sequence[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Ringkasan jumlah potongan bukti dan pemotongan karakter per himpunan dalam satu mode."""
    summary: dict[str, dict[str, int]] = {}
    for set_name in ("V-proxy", "V-synth", "V-pair", "V-real"):
        sub = [r for r in mode_items if r["set"] == set_name]
        if not sub:
            continue
        summary[set_name] = {
            "chunks": sum(int(r["n_chunks"]) for r in sub),
            "truncated": sum(int(r["truncated_chunks"]) for r in sub),
            "pairs_with_truncation": sum(1 for r in sub if int(r["truncated_chunks"]) > 0),
        }
    return summary


def compute_strata(items: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Strata informasional ``k=1`` vs ``k>=2`` (tanpa ambang/status)."""

    def _summarize(sub: Sequence[dict[str, Any]]) -> dict[str, Any]:
        synth_rows = [r for r in sub if r["set"] == "V-synth"]
        j1p = eval_j1p(sub, diagnostic=True)
        j3s = eval_j3s(synth_rows, diagnostic=True)
        j7 = eval_j7(sub, diagnostic=True)
        j4 = eval_j4(sub, diagnostic=True)
        j5 = eval_j5(sub, diagnostic=True)
        return {
            "n": len(sub),
            "J1p": {"value": j1p["value"], "n": j1p["n"]},
            "J3s": {"value": j3s["value"], "n": j3s["n"]},
            "J7": {"value": j7["value"], "n": j7["n"]},
            "J4": {
                "value": j4["value"],
                "n": j4["n"],
                "passed": j4["passed"],
                "structural_failures": j4["structural_failures"],
                "unsupported_without_evidence": j4["unsupported_without_evidence"],
            },
            "J5": {"value": j5["value"], "n": j5["n"]},
        }

    k1_rows = [r for r in items if int(r["n_chunks"]) == 1]
    k_ge2_rows = [r for r in items if int(r["n_chunks"]) >= 2]
    return {"k1": _summarize(k1_rows), "k_ge2": _summarize(k_ge2_rows)}


# ---- butir informasi (tanpa ambang / LULUS-GAGAL) --------------------------------------------
def _is_unsupported_without_evidence(row: dict[str, Any]) -> bool:
    """True bila vonis akhir ``unsupported`` dan suara pertama tidak memiliki bukti."""
    if row.get("verdict") != "unsupported":
        return False
    votes = row.get("votes", ())
    return bool(votes) and "evidence_index" in votes[0] and votes[0]["evidence_index"] is None


def _summarize_findings_bucket(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    unsup_no_ev_ids = [str(r["id"]) for r in rows if _is_unsupported_without_evidence(r)]
    unsup_with_ev = sum(
        1
        for r in rows
        if r.get("verdict") == "unsupported" and not _is_unsupported_without_evidence(r)
    )
    other_findings = sum(
        1 for r in rows if r.get("verdict") in {"partially_supported", "contradicted"}
    )
    return {
        "n": len(rows),
        "unsupported_without_evidence": len(unsup_no_ev_ids),
        "unsupported_with_evidence": unsup_with_ev,
        "other_findings": other_findings,
        "unsupported_without_evidence_ids": unsup_no_ev_ids,
    }


def compute_findings_without_evidence(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Ringkasan informasional temuan ``unsupported`` tanpa/dengan bukti dan temuan lain."""
    by_set: dict[str, dict[str, Any]] = {}
    for set_name in ("V-proxy", "V-synth", "V-pair", "V-real"):
        sub = [r for r in items if r["set"] == set_name]
        if not sub:
            continue
        labels = sorted({str(r["label"]) for r in sub})
        by_label = {
            lbl: _summarize_findings_bucket([r for r in sub if r["label"] == lbl]) for lbl in labels
        }
        entry = _summarize_findings_bucket(sub)
        entry["by_label"] = by_label
        by_set[set_name] = entry
    overall = _summarize_findings_bucket(items)
    overall["by_set"] = by_set
    return overall


def compute_v_pair_unsupported(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Ringkasan informasional vonis akhir ``unsupported`` pada ``V-pair`` per bahasa."""
    pair_rows = [r for r in items if r["set"] == "V-pair"]

    def _bucket(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
        unsup_rows = [r for r in rows if r.get("verdict") == "unsupported"]
        return {
            "n": len(rows),
            "unsupported": len(unsup_rows),
            "unsupported_without_evidence": sum(
                1 for r in unsup_rows if _is_unsupported_without_evidence(r)
            ),
            "unsupported_ids": [str(r["id"]) for r in unsup_rows],
        }

    overall = _bucket(pair_rows)
    overall["by_language"] = {
        cat: _bucket([r for r in pair_rows if r.get("language_category") == cat])
        for cat in ("satu_bahasa", "lintas_bahasa")
    }
    return overall


# ---- perekaman panggilan LLM & subclass gateway malas ----------------------------------------
def _nonneg_int(value: Any) -> int | None:
    """Kembalikan ``value`` bila int non-negatif (bukan bool), selain itu ``None``."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _count_prompt_chars(payload: Any) -> int:
    """Jumlah ``len(content)`` seluruh pesan pada ``payload['messages']`` (hanya integer)."""
    if not isinstance(payload, dict):
        return 0
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return 0
    total = 0
    for msg in messages:
        if isinstance(msg, dict):
            content = msg.get("content")
            if isinstance(content, str):
                total += len(content)
    return total


def _extract_option_int(payload: Any, key: str) -> int | None:
    if not isinstance(payload, dict):
        return None
    options = payload.get("options")
    if not isinstance(options, dict):
        return None
    return _nonneg_int(options.get(key))


def parse_judge_prompt(user_text: str) -> tuple[str, dict[str, str]]:
    """Urai teks pesan ``user`` dari ``build_judge_messages`` menjadi ``(klaim, peta_potongan)``."""
    claim_match = _CLAIM_TAG_RE.search(user_text)
    claim_text = claim_match.group(1) if claim_match is not None else ""
    excerpts: dict[str, str] = {}
    for match in _EXCERPT_TAG_RE.finditer(user_text):
        excerpts[f"C{match.group(1)}"] = match.group(2)
    return claim_text, excerpts


def _extract_user_message(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return ""
    for msg in messages:
        if isinstance(msg, dict) and msg.get("role") == "user":
            content = msg.get("content")
            if isinstance(content, str):
                return content
    return ""


def _extract_response_content(response: Any) -> str | None:
    if not isinstance(response, dict):
        return None
    msg = response.get("message")
    if isinstance(msg, dict) and isinstance(msg.get("content"), str):
        return str(msg["content"])
    choices = response.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0]
        if isinstance(first, dict):
            c_msg = first.get("message")
            if isinstance(c_msg, dict) and isinstance(c_msg.get("content"), str):
                return str(c_msg["content"])
    return None


def _is_subsequence(needle: Sequence[str], haystack: Sequence[str]) -> bool:
    it = iter(haystack)
    return all(tok in it for tok in needle)


def _empty_non_ok_quote_diag(
    parse_state: str,
    *,
    json_ok: bool,
    verdict_raw_any: str | None,
) -> dict[str, Any]:
    return {
        "parse_state": parse_state,
        "json_ok": json_ok,
        "verdict_raw_any": verdict_raw_any,
        "q_words_raw": None,
        "q_tokens": None,
        "exact_cited": None,
        "exact_other": None,
        "tok_cov": None,
        "lcs_run": None,
        "lcs_frac": None,
        "blocks": None,
        "matched_frac": None,
        "in_order": None,
        "partial_ratio": None,
        "claim_cov": None,
        "ellipsis_marker": None,
        "quote_is_claim": None,
        "quote_class": None,
    }


def compute_quote_diag(payload: Any, response: Any) -> dict[str, Any]:
    """Hitung diagnostik kutipan numerik bebas teks untuk satu panggilan penilai ``ok``.

    Fungsi ini hanya mengembalikan angka, boolean, ``None``, dan enum tetap (tidak pernah
    menyimpan teks klaim, potongan bukti, kutipan, maupun alasan model). Seluruh impor
    ``difflib``, ``rapidfuzz``, dan ``naskah_lint.analyzers.claim_judge`` dilakukan malas
    di dalam fungsi agar impor modul skrip tetap ringan dan bebas ``naskah_lint.llm``.
    """
    try:
        raw_content = _extract_response_content(response) or ""
        verdict_match = _VERDICT_RAW_RE.search(raw_content)
        verdict_raw_any: str | None = (
            verdict_match.group(1)
            if (verdict_match is not None and verdict_match.group(1) in VERDICTS)
            else None
        )

        try:
            data = json.loads(raw_content)
        except (json.JSONDecodeError, TypeError, ValueError):
            return _empty_non_ok_quote_diag(
                "not_json", json_ok=False, verdict_raw_any=verdict_raw_any
            )

        if not isinstance(data, dict):
            return _empty_non_ok_quote_diag(
                "not_json", json_ok=False, verdict_raw_any=verdict_raw_any
            )

        evidence_id = data.get("evidence_id")
        quote_raw = data.get("evidence_quote")
        if not isinstance(evidence_id, str) or not isinstance(quote_raw, str):
            return _empty_non_ok_quote_diag(
                "missing_fields", json_ok=True, verdict_raw_any=verdict_raw_any
            )

        if evidence_id == "none":
            return _empty_non_ok_quote_diag(
                "evidence_none", json_ok=True, verdict_raw_any=verdict_raw_any
            )

        claim_text, excerpts = parse_judge_prompt(_extract_user_message(payload))
        if evidence_id not in excerpts:
            return _empty_non_ok_quote_diag(
                "evidence_id_unknown", json_ok=True, verdict_raw_any=verdict_raw_any
            )

        import difflib

        from rapidfuzz import fuzz

        from naskah_lint.analyzers.claim_judge import MIN_QUOTE_TOKENS
        from naskah_lint.textutils import search_tokens

        q_words_raw = len(quote_raw.split())
        q_toks = search_tokens(quote_raw)
        q_tokens = len(q_toks)
        ellipsis_marker = ("..." in quote_raw) or ("\u2026" in quote_raw)

        if q_tokens == 0:
            return {
                "parse_state": "ok",
                "json_ok": True,
                "verdict_raw_any": verdict_raw_any,
                "q_words_raw": q_words_raw,
                "q_tokens": 0,
                "exact_cited": False,
                "exact_other": 0,
                "tok_cov": 0.0,
                "lcs_run": 0,
                "lcs_frac": 0.0,
                "blocks": 0,
                "matched_frac": 0.0,
                "in_order": False,
                "partial_ratio": 0.0,
                "claim_cov": 0.0,
                "ellipsis_marker": ellipsis_marker,
                "quote_is_claim": False,
                "quote_class": "too_short",
            }

        q_norm = " ".join(q_toks)
        c_toks = search_tokens(claim_text)
        c_norm = " ".join(c_toks)
        cited_toks = search_tokens(excerpts[evidence_id])
        cited_norm = " ".join(cited_toks)

        exact_cited = f" {q_norm} " in f" {cited_norm} "
        exact_other = sum(
            1
            for oid, otext in excerpts.items()
            if oid != evidence_id and f" {q_norm} " in f" {normalize_search_text(otext)} "
        )

        cited_set = set(cited_toks)
        tok_cov_raw = sum(1 for tok in q_toks if tok in cited_set) / q_tokens

        matcher = difflib.SequenceMatcher(a=q_toks, b=cited_toks, autojunk=False)
        real_blocks = [b for b in matcher.get_matching_blocks() if b.size > 0]
        lcs_run = max((b.size for b in real_blocks), default=0)
        lcs_frac_raw = lcs_run / q_tokens
        blocks = sum(1 for b in real_blocks if b.size >= 2)
        matched_frac_raw = sum(b.size for b in real_blocks) / q_tokens
        in_order = _is_subsequence(q_toks, cited_toks)
        partial_ratio_raw = float(fuzz.partial_ratio(q_norm, cited_norm)) if cited_norm else 0.0

        claim_set = set(c_toks)
        claim_cov_raw = sum(1 for tok in q_toks if tok in claim_set) / q_tokens
        quote_is_claim = bool(c_norm) and (q_norm in c_norm or c_norm in q_norm)

        if q_tokens < MIN_QUOTE_TOKENS:
            quote_class = "too_short"
        elif exact_cited:
            quote_class = "exact"
        elif exact_other >= 1:
            quote_class = "misattributed"
        elif claim_cov_raw >= QUOTE_DIAG_THRESHOLDS["claim_echo_cov"]:
            quote_class = "claim_echo"
        elif (
            partial_ratio_raw >= QUOTE_DIAG_THRESHOLDS["near_partial_ratio"]
            or lcs_frac_raw >= QUOTE_DIAG_THRESHOLDS["near_lcs_frac"]
        ):
            quote_class = "near_verbatim"
        elif (
            blocks >= QUOTE_DIAG_THRESHOLDS["spliced_blocks"]
            and matched_frac_raw >= QUOTE_DIAG_THRESHOLDS["spliced_matched_frac"]
        ):
            quote_class = "spliced"
        elif (
            tok_cov_raw >= QUOTE_DIAG_THRESHOLDS["paraphrase_tok_cov"]
            and lcs_frac_raw < QUOTE_DIAG_THRESHOLDS["paraphrase_lcs_frac"]
        ):
            quote_class = "paraphrase"
        elif tok_cov_raw < QUOTE_DIAG_THRESHOLDS["fabricated_tok_cov"]:
            quote_class = "fabricated"
        else:
            quote_class = "other"

        return {
            "parse_state": "ok",
            "json_ok": True,
            "verdict_raw_any": verdict_raw_any,
            "q_words_raw": q_words_raw,
            "q_tokens": q_tokens,
            "exact_cited": exact_cited,
            "exact_other": exact_other,
            "tok_cov": round(tok_cov_raw, 4),
            "lcs_run": lcs_run,
            "lcs_frac": round(lcs_frac_raw, 4),
            "blocks": blocks,
            "matched_frac": round(matched_frac_raw, 4),
            "in_order": in_order,
            "partial_ratio": round(partial_ratio_raw, 2),
            "claim_cov": round(claim_cov_raw, 4),
            "ellipsis_marker": ellipsis_marker,
            "quote_is_claim": quote_is_claim,
            "quote_class": quote_class,
        }
    except Exception:
        return {"parse_state": "diag_error"}


def compute_quote_diag_summary(calls: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Ringkas ``quote_diag`` per ``role|mode|set`` untuk panggilan penilai ``ok``."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for call in calls:
        if call.get("role") not in {"judge", "judge_gold"}:
            continue
        if call.get("outcome") != "ok":
            continue
        qd = call.get("quote_diag")
        if not isinstance(qd, dict):
            continue
        key = f"{call['role']}|{call['mode']}|{call['set']}"
        grouped.setdefault(key, []).append(qd)

    summary: dict[str, dict[str, Any]] = {}
    for key in sorted(grouped):
        rows = grouped[key]
        parse_counts = {state: 0 for state in QUOTE_DIAG_PARSE_STATES}
        class_counts = {cls_name: 0 for cls_name in QUOTE_DIAG_CLASSES}
        verdict_counts = {v: 0 for v in VERDICTS}
        verdict_counts["none"] = 0
        q_tokens_vals: list[int] = []
        n_quote_is_claim = 0

        for qd in rows:
            pstate = qd.get("parse_state")
            if pstate in parse_counts:
                parse_counts[pstate] += 1
            if pstate == "ok":
                qcls = qd.get("quote_class")
                if qcls in class_counts:
                    class_counts[qcls] += 1
                qtok = qd.get("q_tokens")
                if isinstance(qtok, int) and not isinstance(qtok, bool):
                    q_tokens_vals.append(qtok)
                if qd.get("quote_is_claim") is True:
                    n_quote_is_claim += 1
            vraw = qd.get("verdict_raw_any")
            if isinstance(vraw, str) and vraw in VERDICTS:
                verdict_counts[vraw] += 1
            else:
                verdict_counts["none"] += 1

        n_cited = parse_counts["ok"]
        exact_share: float | None = (
            round(class_counts["exact"] / n_cited, 4) if n_cited > 0 else None
        )
        q_tokens_median: float | None = (
            round(float(statistics.median(q_tokens_vals)), 4) if q_tokens_vals else None
        )
        summary[key] = {
            "n_calls_ok": len(rows),
            "parse_state": parse_counts,
            "classes": class_counts,
            "n_cited": n_cited,
            "exact_share": exact_share,
            "q_tokens_median": q_tokens_median,
            "n_quote_is_claim": n_quote_is_claim,
            "verdict_raw_any": verdict_counts,
        }
    return summary


class CallRecorder:
    """Perekam angka/kode per panggilan LLM (tanpa menyimpan teks pesan, pikiran, atau respons).

    ``length_cut``, ``ctx_pressure``, dan ``model_loads`` adalah HEURISTIK: semantik
    ``prompt_eval_count`` pada Ollama nyata belum diverifikasi, dan ``prompt_eval_cached_count``
    disimpan mentah serta TIDAK ditambahkan ke ``prompt_eval_count``.
    """

    def __init__(self, *, ram_guard: RamGuard | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.unloads: list[dict[str, Any]] = []
        self.ram_guard: RamGuard | None = ram_guard
        self._seq = 0
        self._context: tuple[str, str, str, str] = ("", "", "", "")
        self._gateways: dict[str, Any] = {}
        self._cur_timeouts: dict[str, int] = {}
        self._max_timeouts: dict[str, int] = {}
        self._stopped_category: dict[str, str] = {}
        self._ok_calls_by_role: dict[str, int] = {}
        self.think_leak_after_probe_roles: set[str] = set()

    def set_context(self, *, mode: str, set_name: str, item_id: str, phase: str = "") -> None:
        """Atur konteks ``(mode, set, id, phase)`` untuk panggilan gateway berikutnya."""
        self._context = (mode, set_name, item_id, phase)

    def register_gateway(self, role: str, gateway: Any) -> None:
        """Daftarkan gateway milik suatu peran untuk pelaporan status breaker."""
        self._gateways[role] = gateway

    def ok_call_count(self, role: str) -> int:
        """Jumlah panggilan berstatus ``ok`` yang sudah dicatat untuk ``role``."""
        return self._ok_calls_by_role.get(role, 0)

    def mark_think_leak_after_probe(self, role: str) -> None:
        """Tandai kebocoran thinking sesudah jendela pengaman awal untuk ``role``."""
        self.think_leak_after_probe_roles.add(role)

    def record_unload(
        self,
        *,
        role: str,
        model: str,
        outcome: str,
        duration_s: float,
    ) -> None:
        """Catat hasil satu permintaan unload model tanpa teks galat."""
        self.unloads.append(
            {
                "role": role,
                "model": model,
                "outcome": outcome,
                "duration_s": round(duration_s, 4),
            }
        )

    def record_call(
        self,
        role: str,
        payload: Any,
        outcome: str,
        duration_s: float,
        response: Any,
        *,
        caused_stop: bool,
        think_injected: bool = False,
    ) -> dict[str, Any]:
        """Catat satu panggilan gateway sebagai dict numerik/kode tanpa teks."""
        self._seq += 1
        mode, set_name, item_id, phase = self._context

        if outcome == "timeout":
            cur = self._cur_timeouts.get(role, 0) + 1
            self._cur_timeouts[role] = cur
            if cur > self._max_timeouts.get(role, 0):
                self._max_timeouts[role] = cur
        elif outcome == "ok":
            self._cur_timeouts[role] = 0
            self._ok_calls_by_role[role] = self._ok_calls_by_role.get(role, 0) + 1

        if caused_stop and role not in self._stopped_category:
            self._stopped_category[role] = "timeouts" if outcome == "timeout" else "unavailable"

        prompt_eval_count: int | None = None
        prompt_eval_cached_count: int | None = None
        eval_count: int | None = None
        done_reason: str | None = None
        length_cut: bool | None = None
        has_thinking: bool | None = None
        load_duration_s: float | None = None
        if outcome == "ok" and isinstance(response, dict):
            prompt_eval_count = _nonneg_int(response.get("prompt_eval_count"))
            prompt_eval_cached_count = _nonneg_int(response.get("prompt_eval_cached_count"))
            eval_count = _nonneg_int(response.get("eval_count"))
            raw_done = response.get("done_reason")
            if isinstance(raw_done, str) and raw_done in VALID_DONE_REASONS:
                done_reason = raw_done
                length_cut = done_reason == "length"
            msg = response.get("message")
            if isinstance(msg, dict):
                raw_think = msg.get("thinking")
                has_thinking = isinstance(raw_think, str) and bool(raw_think.strip())
            raw_load = _nonneg_int(response.get("load_duration"))
            if raw_load is not None:
                load_duration_s = round(raw_load / 1_000_000_000, 4)

        num_ctx = _extract_option_int(payload, "num_ctx")
        num_predict = _extract_option_int(payload, "num_predict")
        if prompt_eval_count is not None and num_predict is not None and num_ctx is not None:
            ctx_pressure: bool | None = (prompt_eval_count + num_predict) >= num_ctx
        else:
            ctx_pressure = None

        quote_diag: dict[str, Any] | None = None
        if role in {"judge", "judge_gold"} and outcome == "ok":
            quote_diag = compute_quote_diag(payload, response)

        record: dict[str, Any] = {
            "seq": self._seq,
            "role": role,
            "mode": mode,
            "set": set_name,
            "id": item_id,
            "phase": phase,
            "outcome": outcome,
            "duration_s": round(duration_s, 4),
            "prompt_chars": _count_prompt_chars(payload),
            "num_ctx": num_ctx,
            "num_predict": num_predict,
            "prompt_eval_count": prompt_eval_count,
            "prompt_eval_cached_count": prompt_eval_cached_count,
            "eval_count": eval_count,
            "done_reason": done_reason,
            "length_cut": length_cut,
            "ctx_pressure": ctx_pressure,
            "think_injected": bool(think_injected),
            "has_thinking": has_thinking,
            "load_duration_s": load_duration_s,
            "quote_diag": quote_diag,
        }
        self.calls.append(record)
        return record

    def summarize(self) -> dict[str, dict[str, Any]]:
        """Ringkasan metrik per ``role|mode|set`` (median/p90/max hanya dari panggilan ``ok``)."""
        grouped: dict[str, list[dict[str, Any]]] = {}
        for call in self.calls:
            key = f"{call['role']}|{call['mode']}|{call['set']}"
            grouped.setdefault(key, []).append(call)
        summary: dict[str, dict[str, Any]] = {}
        for key in sorted(grouped):
            rows = grouped[key]
            ok_rows = [r for r in rows if r["outcome"] == "ok"]
            ok_durs = sorted(float(r["duration_s"]) for r in ok_rows)
            n_ok = len(ok_durs)
            if n_ok > 0:
                median_s: float | None = round(statistics.median(ok_durs), 4)
                p90_idx = math.ceil(0.9 * n_ok) - 1
                p90_s: float | None = round(ok_durs[p90_idx], 4)
                max_s: float | None = round(ok_durs[-1], 4)
            else:
                median_s = None
                p90_s = None
                max_s = None
            summary[key] = {
                "n_calls": len(rows),
                "n_ok": n_ok,
                "n_timeout": sum(1 for r in rows if r["outcome"] == "timeout"),
                "n_error": sum(1 for r in rows if r["outcome"] == "error"),
                "n_unavailable": sum(1 for r in rows if r["outcome"] == "unavailable"),
                "median_s": median_s,
                "p90_s": p90_s,
                "max_s": max_s,
                "n_length_cut": sum(1 for r in rows if r["length_cut"] is True),
                "n_ctx_pressure": sum(1 for r in rows if r["ctx_pressure"] is True),
                "n_usage_missing": sum(1 for r in ok_rows if r["prompt_eval_count"] is None),
                "n_has_thinking": sum(1 for r in rows if r.get("has_thinking") is True),
                "n_think_injected": sum(1 for r in rows if r.get("think_injected") is True),
            }
        return summary

    def load_summary(self) -> dict[str, dict[str, Any]]:
        """Ringkasan durasi load model per ``role|phase``."""
        return compute_load_summary(self.calls)

    def quote_diag_summary(self) -> dict[str, dict[str, Any]]:
        """Ringkasan diagnostik kutipan per ``role|mode|set``."""
        return compute_quote_diag_summary(self.calls)

    def gateway_summary(self) -> dict[str, dict[str, Any]]:
        """Ringkasan status breaker per peran tanpa menyalin teks ``stopped_reason``."""
        out: dict[str, dict[str, Any]] = {}
        for role, gw in self._gateways.items():
            stopped = gw.stopped_reason is not None
            stopped_cat = None if not stopped else self._stopped_category.get(role, "unavailable")
            out[role] = {
                "requests": int(gw.requests),
                "errors": int(gw.errors),
                "max_failures": int(gw.max_failures),
                "stopped": stopped,
                "stopped_category": stopped_cat,
                "max_consecutive_timeouts": self._max_timeouts.get(role, 0),
            }
        return out


@functools.lru_cache(maxsize=1)
def _make_recording_gateway_class() -> type[Any]:
    """Buat subclass ``LlmGateway`` perekam secara malas agar impor modul bebas ``llm``."""
    import httpx

    from naskah_lint.llm.client import LlmError, LlmUnavailable
    from naskah_lint.llm.gateway import LlmGateway

    class RecordingGateway(LlmGateway):
        """Subclass ``LlmGateway`` yang merekam metrik numerik tiap ``post_json``."""

        def __init__(
            self,
            endpoint: str,
            *,
            role: str,
            recorder: CallRecorder,
            judge_think: str = "default",
            **kwargs: Any,
        ) -> None:
            super().__init__(endpoint, **kwargs)
            self._role = role
            self._recorder = recorder
            self._judge_think = judge_think
            recorder.register_gateway(role, self)

        def post_json(
            self,
            path: str,
            payload: dict[str, Any],
            *,
            timeout: float | None = None,
        ) -> Any:
            ram_guard = self._recorder.ram_guard
            if ram_guard is not None and self._role in {"judge", "judge_gold", "translator"}:
                ram_guard.check(self._role)

            send_payload = payload
            think_injected = False
            if (
                self._judge_think == "off"
                and self._role in {"judge", "judge_gold"}
                and path == "/api/chat"
                and isinstance(payload, dict)
                and "think" not in payload
            ):
                send_payload = dict(payload)
                send_payload["think"] = False
                think_injected = True

            was_stopped = self.stopped_reason is not None
            started = time.perf_counter()
            try:
                result = super().post_json(path, send_payload, timeout=timeout)
            except LlmUnavailable:
                caused_stop = (not was_stopped) and (self.stopped_reason is not None)
                self._recorder.record_call(
                    self._role,
                    payload,
                    "unavailable",
                    time.perf_counter() - started,
                    None,
                    caused_stop=caused_stop,
                    think_injected=think_injected,
                )
                raise
            except LlmError as exc:
                outcome = (
                    "timeout" if isinstance(exc.__cause__, httpx.TimeoutException) else "error"
                )
                caused_stop = (not was_stopped) and (self.stopped_reason is not None)
                self._recorder.record_call(
                    self._role,
                    payload,
                    outcome,
                    time.perf_counter() - started,
                    None,
                    caused_stop=caused_stop,
                    think_injected=think_injected,
                )
                raise
            record = self._recorder.record_call(
                self._role,
                payload,
                "ok",
                time.perf_counter() - started,
                result,
                caused_stop=False,
                think_injected=think_injected,
            )
            if (
                self._judge_think == "off"
                and self._role in {"judge", "judge_gold"}
                and record["has_thinking"] is True
            ):
                if self._recorder.ok_call_count(self._role) <= THINK_PROBE_MAX_CALLS:
                    raise ThinkNotHonored("judge_think_not_honored")
                self._recorder.mark_think_leak_after_probe(self._role)
            return result

        def unload_model(self, model: str, *, timeout: float = UNLOAD_TIMEOUT_S) -> str:
            """Minta Ollama membongkar model lewat ``/api/generate`` tanpa masuk ``llm_calls``."""
            started = time.perf_counter()
            try:
                LlmGateway.post_json(
                    self,
                    "/api/generate",
                    {"model": model, "keep_alive": 0},
                    timeout=timeout,
                )
                outcome = "ok"
            except LlmUnavailable:
                outcome = "unavailable"
            except LlmError as exc:
                outcome = (
                    "timeout" if isinstance(exc.__cause__, httpx.TimeoutException) else "error"
                )
            duration_s = time.perf_counter() - started
            self._recorder.record_unload(
                role=self._role,
                model=model,
                outcome=outcome,
                duration_s=duration_s,
            )
            return outcome

    return RecordingGateway


# ---- klien & validasi -------------------------------------------------------------------------
def _default_client_factory(
    *,
    role: str,
    model: str,
    endpoint: str | None,
    seed: int,
    timeout: float = DEFAULT_LLM_TIMEOUT_S,
    recorder: CallRecorder | None = None,
    judge_think: str = "default",
    transport: Any | None = None,
) -> Any:
    """Bangun ``OllamaClient`` lokal (loopback saja, suhu 0 adalah konstanta klien)."""
    from naskah_lint.llm.gateway import LlmGateway
    from naskah_lint.llm.ollama import DEFAULT_ENDPOINT, OllamaClient

    if recorder is not None:
        gateway_cls = _make_recording_gateway_class()
        gateway: Any = gateway_cls(
            endpoint or DEFAULT_ENDPOINT,
            allow_remote=False,
            timeout=timeout,
            role=role,
            recorder=recorder,
            judge_think=judge_think,
            transport=transport,
        )
    else:
        gateway = LlmGateway(
            endpoint or DEFAULT_ENDPOINT,
            allow_remote=False,
            timeout=timeout,
            transport=transport,
        )
    return OllamaClient(gateway, model, seed=seed)


def _validate_client(client: Any, role: str, expected_seed: int) -> tuple[str, list[str]]:
    """Periksa ``health()``, digest ``@`` pada ``model_id``, dan ``client.seed``."""
    from naskah_lint.llm.client import LlmError

    reasons: list[str] = []
    try:
        health = client.health()
    except LlmError:
        reasons.append(f"{role}_health_error")
        return str(getattr(client, "model_id", "")), reasons
    if not health.usable:
        reasons.append(f"{role}_health_unusable")
    model_id = str(getattr(client, "model_id", ""))
    if "@" not in model_id or not model_id.split("@", 1)[1]:
        reasons.append(f"{role}_model_no_digest")
    if not hasattr(client, "seed"):
        reasons.append(f"{role}_seed_missing")
    else:
        seed_val = client.seed
        if isinstance(seed_val, bool) or seed_val != expected_seed:
            reasons.append(f"{role}_seed_mismatch")
    return model_id, reasons


def _record_item(
    *,
    item_id: str,
    set_name: str,
    mode: str,
    label: str,
    verdict: str,
    issue_type: str,
    degraded_reason: str | None,
    n_chunks: int,
    truncated_chunks: int,
    votes: Sequence[Any],
    duration_s: float,
    language_category: str | None = None,
    split: str | None = None,
    perturbation_type: str | None = None,
    excluded_from_diagnostic: bool = False,
    duration_phase1_s: float | None = None,
    duration_phase2_s: float | None = None,
) -> dict[str, Any]:
    """Susun rekaman JSON satu pasangan tanpa teks klaim, kutipan, maupun alasan model."""
    vote_dicts = [
        {
            "order": v.order,
            "verdict": v.verdict,
            "raw_verdict": v.raw_verdict,
            "evidence_index": v.evidence_index,
            "degraded_reason": v.degraded_reason,
            "from_cache": bool(v.from_cache),
        }
        for v in votes
    ]
    entry: dict[str, Any] = {
        "id": item_id,
        "set": set_name,
        "mode": mode,
        "label": label,
        "verdict": verdict,
        "issue_type": issue_type,
        "degraded_reason": degraded_reason,
        "n_chunks": n_chunks,
        "non_independent": n_chunks == 1 and len(vote_dicts) == 2,
        "truncated_chunks": truncated_chunks,
        "votes": vote_dicts,
        "duration_s": round(duration_s, 4),
        "correct": verdict == label,
    }
    if duration_phase1_s is not None:
        entry["duration_phase1_s"] = round(duration_phase1_s, 4)
    if duration_phase2_s is not None:
        entry["duration_phase2_s"] = round(duration_phase2_s, 4)
    if language_category is not None:
        entry["language_category"] = language_category
    if split is not None:
        entry["split"] = split
    if perturbation_type is not None:
        entry["perturbation_type"] = perturbation_type
    if excluded_from_diagnostic:
        entry["excluded_from_diagnostic"] = True
    return entry


def _judge_one(
    judge: Any,
    claim_text: str,
    evidence: Sequence[Any],
    source_sha256: str,
    error_sink: list[str],
    *,
    error_code: str = "judge_llm_error",
) -> tuple[str, str, str | None, tuple[Any, ...], int, int, bool]:
    """Panggil ``ClaimJudge.judge`` dan tangkap ``LlmError`` tanpa teks.

    Nilai ketujuh bernilai ``True`` bila galat berupa ``LlmUnavailable`` (breaker terbuka atau
    server tidak terjangkau).
    """
    from naskah_lint.llm.client import LlmError, LlmUnavailable

    fed = list(evidence)[: judge.max_chunks]
    n_chunks = len(fed)
    truncated_chunks = sum(1 for c in fed if len(normalize_ws(c.text)) > judge.chunk_char_limit)
    try:
        pv = judge.judge(claim_text, evidence, source_sha256=source_sha256)
    except LlmUnavailable:
        if error_code not in error_sink:
            error_sink.append(error_code)
        return "insufficient_evidence", "none", "llm_error", (), n_chunks, truncated_chunks, True
    except LlmError:
        if error_code not in error_sink:
            error_sink.append(error_code)
        return "insufficient_evidence", "none", "llm_error", (), n_chunks, truncated_chunks, False
    return (
        pv.verdict,
        pv.issue_type,
        pv.degraded_reason,
        pv.votes,
        n_chunks,
        truncated_chunks,
        False,
    )


# ---- keluaran terminal (tanpa teks pengguna) --------------------------------------------------
def _build_sets_summary(
    *,
    selected_sets: frozenset[str],
    proxy_labels: dict[str, VerdictLabel],
    synth_all: Sequence[SynthEntry],
    synth_selected: Sequence[SynthEntry],
    synth_subset: str,
    pair_meta: dict[str, Any],
    real_meta: dict[str, Any],
) -> dict[str, Any]:
    """Susun ``payload['sets']`` dengan bendera ``in_sets`` untuk tiap himpunan."""
    proxy_in = "proxy" in selected_sets
    synth_in = "synth" in selected_sets
    pair_in = "pair" in selected_sets
    real_in = "real" in selected_sets

    pair_out = dict(pair_meta)
    pair_out["in_sets"] = pair_in
    if not pair_in:
        pair_out["n"] = 0
        pair_out["counts_by_label"] = {}

    real_out = dict(real_meta)
    real_out["in_sets"] = real_in
    if not real_in:
        real_out["n"] = 0
        real_out["counts_by_label"] = {}

    return {
        "V-proxy": {
            "in_sets": proxy_in,
            "n": len(proxy_labels) if proxy_in else 0,
            "counts_by_label": (
                dict(sorted(Counter(proxy_labels.values()).items())) if proxy_in else {}
            ),
        },
        "V-synth": {
            "in_sets": synth_in,
            "n": len(synth_selected) if synth_in else 0,
            "total_n": len(synth_all),
            "subset": synth_subset,
            "counts_by_label": (
                dict(sorted(Counter(e.item.label for e in synth_selected).items()))
                if synth_in
                else {}
            ),
            "counts_by_type": (
                dict(sorted(Counter(e.item.perturbation_type for e in synth_selected).items()))
                if synth_in
                else {}
            ),
            "counts_by_split": dict(sorted(Counter(e.split for e in synth_all).items())),
        },
        "V-pair": pair_out,
        "V-real": real_out,
    }


def _print_check_summary(
    gold_items: Sequence[Any],
    proxy_labels: dict[str, VerdictLabel],
    synth_all: Sequence[SynthEntry],
    pair_meta: dict[str, Any],
    real_meta: dict[str, Any],
    *,
    canonical_sets: Sequence[str] = CANONICAL_SETS,
    partial_run: bool = False,
    run_label: str | None = None,
) -> None:
    print("== Pemeriksaan (--check, tanpa LLM) ==")
    if run_label is not None:
        print(f"LABEL: {run_label}")
    print(f"sets={','.join(canonical_sets)} partial_run={partial_run}")
    if partial_run:
        print(
            f"RUN PARSIAL: sets={','.join(canonical_sets)}; "
            "kriteria hanya informasional, bukan kriteria"
        )
    proxy_counts = dict(sorted(Counter(proxy_labels.values()).items()))
    print(f"V-proxy: n={len(gold_items)} labels={proxy_counts}")

    synth_types = dict(sorted(Counter(e.item.perturbation_type for e in synth_all).items()))
    synth_labels = dict(sorted(Counter(e.item.label for e in synth_all).items()))
    synth_splits = dict(sorted(Counter(e.split for e in synth_all).items()))
    print(f"V-synth: n={len(synth_all)} splits={synth_splits} types={synth_types}")
    print(f"V-synth labels={synth_labels}")

    print(
        f"V-pair: n={pair_meta['n']} requested={pair_meta['requested_n']} "
        f"capped={pair_meta['capped']} by_language={pair_meta['counts_by_language']} "
        f"shortfall={pair_meta['shortfall']}"
    )

    if real_meta["skipped"]:
        print("V-real: dilewati (kosong)")
    else:
        print(
            f"V-real: n={real_meta['n']} labels={real_meta['counts_by_label']} "
            f"status={real_meta['status']}"
        )
        if real_meta["failed_ids"]:
            print(f"V-real gagal id: {', '.join(real_meta['failed_ids'])}")


def _print_report(payload: dict[str, Any], out_path: Path | None) -> None:
    run = payload["run"]
    print("== Evaluasi Vonis ClaimJudge ==")
    if run.get("label"):
        print(f"LABEL: {run['label']}")
    if run.get("partial_run"):
        print(
            f"RUN PARSIAL: sets={','.join(run.get('sets', ()))}; "
            "kriteria hanya informasional, bukan kriteria"
        )
    print(
        f"mode={run['mode']} synth_subset={run['synth_subset']} seed={run['seed']} "
        f"temp={run['temperature']} ({run['temperature_source']}) "
        f"llm_timeout_s={run['llm_timeout_s']}"
    )
    print(
        f"schedule={run.get('schedule')} effective={run.get('schedule_effective')} "
        f"judge_think={run.get('judge_think')} think_injected={run.get('think_injected')}"
    )
    print(f"judge={run['judge_model_id']} prompt={run['judge_prompt_version']}")
    print(f"translator={run['translator_model_id']} prompt={run['translator_prompt_version']}")
    warnings = run.get("warnings", ())
    if "llm_timeout_non_default" in warnings:
        print(
            f"PERINGATAN: --llm-timeout non-bawaan ({run['llm_timeout_s']} s; "
            f"bawaan {DEFAULT_LLM_TIMEOUT_S} s)"
        )
    if "translator_unload_failed" in warnings:
        print("PERINGATAN: unload model penerjemah gagal (translator_unload_failed)")
    if "judge_think_leak_after_probe" in warnings:
        print(
            "PERINGATAN: thinking terdeteksi sesudah pengaman awal (judge_think_leak_after_probe)"
        )
    if "ram_guard_unavailable" in warnings:
        print("PERINGATAN: pengukuran RAM tidak tersedia (ram_guard_unavailable)")
    rg = run.get("ram_guard")
    if isinstance(rg, dict):
        print(
            f"ram_guard: enabled={rg.get('enabled')} available={rg.get('available')} "
            f"stop_mb={rg.get('stop_mb')} warn_mb={rg.get('warn_mb')} "
            f"checks={rg.get('n_checks')} min_seen_mb={rg.get('min_seen_mb')} "
            f"warn={rg.get('n_warn')} tripped={rg.get('tripped')}"
        )
    aborted = run.get("aborted")
    if aborted:
        ram_extra = ""
        if aborted.get("free_mb") is not None:
            ram_extra = f" free_mb={aborted['free_mb']} stop_mb={aborted.get('stop_mb')}"
        print(
            f"ABORTED: reason={aborted['reason']} phase={aborted['phase']} "
            f"n_judged={aborted['n_judged']}{ram_extra}"
        )
    unload = payload.get("unload")
    if unload and (unload.get("attempted") or run.get("schedule") == "two-stage"):
        print(
            f"unload: attempted={unload['attempted']} model={unload['model']} "
            f"outcome={unload['outcome']} duration_s={unload['duration_s']}"
        )
    phase_totals = run.get("phase_totals") or {}
    if any(v is not None for v in phase_totals.values()):
        print(
            f"phase_totals: phase1_s={phase_totals.get('phase1_s')} "
            f"unload_s={phase_totals.get('unload_s')} "
            f"phase2_s={phase_totals.get('phase2_s')} "
            f"gold_s={phase_totals.get('gold_s')}"
        )
    if payload["invalid_run"]:
        print(f"RUN TIDAK VALID: {', '.join(payload['invalid_reasons'])}")
    diag_warnings = payload.get("diagnostic_warnings", ())
    if diag_warnings:
        print(f"PERINGATAN DIAGNOSTIK: {', '.join(diag_warnings)}")
    print()

    criteria = payload["criteria"]
    print("== Kriteria (end-to-end) ==")
    for name in ("J1p", "J2", "J3s", "J3s_test", "J4", "J5", "J7", "J1r", "J3r", "J3p"):
        c = criteria[name]
        if name == "J5" and c.get("gating") is False:
            rev_label = c.get("revision_label", J5_REVISION_LABEL)
            legacy_status = c.get("legacy_status", c["status"])
            print(
                f"  J5: value={c['value']} n={c['n']} status={c['status']} "
                f"[informasional; {rev_label}; status lama: {legacy_status}]"
            )
            est = c.get("estimate_20_claims_min")
            est_text = f"{est} menit" if est is not None else "tidak tersedia"
            print(
                f"  J5 estimasi 20 klaim: {est_text} "
                "(ekstrapolasi linear dari median run ini; bukan pengukuran 20 klaim)"
            )
        else:
            print(f"  {name}: value={c['value']} n={c['n']} status={c['status']}")
    j6 = criteria["J6"]
    ps = j6["proxy_supported"]
    wbv = ps["wrong_by_verdict"]
    print(
        f"  J6 V-proxy supported (n={ps['n']}): supported={ps['supported']} "
        f"insufficient_evidence={ps['insufficient_evidence']} "
        f"temuan_keliru={ps['wrong_finding']} "
        f"(partially_supported={wbv['partially_supported']}, "
        f"unsupported={wbv['unsupported']}, contradicted={wbv['contradicted']})"
    )
    print(f"  J6 overall counts={j6['value']['counts']} shares={j6['value']['shares']}")
    pbl = j6["pair_by_language"]
    j7_lang = criteria["J7"]["by_language"]
    for cat in ("satu_bahasa", "lintas_bahasa"):
        print(
            f"  V-pair {cat}: n={pbl[cat]['n']} J7={j7_lang[cat]['value']} "
            f"counts={pbl[cat]['counts']} shares={pbl[cat]['shares']}"
        )
    info = payload.get("info", {})
    fwe = info.get("findings_without_evidence", {})
    if fwe:
        print(
            f"  INFO unsupported_tanpa_bukti={fwe.get('unsupported_without_evidence', 0)} "
            f"dengan_bukti={fwe.get('unsupported_with_evidence', 0)} "
            f"lain={fwe.get('other_findings', 0)} "
            f"ids={fwe.get('unsupported_without_evidence_ids', [])}"
        )
    vpu = info.get("v_pair_unsupported", {})
    if vpu:
        sb = vpu.get("by_language", {}).get("satu_bahasa", {})
        lb = vpu.get("by_language", {}).get("lintas_bahasa", {})
        print(
            f"  INFO V-pair unsupported={vpu.get('unsupported', 0)}/{vpu.get('n', 0)} "
            f"tanpa_bukti={vpu.get('unsupported_without_evidence', 0)} "
            f"satu_bahasa={sb.get('unsupported', 0)}/{sb.get('n', 0)} "
            f"lintas_bahasa={lb.get('unsupported', 0)}/{lb.get('n', 0)} "
            f"ids={vpu.get('unsupported_ids', [])}"
        )
    cli_gate = info.get("cli_gate")
    if isinstance(cli_gate, dict):
        reason = cli_gate.get("undetermined_reason")
        reason_suffix = f" alasan={reason}" if reason else ""
        rev_label = cli_gate.get("revision_label", J5_REVISION_LABEL)
        print(
            f"  CLI gate: passed={cli_gate.get('passed')} "
            f"komponen={cli_gate.get('components')} "
            f"[J5 dikecualikan; {rev_label}]{reason_suffix}"
        )
    print()

    if "diagnostic_gold_evidence" in payload:
        print("== Mode gold-evidence (diagnostik, tidak sebanding) ==")
        diag = payload["diagnostic_gold_evidence"]
        print(
            f"  status={diag.get('status')} n_run={diag.get('n_run', 0)} "
            f"n_excluded={diag.get('n_excluded', 0)} "
            f"not_run={len(diag.get('not_run_ids', ()))} "
            f"warnings={diag.get('warnings', [])}"
        )
        for name in ("J1p", "J2", "J3s", "J3s_test", "J4", "J5"):
            c = diag[name]
            print(f"  {name}: value={c['value']} n={c['n']} status={c['status']}")
        diag_fwe = diag.get("info", {}).get("findings_without_evidence", {})
        if diag_fwe:
            print(
                f"  INFO unsupported_tanpa_bukti="
                f"{diag_fwe.get('unsupported_without_evidence', 0)} "
                f"dengan_bukti={diag_fwe.get('unsupported_with_evidence', 0)} "
                f"lain={diag_fwe.get('other_findings', 0)} "
                f"ids={diag_fwe.get('unsupported_without_evidence_ids', [])}"
            )
        print()

    for mode_name, k1 in payload["k1"].items():
        tag = " (diagnostik, tidak sebanding)" if mode_name == "gold-evidence" else ""
        print(
            f"[{mode_name}{tag}] k=1: {k1['pairs_k1']} dari {k1['n']} pasangan "
            f"(non_independent: {k1['non_independent']}, "
            f"from_cache: {k1['non_independent_from_cache']}, "
            f"not_from_cache: {k1['non_independent_not_from_cache']})"
        )
        print(f"  n_chunks dist: {k1['distribution']}")
        trunc = payload["truncation"].get(mode_name, {})
        total_chunks = sum(v["chunks"] for v in trunc.values())
        total_trunc = sum(v["truncated"] for v in trunc.values())
        total_pairs = sum(v["pairs_with_truncation"] for v in trunc.values())
        print(f"  terpotong: {total_trunc} dari {total_chunks} potongan ({total_pairs} pasangan)")
    print()

    llm_summary = payload.get("llm_summary", {})
    gateway = payload.get("gateway", {})
    if llm_summary or gateway:
        print("== Panggilan LLM & Gateway (numerik) ==")
        for key, s in llm_summary.items():
            print(
                f"  {key}: calls={s['n_calls']} ok={s['n_ok']} timeout={s['n_timeout']} "
                f"error={s['n_error']} unavail={s['n_unavailable']} "
                f"med={s['median_s']} p90={s['p90_s']} max={s['max_s']} "
                f"len_cut={s['n_length_cut']} ctx_p={s['n_ctx_pressure']} "
                f"usage_miss={s['n_usage_missing']} "
                f"think_inj={s.get('n_think_injected', 0)} "
                f"has_think={s.get('n_has_thinking', 0)}"
            )
        for role, g in gateway.items():
            print(
                f"  gw[{role}]: req={g['requests']} err={g['errors']} "
                f"max_f={g['max_failures']} stopped={g['stopped']} "
                f"cat={g['stopped_category']} max_ct={g['max_consecutive_timeouts']}"
            )
        print()

    load_summary = payload.get("load_summary", {})
    if load_summary:
        print("== Ringkasan Load Model ==")
        for key, ls in load_summary.items():
            if ls["load_total_s"] is None:
                print(
                    f"  {key}: ok={ls['n_calls_ok']} miss={ls['n_load_missing']} load=tidak terukur"
                )
            else:
                print(
                    f"  {key}: ok={ls['n_calls_ok']} miss={ls['n_load_missing']} "
                    f"total={ls['load_total_s']}s loads={ls['model_loads']} "
                    f"max={ls['max_load_s']}s"
                )
        print()

    qd_summary = payload.get("quote_diag_summary", {})
    if qd_summary:
        print("== Ringkasan Diagnostik Kutipan (tanpa teks) ==")
        for key, qs in qd_summary.items():
            print(
                f"  {key}: ok={qs['n_calls_ok']} cited={qs['n_cited']} "
                f"exact_share={qs['exact_share']} q_tok_med={qs['q_tokens_median']} "
                f"quote_is_claim={qs['n_quote_is_claim']} classes={qs['classes']}"
            )
        print()

    strata = payload["strata"]
    print("== Strata k=1 vs k>=2 (informasional) ==")
    for key in ("k1", "k_ge2"):
        s = strata[key]
        print(
            f"  {key}: n={s['n']} J1p={s['J1p']['value']}/{s['J1p']['n']} "
            f"J3s={s['J3s']['value']}/{s['J3s']['n']} "
            f"J7={s['J7']['value']}/{s['J7']['n']} "
            f"J4={s['J4']['value']} J5={s['J5']['value']}"
        )
    if out_path is not None:
        print(f"\nJSON: {out_path}")


# ---- CLI --------------------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    """Parser argumen CLI ``eval_verdict``."""
    parser = argparse.ArgumentParser(
        prog="eval_verdict",
        description="Evaluasi vonis ClaimJudge terhadap proxy, sintetis, pasangan, dan nyata.",
    )
    parser.add_argument("--gold", type=Path, required=True, help="berkas gold YAML")
    parser.add_argument("--config", type=Path, required=True, help="berkas konfigurasi YAML")
    parser.add_argument("--base-dir", type=Path, default=None, help="dasar path relatif")
    parser.add_argument("--eval-dir", type=Path, default=DEFAULT_EVAL_DIR)
    parser.add_argument("--index-db", type=Path, default=None)
    parser.add_argument("--mode", choices=("end-to-end", "gold-evidence", "both"), default="both")
    parser.add_argument(
        "--synth-subset",
        choices=("all", "dev", "test", "dev-only"),
        default="all",
    )
    parser.add_argument(
        "--sets",
        default=DEFAULT_SETS_ARG,
        help="himpunan yang dijalankan (dipisah koma: proxy,synth,pair,real)",
    )
    parser.add_argument(
        "--run-label",
        default=None,
        help=f"label opsional run (maks. {MAX_RUN_LABEL_LEN} karakter ASCII cetak)",
    )
    parser.add_argument("--pairs", type=int, default=DEFAULT_PAIRS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--judge-model", default=None, help="nama model penilai (WAJIB)")
    parser.add_argument("--translator-model", default=DEFAULT_TRANSLATOR_MODEL)
    parser.add_argument("--llm-endpoint", default=None)
    parser.add_argument(
        "--llm-timeout",
        type=float,
        default=DEFAULT_LLM_TIMEOUT_S,
        help="batas waktu permintaan LLM dalam detik (0 < nilai <= 3600)",
    )
    parser.add_argument(
        "--schedule",
        choices=SCHEDULE_CHOICES,
        default="interleaved",
        help="jadwal eksekusi end-to-end (interleaved atau two-stage)",
    )
    parser.add_argument(
        "--judge-think",
        choices=JUDGE_THINK_CHOICES,
        default="default",
        help="kontrol field think tingkat atas pada /api/chat penilai",
    )
    parser.add_argument(
        "--min-free-ram-mb",
        type=int,
        default=DEFAULT_MIN_FREE_RAM_MB,
        help="batas RAM fisik bebas minimum (MiB) sebelum henti rapi (0 = guard henti mati)",
    )
    parser.add_argument(
        "--ram-warn-mb",
        type=int,
        default=DEFAULT_RAM_WARN_MB,
        help="ambang peringatan RAM fisik bebas (MiB; 0 = tanpa peringatan)",
    )
    parser.add_argument("--out", type=Path, default=None, help="berkas JSON keluaran")
    parser.add_argument("--check", action="store_true", help="validasi masukan tanpa LLM")
    return parser


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(
    argv: Sequence[str] | None = None,
    *,
    client_factory: Callable[..., Any] | None = None,
    use_cache: bool = True,
    resolver_factory: Callable[..., Any] | None = None,
    real_index_override: Any | None = None,
    hash_hook: Callable[[], None] | None = None,
    transport: Any | None = None,
    ram_probe: Callable[[], int | None] | None = None,
    ram_sleep: Callable[[float], None] | None = None,
) -> int:
    """Titik masuk CLI; kode keluar 0 (valid), 2 (input/argumen salah), 3 (run tidak valid).

    ``ram_guard`` hanya dipasang pada ``CallRecorder`` bila factory bawaan
    (``client_factory is None``) dipakai; ``client_factory`` tiruan tidak melewati gateway.
    """
    args = build_parser().parse_args(argv)
    if not args.judge_model or not str(args.judge_model).strip():
        print("galat: --judge-model wajib diisi (tidak ada default)", file=sys.stderr)
        return 2
    if args.pairs < 0:
        print("galat: --pairs harus >= 0", file=sys.stderr)
        return 2
    if (
        not math.isfinite(args.llm_timeout)
        or args.llm_timeout <= 0
        or args.llm_timeout > MAX_LLM_TIMEOUT_S
    ):
        print(
            f"galat: --llm-timeout harus finite, > 0, dan <= {int(MAX_LLM_TIMEOUT_S)}",
            file=sys.stderr,
        )
        return 2
    if args.min_free_ram_mb < 0 or args.min_free_ram_mb > MAX_RAM_MB:
        print(
            f"galat: --min-free-ram-mb harus antara 0 dan {MAX_RAM_MB}",
            file=sys.stderr,
        )
        return 2
    if args.ram_warn_mb < 0 or args.ram_warn_mb > MAX_RAM_MB:
        print(
            f"galat: --ram-warn-mb harus antara 0 dan {MAX_RAM_MB}",
            file=sys.stderr,
        )
        return 2
    if (
        args.min_free_ram_mb > 0
        and args.ram_warn_mb > 0
        and args.ram_warn_mb < args.min_free_ram_mb
    ):
        print(
            "galat: --ram-warn-mb harus >= --min-free-ram-mb bila keduanya > 0",
            file=sys.stderr,
        )
        return 2

    try:
        selected_sets, canonical_sets = parse_sets(args.sets)
        run_label = validate_run_label(args.run_label)
    except InputError as exc:
        print(f"galat: {exc}", file=sys.stderr)
        return 2
    partial_run = selected_sets != frozenset(CANONICAL_SETS)

    er = _load_eval_retrieval()
    base_dir: Path = args.base_dir if args.base_dir is not None else Path.cwd()
    eval_dir: Path = args.eval_dir
    index_db: Path = args.index_db if args.index_db is not None else eval_dir / "refs_eval.sqlite"
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    out_path: Path = args.out if args.out is not None else eval_dir / f"verdict_eval_{stamp}.json"

    try:
        gold = er.load_gold(args.gold, base_dir)
        gold_ids = {item.id for item in gold.items}
        cfg = load_config(args.config, gold_ids)
        synth_path = _resolve_path(cfg.synth_file, base_dir)
        synth_items = load_synth(synth_path, gold_ids)
    except (er.GoldError, InputError) as exc:
        print(f"galat: {exc}", file=sys.stderr)
        return 2

    gold_sha_before = _sha256_file(args.gold)
    config_sha_before = _sha256_file(args.config)
    synth_sha_before = _sha256_file(synth_path)

    item_shas: dict[str, str] = {}
    pdf_sha_cache: dict[Path, str] = {}
    for item in gold.items:
        pdf_path = er.resolve_pdf(item.pdf, base_dir).resolve()
        if pdf_path not in pdf_sha_cache:
            pdf_sha_cache[pdf_path] = _sha256_file(pdf_path)
        item_shas[item.id] = pdf_sha_cache[pdf_path]

    synth_all, synth_selected_raw, synth_test = split_synth_items(synth_items, args.synth_subset)
    synth_selected = synth_selected_raw if "synth" in selected_sets else []
    try:
        pair_entries, pair_meta = build_v_pair(
            gold.items,
            cfg.proxy_labels,
            item_shas,
            n_pairs=(args.pairs if "pair" in selected_sets else 0),
            seed=args.seed,
        )
        if "pair" not in selected_sets:
            pair_entries = []
        if "real" in selected_sets:
            real_entries, real_invalid, real_index, real_meta = prepare_v_real(
                cfg.real,
                base_dir,
                eval_dir,
                resolver_factory=resolver_factory,
                index_override=real_index_override,
            )
        else:
            real_entries, real_invalid, real_index, real_meta = (
                [],
                [],
                None,
                _empty_real_meta(),
            )
    except InputError as exc:
        print(f"galat: {exc}", file=sys.stderr)
        return 2

    if args.check:
        _print_check_summary(
            gold.items,
            cfg.proxy_labels,
            synth_all,
            pair_meta,
            real_meta,
            canonical_sets=canonical_sets,
            partial_run=partial_run,
            run_label=run_label,
        )
        return 3 if real_invalid else 0

    # Impor malas modul LLM/penilai/penerjemah/cache (tidak dieksekusi saat impor atau --check).
    from naskah_lint.analyzers.claim_judge import JUDGE_PROMPT_VERSION, ClaimJudge
    from naskah_lint.analyzers.claim_retrieval import LexicalRetriever
    from naskah_lint.analyzers.claim_translate import (
        PROMPT_VERSION as TRANSLATOR_PROMPT_VERSION,
    )
    from naskah_lint.analyzers.claim_translate import LlmQueryTranslator
    from naskah_lint.analyzers.claim_triage import ClaimCandidate
    from naskah_lint.llm.client import EndpointNotAllowed, LlmError
    from naskah_lint.storage.refs_index import RefsIndex
    from naskah_lint.storage.refs_indexer import RefsIndexer
    from naskah_lint.storage.semantic_cache import SemanticCache

    llm_timeout_is_default = args.llm_timeout == DEFAULT_LLM_TIMEOUT_S
    run_warnings: list[str] = [] if llm_timeout_is_default else ["llm_timeout_non_default"]

    def _on_ram_unavailable() -> None:
        if "ram_guard_unavailable" not in run_warnings:
            run_warnings.append("ram_guard_unavailable")

    ram_guard = RamGuard(
        stop_mb=args.min_free_ram_mb,
        warn_mb=args.ram_warn_mb,
        probe=ram_probe,
        sleep=ram_sleep,
        on_unavailable=_on_ram_unavailable,
    )
    calls_recorded = client_factory is None
    recorder = CallRecorder(ram_guard=ram_guard if calls_recorded else None)
    progress_path = out_path.with_name(out_path.stem + ".progress.jsonl")
    progress_path.parent.mkdir(parents=True, exist_ok=True)
    progress_handle = progress_path.open("w", encoding="utf-8")
    try:
        pair_seq = 0
        retrieve_seq = 0

        def _write_progress(record: dict[str, Any]) -> None:
            progress_handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            progress_handle.flush()

        def _free_label() -> str:
            return f"{ram_guard.last_free_mb}MB" if ram_guard.last_free_mb is not None else "na"

        def _emit_retrieve_progress(
            idx: int,
            total: int,
            spec: _PairSpec,
            pending: _PendingPair,
            duration_s: float,
        ) -> None:
            nonlocal retrieve_seq
            retrieve_seq += 1
            print(
                f"[phase1 {idx}/{total}] {spec.set_name}/{spec.item_id} "
                f"retrieve {duration_s:.1f}s free={_free_label()}",
                file=sys.stderr,
                flush=True,
            )
            _write_progress(
                {
                    "kind": "retrieve",
                    "seq": retrieve_seq,
                    "mode": "end-to-end",
                    "set": spec.set_name,
                    "id": spec.item_id,
                    "phase": "phase1",
                    "n_evidence": len(pending.evidence),
                    "duration_s": round(duration_s, 4),
                    "free_mb": ram_guard.last_free_mb,
                }
            )

        def _emit_pair_progress(
            phase: str,
            idx: int,
            total: int,
            row: dict[str, Any],
        ) -> None:
            nonlocal pair_seq
            pair_seq += 1
            deg = row.get("degraded_reason")
            deg_part = f" deg={deg}" if deg else ""
            dur = (
                row["duration_phase2_s"]
                if (phase == "phase2" and row.get("duration_phase2_s") is not None)
                else row["duration_s"]
            )
            print(
                f"[{phase} {idx}/{total}] {row['set']}/{row['id']} "
                f"{row['verdict']}{deg_part} {float(dur):.1f}s free={_free_label()}",
                file=sys.stderr,
                flush=True,
            )
            _write_progress(
                {
                    "kind": "pair",
                    "seq": pair_seq,
                    "mode": row["mode"],
                    "set": row["set"],
                    "id": row["id"],
                    "phase": phase,
                    "verdict": row["verdict"],
                    "issue_type": row["issue_type"],
                    "degraded_reason": deg,
                    "n_votes": len(row.get("votes", ())),
                    "duration_s": row["duration_s"],
                    "free_mb": ram_guard.last_free_mb,
                }
            )

        def _record_ram_abort(phase: str, n_judged: int) -> dict[str, Any]:
            if "ram_low" not in invalid_reasons:
                invalid_reasons.append("ram_low")
            trip = ram_guard.trip_info or {}
            _write_progress({"kind": "abort", "reason": "ram_low", "phase": phase})
            return {
                "reason": "ram_low",
                "phase": phase,
                "n_judged": n_judged,
                "free_mb": trip.get("free_mb"),
                "stop_mb": trip.get("stop_mb", ram_guard.stop_mb),
            }

        factory: Callable[..., Any] = (
            client_factory
            if client_factory is not None
            else functools.partial(
                _default_client_factory,
                timeout=args.llm_timeout,
                recorder=recorder,
                judge_think=args.judge_think,
                transport=transport,
            )
        )
        modes_to_run = ("end-to-end", "gold-evidence") if args.mode == "both" else (args.mode,)
        schedule_effective = (
            "two-stage"
            if (args.schedule == "two-stage" and "end-to-end" in modes_to_run)
            else "interleaved"
        )
        phase_totals: dict[str, float | None] = {
            "phase1_s": None,
            "unload_s": None,
            "phase2_s": None,
            "gold_s": None,
        }
        aborted_info: dict[str, Any] | None = None
        e2e_aborted = False
        if args.schedule == "two-stage" and "end-to-end" not in modes_to_run:
            unload_info: dict[str, Any] = {
                "attempted": False,
                "model": args.translator_model,
                "outcome": "skipped_no_phase1",
                "duration_s": None,
            }
        else:
            unload_info = {
                "attempted": False,
                "model": args.translator_model,
                "outcome": "skipped_interleaved",
                "duration_s": None,
            }
        invalid_reasons: list[str] = list(real_invalid)
        diagnostic_warnings: list[str] = []
        try:
            judge_client = factory(
                role="judge",
                model=args.judge_model,
                endpoint=args.llm_endpoint,
                seed=args.seed,
            )
            translator_client = factory(
                role="translator",
                model=args.translator_model,
                endpoint=args.llm_endpoint,
                seed=args.seed,
            )
        except (EndpointNotAllowed, ValueError) as exc:
            print(f"galat: {exc}", file=sys.stderr)
            return 2

        raw_max_failures = getattr(getattr(judge_client, "gateway", None), "max_failures", None)
        llm_max_failures: int | None = (
            raw_max_failures
            if isinstance(raw_max_failures, int) and not isinstance(raw_max_failures, bool)
            else None
        )

        judge_model_id, judge_reasons = _validate_client(judge_client, "judge", args.seed)
        translator_model_id, trans_reasons = _validate_client(
            translator_client, "translator", args.seed
        )
        invalid_reasons.extend(judge_reasons)
        invalid_reasons.extend(trans_reasons)

        gold_client: Any = None
        gold_client_usable = False
        if "gold-evidence" in modes_to_run:
            try:
                gold_client = factory(
                    role="judge_gold",
                    model=args.judge_model,
                    endpoint=args.llm_endpoint,
                    seed=args.seed,
                )
            except (EndpointNotAllowed, ValueError) as exc:
                print(f"galat: {exc}", file=sys.stderr)
                return 2
            except LlmError:
                if "judge_gold_init_error" not in diagnostic_warnings:
                    diagnostic_warnings.append("judge_gold_init_error")
                gold_client = None
            if gold_client is not None:
                _, gold_reasons = _validate_client(gold_client, "judge_gold", args.seed)
                for reason in gold_reasons:
                    if reason not in diagnostic_warnings:
                        diagnostic_warnings.append(reason)
                gold_client_usable = not any(
                    r.endswith(("_health_error", "_health_unusable")) for r in gold_reasons
                )

        if invalid_reasons and any(
            r.endswith(("_health_error", "_health_unusable")) for r in invalid_reasons
        ):
            payload = _build_empty_invalid_payload(
                stamp=stamp,
                args=args,
                judge_model_id=judge_model_id,
                translator_model_id=translator_model_id,
                judge_prompt_version=JUDGE_PROMPT_VERSION,
                translator_prompt_version=TRANSLATOR_PROMPT_VERSION,
                hashes={
                    "gold_sha256": gold_sha_before,
                    "perturbasi_sha256": synth_sha_before,
                    "config_sha256": config_sha_before,
                    "before_equals_after": True,
                },
                invalid_reasons=invalid_reasons,
                diagnostic_warnings=diagnostic_warnings,
                llm_timeout_is_default=llm_timeout_is_default,
                llm_max_failures=llm_max_failures,
                calls_recorded=calls_recorded,
                run_warnings=run_warnings,
                proxy_labels=cfg.proxy_labels,
                synth_all=synth_all,
                synth_selected=synth_selected,
                pair_meta=pair_meta,
                real_meta=real_meta,
                selected_sets=selected_sets,
                canonical_sets=canonical_sets,
                partial_run=partial_run,
                run_label=run_label,
                gateway=recorder.gateway_summary(),
                schedule_effective=schedule_effective,
                phase_totals=phase_totals,
                unload_info=unload_info,
                ram_guard_summary=ram_guard.summary(),
                progress_file=progress_path.name,
            )
            _write_json(out_path, payload)
            _print_report(payload, out_path)
            _write_progress({"kind": "end", "exit_code": 3, "invalid": True, "aborted": None})
            return 3

        # Staging dan pengindeksan PDF gold (pola scripts/eval_translator.py).
        try:
            names = er.stage_pdfs(gold, base_dir, eval_dir)
            index_db.parent.mkdir(parents=True, exist_ok=True)
            index = RefsIndex(index_db)
            RefsIndexer(index).sync(eval_dir / "stage")
        except OSError as exc:
            print(f"galat: staging/indeks gagal: {exc}", file=sys.stderr)
            return 2

        gold_by_id = {item.id: item for item in gold.items}
        doc_ids_by_item: dict[str, int] = {}
        doc_id_by_sha: dict[str, int] = {}
        doc_path_by_id: dict[int, str] = {}
        for item in gold.items:
            doc = index.get_doc_by_path(names[item.id])
            if doc is not None and doc.status == "ok":
                doc_ids_by_item[item.id] = doc.doc_id
                doc_id_by_sha[doc.sha256] = doc.doc_id
                doc_path_by_id[doc.doc_id] = doc.path
                # Pastikan item_shas konsisten dengan SHA yang diindeks.
                item_shas[item.id] = doc.sha256

        eval_dir.mkdir(parents=True, exist_ok=True)
        cache_e2e = (
            SemanticCache(_unique_path(eval_dir, f"verdict_e2e_{stamp}", ".sqlite"))
            if use_cache
            else None
        )
        cache_gold = (
            SemanticCache(_unique_path(eval_dir, f"verdict_gold_{stamp}", ".sqlite"))
            if use_cache
            else None
        )
        cache_trans = (
            SemanticCache(_unique_path(eval_dir, f"translator_cache_{stamp}", ".sqlite"))
            if use_cache
            else None
        )

        translator = LlmQueryTranslator(translator_client, cache_trans)
        retriever = LexicalRetriever(index, translator=translator)
        judge_e2e = ClaimJudge(judge_client, cache_e2e)
        judge_gold = (
            ClaimJudge(gold_client, cache_gold)
            if ("gold-evidence" in modes_to_run and gold_client_usable and gold_client is not None)
            else None
        )

        e2e_items: list[dict[str, Any]] = []
        gold_ev_items: list[dict[str, Any]] = []
        test_ids = {entry.item.id for entry in synth_test}

        def _retrieve_pair(spec: _PairSpec, *, phase: str) -> _PendingPair:
            recorder.set_context(
                mode="end-to-end",
                set_name=spec.set_name,
                item_id=spec.item_id,
                phase=phase,
            )
            candidate = ClaimCandidate(
                paragraph_index=0,
                char_start=0,
                text=spec.claim_text,
                keys=spec.keys,
                doc_ids=(spec.doc_id,),
                section="",
                score=0,
                signals=(),
                lang=spec.lang_hint,
            )
            outcome = spec.active_retriever.retrieve(candidate, [spec.doc_id], top_k=DEFAULT_TOP_K)
            evidence = [e for e in outcome.evidence if e.doc_id == spec.doc_id]
            return _PendingPair(
                item_id=spec.item_id,
                set_name=spec.set_name,
                claim_text=spec.claim_text,
                source_sha256=spec.source_sha256,
                label=spec.label,
                bucket=spec.bucket,
                evidence=evidence,
                language_category=spec.language_category,
                split=spec.split,
                perturbation_type=spec.perturbation_type,
            )

        def _judge_pair(
            pending: _PendingPair,
            *,
            phase: str,
            started: float | None = None,
        ) -> dict[str, Any]:
            if started is None:
                recorder.set_context(
                    mode="end-to-end",
                    set_name=pending.set_name,
                    item_id=pending.item_id,
                    phase=phase,
                )
                t_p2 = time.perf_counter()
                verdict, issue_type, deg, votes, n_chunks, trunc_chunks, _ = _judge_one(
                    judge_e2e,
                    pending.claim_text,
                    pending.evidence,
                    pending.source_sha256,
                    invalid_reasons,
                    error_code="judge_llm_error",
                )
                d2 = time.perf_counter() - t_p2
                d1 = pending.duration_phase1_s if pending.duration_phase1_s is not None else 0.0
                return _record_item(
                    item_id=pending.item_id,
                    set_name=pending.set_name,
                    mode="end-to-end",
                    label=pending.label,
                    verdict=verdict,
                    issue_type=issue_type,
                    degraded_reason=deg,
                    n_chunks=n_chunks,
                    truncated_chunks=trunc_chunks,
                    votes=votes,
                    duration_s=d1 + d2,
                    language_category=pending.language_category,
                    split=pending.split,
                    perturbation_type=pending.perturbation_type,
                    duration_phase1_s=d1,
                    duration_phase2_s=d2,
                )
            verdict, issue_type, deg, votes, n_chunks, trunc_chunks, _ = _judge_one(
                judge_e2e,
                pending.claim_text,
                pending.evidence,
                pending.source_sha256,
                invalid_reasons,
                error_code="judge_llm_error",
            )
            duration_s = time.perf_counter() - started
            return _record_item(
                item_id=pending.item_id,
                set_name=pending.set_name,
                mode="end-to-end",
                label=pending.label,
                verdict=verdict,
                issue_type=issue_type,
                degraded_reason=deg,
                n_chunks=n_chunks,
                truncated_chunks=trunc_chunks,
                votes=votes,
                duration_s=duration_s,
                language_category=pending.language_category,
                split=pending.split,
                perturbation_type=pending.perturbation_type,
            )

        # Untuk memastikan J3s_test selalu dihitung bahkan saat --synth-subset dev.
        # Mode dev-only tidak pernah menambah baris uji tambahan.
        synth_for_e2e = list(synth_selected)
        if "synth" in selected_sets and args.synth_subset == "dev":
            extra_test = [
                e for e in synth_test if e.item.id not in {x.item.id for x in synth_for_e2e}
            ]
            synth_for_e2e_test_extra = extra_test
        else:
            synth_for_e2e_test_extra = []

        e2e_extra_test_rows: list[dict[str, Any]] = []
        gold_extra_test_rows: list[dict[str, Any]] = []
        gold_not_run_ids: list[str] = []

        for mode_name in modes_to_run:
            if mode_name == "end-to-end":
                e2e_specs: list[_PairSpec] = []
                if "proxy" in selected_sets:
                    for item in gold.items:
                        doc_id = doc_ids_by_item.get(item.id)
                        if doc_id is None:
                            continue
                        claim_lang = item.pair.split("-")[0]
                        hint = claim_lang if claim_lang in {"id", "en"} else "auto"
                        e2e_specs.append(
                            _PairSpec(
                                item_id=item.id,
                                set_name="V-proxy",
                                claim_text=item.claim,
                                keys=tuple(item.keys),
                                lang_hint=hint,
                                doc_id=doc_id,
                                source_sha256=item_shas[item.id],
                                label=cfg.proxy_labels[item.id],
                                active_retriever=retriever,
                            )
                        )
                for entry in synth_selected:
                    base_item = gold_by_id[entry.item.base_id]
                    doc_id = doc_ids_by_item.get(base_item.id)
                    if doc_id is None:
                        continue
                    d_lang = entry.item.direction.split("-")[0]
                    hint = d_lang if d_lang in {"id", "en"} else "auto"
                    e2e_specs.append(
                        _PairSpec(
                            item_id=entry.item.id,
                            set_name="V-synth",
                            claim_text=entry.item.claim,
                            keys=tuple(base_item.keys),
                            lang_hint=hint,
                            doc_id=doc_id,
                            source_sha256=item_shas[base_item.id],
                            label=entry.item.label,
                            active_retriever=retriever,
                            split=entry.split,
                            perturbation_type=entry.item.perturbation_type,
                        )
                    )
                for entry in synth_for_e2e_test_extra:
                    base_item = gold_by_id[entry.item.base_id]
                    doc_id = doc_ids_by_item.get(base_item.id)
                    if doc_id is None:
                        continue
                    d_lang = entry.item.direction.split("-")[0]
                    hint = d_lang if d_lang in {"id", "en"} else "auto"
                    e2e_specs.append(
                        _PairSpec(
                            item_id=entry.item.id,
                            set_name="V-synth",
                            claim_text=entry.item.claim,
                            keys=tuple(base_item.keys),
                            lang_hint=hint,
                            doc_id=doc_id,
                            source_sha256=item_shas[base_item.id],
                            label=entry.item.label,
                            active_retriever=retriever,
                            bucket="extra_test",
                            split=entry.split,
                            perturbation_type=entry.item.perturbation_type,
                        )
                    )
                for p_entry in pair_entries:
                    target_doc_id = doc_id_by_sha.get(p_entry.target_sha256)
                    if target_doc_id is None:
                        continue
                    e2e_specs.append(
                        _PairSpec(
                            item_id=p_entry.id,
                            set_name="V-pair",
                            claim_text=p_entry.claim,
                            keys=p_entry.keys,
                            lang_hint=p_entry.claim_lang_hint,
                            doc_id=target_doc_id,
                            source_sha256=p_entry.target_sha256,
                            label=p_entry.label,
                            active_retriever=retriever,
                            language_category=p_entry.language_category,
                        )
                    )
                if real_entries and real_index is not None:
                    real_retriever = LexicalRetriever(real_index, translator=translator)
                    for r_entry in real_entries:
                        e2e_specs.append(
                            _PairSpec(
                                item_id=r_entry.id,
                                set_name="V-real",
                                claim_text=r_entry.claim,
                                keys=r_entry.keys,
                                lang_hint=r_entry.lang_hint,
                                doc_id=r_entry.doc_id,
                                source_sha256=r_entry.source_sha256,
                                label=r_entry.label,
                                active_retriever=real_retriever,
                            )
                        )

                if schedule_effective == "interleaved":
                    total_e2e = len(e2e_specs)
                    for idx_e2e, spec in enumerate(e2e_specs, start=1):
                        started = time.perf_counter()
                        try:
                            pending = _retrieve_pair(spec, phase="interleaved")
                            ram_guard.raise_if_tripped()
                            row = _judge_pair(pending, phase="interleaved", started=started)
                        except ThinkNotHonored:
                            e2e_aborted = True
                            if "judge_think_not_honored" not in invalid_reasons:
                                invalid_reasons.append("judge_think_not_honored")
                            aborted_info = {
                                "reason": "judge_think_not_honored",
                                "phase": "interleaved",
                                "n_judged": len(e2e_items) + len(e2e_extra_test_rows),
                            }
                            _write_progress(
                                {
                                    "kind": "abort",
                                    "reason": "judge_think_not_honored",
                                    "phase": "interleaved",
                                }
                            )
                            break
                        except RamLow:
                            e2e_aborted = True
                            aborted_info = _record_ram_abort(
                                "interleaved",
                                len(e2e_items) + len(e2e_extra_test_rows),
                            )
                            break
                        if spec.bucket == "extra_test":
                            e2e_extra_test_rows.append(row)
                        else:
                            e2e_items.append(row)
                        _emit_pair_progress("interleaved", idx_e2e, total_e2e, row)
                else:
                    pending_pairs: list[_PendingPair] = []
                    total_e2e = len(e2e_specs)
                    t_p1_total = time.perf_counter()
                    try:
                        for idx_p1, spec in enumerate(e2e_specs, start=1):
                            t_p1 = time.perf_counter()
                            pending = _retrieve_pair(spec, phase="phase1")
                            ram_guard.raise_if_tripped()
                            d1 = time.perf_counter() - t_p1
                            pending.duration_phase1_s = d1
                            pending_pairs.append(pending)
                            _emit_retrieve_progress(idx_p1, total_e2e, spec, pending, d1)
                    except RamLow:
                        e2e_aborted = True
                        aborted_info = _record_ram_abort(
                            "phase1",
                            len(e2e_items) + len(e2e_extra_test_rows),
                        )
                        unload_info = {
                            "attempted": False,
                            "model": args.translator_model,
                            "outcome": "skipped_aborted",
                            "duration_s": None,
                        }
                    finally:
                        phase_totals["phase1_s"] = round(time.perf_counter() - t_p1_total, 4)

                    if not e2e_aborted:
                        _write_progress(
                            {
                                "kind": "phase",
                                "name": "phase1_done",
                                "duration_s": phase_totals["phase1_s"],
                            }
                        )
                        if args.translator_model == args.judge_model:
                            unload_info = {
                                "attempted": False,
                                "model": args.translator_model,
                                "outcome": "skipped_same_model",
                                "duration_s": None,
                            }
                        else:
                            trans_gw = getattr(translator_client, "gateway", None)
                            unload_fn = getattr(trans_gw, "unload_model", None)
                            if not callable(unload_fn):
                                unload_info = {
                                    "attempted": False,
                                    "model": args.translator_model,
                                    "outcome": "skipped_not_supported",
                                    "duration_s": None,
                                }
                            else:
                                t_un = time.perf_counter()
                                un_outcome = unload_fn(
                                    args.translator_model, timeout=UNLOAD_TIMEOUT_S
                                )
                                un_wall = round(time.perf_counter() - t_un, 4)
                                phase_totals["unload_s"] = un_wall
                                un_dur = (
                                    recorder.unloads[-1]["duration_s"]
                                    if recorder.unloads
                                    else un_wall
                                )
                                unload_info = {
                                    "attempted": True,
                                    "model": args.translator_model,
                                    "outcome": un_outcome,
                                    "duration_s": un_dur,
                                }
                                if (
                                    un_outcome != "ok"
                                    and not str(un_outcome).startswith("skipped_")
                                    and "translator_unload_failed" not in run_warnings
                                ):
                                    run_warnings.append("translator_unload_failed")

                        total_p2 = len(pending_pairs)
                        t_p2_total = time.perf_counter()
                        try:
                            for idx_p2, pending in enumerate(pending_pairs, start=1):
                                try:
                                    row = _judge_pair(pending, phase="phase2")
                                except ThinkNotHonored:
                                    e2e_aborted = True
                                    if "judge_think_not_honored" not in invalid_reasons:
                                        invalid_reasons.append("judge_think_not_honored")
                                    aborted_info = {
                                        "reason": "judge_think_not_honored",
                                        "phase": "phase2",
                                        "n_judged": len(e2e_items) + len(e2e_extra_test_rows),
                                    }
                                    _write_progress(
                                        {
                                            "kind": "abort",
                                            "reason": "judge_think_not_honored",
                                            "phase": "phase2",
                                        }
                                    )
                                    break
                                except RamLow:
                                    e2e_aborted = True
                                    aborted_info = _record_ram_abort(
                                        "phase2",
                                        len(e2e_items) + len(e2e_extra_test_rows),
                                    )
                                    break
                                if pending.bucket == "extra_test":
                                    e2e_extra_test_rows.append(row)
                                else:
                                    e2e_items.append(row)
                                _emit_pair_progress("phase2", idx_p2, total_p2, row)
                        finally:
                            phase_totals["phase2_s"] = round(time.perf_counter() - t_p2_total, 4)
                        if not e2e_aborted:
                            _write_progress(
                                {
                                    "kind": "phase",
                                    "name": "phase2_done",
                                    "duration_s": phase_totals["phase2_s"],
                                }
                            )
            else:
                if e2e_aborted:
                    continue
                t_gold_total = time.perf_counter()
                gold_tasks: list[
                    tuple[str, str, int, Any, str, str, str, str | None, str | None, bool]
                ] = []
                if "proxy" in selected_sets:
                    for item in gold.items:
                        doc_id = doc_ids_by_item.get(item.id)
                        if doc_id is None:
                            continue
                        gold_tasks.append(
                            (
                                item.id,
                                "V-proxy",
                                doc_id,
                                item,
                                item.claim,
                                item_shas[item.id],
                                cfg.proxy_labels[item.id],
                                None,
                                None,
                                False,
                            )
                        )
                for entry in synth_selected:
                    base_item = gold_by_id[entry.item.base_id]
                    doc_id = doc_ids_by_item.get(base_item.id)
                    if doc_id is None:
                        continue
                    gold_tasks.append(
                        (
                            entry.item.id,
                            "V-synth",
                            doc_id,
                            base_item,
                            entry.item.claim,
                            item_shas[base_item.id],
                            entry.item.label,
                            entry.split,
                            entry.item.perturbation_type,
                            False,
                        )
                    )
                for entry in synth_for_e2e_test_extra:
                    base_item = gold_by_id[entry.item.base_id]
                    doc_id = doc_ids_by_item.get(base_item.id)
                    if doc_id is None:
                        continue
                    gold_tasks.append(
                        (
                            entry.item.id,
                            "V-synth",
                            doc_id,
                            base_item,
                            entry.item.claim,
                            item_shas[base_item.id],
                            entry.item.label,
                            entry.split,
                            entry.item.perturbation_type,
                            True,
                        )
                    )

                gold_aborted = False
                try:
                    if not gold_client_usable or judge_gold is None:
                        gold_not_run_ids = [t[0] for t in gold_tasks]
                        gold_aborted = True
                    else:
                        total_gold = len(gold_tasks)
                        chunks_cache: dict[int, list[Any]] = {}
                        for idx, (
                            task_id,
                            set_name,
                            doc_id,
                            ev_source,
                            claim_text,
                            source_sha256,
                            label,
                            split,
                            perturbation_type,
                            is_extra_test,
                        ) in enumerate(gold_tasks):
                            chunks = chunks_cache.setdefault(doc_id, index.chunks_for_doc(doc_id))
                            ev = build_gold_evidence(
                                chunks,
                                path=doc_path_by_id[doc_id],
                                gold_anchor=ev_source.gold_anchor,
                                gold_pages=ev_source.gold_pages,
                                max_chunks=judge_gold.max_chunks,
                            )
                            recorder.set_context(
                                mode="gold-evidence",
                                set_name=set_name,
                                item_id=task_id,
                                phase="gold",
                            )
                            started = time.perf_counter()
                            try:
                                (
                                    verdict,
                                    issue_type,
                                    deg,
                                    votes,
                                    n_chunks,
                                    trunc_chunks,
                                    unavailable,
                                ) = _judge_one(
                                    judge_gold,
                                    claim_text,
                                    ev,
                                    source_sha256,
                                    diagnostic_warnings,
                                    error_code="gold_evidence_llm_error",
                                )
                            except ThinkNotHonored:
                                gold_aborted = True
                                if "judge_think_not_honored" not in diagnostic_warnings:
                                    diagnostic_warnings.append("judge_think_not_honored")
                                gold_not_run_ids.extend(t[0] for t in gold_tasks[idx:])
                                _write_progress(
                                    {
                                        "kind": "abort",
                                        "reason": "judge_think_not_honored",
                                        "phase": "gold",
                                    }
                                )
                                break
                            except RamLow:
                                gold_aborted = True
                                aborted_info = _record_ram_abort(
                                    "gold",
                                    len(gold_ev_items) + len(gold_extra_test_rows),
                                )
                                gold_not_run_ids.extend(t[0] for t in gold_tasks[idx:])
                                break
                            if unavailable:
                                gold_aborted = True
                                gold_not_run_ids.extend(t[0] for t in gold_tasks[idx:])
                                break
                            row = _record_item(
                                item_id=task_id,
                                set_name=set_name,
                                mode="gold-evidence",
                                label=label,
                                verdict=verdict,
                                issue_type=issue_type,
                                degraded_reason=deg,
                                n_chunks=n_chunks,
                                truncated_chunks=trunc_chunks,
                                votes=votes,
                                duration_s=time.perf_counter() - started,
                                split=split,
                                perturbation_type=perturbation_type,
                                excluded_from_diagnostic=(deg == "llm_error"),
                            )
                            if is_extra_test:
                                gold_extra_test_rows.append(row)
                            else:
                                gold_ev_items.append(row)
                            _emit_pair_progress("gold", idx + 1, total_gold, row)
                finally:
                    phase_totals["gold_s"] = round(time.perf_counter() - t_gold_total, 4)
                if not gold_aborted:
                    _write_progress(
                        {
                            "kind": "phase",
                            "name": "gold_done",
                            "duration_s": phase_totals["gold_s"],
                        }
                    )

        if (
            "judge" in recorder.think_leak_after_probe_roles
            and "judge_think_leak_after_probe" not in run_warnings
        ):
            run_warnings.append("judge_think_leak_after_probe")
        if (
            "judge_gold" in recorder.think_leak_after_probe_roles
            and "judge_think_leak_after_probe" not in diagnostic_warnings
        ):
            diagnostic_warnings.append("judge_think_leak_after_probe")

        if hash_hook is not None:
            hash_hook()

        gold_sha_after = _sha256_file(args.gold)
        config_sha_after = _sha256_file(args.config)
        synth_sha_after = _sha256_file(synth_path)
        before_equals_after = (
            gold_sha_before == gold_sha_after
            and config_sha_before == config_sha_after
            and synth_sha_before == synth_sha_after
        )
        if not before_equals_after:
            invalid_reasons.append("input_hash_changed")

        gold_valid_items = [r for r in gold_ev_items if not r.get("excluded_from_diagnostic")]
        gold_valid_extra_test = [
            r for r in gold_extra_test_rows if not r.get("excluded_from_diagnostic")
        ]
        gold_n_run = len(gold_ev_items) + len(gold_extra_test_rows)
        gold_n_excluded = sum(1 for r in gold_ev_items if r.get("excluded_from_diagnostic")) + sum(
            1 for r in gold_extra_test_rows if r.get("excluded_from_diagnostic")
        )
        gold_status = ""
        if "gold-evidence" in modes_to_run and not e2e_aborted:
            if not gold_client_usable or gold_not_run_ids:
                gold_status = "aborted"
            elif gold_n_excluded > 0:
                gold_status = "partial"
            else:
                gold_status = "ok"
            if (
                args.mode == "gold-evidence"
                and gold_status == "aborted"
                and "gold_evidence_aborted" not in invalid_reasons
            ):
                invalid_reasons.append("gold_evidence_aborted")

        if calls_recorded and recorder.calls:
            grouped_calls: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
            for c in recorder.calls:
                ckey = (str(c.get("mode", "")), str(c.get("set", "")), str(c.get("id", "")))
                grouped_calls.setdefault(ckey, []).append(c)
            for row in e2e_items:
                if row.get("set") != "V-proxy":
                    continue
                rkey = (str(row.get("mode", "")), str(row.get("set", "")), str(row.get("id", "")))
                pair_load, pair_excl = compute_pair_load_durations(row, grouped_calls.get(rkey, ()))
                row["load_duration_s"] = pair_load
                row["duration_excl_load_s"] = pair_excl

        if (
            check_dev_only_test_leak(
                args.synth_subset,
                e2e_items + e2e_extra_test_rows + gold_ev_items + gold_extra_test_rows,
            )
            and "dev_only_test_leak" not in invalid_reasons
        ):
            invalid_reasons.append("dev_only_test_leak")

        e2e_synth_rows = [r for r in e2e_items if r["set"] == "V-synth"]
        e2e_synth_test_rows = [
            r for r in e2e_synth_rows if r["id"] in test_ids
        ] + e2e_extra_test_rows
        j5_result = eval_j5(e2e_items)
        j5_result.update(
            compute_j5_variants(e2e_items, recorder.calls, calls_recorded=calls_recorded)
        )
        j5_result = annotate_j5(j5_result)
        is_dev_synth = "synth" in selected_sets and args.synth_subset in {"dev", "dev-only"}
        criteria: dict[str, Any] = {
            "J1p": eval_j1p(e2e_items),
            "J2": eval_j2(judge_e2e.stats),
            "J3s": eval_j3s(e2e_synth_rows, is_dev_subset=is_dev_synth),
            "J3s_test": eval_j3s(e2e_synth_test_rows),
            "J4": eval_j4(e2e_items),
            "J5": j5_result,
            "J7": eval_j7(e2e_items),
            "J1r": eval_j1r(e2e_items),
            "J3r": eval_j3r(e2e_items),
            "J3p": eval_j3p(e2e_items),
            "J6": eval_j6(e2e_items),
        }

        k1_map: dict[str, Any] = {}
        trunc_map: dict[str, Any] = {}
        if "end-to-end" in modes_to_run:
            k1_map["end-to-end"] = compute_k1_summary(e2e_items)
            trunc_map["end-to-end"] = compute_truncation_summary(e2e_items)
        if "gold-evidence" in modes_to_run and not e2e_aborted:
            k1_map["gold-evidence"] = compute_k1_summary(gold_valid_items)
            trunc_map["gold-evidence"] = compute_truncation_summary(gold_valid_items)

        sets_summary = _build_sets_summary(
            selected_sets=selected_sets,
            proxy_labels=cfg.proxy_labels,
            synth_all=synth_all,
            synth_selected=synth_selected,
            synth_subset=args.synth_subset,
            pair_meta=pair_meta,
            real_meta=real_meta,
        )

        think_injected_any = any(
            c["role"] in {"judge", "judge_gold"} and c.get("think_injected") is True
            for c in recorder.calls
        )
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "invalid_run": bool(invalid_reasons),
            "invalid_reasons": invalid_reasons,
            "diagnostic_warnings": diagnostic_warnings,
            "run": {
                "timestamp_utc": stamp,
                "mode": args.mode,
                "schedule": args.schedule,
                "schedule_effective": schedule_effective,
                "judge_think": args.judge_think,
                "think_injected": think_injected_any,
                "phase_totals": phase_totals,
                "aborted": aborted_info,
                "seed": args.seed,
                "temperature": 0,
                "temperature_source": "konstanta_klien",
                "judge_model_id": judge_model_id,
                "translator_model_id": translator_model_id,
                "judge_prompt_version": JUDGE_PROMPT_VERSION,
                "translator_prompt_version": TRANSLATOR_PROMPT_VERSION,
                "synth_subset": args.synth_subset,
                "sets": canonical_sets,
                "partial_run": partial_run,
                "label": run_label,
                "quote_diag_version": QUOTE_DIAG_VERSION,
                "quote_diag_thresholds": dict(QUOTE_DIAG_THRESHOLDS),
                "llm_timeout_s": args.llm_timeout,
                "llm_timeout_is_default": llm_timeout_is_default,
                "llm_max_failures": llm_max_failures,
                "calls_recorded": calls_recorded,
                "ram_guard": ram_guard.summary(),
                "progress_file": progress_path.name,
                "warnings": run_warnings,
                "criteria_revision": {
                    "id": CRITERIA_REVISION_ID,
                    "J5": {"gating": False, "label": J5_REVISION_LABEL},
                },
                "hashes": {
                    "gold_sha256": gold_sha_before,
                    "perturbasi_sha256": synth_sha_before,
                    "config_sha256": config_sha_before,
                    "before_equals_after": before_equals_after,
                },
            },
            "sets": sets_summary,
            "items": e2e_items + gold_ev_items,
            "criteria": criteria,
            "info": {
                "findings_without_evidence": compute_findings_without_evidence(e2e_items),
                "v_pair_unsupported": compute_v_pair_unsupported(e2e_items),
                "cli_gate": compute_cli_gate(
                    criteria,
                    invalid_run=bool(invalid_reasons),
                    partial_run=partial_run,
                ),
            },
            "k1": k1_map,
            "truncation": trunc_map,
            "strata": compute_strata(e2e_items),
            "stats": {
                "judge_e2e": dict(judge_e2e.stats),
                "judge_gold": dict(judge_gold.stats) if judge_gold is not None else {},
                "translator": dict(translator.stats),
            },
            "unload": unload_info,
            "load_summary": recorder.load_summary(),
            "quote_diag_summary": recorder.quote_diag_summary(),
            "llm_calls": recorder.calls,
            "llm_summary": recorder.summarize(),
            "gateway": recorder.gateway_summary(),
        }

        if "gold-evidence" in modes_to_run and not e2e_aborted:
            gold_synth_rows = [r for r in gold_valid_items if r["set"] == "V-synth"]
            gold_synth_test = [
                r for r in gold_synth_rows if r["id"] in test_ids
            ] + gold_valid_extra_test
            gold_stats = dict(judge_gold.stats) if judge_gold is not None else {}
            payload["diagnostic_gold_evidence"] = {
                "note": "diagnostik, tidak sebanding",
                "status": gold_status,
                "n_run": gold_n_run,
                "n_excluded": gold_n_excluded,
                "not_run_ids": gold_not_run_ids,
                "warnings": list(diagnostic_warnings),
                "J1p": eval_j1p(gold_valid_items, diagnostic=True),
                "J2": eval_j2(gold_stats, diagnostic=True),
                "J3s": eval_j3s(gold_synth_rows, diagnostic=True),
                "J3s_test": eval_j3s(gold_synth_test, diagnostic=True),
                "J4": eval_j4(gold_valid_items, diagnostic=True),
                "J5": eval_j5(gold_valid_items, diagnostic=True),
                "J6": eval_j6(gold_valid_items),
                "info": {
                    "findings_without_evidence": compute_findings_without_evidence(
                        gold_valid_items
                    ),
                },
            }

        _write_json(out_path, payload)
        _print_report(payload, out_path)
        exit_code = 3 if invalid_reasons else 0
        _write_progress(
            {
                "kind": "end",
                "exit_code": exit_code,
                "invalid": bool(invalid_reasons),
                "aborted": aborted_info["reason"] if aborted_info else None,
            }
        )
        return exit_code
    finally:
        progress_handle.close()


def _build_empty_invalid_payload(
    *,
    stamp: str,
    args: argparse.Namespace,
    judge_model_id: str,
    translator_model_id: str,
    judge_prompt_version: str,
    translator_prompt_version: str,
    hashes: dict[str, Any],
    invalid_reasons: list[str],
    diagnostic_warnings: list[str],
    llm_timeout_is_default: bool,
    llm_max_failures: int | None,
    calls_recorded: bool,
    run_warnings: list[str],
    proxy_labels: dict[str, VerdictLabel],
    synth_all: Sequence[SynthEntry],
    pair_meta: dict[str, Any],
    real_meta: dict[str, Any],
    gateway: dict[str, dict[str, Any]],
    synth_selected: Sequence[SynthEntry] = (),
    selected_sets: frozenset[str] = frozenset(CANONICAL_SETS),
    canonical_sets: Sequence[str] = CANONICAL_SETS,
    partial_run: bool = False,
    run_label: str | None = None,
    schedule_effective: str = "interleaved",
    phase_totals: dict[str, float | None] | None = None,
    unload_info: dict[str, Any] | None = None,
    ram_guard_summary: dict[str, Any] | None = None,
    progress_file: str | None = None,
) -> dict[str, Any]:
    j5_empty = eval_j5([])
    j5_empty.update(compute_j5_variants([], [], calls_recorded=calls_recorded))
    j5_empty = annotate_j5(j5_empty)
    criteria_empty: dict[str, Any] = {
        "J1p": eval_j1p([]),
        "J2": eval_j2({}),
        "J3s": eval_j3s([]),
        "J3s_test": eval_j3s([]),
        "J4": eval_j4([]),
        "J5": j5_empty,
        "J7": eval_j7([]),
        "J1r": eval_j1r([]),
        "J3r": eval_j3r([]),
        "J3p": eval_j3p([]),
        "J6": eval_j6([]),
    }
    resolved_phase_totals = phase_totals or {
        "phase1_s": None,
        "unload_s": None,
        "phase2_s": None,
        "gold_s": None,
    }
    resolved_unload = unload_info or {
        "attempted": False,
        "model": args.translator_model,
        "outcome": "skipped_interleaved",
        "duration_s": None,
    }
    sets_summary = _build_sets_summary(
        selected_sets=selected_sets,
        proxy_labels=proxy_labels,
        synth_all=synth_all,
        synth_selected=synth_selected,
        synth_subset=args.synth_subset,
        pair_meta=pair_meta,
        real_meta=real_meta,
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "invalid_run": True,
        "invalid_reasons": invalid_reasons,
        "diagnostic_warnings": diagnostic_warnings,
        "run": {
            "timestamp_utc": stamp,
            "mode": args.mode,
            "schedule": args.schedule,
            "schedule_effective": schedule_effective,
            "judge_think": args.judge_think,
            "think_injected": False,
            "phase_totals": resolved_phase_totals,
            "aborted": None,
            "seed": args.seed,
            "temperature": 0,
            "temperature_source": "konstanta_klien",
            "judge_model_id": judge_model_id,
            "translator_model_id": translator_model_id,
            "judge_prompt_version": judge_prompt_version,
            "translator_prompt_version": translator_prompt_version,
            "synth_subset": args.synth_subset,
            "sets": list(canonical_sets),
            "partial_run": partial_run,
            "label": run_label,
            "quote_diag_version": QUOTE_DIAG_VERSION,
            "quote_diag_thresholds": dict(QUOTE_DIAG_THRESHOLDS),
            "llm_timeout_s": args.llm_timeout,
            "llm_timeout_is_default": llm_timeout_is_default,
            "llm_max_failures": llm_max_failures,
            "calls_recorded": calls_recorded,
            "ram_guard": ram_guard_summary,
            "progress_file": progress_file,
            "warnings": run_warnings,
            "criteria_revision": {
                "id": CRITERIA_REVISION_ID,
                "J5": {"gating": False, "label": J5_REVISION_LABEL},
            },
            "hashes": hashes,
        },
        "sets": sets_summary,
        "items": [],
        "criteria": criteria_empty,
        "info": {
            "findings_without_evidence": compute_findings_without_evidence([]),
            "v_pair_unsupported": compute_v_pair_unsupported([]),
            "cli_gate": compute_cli_gate(
                criteria_empty,
                invalid_run=True,
                partial_run=partial_run,
            ),
        },
        "k1": {},
        "truncation": {},
        "strata": compute_strata([]),
        "stats": {"judge_e2e": {}, "judge_gold": {}, "translator": {}},
        "unload": resolved_unload,
        "load_summary": {},
        "quote_diag_summary": {},
        "llm_calls": [],
        "llm_summary": {},
        "gateway": gateway,
    }


if __name__ == "__main__":
    raise SystemExit(main())
