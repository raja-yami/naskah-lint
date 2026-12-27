"""Typer CLI entry point for naskah-lint."""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape

from naskah_lint import __version__
from naskah_lint.config import (
    DEFAULT_SEMANTIC_DB_PATH,
    DEFAULT_SEMANTIC_MAX_CLAIMS,
    DEFAULT_SEMANTIC_TIMEOUT,
    SemanticOptions,
    list_profiles,
    resolve_rules_dir,
)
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
        help="Folder aturan YAML. Bawaan: ./rules (jika ada), lalu aturan bawaan package.",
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
    semantic: bool = typer.Option(
        False,
        "--semantic",
        help=(
            "Audit klaim semantik (CLAIM-*): membandingkan kalimat bersitasi dengan potongan PDF "
            "sumber memakai LLM, lalu memberi pertanyaan Sokratik untuk memeriksa sumber sendiri. "
            "Butuh --refs-dir. Bawaan LLM lokal (Ollama); tanpa flag ini tidak ada panggilan LLM."
        ),
    ),
    semantic_provider: str = typer.Option(
        "ollama",
        "--semantic-provider",
        help="Penyedia LLM untuk --semantic: 'ollama' (bawaan) atau 'openai' (OpenAI-compatible).",
    ),
    semantic_model: str | None = typer.Option(
        None,
        "--semantic-model",
        help="Nama model. Bawaan 'llama3.1:8b' untuk ollama; wajib diisi untuk openai.",
    ),
    semantic_base_url: str | None = typer.Option(
        None,
        "--semantic-base-url",
        help=(
            "Endpoint LLM. Bawaan: http://localhost:11434 (ollama) atau "
            "http://localhost:1234/v1 (openai). Kunci API dibaca dari env "
            "NASKAH_LINT_LLM_API_KEY, tidak pernah dari argumen."
        ),
    ),
    semantic_allow_remote: bool = typer.Option(
        False,
        "--semantic-allow-remote",
        help=(
            "Izinkan endpoint non-localhost. Kalimat klaim dan potongan PDF sumber akan "
            "TERKIRIM ke server itu; tanpa flag ini endpoint remote ditolak."
        ),
    ),
    max_claims: int = typer.Option(
        DEFAULT_SEMANTIC_MAX_CLAIMS,
        "--max-claims",
        min=1,
        help="Maks. klaim bersitasi yang dinilai oleh --semantic (hemat waktu dan kredit API).",
    ),
    semantic_timeout: float = typer.Option(
        DEFAULT_SEMANTIC_TIMEOUT,
        "--semantic-timeout",
        min=1.0,
        help=(
            "Batas waktu (detik) per panggilan LLM. Timeout atau galat endpoint menjadikan "
            "klaim itu ABSTAIN, bukan menghentikan audit."
        ),
    ),
    semantic_db: Path = typer.Option(
        DEFAULT_SEMANTIC_DB_PATH,
        "--semantic-db",
        help="Path cache SQLite vonis semantik (dipakai bersama --semantic).",
    ),
    report_lang: str = typer.Option(
        "id",
        "--report-lang",
        help=(
            "Bahasa tampilan laporan terminal dan HTML: 'id' (bawaan) atau 'en'. Dengan 'en', "
            "temuan CLAIM-* juga memakai prompt penilai berbahasa Inggris (cjv3-en)."
        ),
    ),
) -> None:
    """Audit naskah: anti-AI slop, sinkronisasi sitasi, audit draf mandiri, dan bibliografi."""
    if not manuscript.is_file():
        err_console.print(f"[red]Error:[/red] File naskah tidak ditemukan: {manuscript}")
        raise typer.Exit(code=1)
    if lang not in {"auto", "id", "en"}:
        err_console.print("[red]Error:[/red] --lang harus 'auto', 'id', atau 'en'.")
        raise typer.Exit(code=1)

    if report_lang not in {"id", "en"}:
        err_console.print("[red]Error:[/red] --report-lang harus 'id' atau 'en'.")
        raise typer.Exit(code=1)
    if semantic_provider not in {"ollama", "openai"}:
        err_console.print("[red]Error:[/red] --semantic-provider harus 'ollama' atau 'openai'.")
        raise typer.Exit(code=1)
    semantic_options: SemanticOptions | None = None
    if semantic and refs_dir is None:
        err_console.print(
            "[yellow]Peringatan:[/yellow] --semantic butuh --refs-dir (folder PDF sumber). "
            "Audit klaim dilewati dan tidak ada panggilan LLM; pemeriksaan lain tetap berjalan."
        )
    elif semantic:
        semantic_options = SemanticOptions(
            provider=semantic_provider,  # type: ignore[arg-type]  # divalidasi di atas
            model=semantic_model,
            base_url=semantic_base_url,
            allow_remote=semantic_allow_remote,
            max_claims=max_claims,
            timeout=semantic_timeout,
            db_path=semantic_db,
        )
    if refs_dir is not None and not refs_dir.is_dir():
        err_console.print(
            f"[red]Error:[/red] Folder referensi tidak ditemukan: {refs_dir}. "
            "Buat folder dan isi dengan PDF, atau jalankan 'init'."
        )
        raise typer.Exit(code=1)

    def progress(done: int, total: int, name: str) -> None:
        verb = "indexing" if report_lang == "en" else "mengindeks"
        err_console.print(f"[dim]({done}/{total}) {verb} {escape(name)}[/dim]")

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
            on_refs_progress=progress,
            semantic=semantic_options,
            report_lang=report_lang,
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

    TerminalReporter(console).render(report)

    if html is not None:
        HtmlReporter().write(report, html)
        label = "HTML report saved to" if report_lang == "en" else "Laporan HTML disimpan di"
        console.print(f"{label}: [bold]{html}[/bold]")
    if json_path is not None:
        JsonReporter().write(report, json_path)
        label = "JSON report saved to" if report_lang == "en" else "Laporan JSON disimpan di"
        console.print(f"{label}: [bold]{json_path}[/bold]")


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
