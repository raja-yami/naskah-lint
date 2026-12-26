"""Typer CLI entry point for naskah-lint."""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape

from naskah_lint import __version__
from naskah_lint.config import list_profiles, resolve_rules_dir
from naskah_lint.pipeline import (
    UnsupportedFormatError,
    run_check,
    run_index_refs,
    run_refs_status,
    run_verify_refs,
)
from naskah_lint.reporters.html_report import HtmlReporter
from naskah_lint.reporters.json_report import JsonReporter
from naskah_lint.reporters.refs_terminal import render_status, render_sync
from naskah_lint.reporters.terminal import TerminalReporter
from naskah_lint.storage.cache import DEFAULT_CACHE_PATH
from naskah_lint.storage.refs_index import DEFAULT_REFS_INDEX_PATH

app = typer.Typer(
    name="naskah-lint",
    help=(
        "Local-first academic writing quality linter & reference verification tool "
        "untuk naskah Bahasa Indonesia dan Inggris."
    ),
    no_args_is_help=True,
    add_completion=False,
)
console = Console()
err_console = Console(stderr=True)

NOT_IMPLEMENTED_EXIT = 2


def _safe_stdio() -> None:
    """Avoid UnicodeEncodeError on legacy Windows code pages by replacing bad characters."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            with contextlib.suppress(OSError, ValueError):
                reconfigure(errors="replace")


def _version_callback(value: bool) -> None:
    """Print version and exit when --version is passed."""
    if value:
        console.print(f"naskah-lint v{__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="Tampilkan versi naskah-lint lalu keluar.",
    ),
) -> None:
    """naskah-lint: Audit kualitas tulisan akademik dan verifikasi referensi lokal."""
    _safe_stdio()


@app.command()
def check(
    manuscript: Path = typer.Argument(
        ...,
        help="Path ke file naskah. Didukung: .md, .docx, dan .pdf.",
    ),
    profile: str = typer.Option(
        "skripsi",
        "--profile",
        "-p",
        help="Profil aturan: laporan_praktikum, makalah, atau skripsi.",
    ),
    lang: str = typer.Option(
        "auto",
        "--lang",
        "-l",
        help="Batasi aturan ke satu bahasa (id atau en). 'auto' memakai semua aturan profil.",
    ),
    html: Path | None = typer.Option(
        None,
        "--html",
        help="Simpan laporan HTML mandiri (satu file, tanpa CDN) ke path ini.",
    ),
    json_path: Path | None = typer.Option(
        None,
        "--json",
        help="Simpan laporan JSON ke path ini.",
    ),
    rules_dir: Path | None = typer.Option(
        None,
        "--rules-dir",
        help="Folder aturan YAML. Bawaan: ./rules, lalu folder rules di repositori.",
    ),
    refs_dir: Path | None = typer.Option(
        None,
        "--refs-dir",
        "-r",
        help=(
            "[Aktif untuk source_grounding dan similarity] Folder PDF referensi lokal. Indeks "
            "disinkronkan otomatis dan inkremental (berkas yang tidak berubah dilewati). Kutipan "
            "langsung (GROUND-003) dan angka (GROUND-004) pada kalimat bersitasi dicocokkan ke "
            "PDF sumbernya; kemiripan teks (SIM-002, maks. WARNING) dihitung terhadap semua PDF "
            "di folder ini, disitir atau tidak. 100% lokal, hanya petunjuk untuk ditinjau. "
            "Tanpa flag ini folder tidak dibaca (v0.3)."
        ),
    ),
    refs_index_db: Path = typer.Option(
        DEFAULT_REFS_INDEX_PATH,
        "--index-db",
        help="Path indeks SQLite korpus lokal yang dipakai bersama --refs-dir.",
    ),
    online: bool = typer.Option(
        False,
        "--online",
        help=(
            "Verifikasi DOI ke Crossref & OpenAlex (cache SQLite lokal). Entri tanpa DOI "
            "hanya dicari judulnya bila ditambah --title-search."
        ),
    ),
    cache_db: Path = typer.Option(
        DEFAULT_CACHE_PATH,
        "--cache-db",
        help="Path file cache SQLite lokal.",
    ),
    title_search: bool = typer.Option(
        False,
        "--title-search",
        help=(
            "Cari judul entri TANPA DOI ke Crossref/OpenAlex (butuh --online; bawaan mati, "
            "maks. 25 pencarian per run, kecocokan ketat, temuan paling tinggi WARNING). "
            "Tanpa flag ini entri tanpa DOI tidak dikirim ke jaringan."
        ),
    ),
    abstract_grounding: bool = typer.Option(
        False,
        "--abstract-grounding",
        help=(
            "[Kalibrasi, semua INFO] Aktifkan GROUND-002 untuk run ini tanpa mengubah profil. "
            "Tanpa --online hanya memakai abstrak di cache lokal. Hanya entri ber-DOI."
        ),
    ),
    export_handoff: Path | None = typer.Option(
        None,
        "--export-handoff",
        rich_help_panel="Ekspor offline",
        metavar="DIR",
        help="Ekspor tiga berkas handoff v1 ke direktori baru atau kosong, hanya offline.",
    ),
    max_claims: int = typer.Option(
        40,
        "--max-claims",
        rich_help_panel="Ekspor offline",
        min=0,
        help="Batas klaim ekspor setelah filter (0 = semua).",
    ),
    strict_privacy: bool = typer.Option(
        False,
        "--strict-privacy",
        rich_help_panel="Ekspor offline",
        help="Tolak ekspor bila teks sumber memuat path lokal.",
    ),
    semantic: bool = typer.Option(
        False,
        "--semantic",
        help="[Belum aktif] Audit klaim semantik via LLM lokal (v0.4).",
    ),
) -> None:
    """Audit naskah: anti-AI slop, sinkronisasi sitasi, audit draf mandiri, dan bibliografi."""
    if export_handoff is None:
        if max_claims != 40 or strict_privacy:
            raise typer.BadParameter(
                "--max-claims dan --strict-privacy memerlukan --export-handoff."
            )
    else:
        if online or semantic:
            raise typer.BadParameter("Gunakan mode offline tanpa --online atau --semantic.")
        for output in (html, json_path, cache_db, refs_index_db):
            if output and output.resolve().is_relative_to(export_handoff.resolve()):
                raise typer.BadParameter("Laporan dan cache harus di luar paket handoff.")
    if not manuscript.is_file():
        err_console.print(f"[red]Error:[/red] File naskah tidak ditemukan: {manuscript}")
        raise typer.Exit(code=1)
    if lang not in {"auto", "id", "en"}:
        err_console.print("[red]Error:[/red] --lang harus 'auto', 'id', atau 'en'.")
        raise typer.Exit(code=1)

    if semantic:
        err_console.print(
            "[yellow]Peringatan:[/yellow] --semantic belum diimplementasikan (roadmap v0.4). "
            "Flag diabaikan."
        )
    if refs_dir is not None and not refs_dir.is_dir():
        err_console.print(
            f"[red]Error:[/red] Folder referensi tidak ditemukan: {refs_dir}. "
            "Buat folder dan isi dengan PDF, atau jalankan 'init'."
        )
        raise typer.Exit(code=1)

    def progress(done: int, total: int, name: str) -> None:
        err_console.print(f"[dim]({done}/{total}) mengindeks {escape(name)}[/dim]")

    try:
        _document, report = run_check(
            manuscript,
            profile,
            rules_dir,
            lang,
            online=online,
            cache_db=cache_db,
            abstract_grounding=abstract_grounding,
            title_search=title_search,
            refs_dir=refs_dir,
            refs_index_db=refs_index_db,
            on_refs_progress=progress if export_handoff is None else None,
            export_handoff=export_handoff,
            export_max_claims=max_claims,
            strict_privacy=strict_privacy,
        )
    except FileNotFoundError as exc:
        available = ", ".join(list_profiles(resolve_rules_dir(rules_dir))) or "-"
        err_console.print(f"[red]Error:[/red] {exc}\nProfil tersedia: {available}")
        raise typer.Exit(code=1) from exc
    except UnsupportedFormatError as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    except NotImplementedError as exc:
        err_console.print(
            f"[yellow]Belum tersedia:[/yellow] {exc} "
            "Gunakan file .md, .docx, atau .pdf untuk saat ini."
        )
        raise typer.Exit(code=NOT_IMPLEMENTED_EXIT) from exc
    except ValueError as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if export_handoff is None:
        TerminalReporter(console).render(report)
    else:
        console.print("Ekspor handoff selesai. Periksa privacy_warnings sebelum berbagi.")

    if html is not None:
        HtmlReporter().write(report, html)
        console.print(f"Laporan HTML disimpan di: [bold]{html}[/bold]")
    if json_path is not None:
        JsonReporter().write(report, json_path)
        console.print(f"Laporan JSON disimpan di: [bold]{json_path}[/bold]")


@app.command("verify-refs")
def verify_refs(
    refs_dir: Path = typer.Option(
        Path("refs"),
        "--refs-dir",
        "-r",
        help=(
            "[BELUM AKTIF, folder TIDAK dibaca] Folder PDF referensi asli (roadmap v0.3). "
            "Untuk mengindeks folder ini gunakan 'index-refs'."
        ),
    ),
    manuscript: Path | None = typer.Option(
        None,
        "--manuscript",
        "-m",
        help="Naskah yang daftar pustakanya akan diverifikasi.",
    ),
    online: bool = typer.Option(False, "--online", help="Cek DOI ke Crossref & OpenAlex."),
    title_search: bool = typer.Option(
        False,
        "--title-search",
        help="Cari judul entri tanpa DOI (butuh --online; bawaan mati, maks. 25 per run).",
    ),
    cache_db: Path = typer.Option(
        DEFAULT_CACHE_PATH,
        "--cache-db",
        help="Path file cache SQLite lokal.",
    ),
) -> None:
    """Verifikasi metadata daftar pustaka naskah (cache lokal & Crossref/OpenAlex)."""
    if manuscript is None:
        err_console.print(
            "[yellow]Catatan:[/yellow] Pencocokan isi PDF di ./refs/ belum aktif (roadmap v0.3).\n"
            "Untuk memverifikasi metadata daftar pustaka (DOI/judul/tahun/penulis) via cache "
            "lokal dan Crossref/OpenAlex, sertakan opsi [bold]--manuscript <file>[/bold] "
            "(dan tambahkan [bold]--online[/bold] bila ingin kueri jaringan)."
        )
        raise typer.Exit(code=NOT_IMPLEMENTED_EXIT)

    if not manuscript.is_file():
        err_console.print(f"[red]Error:[/red] File naskah tidak ditemukan: {manuscript}")
        raise typer.Exit(code=1)

    try:
        _document, report = run_verify_refs(
            manuscript,
            online=online,
            cache_db=cache_db,
            refs_dir=refs_dir,
            title_search=title_search,
        )
    except UnsupportedFormatError as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    except NotImplementedError as exc:
        err_console.print(
            f"[yellow]Belum tersedia:[/yellow] {exc} "
            "Gunakan file .md, .docx, atau .pdf untuk saat ini."
        )
        raise typer.Exit(code=NOT_IMPLEMENTED_EXIT) from exc

    TerminalReporter(console).render(report)


@app.command("index-refs")
def index_refs(
    refs_dir: Path = typer.Option(
        Path("refs"),
        "--refs-dir",
        "-r",
        help="Folder PDF referensi yang diindeks (rekursif, 100% lokal).",
    ),
    index_db: Path = typer.Option(
        DEFAULT_REFS_INDEX_PATH,
        "--index-db",
        help="Path indeks SQLite korpus lokal (terpisah dari cache Crossref/OpenAlex).",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Indeks ulang semua PDF walau ukuran/waktu ubah/hash tidak berubah.",
    ),
) -> None:
    """Bangun atau perbarui indeks teks PDF di ./refs/ (inkremental, tanpa jaringan, tanpa OCR)."""

    def progress(done: int, total: int, name: str) -> None:
        err_console.print(f"[dim]({done}/{total}) mengindeks {escape(name)}[/dim]")

    try:
        result, stats = run_index_refs(refs_dir, index_db, force=force, on_progress=progress)
    except FileNotFoundError as exc:
        err_console.print(
            f"[red]Error:[/red] {exc} Buat folder dan isi dengan PDF, atau jalankan 'init'."
        )
        raise typer.Exit(code=1) from exc
    render_sync(console, result, stats)
    console.print(
        "[yellow]Catatan:[/yellow] indeks ini dipakai oleh 'check --refs-dir' (disinkronkan "
        "otomatis di sana), belum oleh 'verify-refs'. Pemeriksaan rumus belum tersedia "
        "(roadmap)."
    )


@app.command("refs-status")
def refs_status(
    refs_dir: Path = typer.Option(
        Path("refs"),
        "--refs-dir",
        "-r",
        help="Folder PDF referensi (untuk membandingkan isi folder dengan indeks).",
    ),
    index_db: Path = typer.Option(
        DEFAULT_REFS_INDEX_PATH,
        "--index-db",
        help="Path indeks SQLite korpus lokal.",
    ),
    manuscript: Path | None = typer.Option(
        None,
        "--manuscript",
        "-m",
        help="Petakan daftar pustaka naskah ini ke dokumen di indeks (index.yaml/DOI/judul/nama).",
    ),
) -> None:
    """Tampilkan status indeks ./refs/ (hanya baca) dan, opsional, pemetaan daftar pustaka."""
    if manuscript is not None and not manuscript.is_file():
        err_console.print(f"[red]Error:[/red] File naskah tidak ditemukan: {manuscript}")
        raise typer.Exit(code=1)
    try:
        status = run_refs_status(refs_dir, index_db, manuscript=manuscript)
    except FileNotFoundError as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    except UnsupportedFormatError as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    except NotImplementedError as exc:
        err_console.print(f"[yellow]Belum tersedia:[/yellow] {exc}")
        raise typer.Exit(code=NOT_IMPLEMENTED_EXIT) from exc
    render_status(console, status)


@app.command()
def init(
    target_dir: Path = typer.Argument(
        Path("."),
        help="Direktori kerja proyek naskah mahasiswa.",
    ),
    profile: str = typer.Option(
        "skripsi",
        "--profile",
        "-p",
        help="Profil bawaan yang akan ditulis ke konfigurasi lokal.",
    ),
) -> None:
    """Siapkan folder kerja lokal (./refs/ dan file konfigurasi awal)."""
    refs_path = target_dir / "refs"
    refs_path.mkdir(parents=True, exist_ok=True)

    config_file = target_dir / ".naskah-lint.yaml"
    if not config_file.exists():
        config_file.write_text(
            f"# Konfigurasi lokal naskah-lint\nprofile: {profile}\n"
            "language: id\nrefs_dir: ./refs\n",
            encoding="utf-8",
        )

    console.print(
        f"[green]Selesai.[/green] Direktori referensi siap di [bold]{refs_path}[/bold] "
        f"dan konfigurasi awal dibuat di [bold]{config_file}[/bold]. "
        "(Catatan: .naskah-lint.yaml belum dibaca oleh 'check'; gunakan flag CLI.)"
    )


if __name__ == "__main__":
    app()
