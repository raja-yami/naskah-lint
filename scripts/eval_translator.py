"""Evaluasi penerjemah kueri LLM lokal (``LlmQueryTranslator``) terhadap gold buatan pengguna.

Tujuan: mengukur apakah penerjemah kueri LLM lokal meningkatkan ``recall@k`` pada butir lintas
bahasa dibanding mode tanpa terjemahan (``none``) dan terjemahan rekaman (``recorded``), pada
konfigurasi bawaan retriever (penalti back matter 0.3, anchor aktif; tanpa sweep). Skrip ini
adalah alat pengembang di luar paket, belum terhubung ke CLI/pipeline, dan ``--semantic`` tetap
belum diimplementasikan.

Protokol dua run:
- Run 1 (tanpa ``--compare``) adalah run penilaian untuk kriteria K1-K5.
- Run 2 (dengan ``--compare <run1.json>``) bersifat INFORMASIONAL: hanya melaporkan selisih per
  butir (``rank_llm``, ``outcome``, ``status_llm``) dan diberi label
  ``"INFORMASIONAL (K dinilai dari run pertama)"``.

Aturan held-out:
- Enam butir lintas bahasa bawaan tanpa penanda netral (``--heldout-ids``) berstatus HELD-OUT.
  Jangan menyetel prompt, model, atau ambang dengan melihat hasil pada butir tersebut.

Kriteria sukses pra-terdaftar (dihitung dan diberi label; tanpa penafsiran otomatis):
- ``K1``: ``R@5`` mode ``llm`` pada ``HELDOUT`` >= ``ceil(5n/6)``.
  Label: ``LULUS`` (>= ``ceil(5n/6)``), ``ITERASI`` (>= ``ceil(n/2)``), selain itu ``GAGAL``.
- ``K2``: jumlah butir lintas bahasa ber-kueri terjemahan valid (``accepted`` atau
  ``cache_hit``) >= ``ceil(17n/19)``.
  Label: ``LULUS`` (terpenuhi), ``TIPIS`` (meleset <= 1 butir), selain itu ``GAGAL``.
- ``K3``: ``R@5`` mode ``llm`` pada ``CROSS_ALL`` >= ``ceil(16n/19)``.
  Label: ``LULUS`` (terpenuhi), ``TIPIS`` (meleset <= 1 butir), selain itu ``GAGAL``.
- ``K4``: tidak ada regresi pada ``CROSS_NEUTRAL`` (``n_neutral > 0``, bukan ``HELDOUT``):
  ``R@5`` mode ``llm`` >= ``R@5`` mode ``none``. Label: ``LULUS`` atau ``GAGAL``.
- ``K5``: median durasi per terjemahan (event dengan ``llm_call=True``, di luar pemanasan)
  <= 20 detik. Label: ``LULUS`` (<= 20.0s), ``TIPIS`` (<= 30.0s), selain itu ``GAGAL``.

Pelaporan per arah (INFORMASIONAL: tanpa label dan tanpa ambang, tidak masuk K1-K5):
- ``HELDOUT_ID_EN``, ``HELDOUT_EN_ID``, ``CROSS_ID_EN``, ``CROSS_EN_ID`` untuk tiap mode
  (``none``, ``recorded``, ``llm``); ditandai ``(n kecil)`` bila ``n < 8``.

Privasi & cache:
- Klaim hanya dikirim ke endpoint loopback kecuali pengguna menambahkan ``--llm-allow-remote``.
- Kunci API (hanya provider ``openai``) dibaca dari env ``NASKAH_LINT_LLM_API_KEY`` oleh factory.
- JSON dan keluaran terminal tidak pernah memuat teks klaim, kueri/terjemahan, atau cuplikan PDF.
- Cache evaluasi memakai berkas baru ``<eval-dir>/semantic_eval_<UTC>.sqlite`` per pemanggilan
  (kecuali ``--cache-db`` diberikan); ``.naskah-lint/semantic.sqlite`` pengguna tidak dipakai.
- Impor ``naskah_lint.llm``, ``naskah_lint.storage.semantic_cache``, dan
  ``naskah_lint.analyzers.claim_translate`` dilakukan malas di dalam fungsi agar impor modul ini
  tidak memuatnya dan ``scripts/eval_retrieval.py`` tetap bebas LLM.

Kode keluar:
- ``0``: evaluasi selesai tanpa galat transport LLM.
- ``2``: masukan tidak valid, ``--compare`` gagal dibaca, endpoint ditolak, atau LLM tidak
  tersedia/pemanasan gagal (tanpa menulis berkas cache atau JSON).
- ``3``: evaluasi selesai tetapi ``translator.stats["errors"] > 0``
  (``RUN TIDAK VALID``; JSON tetap ditulis).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import statistics
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlsplit

DEFAULT_LLM_MODEL = "llama3.2:3b"
DEFAULT_EVAL_DIR = Path(".naskah-lint/eval")
DEFAULT_MAX_REQUESTS = 60
DEFAULT_HELDOUT_IDS = "hayes-03,savolainen-03,savolainen-04,fafurida-01,fafurida-02,fafurida-03"
REJECT_REASONS: tuple[str, ...] = (
    "invalid_json",
    "invalid_shape",
    "too_short",
    "same_as_source",
    "wrong_language",
    "copied",
)
_SKIP_REASONS: tuple[str, ...] = ("unsupported_lang", "empty_input")
MAIN_GROUPS: tuple[str, ...] = (
    "HELDOUT",
    "CROSS_ALL",
    "CROSS_NEUTRAL",
    "CROSS_NONEUTRAL_DEV",
)
DIRECTION_GROUPS: tuple[str, ...] = (
    "HELDOUT_ID_EN",
    "HELDOUT_EN_ID",
    "CROSS_ID_EN",
    "CROSS_EN_ID",
)
COMPARE_LABEL = "INFORMASIONAL (K dinilai dari run pertama)"
INVALID_RUN_MSG = "RUN TIDAK VALID: galat transport; K tidak andal"


def _load_eval_retrieval() -> ModuleType:
    """Muat ``scripts/eval_retrieval.py`` di samping skrip ini dan daftarkan di ``sys.modules``."""
    existing = sys.modules.get("eval_retrieval")
    if existing is not None:
        return existing
    target = Path(__file__).resolve().with_name("eval_retrieval.py")
    spec = importlib.util.spec_from_file_location("eval_retrieval", target)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"tidak dapat memuat modul eval_retrieval dari {target}")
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


def _format_cache_db(cache_db: Path, eval_dir: Path) -> str:
    """Path cache relatif terhadap ``eval_dir`` bila berada di bawahnya."""
    try:
        return cache_db.resolve().relative_to(eval_dir.resolve()).as_posix()
    except ValueError:
        return cache_db.as_posix()


def _parse_heldout_ids(raw: str) -> set[str]:
    """Urai daftar id held-out dipisahkan koma."""
    return {part.strip() for part in raw.split(",") if part.strip()}


def _frac(value: float | None, digits: int = 3) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


class ObservedTranslator:
    """Pembungkus ``LlmQueryTranslator`` yang merekam outcome dan durasi per panggilan."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.active: str | None = None
        self.events: list[dict[str, Any]] = []

    def translate(self, text: str, target_lang: str) -> str | None:
        """Delegasikan terjemahan, catat outcome berdasarkan delta ``inner.stats`` dan durasi."""
        before = dict(self.inner.stats)
        started = time.perf_counter()
        try:
            result: str | None = self.inner.translate(text, target_lang)
        except Exception:
            elapsed = time.perf_counter() - started
            after = self.inner.stats
            llm_call = after.get("llm_calls", 0) > before.get("llm_calls", 0)
            self.events.append(
                {
                    "item_id": self.active,
                    "outcome": "error",
                    "seconds": elapsed,
                    "llm_call": llm_call,
                }
            )
            raise
        elapsed = time.perf_counter() - started
        after = self.inner.stats
        llm_call = after.get("llm_calls", 0) > before.get("llm_calls", 0)
        if after.get("cache_hits", 0) > before.get("cache_hits", 0):
            outcome = "cache_hit"
        elif result is not None:
            outcome = "accepted"
        else:
            reason = next(
                (
                    r
                    for r in (*REJECT_REASONS, *_SKIP_REASONS)
                    if after.get(r, 0) > before.get(r, 0)
                ),
                "unknown",
            )
            outcome = f"rejected:{reason}"
        self.events.append(
            {
                "item_id": self.active,
                "outcome": outcome,
                "seconds": elapsed,
                "llm_call": llm_call,
            }
        )
        return result

    def item_outcome(self, item_id: str) -> tuple[str, float | None]:
        """``(outcome, detik)`` dari event terakhir untuk ``item_id``, atau ``not_called``."""
        for event in reversed(self.events):
            if event["item_id"] == item_id:
                seconds = round(float(event["seconds"]), 4) if event["llm_call"] else None
                return str(event["outcome"]), seconds
        return "not_called", None

    def llm_durations(self) -> list[float]:
        """Durasi dinding seluruh event yang benar-benar memanggil LLM (``llm_call=True``)."""
        return [float(event["seconds"]) for event in self.events if event["llm_call"]]


# ---- kriteria K1-K5 & statistik durasi (fungsi murni) -----------------------------------------
def eval_k1(hits: int, n: int) -> dict[str, Any]:
    """K1: ``R@5`` mode ``llm`` pada ``HELDOUT`` >= ``ceil(5n/6)``."""
    if n == 0:
        return {
            "value": "0/0",
            "threshold": ">= 0/0",
            "label": "N/A",
            "detail": "n=0 (tidak ada butir HELDOUT)",
        }
    pass_min = (5 * n + 5) // 6
    iter_min = (n + 1) // 2
    if hits >= pass_min:
        label = "LULUS"
    elif hits >= iter_min:
        label = "ITERASI"
    else:
        label = "GAGAL"
    return {
        "value": f"{hits}/{n}",
        "threshold": f">= {pass_min}/{n}",
        "label": label,
        "detail": f"HELDOUT R@5 llm {hits}/{n} (LULUS>={pass_min}, ITERASI>={iter_min})",
    }


def eval_k2(valid: int, n: int) -> dict[str, Any]:
    """K2: butir lintas bahasa ber-kueri valid (``accepted``/``cache_hit``) >= ``ceil(17n/19)``."""
    if n == 0:
        return {
            "value": "0/0",
            "threshold": ">= 0/0",
            "label": "N/A",
            "detail": "n=0 (tidak ada butir lintas bahasa)",
        }
    pass_min = (17 * n + 18) // 19
    thin_min = max(0, pass_min - 1)
    if valid >= pass_min:
        label = "LULUS"
    elif valid >= thin_min:
        label = "TIPIS"
    else:
        label = "GAGAL"
    return {
        "value": f"{valid}/{n}",
        "threshold": f">= {pass_min}/{n}",
        "label": label,
        "detail": (f"CROSS_ALL kueri valid {valid}/{n} (LULUS>={pass_min}, TIPIS>={thin_min})"),
    }


def eval_k3(hits: int, n: int) -> dict[str, Any]:
    """K3: ``R@5`` mode ``llm`` pada ``CROSS_ALL`` >= ``ceil(16n/19)``."""
    if n == 0:
        return {
            "value": "0/0",
            "threshold": ">= 0/0",
            "label": "N/A",
            "detail": "n=0 (tidak ada butir lintas bahasa)",
        }
    pass_min = (16 * n + 18) // 19
    thin_min = max(0, pass_min - 1)
    if hits >= pass_min:
        label = "LULUS"
    elif hits >= thin_min:
        label = "TIPIS"
    else:
        label = "GAGAL"
    return {
        "value": f"{hits}/{n}",
        "threshold": f">= {pass_min}/{n}",
        "label": label,
        "detail": f"CROSS_ALL R@5 llm {hits}/{n} (LULUS>={pass_min}, TIPIS>={thin_min})",
    }


def eval_k4(hits_llm: int, hits_none: int, n: int) -> dict[str, Any]:
    """K4: tidak ada regresi ``R@5`` pada ``CROSS_NEUTRAL`` (``llm >= none``)."""
    if n == 0:
        return {
            "value": "0/0",
            "threshold": ">= 0/0",
            "label": "N/A",
            "detail": "n=0 (tidak ada butir CROSS_NEUTRAL)",
        }
    label = "LULUS" if hits_llm >= hits_none else "GAGAL"
    return {
        "value": f"{hits_llm}/{n}",
        "threshold": f">= {hits_none}/{n}",
        "label": label,
        "detail": f"CROSS_NEUTRAL R@5 llm {hits_llm}/{n} vs none {hits_none}/{n}",
    }


def eval_k5(median_s: float | None, n: int) -> dict[str, Any]:
    """K5: median durasi per terjemahan LLM <= 20 detik (``TIPIS`` bila <= 30 detik)."""
    if n == 0 or median_s is None:
        return {
            "value": None,
            "threshold": "<= 20.0s",
            "label": "N/A",
            "detail": "n=0 (tidak ada panggilan LLM)",
        }
    if median_s <= 20.0:
        label = "LULUS"
    elif median_s <= 30.0:
        label = "TIPIS"
    else:
        label = "GAGAL"
    return {
        "value": round(median_s, 4),
        "threshold": "<= 20.0s",
        "label": label,
        "detail": f"median {median_s:.3f}s dari {n} panggilan LLM (LULUS<=20.0s, TIPIS<=30.0s)",
    }


def compute_duration_stats(durations: Sequence[float]) -> dict[str, Any]:
    """Hitung ``median``, ``p90``, ``max``, ``total``, dan ``n`` dari daftar durasi (detik)."""
    if not durations:
        return {"median": None, "p90": None, "max": None, "total": 0.0, "n": 0}
    ordered = sorted(float(d) for d in durations)
    median_val = statistics.median(ordered)
    p90_idx = min(len(ordered) - 1, math.ceil(0.9 * len(ordered)) - 1)
    return {
        "median": round(median_val, 4),
        "p90": round(ordered[p90_idx], 4),
        "max": round(ordered[-1], 4),
        "total": round(sum(ordered), 4),
        "n": len(ordered),
    }


# ---- pengelompokan & agregasi -----------------------------------------------------------------
def classify_item_group(item_id: str, pair: str, n_neutral: int, heldout_ids: set[str]) -> str:
    """Kelompok utama butir: ``HELDOUT`` | ``CROSS_NEUTRAL`` | ``CROSS_NONEUTRAL_DEV`` |
    ``SAME_LANG``."""
    if pair not in ("id-en", "en-id"):
        return "SAME_LANG"
    if n_neutral == 0 and item_id in heldout_ids:
        return "HELDOUT"
    if n_neutral > 0:
        return "CROSS_NEUTRAL"
    return "CROSS_NONEUTRAL_DEV"


def _summarize_group(er: ModuleType, subset: Sequence[dict[str, Any]]) -> dict[str, Any]:
    m = er.compute_metrics(subset)
    return {
        "n": m["n"],
        "R@1": m["recall@1_count"],
        "R@3": m["recall@3_count"],
        "R@5": m["recall@5_count"],
        "R@8": m["recall@8_count"],
        "mrr": m["mrr"],
        "non_ok": m["empty"],
        "small_n": m["small_n"],
    }


def compute_mode_groups(
    er: ModuleType, items: Sequence[dict[str, Any]], heldout_ids: set[str]
) -> dict[str, dict[str, Any]]:
    """Hitung metrik kelompok utama dan kelompok per arah (informasional, tanpa label/ambang)."""
    by_group: dict[str, list[dict[str, Any]]] = {
        name: [] for name in (*MAIN_GROUPS, *DIRECTION_GROUPS)
    }
    for row in items:
        pair = row["pair"]
        if pair not in er.CROSS_PAIRS:
            continue
        by_group["CROSS_ALL"].append(row)
        if pair == "id-en":
            by_group["CROSS_ID_EN"].append(row)
        else:
            by_group["CROSS_EN_ID"].append(row)
        group = classify_item_group(row["id"], pair, row["n_neutral"], heldout_ids)
        by_group[group].append(row)
        if group == "HELDOUT":
            if pair == "id-en":
                by_group["HELDOUT_ID_EN"].append(row)
            else:
                by_group["HELDOUT_EN_ID"].append(row)
    return {
        name: _summarize_group(er, by_group[name]) for name in (*MAIN_GROUPS, *DIRECTION_GROUPS)
    }


def _r5_counts(items: Sequence[dict[str, Any]]) -> tuple[int, int]:
    strict = [r for r in items if r["indexed"] and r["strict_eligible"]]
    hits = sum(1 for r in strict if r["rank_strict"] is not None and r["rank_strict"] <= 5)
    return hits, len(strict)


def _compute_k_criteria(
    er: ModuleType,
    items_none: Sequence[dict[str, Any]],
    items_llm: Sequence[dict[str, Any]],
    item_outcomes: dict[str, tuple[str, float | None]],
    heldout_ids: set[str],
    durations: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    def split(rows: Sequence[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        buckets: dict[str, list[dict[str, Any]]] = {
            "HELDOUT": [],
            "CROSS_ALL": [],
            "CROSS_NEUTRAL": [],
        }
        for row in rows:
            if row["pair"] not in er.CROSS_PAIRS:
                continue
            buckets["CROSS_ALL"].append(row)
            grp = classify_item_group(row["id"], row["pair"], row["n_neutral"], heldout_ids)
            if grp in buckets:
                buckets[grp].append(row)
        return buckets

    none_b = split(items_none)
    llm_b = split(items_llm)

    k1_hits, k1_n = _r5_counts(llm_b["HELDOUT"])
    cross_indexed = [r for r in llm_b["CROSS_ALL"] if r["indexed"]]
    k2_valid = sum(
        1 for r in cross_indexed if item_outcomes[r["id"]][0] in {"accepted", "cache_hit"}
    )
    k3_hits, k3_n = _r5_counts(llm_b["CROSS_ALL"])
    k4_llm, k4_n = _r5_counts(llm_b["CROSS_NEUTRAL"])
    k4_none, _ = _r5_counts(none_b["CROSS_NEUTRAL"])

    return {
        "K1": eval_k1(k1_hits, k1_n),
        "K2": eval_k2(k2_valid, len(cross_indexed)),
        "K3": eval_k3(k3_hits, k3_n),
        "K4": eval_k4(k4_llm, k4_none, k4_n),
        "K5": eval_k5(durations["median"], durations["n"]),
    }


# ---- --compare --------------------------------------------------------------------------------
def load_compare_json(path: Path) -> dict[str, Any]:
    """Muat dan validasi JSON keluaran run sebelumnya dari skrip ini."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"berkas --compare tidak dapat dibaca: {path} ({exc})") from exc
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ValueError(f"format --compare tidak dikenali (butuh version=1): {path}")
    items = raw.get("items")
    if not isinstance(items, list):
        raise ValueError(f"format --compare tidak memuat daftar 'items': {path}")
    required = {"id", "rank_llm", "outcome", "status_llm"}
    for entry in items:
        if not isinstance(entry, dict) or not required <= set(entry):
            raise ValueError(f"entri 'items' di --compare tidak lengkap: {path}")
    return raw


def build_compare(
    prev_path: Path, prev_data: dict[str, Any], curr_items: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    """Hitung selisih per butir (``rank_llm``, ``outcome``, ``status_llm``) terhadap run lama."""
    prev_by_id = {str(entry["id"]): entry for entry in prev_data["items"]}
    curr_by_id = {str(entry["id"]): entry for entry in curr_items}
    changes: list[dict[str, Any]] = []
    common_ids = [item_id for item_id in curr_by_id if item_id in prev_by_id]
    for item_id in common_ids:
        prev = prev_by_id[item_id]
        curr = curr_by_id[item_id]
        diff: dict[str, dict[str, Any]] = {}
        for field in ("rank_llm", "outcome", "status_llm"):
            if prev.get(field) != curr.get(field):
                diff[field] = {"prev": prev.get(field), "curr": curr.get(field)}
        if diff:
            changes.append({"id": item_id, "changes": diff})
    prev_llm = prev_data.get("llm") if isinstance(prev_data.get("llm"), dict) else {}
    return {
        "label": COMPARE_LABEL,
        "previous_file": prev_path.name,
        "previous_generated_utc": prev_data.get("generated_utc"),
        "previous_model_id": prev_llm.get("model_id"),
        "total_compared": len(common_ids),
        "changed_count": len(changes),
        "only_in_previous": sorted(set(prev_by_id) - set(curr_by_id)),
        "only_in_current": sorted(set(curr_by_id) - set(prev_by_id)),
        "changes": changes,
    }


# ---- keluaran terminal (tanpa teks klaim/kueri/cuplikan) --------------------------------------
def _render_table(rows: list[list[str]]) -> list[str]:
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in rows]


def _format_group_table(
    group_names: Sequence[str], groups: dict[str, dict[str, dict[str, Any]]], modes: Sequence[str]
) -> list[str]:
    rows: list[list[str]] = [["kelompok", "mode", "n", "R@1", "R@3", "R@5", "R@8", "MRR", "non_ok"]]
    for group_name in group_names:
        for mode in modes:
            m = groups[mode][group_name]
            label = f"{group_name} (n kecil)" if m["small_n"] else group_name
            rows.append(
                [
                    label,
                    mode,
                    str(m["n"]),
                    m["R@1"],
                    m["R@3"],
                    m["R@5"],
                    m["R@8"],
                    _frac(m["mrr"]),
                    str(m["non_ok"]),
                ]
            )
    return _render_table(rows)


def _format_k_table(k_criteria: dict[str, dict[str, Any]]) -> list[str]:
    rows: list[list[str]] = [["kriteria", "nilai", "ambang", "label", "detail"]]
    for key in ("K1", "K2", "K3", "K4", "K5"):
        entry = k_criteria[key]
        val = "-" if entry["value"] is None else str(entry["value"])
        rows.append([key, val, entry["threshold"], entry["label"], entry["detail"]])
    return _render_table(rows)


def _format_items_table(items: Sequence[dict[str, Any]]) -> list[str]:
    rows: list[list[str]] = [
        ["id", "pair", "group", "outcome", "detik", "r_none", "r_rec", "r_llm", "status_llm"]
    ]
    for row in items:
        if row["pair"] not in ("id-en", "en-id"):
            continue
        sec = "-" if row["seconds"] is None else f"{row['seconds']:.2f}"
        r_none = "-" if row["rank_none"] is None else str(row["rank_none"])
        r_rec = "-" if row["rank_recorded"] is None else str(row["rank_recorded"])
        r_llm = "-" if row["rank_llm"] is None else str(row["rank_llm"])
        status = row["status_llm"]
        if row["reason_llm"]:
            status = f"{status}/{row['reason_llm']}"
        rows.append(
            [
                row["id"],
                row["pair"],
                row["group"],
                row["outcome"],
                sec,
                r_none,
                r_rec,
                r_llm,
                status,
            ]
        )
    return _render_table(rows)


def _print_report(payload: dict[str, Any], out_path: Path, *, invalid_run: bool) -> None:
    llm = payload["llm"]
    modes = list(payload["groups"].keys())
    print("== Evaluasi Penerjemah Kueri LLM ==")
    print(
        f"model_id={llm['model_id']} provider={llm['provider']} "
        f"prompt_version={llm['prompt_version']} seed={llm['seed']} "
        f"endpoint_is_local={llm['endpoint_is_local']}"
    )
    print(f"warmup_s={llm['warmup_s']} cache_db={payload['cache_db']}")
    if invalid_run:
        print(INVALID_RUN_MSG)
    print()

    print("== Kelompok utama x mode ==")
    for line in _format_group_table(MAIN_GROUPS, payload["groups"], modes):
        print(line)
    print()

    print("== Kelompok per arah (informasional, tanpa label) ==")
    for line in _format_group_table(DIRECTION_GROUPS, payload["groups"], modes):
        print(line)
    print()

    print("== Kriteria pra-terdaftar K1-K5 ==")
    for line in _format_k_table(payload["k_criteria"]):
        print(line)
    print()

    stats = payload["translator_stats"]
    print("== Statistik penerjemah ==")
    reject_parts = " ".join(f"{r}={stats.get(r, 0)}" for r in REJECT_REASONS)
    print(f"alasan_tolak: {reject_parts}")
    print(
        f"accepted={stats.get('accepted', 0)} lang_match={stats.get('lang_match', 0)} "
        f"lang_auto={stats.get('lang_auto', 0)} llm_calls={stats.get('llm_calls', 0)} "
        f"cache_hits={stats.get('cache_hits', 0)} errors={stats.get('errors', 0)}"
    )
    print(
        f"requests={stats.get('requests', 0)} cache_errors={stats.get('cache_errors', 0)} "
        f"unsupported_lang={stats.get('unsupported_lang', 0)} "
        f"empty_input={stats.get('empty_input', 0)}"
    )
    dur = payload["durations_s"]
    print(
        f"durasi_s (n={dur['n']}): warmup={llm['warmup_s']} "
        f"median={_frac(dur['median'], 3)} p90={_frac(dur['p90'], 3)} "
        f"max={_frac(dur['max'], 3)} total={_frac(dur['total'], 3)}"
    )
    print()

    print("== Butir lintas bahasa ==")
    for line in _format_items_table(payload["items"]):
        print(line)
    print()

    compare = payload.get("compare")
    if isinstance(compare, dict):
        print(f"== Perbandingan --compare: {compare['label']} ==")
        print(
            f"prev={compare['previous_file']} prev_model_id={compare['previous_model_id']} "
            f"dibandingkan={compare['total_compared']} berubah={compare['changed_count']}"
        )
        if compare["only_in_previous"]:
            print(f"hanya_di_lama: {', '.join(compare['only_in_previous'])}")
        if compare["only_in_current"]:
            print(f"hanya_di_baru: {', '.join(compare['only_in_current'])}")
        for entry in compare["changes"]:
            parts = ", ".join(
                f"{field}: {vals['prev']} -> {vals['curr']}"
                for field, vals in entry["changes"].items()
            )
            print(f"  {entry['id']}: {parts}")
        if not compare["changes"]:
            print("  (tidak ada butir yang berubah)")
        print()

    print(f"JSON: {out_path}")


# ---- CLI --------------------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    """Parser argumen CLI."""
    parser = argparse.ArgumentParser(
        prog="eval_translator",
        description="Evaluasi penerjemah kueri LLM lokal terhadap gold.",
    )
    parser.add_argument("--gold", type=Path, required=True, help="berkas gold YAML")
    parser.add_argument("--base-dir", type=Path, default=None, help="dasar path pdf (bawaan cwd)")
    parser.add_argument("--eval-dir", type=Path, default=DEFAULT_EVAL_DIR)
    parser.add_argument("--index-db", type=Path, default=None)
    parser.add_argument("--translations", type=Path, default=None, help="YAML id -> kueri")
    parser.add_argument(
        "--llm-provider", choices=("ollama", "openai"), default="ollama", help="provider LLM"
    )
    parser.add_argument("--llm-model", default=DEFAULT_LLM_MODEL, help="nama model LLM")
    parser.add_argument("--llm-endpoint", default=None, help="endpoint server LLM")
    parser.add_argument(
        "--llm-allow-remote",
        action="store_true",
        help="izinkan endpoint non-loopback (teks klaim akan dikirim ke server itu)",
    )
    parser.add_argument(
        "--llm-max-requests", type=int, default=DEFAULT_MAX_REQUESTS, help="batas permintaan LLM"
    )
    parser.add_argument(
        "--cache-db",
        type=Path,
        default=None,
        help="DB cache semantik (bawaan: berkas baru semantic_eval_<UTC>.sqlite per run)",
    )
    parser.add_argument(
        "--heldout-ids",
        default=DEFAULT_HELDOUT_IDS,
        help="daftar id butir held-out dipisahkan koma",
    )
    parser.add_argument("--compare", type=Path, default=None, help="JSON run sebelumnya")
    parser.add_argument("--out", type=Path, default=None, help="berkas JSON keluaran")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    client_factory: Callable[..., Any] | None = None,
) -> int:
    """Titik masuk CLI; kode keluar 0 (sukses), 2 (masukan/LLM tak valid), 3 (run tak valid)."""
    args = build_parser().parse_args(argv)
    if args.llm_max_requests < 1:
        print("galat: --llm-max-requests harus >= 1", file=sys.stderr)
        return 2

    er = _load_eval_retrieval()
    base_dir: Path = args.base_dir if args.base_dir is not None else Path.cwd()
    try:
        gold = er.load_gold(args.gold, base_dir)
        translations = (
            er.load_translations(args.translations, gold) if args.translations is not None else None
        )
        prev_data = load_compare_json(args.compare) if args.compare is not None else None
    except (er.GoldError, ValueError) as exc:
        print(f"galat: {exc}", file=sys.stderr)
        return 2

    # Impor malas agar impor modul ini tidak memuat llm/, semantic_cache, atau claim_translate.
    from naskah_lint.analyzers.claim_translate import (
        PROMPT_VERSION,
        QUERY_SCHEMA,
        LlmQueryTranslator,
        build_messages,
    )
    from naskah_lint.llm.client import EndpointNotAllowed, LlmError
    from naskah_lint.llm.factory import DEFAULT_ENDPOINTS, build_client
    from naskah_lint.llm.gateway import is_loopback_host
    from naskah_lint.storage.semantic_cache import SemanticCache

    factory = client_factory or build_client
    try:
        client = factory(
            provider=args.llm_provider,
            model=args.llm_model,
            endpoint=args.llm_endpoint,
            allow_remote=args.llm_allow_remote,
            max_requests=args.llm_max_requests,
        )
    except (EndpointNotAllowed, ValueError) as exc:
        print(f"galat: {exc}", file=sys.stderr)
        return 2

    gateway_is_local = getattr(getattr(client, "gateway", None), "is_local", None)
    if isinstance(gateway_is_local, bool):
        endpoint_is_local = gateway_is_local
    else:
        resolved_endpoint = args.llm_endpoint or DEFAULT_ENDPOINTS[args.llm_provider]
        hostname = urlsplit(resolved_endpoint).hostname or ""
        endpoint_is_local = is_loopback_host(hostname)

    if args.llm_allow_remote and not endpoint_is_local:
        print(
            "peringatan: --llm-allow-remote aktif; teks klaim dikirim ke server non-lokal.",
            file=sys.stderr,
        )

    try:
        health = client.health()
    except LlmError as exc:
        print(f"galat: {exc}", file=sys.stderr)
        return 2
    if not health.usable:
        detail = health.detail or "server/model LLM tidak tersedia"
        print(f"galat: {detail}", file=sys.stderr)
        return 2
    model_id: str = client.model_id

    warm_system, warm_user = build_messages("Warm-up.", "en")
    warm_started = time.perf_counter()
    try:
        client.chat_json(warm_system, warm_user, QUERY_SCHEMA, max_tokens=8)
    except LlmError as exc:
        print(f"galat: pemanasan LLM gagal: {exc}", file=sys.stderr)
        return 2
    warmup_s = round(time.perf_counter() - warm_started, 4)

    eval_dir: Path = args.eval_dir
    index_db: Path = args.index_db if args.index_db is not None else eval_dir / "refs_eval.sqlite"
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    cache_db: Path = (
        args.cache_db
        if args.cache_db is not None
        else _unique_path(eval_dir, f"semantic_eval_{stamp}", ".sqlite")
    )
    out_path: Path = (
        args.out if args.out is not None else eval_dir / f"translator_eval_{stamp}.json"
    )

    from naskah_lint.storage.refs_index import RefsIndex
    from naskah_lint.storage.refs_indexer import RefsIndexer

    # Disalin dari scripts/eval_retrieval.py::main (staging sampai doc_langs);
    # paritas dijaga oleh tes E12.
    try:
        names = er.stage_pdfs(gold, base_dir, eval_dir)
        index_db.parent.mkdir(parents=True, exist_ok=True)
        index = RefsIndex(index_db)
        RefsIndexer(index).sync(eval_dir / "stage")
    except OSError as exc:
        print(f"galat: staging/indeks gagal: {exc}", file=sys.stderr)
        return 2

    data: dict[int, Any] = {}
    doc_ids: dict[str, int | None] = {}
    checks: dict[str, dict[str, Any]] = {}
    for item in gold.items:
        doc = index.get_doc_by_path(names[item.id])
        doc_id: int | None = None
        if doc is not None and doc.status == "ok":
            doc_id = doc.doc_id
            if doc_id not in data:
                data[doc_id] = er._DocData(index.chunks_for_doc(doc_id), doc.page_count)
        doc_ids[item.id] = doc_id
        doc_data = data.get(doc_id) if doc_id is not None else None
        checks[item.id] = er.check_gold_item(item, doc_data)
    er.gold_warnings(gold.items, checks)
    anchors: dict[int, int | None] = {}
    for doc_id, doc_data in data.items():
        found = er.find_back_matter_heading(doc_data.chunks, min_fraction=er.ANCHOR_MIN_FRACTION)
        anchors[doc_id] = None if found is None else found[0]
    doc_langs = er.detect_doc_languages(index, [d for d in doc_ids.values() if d is not None])

    cfg_none = er.run_config(
        index,
        gold,
        doc_ids,
        checks,
        anchors,
        penalty=er.DEFAULT_PENALTY,
        use_anchor=True,
        translations=None,
        doc_langs=doc_langs,
    )
    configs: dict[str, dict[str, Any]] = {"none": cfg_none}
    if translations is not None:
        configs["recorded"] = er.run_config(
            index,
            gold,
            doc_ids,
            checks,
            anchors,
            penalty=er.DEFAULT_PENALTY,
            use_anchor=True,
            translations=translations,
            doc_langs=doc_langs,
        )

    cache = SemanticCache(cache_db)
    llm_translator = LlmQueryTranslator(client, cache)
    observed = ObservedTranslator(llm_translator)
    cfg_llm = er.run_config(
        index,
        gold,
        doc_ids,
        checks,
        anchors,
        penalty=er.DEFAULT_PENALTY,
        use_anchor=True,
        translations=None,
        doc_langs=doc_langs,
        translator=observed,
        label="llm",
    )
    configs["llm"] = cfg_llm

    heldout_ids = _parse_heldout_ids(args.heldout_ids)
    groups = {
        mode: compute_mode_groups(er, cfg["items"], heldout_ids) for mode, cfg in configs.items()
    }
    harness_metrics = {mode: cfg["metrics"] for mode, cfg in configs.items()}
    durations = compute_duration_stats(observed.llm_durations())

    none_by_id = {row["id"]: row for row in cfg_none["items"]}
    rec_by_id = (
        {row["id"]: row for row in configs["recorded"]["items"]} if "recorded" in configs else {}
    )
    item_outcomes = {row["id"]: observed.item_outcome(row["id"]) for row in cfg_llm["items"]}
    k_criteria = _compute_k_criteria(
        er, cfg_none["items"], cfg_llm["items"], item_outcomes, heldout_ids, durations
    )

    items_out: list[dict[str, Any]] = []
    for row in cfg_llm["items"]:
        item_id = row["id"]
        outcome, seconds = item_outcomes[item_id]
        none_row = none_by_id[item_id]
        rec_row = rec_by_id.get(item_id)
        items_out.append(
            {
                "id": item_id,
                "pair": row["pair"],
                "group": classify_item_group(item_id, row["pair"], row["n_neutral"], heldout_ids),
                "n_neutral": row["n_neutral"],
                "outcome": outcome,
                "seconds": seconds,
                "rank_none": none_row["rank_strict"],
                "rank_recorded": None if rec_row is None else rec_row["rank_strict"],
                "rank_llm": row["rank_strict"],
                "status_llm": row["status"],
                "reason_llm": row["reason"],
                "n_queries_llm": row["n_queries"],
            }
        )

    notes: list[str] = [
        "Kelompok per arah (HELDOUT_ID_EN, HELDOUT_EN_ID, CROSS_ID_EN, CROSS_EN_ID) "
        "bersifat informasional tanpa label dan tanpa ambang."
    ]
    invalid_run = llm_translator.stats["errors"] > 0
    if invalid_run:
        notes.append(INVALID_RUN_MSG)

    payload: dict[str, Any] = {
        "version": 1,
        "generated_utc": stamp,
        "gold_file": args.gold.name,
        "llm": {
            "provider": args.llm_provider,
            "model": args.llm_model,
            "model_id": model_id,
            "prompt_version": PROMPT_VERSION,
            "endpoint_is_local": endpoint_is_local,
            "seed": getattr(client, "seed", None),
            "warmup_s": warmup_s,
        },
        "cache_db": _format_cache_db(cache_db, eval_dir),
        "translator_stats": dict(llm_translator.stats),
        "durations_s": durations,
        "groups": groups,
        "harness_metrics": harness_metrics,
        "k_criteria": k_criteria,
        "items": items_out,
        "notes": notes,
    }
    if prev_data is not None and args.compare is not None:
        payload["compare"] = build_compare(args.compare, prev_data, items_out)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    _print_report(payload, out_path, invalid_run=invalid_run)
    if invalid_run:
        print(INVALID_RUN_MSG, file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
