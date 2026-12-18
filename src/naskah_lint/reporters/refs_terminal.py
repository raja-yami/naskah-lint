"""Tampilan terminal (Rich) untuk perintah ``index-refs`` dan ``refs-status``."""

from __future__ import annotations

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from naskah_lint.pipeline import RefsStatus
from naskah_lint.storage.refs_index import IndexStats
from naskah_lint.storage.refs_indexer import SyncResult, describe_doc_status

_METHOD_LABEL = {
    "override": "index.yaml",
    "doi_first_page": "DOI hlm. awal",
    "title_first_page": "judul hlm. awal",
    "filename": "nama berkas",
    "none": "-",
}
_STATUS_LABEL = {
    "resolved": "[green]terpetakan[/green]",
    "ambiguous": "[yellow]ambigu[/yellow]",
    "missing_file": "[red]berkas tidak ada[/red]",
    "unmatched": "[dim]tidak ada kecocokan[/dim]",
}


def render_sync(console: Console, result: SyncResult, stats: IndexStats) -> None:
    """Ringkasan hasil ``index-refs`` plus pesan INFO (PDF pindai, galat, duplikat)."""
    console.print(
        f"[bold]Indeks ./refs/ diperbarui[/bold] ({stats.engine}): "
        f"{result.scanned} PDF dipindai, {result.added} baru, {result.updated} diperbarui, "
        f"{result.renamed} diganti nama, {result.unchanged} tidak berubah, "
        f"{result.removed} dihapus dari indeks."
    )
    console.print(
        f"Total di indeks: {stats.docs_total} dokumen, {stats.chunks_total} potongan, "
        f"{stats.pages_total} halaman. Semua diproses lokal; tidak ada data dikirim keluar."
    )
    for message in result.info_messages():
        console.print(f"[cyan]{escape(message)}[/cyan]", highlight=False)


def render_status(console: Console, status: RefsStatus) -> None:
    """Tampilkan status indeks, selisih dengan disk, dan (opsional) pemetaan entri pustaka."""
    stats = status.stats
    console.print(
        f"[bold]Indeks:[/bold] {escape(str(status.index_path))} (skema v{stats.schema_version}, "
        f"pencarian: {stats.engine})"
    )
    by_status = ", ".join(f"{k}={v}" for k, v in sorted(stats.docs_by_status.items())) or "-"
    console.print(
        f"{stats.docs_total} dokumen ({by_status}), {stats.chunks_total} potongan, "
        f"{stats.pages_total} halaman."
    )
    for warning in status.warnings:
        console.print(f"[yellow]Catatan:[/yellow] {escape(warning)}")
    if status.diff is not None:
        diff = status.diff
        if diff.up_to_date:
            console.print("Indeks sesuai dengan isi folder (menurut ukuran/waktu ubah).")
        else:
            console.print(
                f"[yellow]Perlu 'index-refs':[/yellow] {len(diff.new)} baru, "
                f"{len(diff.changed)} berubah, {len(diff.removed)} terhapus dari folder."
            )

    if status.docs:
        table = Table(title="Dokumen terindeks", show_lines=False)
        table.add_column("Berkas", overflow="fold")
        table.add_column("Status", overflow="fold")
        for doc in status.docs:
            table.add_row(escape(doc.path), escape(describe_doc_status(doc)))
        console.print(table)

    if status.mapping is not None:
        _render_mapping(console, status)


def _render_mapping(console: Console, status: RefsStatus) -> None:
    rows = status.mapping or []
    if not rows:
        console.print("Naskah tidak memiliki entri daftar pustaka yang terbaca.")
        return
    table = Table(title="Pemetaan daftar pustaka ke ./refs/", show_lines=False)
    table.add_column("Kunci")
    table.add_column("Metode")
    table.add_column("Status")
    table.add_column("Berkas", overflow="fold")
    for row in rows:
        res = row.resolution
        target = res.path or ", ".join(res.candidates) or "-"
        table.add_row(
            escape(row.key or "-"),
            _METHOD_LABEL.get(res.method, res.method),
            _STATUS_LABEL.get(res.status, res.status),
            escape(target),
        )
    console.print(table)
    resolved = sum(1 for r in rows if r.resolution.resolved)
    console.print(f"{resolved} dari {len(rows)} entri terpetakan ke satu dokumen.")
    for row in rows:
        if row.resolution.status in {"ambiguous", "missing_file"}:
            console.print(
                f"[yellow]{escape(row.key or '-')}:[/yellow] {escape(row.resolution.detail)}"
            )
