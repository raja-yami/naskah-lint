"""Rich terminal reporter for displaying AuditReport summaries and findings."""

from __future__ import annotations

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from naskah_lint.models.schemas import AuditReport, Severity

SEVERITY_LABEL = {
    Severity.CRITICAL: "KRITIS",
    Severity.ERROR: "ERROR",
    Severity.WARNING: "PERINGATAN",
    Severity.INFO: "INFO",
}
SEVERITY_STYLE = {
    Severity.CRITICAL: "bold white on red",
    Severity.ERROR: "bold red",
    Severity.WARNING: "yellow",
    Severity.INFO: "cyan",
}
CATEGORY_LABEL = {
    "slop": "Gaya tulisan (slop)",
    "citation_sync": "Sinkronisasi sitasi",
    "bib_verification": "Verifikasi pustaka",
    "source_grounding": "Kecocokan sumber",
    "similarity": "Kemiripan lokal",
    "claim_audit": "Audit klaim",
}
DISCLAIMER = (
    "Hasil ini alat bantu refleksi, bukan vonis. Penulis tetap bertanggung jawab atas "
    "isi, data, rumus, dan sitasi."
)


class TerminalReporter:
    """Renders AuditReport findings cleanly in the terminal using Rich."""

    def __init__(self, console: Console | None = None) -> None:
        self.console = console or Console()

    def render(self, report: AuditReport) -> None:
        """Print the summary panel, the findings table, and notes to the console."""
        self.console.print(self._summary_panel(report))
        issues = report.sorted_issues()
        if not issues:
            self.console.print("[green]Tidak ada temuan dari pemeriksaan yang tersedia.[/green]")
        else:
            self.console.print(self._issue_table(report))
        if report.notes:
            self.console.print("\n[bold]Catatan[/bold]")
            for note in report.notes:
                self.console.print(f"  [yellow]*[/yellow] {escape(note)}")
        self.console.print(f"\n[dim]{DISCLAIMER}[/dim]")

    def _summary_panel(self, report: AuditReport) -> Panel:
        s = report.summary
        lines = [
            f"Naskah    : {escape(str(report.document_path))}",
            f"Profil    : {escape(report.profile)}",
            f"Isi       : {s.word_count} kata, {s.paragraph_count} paragraf, "
            f"{s.citation_count} sitasi di teks, {s.bibliography_count} entri pustaka",
            "",
            f"[bold]Total temuan: {s.total_issues}[/bold]",
        ]
        for severity in (Severity.CRITICAL, Severity.ERROR, Severity.WARNING, Severity.INFO):
            count = s.by_severity.get(severity.value, 0)
            if count:
                style = SEVERITY_STYLE[severity]
                lines.append(f"  [{style}]{SEVERITY_LABEL[severity]:<10}[/{style}] {count}")
        categories = [
            f"{CATEGORY_LABEL.get(name, name)}: {count}"
            for name, count in s.by_category.items()
            if count
        ]
        if categories:
            lines.append("  " + " | ".join(categories))
        stats = report.metrics.get("sentence_length", {}).get("document")
        if stats and stats.get("sentences"):
            lines.append(
                f"\nVariasi panjang kalimat: rata-rata {stats['mean_words']} kata, simpangan baku "
                f"{stats['std_words']} ({stats['sentences']} kalimat)"
            )
        docx_tables = report.metrics.get("docx_tables")
        if isinstance(docx_tables, dict):
            total = int(docx_tables.get("total", 0))
            complete = int(docx_tables.get("complete", 0))
            partial = int(docx_tables.get("partial", 0))
            failed = int(docx_tables.get("failed", 0))
            table_line = (
                f"Tabel DOCX: {complete} dari {total} terbaca lengkap, "
                f"{partial} parsial, {failed} gagal"
            )
            attention = [
                item
                for item in docx_tables.get("attention", [])
                if isinstance(item, dict) and "ordinal" in item
            ]
            if attention:
                items = ", ".join(
                    f"#{int(item['ordinal'])} ({item.get('reason') or 'periksa'})"
                    for item in attention
                )
                table_line += f"; perlu pemeriksaan manual: tabel {items}"
            lines.append(escape(table_line))
        if "source_grounding_number_present_lexical" in report.metrics:
            present = int(report.metrics.get("source_grounding_number_present_lexical", 0))
            checked = int(report.metrics.get("source_grounding_number_checked", 0))
            flagged = int(report.metrics.get("source_grounding_number_flagged", 0))
            lines.append(
                escape(
                    f"Angka ditemukan secara leksikal: {present} dari {checked} unit "
                    f"({flagged} ditandai; tidak menilai variabel, satuan, atau makna)"
                )
            )
        return Panel("\n".join(lines), title=f"naskah-lint v{report.tool_version}", expand=False)

    def _issue_table(self, report: AuditReport) -> Table:
        table = Table(show_lines=True, expand=True, title="Temuan")
        table.add_column("# / Tingkat", no_wrap=True)
        table.add_column("Aturan / lokasi", max_width=26)
        table.add_column("Temuan dan saran", ratio=1, min_width=30)
        for number, issue in enumerate(report.sorted_issues(), start=1):
            style = SEVERITY_STYLE[issue.severity]
            detail = escape(issue.message)
            if issue.excerpt:
                detail += f"\n[dim]Cuplikan:[/dim] {escape(issue.excerpt)}"
            if issue.suggestion:
                detail += f"\n[green]Saran:[/green] {escape(' '.join(issue.suggestion.split()))}"
            where = escape(issue.location.describe() if issue.location else "-")
            table.add_row(
                f"{number}\n[{style}]{SEVERITY_LABEL[issue.severity]}[/{style}]",
                f"{escape(issue.rule_id)}\n{where}",
                detail,
            )
        return table
