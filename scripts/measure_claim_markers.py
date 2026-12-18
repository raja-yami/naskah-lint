"""Alat pengembang untuk mengukur proporsi klaim lintas bahasa tanpa penanda netral.

Skrip ini berjalan 100% lokal (tanpa LLM, tanpa jaringan, tanpa telemetri) dan belum terhubung
ke CLI maupun pipeline ``naskah-lint``. Bahasa sumber diperkirakan dari bahasa entri daftar
pustaka (judul bila >= 3 token, selain itu ``raw_text``); validasi terhadap PDF lokal bersifat
opsional (``--refs-dir``/``--refs-pdf``) dan tidak memengaruhi hitungan ``lower``/``upper``.

Privasi: terminal tidak pernah menampilkan nama berkas naskah/PDF, teks klaim, judul entri,
kunci sitasi, maupun nama penulis. JSON lokal hanya memuat label (``M1``, ``M2``, ...), basename
``source_file``, angka, kode bahasa, nomor paragraf/offset karakter klaim, dan status.

Contoh::

    python scripts/measure_claim_markers.py --manuscript drafts/naskah.docx
    python scripts/measure_claim_markers.py --manuscript a.docx --refs-dir drafts/en_jurnal

Kode keluar: 0 sukses (minimal satu naskah berhasil diparse); 1 semua naskah gagal diparse;
2 masukan tidak valid (pesan ke stderr, tanpa menulis JSON).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from naskah_lint.analyzers.claim_retrieval import (
    claim_language,
    detect_document_language,
    neutral_query_tokens,
)
from naskah_lint.analyzers.claim_triage import (
    COUNTER_KEYS,
    ClaimCandidate,
    SourceRef,
    analyze_claims,
    build_source_map,
    extract_claims,
    triage,
)
from naskah_lint.langdetect import AUTO, detect_language
from naskah_lint.models.schemas import Citation, Document
from naskah_lint.pipeline import select_parser
from naskah_lint.storage.refs_index import RefsIndex
from naskah_lint.storage.refs_indexer import RefsIndexer
from naskah_lint.storage.refs_resolver import RefsResolver
from naskah_lint.textutils import search_tokens

SUPPORTED_EXTS = frozenset({".docx", ".pdf", ".md"})
DEFAULT_EVAL_DIR = Path(".naskah-lint/eval")
PAIR_KEYS = ("id>en", "en>id", "id>id", "en>en", "auto>*", "*>auto")
LANGS = ("id", "en", "auto")
MAX_LOCATIONS = 50
GROUPS = ("selected", "all")

VALIDITY_NOTES = [
    "Bahasa entri daftar pustaka hanya perkiraan bahasa dokumen PDF sumber "
    "(misalnya judul Inggris pada jurnal berbahasa Indonesia dapat keliru terklasifikasi).",
    "Detektor kata fungsi lemah untuk judul pendek atau entri tanpa judul sehingga jatuh ke "
    "'auto'; karena itu dilaporkan batas bawah (lower) dan batas atas (upper).",
    "Kelompok 'selected' dipotong oleh kuota triase --max-claims; gunakan kelompok 'all' "
    "untuk melihat seluruh kandidat klaim yang lolos penyaringan.",
    "Definisi bahasa klaim dan penanda netral memakai fungsi publik retriever "
    "(claim_language dan neutral_query_tokens), bukan n_neutral pada harness evaluasi.",
    "Sampel naskah dapat kecil, tidak ditimbang menurut pentingnya klaim, dan hanya mengukur "
    "potensi kebutuhan penerjemah kueri, bukan kualitas retrieval maupun kebenaran klaim.",
]


class InputError(ValueError):
    """Masukan CLI tidak valid."""


def build_parser() -> argparse.ArgumentParser:
    """Bangun parser argumen CLI untuk skrip pengukuran."""
    parser = argparse.ArgumentParser(
        prog="measure_claim_markers",
        description="Ukur proporsi klaim lintas bahasa tanpa penanda netral (tanpa LLM).",
    )
    parser.add_argument(
        "--manuscript",
        type=Path,
        action="append",
        required=True,
        help="path naskah .docx/.pdf/.md (wajib, dapat diulang)",
    )
    parser.add_argument(
        "--lang",
        choices=("auto", "id", "en"),
        default="auto",
        help="bahasa untuk parser (bawaan: auto)",
    )
    parser.add_argument(
        "--max-claims",
        type=int,
        default=40,
        help="kuota triase untuk kelompok 'selected' (bawaan: 40)",
    )
    parser.add_argument(
        "--entry-min-words",
        type=str,
        default="1,2,3",
        help="daftar min_words dipisah koma untuk deteksi bahasa entri (bawaan: 1,2,3)",
    )
    parser.add_argument(
        "--primary-min-words",
        type=int,
        default=2,
        help="varian utama dari --entry-min-words (bawaan: 2)",
    )
    parser.add_argument(
        "--refs-dir",
        type=Path,
        action="append",
        default=None,
        help="folder PDF referensi untuk validasi bahasa opsional (dapat diulang)",
    )
    parser.add_argument(
        "--refs-pdf",
        type=Path,
        action="append",
        default=None,
        help="berkas PDF tunggal untuk validasi bahasa opsional (dapat diulang)",
    )
    parser.add_argument(
        "--eval-dir",
        type=Path,
        default=DEFAULT_EVAL_DIR,
        help="direktori keluaran/indeks sementara (bawaan: .naskah-lint/eval)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="path berkas JSON keluaran (bawaan: <eval-dir>/measure_markers_<UTC>.json)",
    )
    return parser


def _parse_entry_min_words(raw: str) -> list[int]:
    parts = [part.strip() for part in raw.split(",")]
    if not parts or any(not part for part in parts):
        raise InputError("--entry-min-words tidak valid; gunakan daftar integer seperti '1,2,3'.")
    values: list[int] = []
    for part in parts:
        try:
            value = int(part)
        except ValueError as exc:
            raise InputError(f"--entry-min-words memuat nilai bukan integer: '{part}'.") from exc
        if value < 1:
            raise InputError("--entry-min-words harus berisi bilangan bulat >= 1.")
        if value not in values:
            values.append(value)
    return values


def _validate_args(args: argparse.Namespace) -> list[int]:
    entry_min_words = _parse_entry_min_words(args.entry_min_words)
    if args.primary_min_words not in entry_min_words:
        raise InputError(
            f"--primary-min-words ({args.primary_min_words}) harus ada di "
            f"--entry-min-words ({','.join(str(v) for v in entry_min_words)})."
        )
    if args.max_claims < 0:
        raise InputError("--max-claims harus >= 0.")
    for path in args.manuscript:
        if not path.is_file():
            raise InputError(f"Berkas naskah tidak ditemukan: {path}")
        if path.suffix.lower() not in SUPPORTED_EXTS:
            raise InputError(
                f"Format naskah tidak didukung: '{path.suffix or '(tanpa ekstensi)'}' "
                f"({path.name}). Didukung: .docx, .pdf, .md."
            )
    for refs_dir in args.refs_dir or ():
        if not refs_dir.is_dir():
            raise InputError(f"Folder --refs-dir tidak ditemukan: {refs_dir}")
    for refs_pdf in args.refs_pdf or ():
        if not refs_pdf.is_file():
            raise InputError(f"Berkas --refs-pdf tidak ditemukan: {refs_pdf}")
        if refs_pdf.suffix.lower() != ".pdf":
            raise InputError(f"Berkas --refs-pdf harus berformat .pdf: {refs_pdf.name}")
    return entry_min_words


def entry_language(entry: Citation, min_words: int) -> str:
    """Perkirakan bahasa entri daftar pustaka dari judul (>= 3 token) atau ``raw_text``."""
    title = (entry.title or "").strip()
    text = title if title and len(search_tokens(title)) >= 3 else entry.raw_text
    return detect_language(text, min_words=min_words)


def _build_synthetic_source_map(
    document: Document,
) -> tuple[dict[str, int], dict[str, SourceRef]]:
    """Bangun peta kunci sitasi -> indeks entri pustaka dan ``doc_id`` sintetis (1-based)."""
    entries_by_key: dict[str, int] = {}
    for idx, entry in enumerate(document.bibliography_entries):
        for key in (entry.citation_key, *entry.alias_keys):
            if key:
                entries_by_key.setdefault(key, idx)
    source_map = {
        key: SourceRef(doc_id=idx + 1, category="ok") for key, idx in entries_by_key.items()
    }
    return entries_by_key, source_map


def _empty_pair_breakdown() -> dict[str, int]:
    return {key: 0 for key in PAIR_KEYS}


def _empty_entry_lang_dist() -> dict[str, int]:
    return {"id": 0, "en": 0, "auto": 0, "total": 0}


def _empty_matrix() -> dict[str, dict[str, int]]:
    return {e_lang: {p_lang: 0 for p_lang in LANGS} for e_lang in LANGS}


def _ratio(num: int, den: int) -> float | None:
    return num / den if den else None


def _pair_direction(claim_lang: str, source_lang: str) -> str:
    if claim_lang == AUTO:
        return "auto>*"
    if source_lang == AUTO:
        return "*>auto"
    return f"{claim_lang}>{source_lang}"


def _measure_group(
    claims: Sequence[ClaimCandidate],
    source_langs: Sequence[str],
    claim_cache: dict[tuple[int, int], tuple[str, bool]],
    *,
    include_locations: bool,
) -> dict[str, Any]:
    n_claims = len(claims)
    n_pairs = 0
    same = 0
    cross = 0
    unknown = 0
    cross_with_neutral = 0
    cross_no_neutral = 0
    unknown_no_neutral = 0
    claims_needs_translator = 0
    claims_maybe = 0
    pair_breakdown = _empty_pair_breakdown()
    locations: list[list[int]] = []

    for claim in claims:
        c_lang, has_neutral = claim_cache[(claim.paragraph_index, claim.char_start)]
        has_cross = False
        has_unknown = False
        for syn_id in claim.doc_ids:
            s_lang = source_langs[syn_id - 1]
            n_pairs += 1
            pair_breakdown[_pair_direction(c_lang, s_lang)] += 1
            if c_lang == AUTO or s_lang == AUTO:
                unknown += 1
                has_unknown = True
                if not has_neutral:
                    unknown_no_neutral += 1
            elif c_lang == s_lang:
                same += 1
            else:
                cross += 1
                has_cross = True
                if has_neutral:
                    cross_with_neutral += 1
                else:
                    cross_no_neutral += 1
        needs = (not has_neutral) and has_cross
        maybe = (not needs) and (not has_neutral) and has_unknown
        if needs:
            claims_needs_translator += 1
            if include_locations and len(locations) < MAX_LOCATIONS:
                locations.append([claim.paragraph_index, claim.char_start])
        elif maybe:
            claims_maybe += 1

    upper_num = claims_needs_translator + claims_maybe
    result: dict[str, Any] = {
        "n_claims": n_claims,
        "n_pairs": n_pairs,
        "same": same,
        "cross": cross,
        "unknown": unknown,
        "cross_with_neutral": cross_with_neutral,
        "cross_no_neutral": cross_no_neutral,
        "unknown_no_neutral": unknown_no_neutral,
        "claims_needs_translator": claims_needs_translator,
        "claims_maybe": claims_maybe,
        "lower": _ratio(claims_needs_translator, n_claims),
        "upper": _ratio(upper_num, n_claims),
        "lower_count": f"{claims_needs_translator}/{n_claims}",
        "upper_count": f"{upper_num}/{n_claims}",
        "pair_breakdown": pair_breakdown,
    }
    if include_locations:
        result["locations_needs_translator"] = locations
    return result


def _aggregate_group_metrics(
    records: Sequence[dict[str, Any]], group_name: str, mw_key: str
) -> dict[str, Any]:
    int_fields = (
        "n_claims",
        "n_pairs",
        "same",
        "cross",
        "unknown",
        "cross_with_neutral",
        "cross_no_neutral",
        "unknown_no_neutral",
        "claims_needs_translator",
        "claims_maybe",
    )
    totals = {field: 0 for field in int_fields}
    pair_breakdown = _empty_pair_breakdown()
    for rec in records:
        metrics = rec["groups"][group_name][mw_key]
        for field in int_fields:
            totals[field] += int(metrics[field])
        for key in PAIR_KEYS:
            pair_breakdown[key] += int(metrics["pair_breakdown"][key])
    n_claims = totals["n_claims"]
    needs = totals["claims_needs_translator"]
    upper_num = needs + totals["claims_maybe"]
    return {
        **totals,
        "lower": _ratio(needs, n_claims),
        "upper": _ratio(upper_num, n_claims),
        "lower_count": f"{needs}/{n_claims}",
        "upper_count": f"{upper_num}/{n_claims}",
        "pair_breakdown": pair_breakdown,
    }


def _aggregate_scope(
    records: Sequence[dict[str, Any]], entry_min_words: Sequence[int]
) -> dict[str, Any]:
    triage_counters = {key: 0 for key in COUNTER_KEYS}
    entry_lang_dist: dict[str, dict[str, int]] = {}
    for mw in entry_min_words:
        mw_key = str(mw)
        dist = _empty_entry_lang_dist()
        for rec in records:
            src_dist = rec["entry_lang_distribution"][mw_key]
            for key in ("id", "en", "auto", "total"):
                dist[key] += int(src_dist[key])
        entry_lang_dist[mw_key] = dist
    for rec in records:
        for key in COUNTER_KEYS:
            triage_counters[key] += int(rec["triage_counters"].get(key, 0))
    groups = {
        group_name: {
            str(mw): _aggregate_group_metrics(records, group_name, str(mw))
            for mw in entry_min_words
        }
        for group_name in GROUPS
    }
    return {
        "n_manuscripts": len(records),
        "n_in_text_citations": sum(int(rec["n_in_text_citations"]) for rec in records),
        "n_bibliography_entries": sum(int(rec["n_bibliography_entries"]) for rec in records),
        "triage_counters": triage_counters,
        "entry_lang_distribution": entry_lang_dist,
        "groups": groups,
    }


def _stage_refs_pdfs(pdfs: Sequence[Path], eval_dir: Path) -> Path:
    """Salin PDF tunggal ke ``<eval-dir>/measure_stage/`` dengan nama asli (bentrok -> -2, -3)."""
    stage = eval_dir / "measure_stage"
    stage.mkdir(parents=True, exist_ok=True)
    used_lower: set[str] = set()
    kept_names: set[str] = set()
    for src in pdfs:
        stem = src.stem
        suffix = src.suffix
        name = src.name
        counter = 2
        while name.lower() in used_lower:
            name = f"{stem}-{counter}{suffix}"
            counter += 1
        used_lower.add(name.lower())
        kept_names.add(name)
        target = stage / name
        shutil.copyfile(src, target)
    for existing in stage.glob("*.pdf"):
        if existing.name not in kept_names:
            existing.unlink()
    return stage


def _prepare_validation_sources(
    refs_dirs: Sequence[Path], refs_pdfs: Sequence[Path], eval_dir: Path
) -> list[tuple[RefsIndex, RefsResolver, dict[int, str]]]:
    source_dirs: list[Path] = list(refs_dirs)
    if refs_pdfs:
        source_dirs.append(_stage_refs_pdfs(refs_pdfs, eval_dir))
    sources: list[tuple[RefsIndex, RefsResolver, dict[int, str]]] = []
    for idx, src_dir in enumerate(source_dirs, start=1):
        index = RefsIndex(eval_dir / f"measure_refs_{idx}.sqlite")
        RefsIndexer(index).sync(src_dir)
        resolver = RefsResolver(index, src_dir)
        sha_by_id = {doc.doc_id: doc.sha256 for doc in index.list_docs()}
        sources.append((index, resolver, sha_by_id))
    return sources


def _validate_manuscript(
    document: Document,
    entries_by_key: dict[str, int],
    candidates: Sequence[ClaimCandidate],
    primary_entry_langs: Sequence[str],
    sources: Sequence[tuple[RefsIndex, RefsResolver, dict[int, str]]],
    lang_cache: dict[tuple[int, int], str],
) -> dict[str, Any]:
    pdf_maps = [build_source_map(document, resolver) for _, resolver, _ in sources]
    cited_entries = sorted({syn_id - 1 for claim in candidates for syn_id in claim.doc_ids})
    keys_by_entry: dict[int, list[str]] = {}
    for entry_idx in cited_entries:
        keys_by_entry[entry_idx] = sorted(
            {
                key
                for claim in candidates
                for key in claim.keys
                if entries_by_key.get(key) == entry_idx
            }
        )

    terpetakan = 0
    agree = 0
    disagree = 0
    entry_auto = 0
    pdf_auto = 0
    conflict = 0
    matrix = _empty_matrix()

    for entry_idx in cited_entries:
        entry_keys = keys_by_entry[entry_idx]
        matches: list[tuple[int, int, str]] = []
        for src_idx, (_, _, sha_by_id) in enumerate(sources):
            pdf_map = pdf_maps[src_idx]
            for key in entry_keys:
                ref = pdf_map.get(key)
                if ref is not None and ref.category == "ok" and ref.doc_id is not None:
                    sha = sha_by_id.get(ref.doc_id, f"doc:{src_idx}:{ref.doc_id}")
                    matches.append((src_idx, ref.doc_id, sha))
        if not matches:
            continue
        terpetakan += 1
        unique_shas = {sha for _, _, sha in matches}
        if len(unique_shas) > 1:
            conflict += 1
        win_src_idx, win_doc_id, _ = matches[0]
        cache_key = (win_src_idx, win_doc_id)
        if cache_key not in lang_cache:
            index = sources[win_src_idx][0]
            lang_cache[cache_key] = detect_document_language(index.chunks_for_doc(win_doc_id))
        p_lang = lang_cache[cache_key]
        e_lang = primary_entry_langs[entry_idx]
        matrix[e_lang][p_lang] += 1
        if e_lang == AUTO:
            entry_auto += 1
        if p_lang == AUTO:
            pdf_auto += 1
        if e_lang != AUTO and p_lang != AUTO:
            if e_lang == p_lang:
                agree += 1
            else:
                disagree += 1

    total = len(cited_entries)
    return {
        "entri_dikutip": total,
        "terpetakan_ke_pdf": terpetakan,
        "coverage": _ratio(terpetakan, total),
        "coverage_count": f"{terpetakan}/{total}",
        "agree": agree,
        "disagree": disagree,
        "entry_auto": entry_auto,
        "pdf_auto": pdf_auto,
        "conflict": conflict,
        "matrix": matrix,
    }


def _aggregate_validation(per_ms: Sequence[dict[str, Any]]) -> dict[str, Any]:
    int_fields = (
        "entri_dikutip",
        "terpetakan_ke_pdf",
        "agree",
        "disagree",
        "entry_auto",
        "pdf_auto",
        "conflict",
    )
    totals = {field: 0 for field in int_fields}
    matrix = _empty_matrix()
    for item in per_ms:
        for field in int_fields:
            totals[field] += int(item[field])
        for e_lang in LANGS:
            for p_lang in LANGS:
                matrix[e_lang][p_lang] += int(item["matrix"][e_lang][p_lang])
    total = totals["entri_dikutip"]
    mapped = totals["terpetakan_ke_pdf"]
    return {
        **totals,
        "coverage": _ratio(mapped, total),
        "coverage_count": f"{mapped}/{total}",
        "matrix": matrix,
    }


def _fmt_pct(value: float | None, count_str: str) -> str:
    if value is None:
        return f"- ({count_str})"
    return f"{value * 100:.1f}% ({count_str})"


def _format_table(rows: Sequence[list[str]]) -> list[str]:
    if not rows:
        return []
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in rows]


def _print_terminal_report(payload: dict[str, Any], out_path: Path) -> None:
    params = payload["params"]
    primary_key = str(params["primary_min_words"])
    entry_min_words: list[int] = params["entry_min_words"]
    manuscripts: list[dict[str, Any]] = payload["manuscripts"]
    aggregate: dict[str, Any] = payload["aggregate"]

    print("== Ringkasan naskah ==")
    ms_rows = [["label", "format", "lang", "sitasi/entri", "kandidat", "terpilih", "error"]]
    for rec in manuscripts:
        if rec["error"] is not None:
            ms_rows.append([rec["label"], rec["format"], "-", "-", "-", "-", rec["error"]])
            continue
        c = rec["triage_counters"]
        n_cand = int(rec["groups"]["all"][primary_key]["n_claims"])
        n_sel = int(c.get("selected", 0))
        ms_rows.append(
            [
                rec["label"],
                rec["format"],
                rec["language"] or "auto",
                f"{rec['n_in_text_citations']}/{rec['n_bibliography_entries']}",
                str(n_cand),
                str(n_sel),
                "-",
            ]
        )
    print("\n".join(_format_table(ms_rows)))
    print()

    print(f"== Varian utama (entry_min_words={primary_key}, kelompok='selected') ==")
    pair_rows = [
        [
            "label",
            "claims",
            "pairs",
            "same",
            "cross",
            "unk",
            "cross_0n",
            "lower",
            "upper",
        ]
    ]
    for rec in manuscripts:
        if rec["error"] is not None:
            continue
        m = rec["groups"]["selected"][primary_key]
        pair_rows.append(
            [
                rec["label"],
                str(m["n_claims"]),
                str(m["n_pairs"]),
                str(m["same"]),
                str(m["cross"]),
                str(m["unknown"]),
                str(m["cross_no_neutral"]),
                _fmt_pct(m["lower"], m["lower_count"]),
                _fmt_pct(m["upper"], m["upper_count"]),
            ]
        )
    for scope in ("ALL", "DOCX"):
        m = aggregate[scope]["groups"]["selected"][primary_key]
        pair_rows.append(
            [
                scope,
                str(m["n_claims"]),
                str(m["n_pairs"]),
                str(m["same"]),
                str(m["cross"]),
                str(m["unknown"]),
                str(m["cross_no_neutral"]),
                _fmt_pct(m["lower"], m["lower_count"]),
                _fmt_pct(m["upper"], m["upper_count"]),
            ]
        )
    print("\n".join(_format_table(pair_rows)))
    print()

    print("== Sensitivitas entry_min_words (agregat='ALL', kelompok='selected') ==")
    sens_rows = [["min_words", "lower", "upper", "entri_id", "entri_en", "entri_auto"]]
    for mw in entry_min_words:
        mw_key = str(mw)
        m = aggregate["ALL"]["groups"]["selected"][mw_key]
        dist = aggregate["ALL"]["entry_lang_distribution"][mw_key]
        sens_rows.append(
            [
                mw_key,
                _fmt_pct(m["lower"], m["lower_count"]),
                _fmt_pct(m["upper"], m["upper_count"]),
                str(dist["id"]),
                str(dist["en"]),
                str(dist["auto"]),
            ]
        )
    print("\n".join(_format_table(sens_rows)))
    print()

    validation = payload["validation"]
    if validation is not None:
        print(f"== Validasi PDF (entry_min_words={primary_key}) ==")
        val_rows = [
            ["label", "coverage", "agree", "disagree", "entry_auto", "pdf_auto", "conflict"]
        ]
        for label, item in validation["per_manuscript"].items():
            val_rows.append(
                [
                    label,
                    _fmt_pct(item["coverage"], item["coverage_count"]),
                    str(item["agree"]),
                    str(item["disagree"]),
                    str(item["entry_auto"]),
                    str(item["pdf_auto"]),
                    str(item["conflict"]),
                ]
            )
        agg = validation["aggregate"]
        val_rows.append(
            [
                "ALL",
                _fmt_pct(agg["coverage"], agg["coverage_count"]),
                str(agg["agree"]),
                str(agg["disagree"]),
                str(agg["entry_auto"]),
                str(agg["pdf_auto"]),
                str(agg["conflict"]),
            ]
        )
        print("\n".join(_format_table(val_rows)))
        print("Matriks (baris=entry_lang, kolom=pdf_lang):")
        mat_rows = [["entry\\pdf", "id", "en", "auto"]]
        for e_lang in LANGS:
            mat_rows.append([e_lang, *(str(agg["matrix"][e_lang][p_lang]) for p_lang in LANGS)])
        print("\n".join(_format_table(mat_rows)))
        print()

    print(f"JSON: {out_path}")


def main(argv: Sequence[str] | None = None) -> int:
    """Titik masuk CLI; kode keluar 0 (sukses), 1 (semua gagal), atau 2 (masukan invalid)."""
    args = build_parser().parse_args(argv)
    try:
        entry_min_words = _validate_args(args)
    except InputError as exc:
        print(f"galat: {exc}", file=sys.stderr)
        return 2

    eval_dir: Path = args.eval_dir
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    out_path: Path = (
        args.out if args.out is not None else eval_dir / f"measure_markers_{stamp}.json"
    )
    refs_dirs: list[Path] = list(args.refs_dir or ())
    refs_pdfs: list[Path] = list(args.refs_pdf or ())
    use_validation = bool(refs_dirs or refs_pdfs)

    val_sources: list[tuple[RefsIndex, RefsResolver, dict[int, str]]] = []
    val_lang_cache: dict[tuple[int, int], str] = {}
    if use_validation:
        try:
            val_sources = _prepare_validation_sources(refs_dirs, refs_pdfs, eval_dir)
        except OSError as exc:
            print(f"galat: validasi PDF gagal: {exc}", file=sys.stderr)
            return 2

    manuscript_records: list[dict[str, Any]] = []
    ok_records: list[dict[str, Any]] = []
    val_per_ms: dict[str, dict[str, Any]] = {}

    for idx, path in enumerate(args.manuscript, start=1):
        label = f"M{idx}"
        fmt = path.suffix.lower().lstrip(".")
        try:
            document = select_parser(path).parse(path, args.lang)
        except Exception as exc:
            manuscript_records.append(
                {
                    "label": label,
                    "source_file": path.name,
                    "format": fmt,
                    "language": None,
                    "n_in_text_citations": 0,
                    "n_bibliography_entries": 0,
                    "error": type(exc).__name__,
                    "triage_counters": {},
                    "entry_lang_distribution": {},
                    "groups": {},
                }
            )
            continue

        entries_by_key, source_map = _build_synthetic_source_map(document)
        counters = {key: 0 for key in COUNTER_KEYS}
        counters.update(analyze_claims(document, source_map, None).counters)
        candidates = extract_claims(document, source_map, thresholds={})
        selected, not_selected = triage(candidates, max_claims=args.max_claims)
        counters["selected"] = len(selected)
        counters["not_selected_max_claims"] = not_selected

        claim_cache: dict[tuple[int, int], tuple[str, bool]] = {
            (c.paragraph_index, c.char_start): (
                claim_language(c),
                len(neutral_query_tokens(c)) > 0,
            )
            for c in candidates
        }

        entry_langs_by_mw: dict[int, list[str]] = {}
        entry_lang_dist: dict[str, dict[str, int]] = {}
        for mw in entry_min_words:
            langs = [entry_language(entry, mw) for entry in document.bibliography_entries]
            entry_langs_by_mw[mw] = langs
            dist = _empty_entry_lang_dist()
            for lang_code in langs:
                dist[lang_code] += 1
            dist["total"] = len(langs)
            entry_lang_dist[str(mw)] = dist

        groups: dict[str, dict[str, Any]] = {"selected": {}, "all": {}}
        for mw in entry_min_words:
            mw_key = str(mw)
            groups["selected"][mw_key] = _measure_group(
                selected, entry_langs_by_mw[mw], claim_cache, include_locations=True
            )
            groups["all"][mw_key] = _measure_group(
                candidates, entry_langs_by_mw[mw], claim_cache, include_locations=True
            )

        record: dict[str, Any] = {
            "label": label,
            "source_file": path.name,
            "format": fmt,
            "language": document.language,
            "n_in_text_citations": len(document.in_text_citations),
            "n_bibliography_entries": len(document.bibliography_entries),
            "error": None,
            "triage_counters": counters,
            "entry_lang_distribution": entry_lang_dist,
            "groups": groups,
        }
        manuscript_records.append(record)
        ok_records.append(record)

        if use_validation:
            val_per_ms[label] = _validate_manuscript(
                document,
                entries_by_key,
                candidates,
                entry_langs_by_mw[args.primary_min_words],
                val_sources,
                val_lang_cache,
            )

    docx_records = [rec for rec in ok_records if rec["format"] == "docx"]
    validation_payload: dict[str, Any] | None = None
    if use_validation:
        validation_payload = {
            "primary_min_words": args.primary_min_words,
            "per_manuscript": val_per_ms,
            "aggregate": _aggregate_validation(list(val_per_ms.values())),
        }

    payload: dict[str, Any] = {
        "version": 1,
        "generated_utc": stamp,
        "params": {
            "lang": args.lang,
            "max_claims": args.max_claims,
            "entry_min_words": entry_min_words,
            "primary_min_words": args.primary_min_words,
        },
        "manuscripts": manuscript_records,
        "aggregate": {
            "ALL": _aggregate_scope(ok_records, entry_min_words),
            "DOCX": _aggregate_scope(docx_records, entry_min_words),
        },
        "validation": validation_payload,
        "notes": list(VALIDITY_NOTES),
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _print_terminal_report(payload, out_path)
    return 0 if ok_records else 1


if __name__ == "__main__":
    raise SystemExit(main())
