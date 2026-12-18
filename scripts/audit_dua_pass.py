"""Audit dua-pass: baseline penuh + SIM-* dari korpus tambahan, digabung ke satu laporan.

Pembungkus tipis di atas ``naskah-lint check`` (tidak mengubah kode inti, tidak mengimpor
``naskah_lint``). Dua kali menjalankan CLI:

* Pass A (``baseline``): ``--refs-dir`` + ``--index-db`` baseline, semua analyzer sesuai flag
  pengguna (``--profile``, ``--lang``, ``--online``, ``--title-search``, ``--abstract-grounding``,
  ``--semantic``). Seluruh temuan diberi ``ref_pool: "baseline"``.
* Pass B (``teman``): folder dan indeks korpus tambahan, SELALU 100% lokal. Flag jaringan atau
  semantik tidak pernah diteruskan. Hanya temuan ``SIM-*`` (similarity) yang diambil dan diberi
  ``ref_pool: "teman"``. Temuan grounding/claim dari pass ini sengaja dibuang karena PDF teman
  bukan sumber yang Anda sitasi.

Contoh::

    python scripts/audit_dua_pass.py drafts/skripsi.docx --profile skripsi --lang id
    python scripts/audit_dua_pass.py draf.md --online --out drafts/hasil.json

Catatan privasi: ``evidence.source_snippet`` temuan ``teman`` berisi cuplikan PDF milik orang
lain. Simpan keluaran di folder yang di-ignore git (bawaan: ``drafts/``) dan jangan dibagikan.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.markup import escape
from rich.table import Table

SCHEMA_VERSION = 1
POOL_BASELINE = "baseline"
POOL_TEMAN = "teman"
SIM_PREFIX = "SIM-"
SEVERITY_ORDER = ("critical", "error", "warning", "info")

DEFAULT_REFS_BASELINE = Path("drafts/corpus")
DEFAULT_INDEX_BASELINE = Path(".naskah-lint/refs.sqlite")
DEFAULT_REFS_TEMAN = Path("drafts/corpus_teman")
DEFAULT_INDEX_TEMAN = Path(".naskah-lint/refs_teman.sqlite")

# Flag yang tidak boleh muncul di pass B (jaringan, semantik, atau cache verifikasi online).
FORBIDDEN_PASS_B_FLAGS = frozenset(
    {"--online", "--title-search", "--abstract-grounding", "--semantic", "--cache-db"}
)


class ScriptError(RuntimeError):
    """Kesalahan yang dilaporkan ke pengguna tanpa traceback."""


def build_parser() -> argparse.ArgumentParser:
    """Bangun parser argumen skrip."""
    parser = argparse.ArgumentParser(
        prog="audit_dua_pass",
        description="Audit dua-pass naskah-lint: baseline penuh + SIM-* korpus teman.",
    )
    parser.add_argument("manuscript", type=Path, help="Naskah (.md, .docx, atau .pdf).")
    parser.add_argument("--profile", "-p", default="skripsi")
    parser.add_argument("--lang", "-l", default="auto", choices=("auto", "id", "en"))
    parser.add_argument("--rules-dir", type=Path, default=None)
    parser.add_argument("--refs-dir", type=Path, default=DEFAULT_REFS_BASELINE)
    parser.add_argument("--index-db", type=Path, default=DEFAULT_INDEX_BASELINE)
    parser.add_argument("--refs-dir-teman", type=Path, default=DEFAULT_REFS_TEMAN)
    parser.add_argument("--index-db-teman", type=Path, default=DEFAULT_INDEX_TEMAN)
    parser.add_argument("--online", action="store_true", help="Hanya pass A.")
    parser.add_argument("--title-search", action="store_true", help="Hanya pass A.")
    parser.add_argument("--abstract-grounding", action="store_true", help="Hanya pass A.")
    parser.add_argument("--semantic", action="store_true", help="Hanya pass A.")
    parser.add_argument("--cache-db", type=Path, default=None, help="Hanya pass A.")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Path JSON gabungan. Bawaan: drafts/<nama-naskah>-dua-pass.json",
    )
    return parser


def _cli_base(
    args: argparse.Namespace, refs_dir: Path, index_db: Path, json_path: Path
) -> list[str]:
    """Argumen ``check`` yang dipakai bersama kedua pass."""
    cmd = [
        sys.executable,
        "-m",
        "naskah_lint.cli",
        "check",
        str(args.manuscript),
        "--profile",
        args.profile,
        "--lang",
        args.lang,
        "--refs-dir",
        str(refs_dir),
        "--index-db",
        str(index_db),
        "--json",
        str(json_path),
    ]
    if args.rules_dir is not None:
        cmd += ["--rules-dir", str(args.rules_dir)]
    return cmd


def build_pass_a_command(args: argparse.Namespace, json_path: Path) -> list[str]:
    """Perintah pass A: seluruh flag pengguna diteruskan."""
    cmd = _cli_base(args, args.refs_dir, args.index_db, json_path)
    for flag, enabled in (
        ("--online", args.online),
        ("--title-search", args.title_search),
        ("--abstract-grounding", args.abstract_grounding),
        ("--semantic", args.semantic),
    ):
        if enabled:
            cmd.append(flag)
    if args.cache_db is not None:
        cmd += ["--cache-db", str(args.cache_db)]
    return cmd


def build_pass_b_command(args: argparse.Namespace, json_path: Path) -> list[str]:
    """Perintah pass B: hanya flag lokal, apa pun yang diminta pengguna untuk pass A."""
    cmd = _cli_base(args, args.refs_dir_teman, args.index_db_teman, json_path)
    leaked = FORBIDDEN_PASS_B_FLAGS.intersection(cmd)
    if leaked:  # pertahanan berlapis: tidak boleh terjadi
        raise ScriptError(f"Pass B tidak boleh memakai flag: {', '.join(sorted(leaked))}")
    return cmd


def validate_paths(args: argparse.Namespace) -> None:
    """Pastikan input ada dan korpus baseline tidak bercampur dengan korpus teman."""
    if not args.manuscript.is_file():
        raise ScriptError(f"File naskah tidak ditemukan: {args.manuscript}")
    for label, folder in (("baseline", args.refs_dir), ("teman", args.refs_dir_teman)):
        if not folder.is_dir():
            raise ScriptError(f"Folder referensi {label} tidak ditemukan: {folder}")
    if args.refs_dir.resolve() == args.refs_dir_teman.resolve():
        raise ScriptError("--refs-dir dan --refs-dir-teman tidak boleh folder yang sama.")
    if args.index_db.resolve() == args.index_db_teman.resolve():
        raise ScriptError(
            "--index-db dan --index-db-teman tidak boleh sama: sinkronisasi indeks akan "
            "menghapus entri korpus lain (satu --index-db per --refs-dir)."
        )


def _run_cli(cmd: list[str]) -> None:
    """Jalankan satu pass. stdout (laporan terminal) dibuang, stderr (progres) diteruskan."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        cmd,
        stdout=subprocess.DEVNULL,
        env=env,
        check=False,
    )
    if result.returncode != 0:
        raise ScriptError(f"Perintah gagal (exit {result.returncode}): {' '.join(cmd[3:6])} ...")


def _load_report(path: Path) -> dict[str, Any]:
    """Baca JSON laporan hasil ``check --json``."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ScriptError(f"Laporan JSON tidak terbaca: {path} ({exc})") from exc
    if not isinstance(data, dict) or not isinstance(data.get("issues"), list):
        raise ScriptError(f"Format laporan JSON tidak dikenali: {path}")
    return data


def _severity_rank(value: str) -> int:
    """Urutan keparahan (kecil = lebih berat)."""
    return SEVERITY_ORDER.index(value) if value in SEVERITY_ORDER else len(SEVERITY_ORDER)


def _tag(issue: dict[str, Any], pool: str) -> dict[str, Any]:
    """Salinan temuan dengan field ``ref_pool``."""
    return {**issue, "ref_pool": pool}


def _paragraph(issue: dict[str, Any]) -> int:
    loc = issue.get("location") or {}
    value = loc.get("paragraph_index")
    return int(value) if isinstance(value, int) else 10**9


def merge_reports(
    report_a: dict[str, Any],
    report_b: dict[str, Any],
    meta: dict[str, Any],
) -> dict[str, Any]:
    """Gabungkan dua laporan JSON ``check`` menjadi satu laporan beretiket ``ref_pool``."""
    issues_a = [_tag(i, POOL_BASELINE) for i in report_a["issues"]]
    all_b = list(report_b["issues"])
    kept_b = [
        _tag(i, POOL_TEMAN)
        for i in all_b
        if str(i.get("rule_id", "")).startswith(SIM_PREFIX)
    ]
    merged = sorted(
        issues_a + kept_b,
        key=lambda i: (_severity_rank(str(i.get("severity", ""))), _paragraph(i)),
    )
    summary = {
        "total_issues": len(merged),
        "by_pool": dict(Counter(i["ref_pool"] for i in merged)),
        "by_severity": dict(Counter(str(i.get("severity")) for i in merged)),
        "by_category": dict(Counter(str(i.get("category")) for i in merged)),
        "by_rule": dict(sorted(Counter(str(i.get("rule_id")) for i in merged).items())),
    }
    return {
        "wrapper": {"name": "audit_dua_pass", "schema_version": SCHEMA_VERSION},
        "generated_at": datetime.now(UTC).isoformat(),
        "tool_version": report_a.get("tool_version"),
        **meta,
        "passes": {
            POOL_BASELINE: {
                **meta["passes"][POOL_BASELINE],
                "issues_total": len(report_a["issues"]),
                "issues_kept": len(issues_a),
                "notes": report_a.get("notes", []),
            },
            POOL_TEMAN: {
                **meta["passes"][POOL_TEMAN],
                "issues_total": len(all_b),
                "issues_kept": len(kept_b),
                "issues_dropped": len(all_b) - len(kept_b),
                "kept_rule_prefix": SIM_PREFIX,
                "notes": report_b.get("notes", []),
            },
        },
        "summary": summary,
        "issues": merged,
        "notes": [
            f"Pool '{POOL_TEMAN}' hanya mengambil temuan {SIM_PREFIX}* (similarity). Temuan "
            "lain dari pass itu dibuang karena PDF teman bukan sumber yang Anda sitasi.",
            f"evidence.source_snippet pada temuan '{POOL_TEMAN}' memuat cuplikan PDF milik "
            "orang lain. Jangan bagikan berkas ini.",
        ],
    }


def render_summary(console: Console, merged: dict[str, Any], out_path: Path) -> None:
    """Cetak ringkasan terminal dari laporan gabungan."""
    passes = merged["passes"]
    table = Table(title="Audit dua-pass", show_lines=False)
    for column in ("Pool", "Korpus", "Temuan total", "Dipakai"):
        table.add_column(column)
    for pool in (POOL_BASELINE, POOL_TEMAN):
        info = passes[pool]
        table.add_row(
            pool,
            escape(str(info["refs_dir"])),
            str(info["issues_total"]),
            str(info["issues_kept"]),
        )
    console.print(table)
    summary = merged["summary"]
    by_sev = summary["by_severity"]
    console.print(
        "Keparahan: "
        + ", ".join(f"{s}={by_sev.get(s, 0)}" for s in SEVERITY_ORDER)
        + f" | total={summary['total_issues']}"
    )
    console.print(
        "Per aturan: "
        + (", ".join(f"{k}={v}" for k, v in summary["by_rule"].items()) or "-")
    )
    teman = [i for i in merged["issues"] if i["ref_pool"] == POOL_TEMAN]
    if teman:
        detail = Table(title=f"Temuan {SIM_PREFIX}* dari korpus teman")
        for column in ("Aturan", "Level", "Lokasi", "Skor", "Berkas"):
            detail.add_column(column)
        for issue in teman:
            loc = issue.get("location") or {}
            ev = issue.get("evidence") or {}
            para = loc.get("paragraph_index")
            score = ev.get("similarity")
            detail.add_row(
                str(issue.get("rule_id")),
                str(issue.get("severity")),
                f"paragraf {para + 1}" if isinstance(para, int) else "-",
                f"{score:.2f}" if isinstance(score, int | float) else "-",
                escape(str(ev.get("source_file", "-"))),
            )
        console.print(detail)
    else:
        console.print(f"Tidak ada temuan {SIM_PREFIX}* dari korpus teman.")
    console.print(f"JSON gabungan: [bold]{escape(str(out_path))}[/bold]")
    console.print(
        "[yellow]Jangan bagikan berkas ini:[/yellow] temuan 'teman' memuat cuplikan PDF orang lain."
    )


def run(args: argparse.Namespace, console: Console | None = None) -> Path:
    """Jalankan kedua pass, tulis JSON gabungan, dan kembalikan path keluaran."""
    console = console or Console()
    validate_paths(args)
    out_path: Path = args.out or Path("drafts") / f"{args.manuscript.stem}-dua-pass.json"
    with tempfile.TemporaryDirectory(prefix="naskah-dua-pass-") as tmp:
        json_a = Path(tmp) / "pass_a.json"
        json_b = Path(tmp) / "pass_b.json"
        cmd_a = build_pass_a_command(args, json_a)
        cmd_b = build_pass_b_command(args, json_b)
        console.print(f"[bold]Pass A[/bold] ({POOL_BASELINE}): {escape(str(args.refs_dir))}")
        _run_cli(cmd_a)
        console.print(
            f"[bold]Pass B[/bold] ({POOL_TEMAN}, lokal): {escape(str(args.refs_dir_teman))}"
        )
        _run_cli(cmd_b)
        report_a = _load_report(json_a)
        report_b = _load_report(json_b)
    meta: dict[str, Any] = {
        "manuscript": str(args.manuscript),
        "profile": args.profile,
        "lang": args.lang,
        "passes": {
            POOL_BASELINE: {
                "refs_dir": str(args.refs_dir),
                "index_db": str(args.index_db),
                "flags": [
                    f
                    for f, on in (
                        ("--online", args.online),
                        ("--title-search", args.title_search),
                        ("--abstract-grounding", args.abstract_grounding),
                        ("--semantic", args.semantic),
                    )
                    if on
                ],
            },
            POOL_TEMAN: {
                "refs_dir": str(args.refs_dir_teman),
                "index_db": str(args.index_db_teman),
                "flags": [],
            },
        },
    }
    merged = merge_reports(report_a, report_b, meta)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    render_summary(console, merged, out_path)
    return out_path


def main(argv: list[str] | None = None) -> int:
    """Titik masuk skrip. Kembalikan 0 bila sukses, 1 bila gagal."""
    args = build_parser().parse_args(argv)
    try:
        run(args)
    except ScriptError as exc:
        Console(stderr=True).print(f"[red]Error:[/red] {escape(str(exc))}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
