"""Rich terminal reporter for displaying AuditReport summaries and findings."""
from __future__ import annotations

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from naskah_lint.models.schemas import AuditReport, Severity
from naskah_lint.reporters.i18n import (
    ABSTAIN_RULE,
    CATEGORY_LABELS,
    DISCLAIMERS,
    SEVERITY_LABELS,
    localize_issue,
    localize_note,
    severity_label,
    tr,
)

# Label bahasa Indonesia (bawaan); dipertahankan karena dipakai modul/tes lain.
SEVERITY_LABEL = SEVERITY_LABELS["id"]
CATEGORY_LABEL = CATEGORY_LABELS["id"]
DISCLAIMER = DISCLAIMERS["id"]

SEVERITY_STYLE = {
    Severity.CRITICAL: "bold white on red",
    Severity.ERROR: "bold red",
    Severity.WARNING: "yellow",
    Severity.INFO: "cyan",
}
ABSTAIN_STYLE = "bold magenta"


def claim_summary_text(report: AuditReport) -> str | None:
    """Ringkasan satu baris hasil audit klaim (``--semantic``), atau None bila tidak berjalan."""
    m = report.metrics
    if "semantic_claims_selected" not in m:
        return None
    contradicted = int(m.get("semantic_contradicted", 0))
    partial = int(m.get("semantic_partially_supported", 0))
    unsupported = int(m.get("semantic_unsupported", 0))
    abstain = int(m.get("semantic_abstained", 0))
    supported = int(m.get("semantic_supported", 0))
    return tr(
        report.report_lang,
        "claim_summary_value",
        n=int(m["semantic_claims_selected"]),
        contradicted=contradicted,
        partial=partial,
        unsupported=unsupported,
        abstain=abstain,
        supported=supported,
    )


class TerminalReporter:
    """Renders AuditReport findings cleanly in the terminal using Rich."""

    def __init__(self, console: Console | None = None) -> None:
        self.console = console or Console()

    def render(self, report: AuditReport) -> None:
        """Print the summary panel, the findings table, and notes to the console."""
        lang = report.report_lang
        self.console.print(self._summary_panel(report))
        issues = report.sorted_issues()
        if not issues:
            self.console.print(f"[green]{tr(lang, 'no_findings')}[/green]")
        else:
            self.console.print(self._issue_table(report))
        if report.notes:
            self.console.print(f"\n[bold]{tr(lang, 'notes')}[/bold]")
            for note in report.notes:
                self.console.print(f"  [yellow]*[/yellow] {escape(localize_note(note, lang))}")
        self.console.print(f"\n[dim]{DISCLAIMERS.get(lang, DISCLAIMER)}[/dim]")

    def _summary_panel(self, report: AuditReport) -> Panel:
        s = report.summary
        lang = report.report_lang
        labels = SEVERITY_LABELS.get(lang, SEVERITY_LABELS["id"])
        lines = [
            f"{tr(lang, 'manuscript'):<10}: {escape(str(report.document_path))}",
            f"{tr(lang, 'profile'):<10}: {escape(report.profile)}",
            f"{tr(lang, 'content'):<10}: "
            + tr(
                lang,
                "content_value",
                words=s.word_count,
                paras=s.paragraph_count,
                cites=s.citation_count,
                bib=s.bibliography_count,
            ),
            "",
            f"[bold]{tr(lang, 'total')}: {s.total_issues}[/bold]",
        ]
        abstained = sum(1 for i in report.issues if i.rule_id == ABSTAIN_RULE)
        for severity in (Severity.CRITICAL, Severity.ERROR, Severity.WARNING, Severity.INFO):
            count = s.by_severity.get(severity.value, 0)
            if severity == Severity.INFO:
                count -= abstained  # ABSTAIN (CLAIM-000) dihitung di baris sendiri
            if count:
                style = SEVERITY_STYLE[severity]
                lines.append(f"  [{style}]{labels[severity]:<10}[/{style}] {count}")
        if abstained:
            lines.append(f"  [{ABSTAIN_STYLE}]{'ABSTAIN':<10}[/{ABSTAIN_STYLE}] {abstained}")
        category_labels = CATEGORY_LABELS.get(lang, CATEGORY_LABELS["id"])
        categories = [
            f"{category_labels.get(name, name)}: {count}"
            for name, count in s.by_category.items()
            if count
        ]
        if categories:
            lines.append("  " + " | ".join(categories))
        claim_line = claim_summary_text(report)
        if claim_line is not None:
            lines.append(escape(f"{tr(lang, 'claim_summary')}: {claim_line}"))
        stats = report.metrics.get("sentence_length", {}).get("document")
        if stats and stats.get("sentences"):
            lines.append(
                "\n"
                + tr(
                    lang,
                    "sentence_var",
                    mean=stats["mean_words"],
                    std=stats["std_words"],
                    n=stats["sentences"],
                )
            )
        docx_tables = report.metrics.get("docx_tables")
        if isinstance(docx_tables, dict):
            total = int(docx_tables.get("total", 0))
            complete = int(docx_tables.get("complete", 0))
            partial = int(docx_tables.get("partial", 0))
            failed = int(docx_tables.get("failed", 0))
            table_line = f"{tr(lang, 'docx_tables')}: " + tr(
                lang, "docx_tables_value", c=complete, t=total, p=partial, f=failed
            )
            attention = [
                item
                for item in docx_tables.get("attention", [])
                if isinstance(item, dict) and "ordinal" in item
            ]
            if attention:
                items = ", ".join(
                    f"#{int(item['ordinal'])} ({item.get('reason') or tr(lang, 'docx_check')})"
                    for item in attention
                )
                table_line += tr(lang, "docx_manual", items=items)
            lines.append(escape(table_line))
        if "source_grounding_number_present_lexical" in report.metrics:
            present = int(report.metrics.get("source_grounding_number_present_lexical", 0))
            checked = int(report.metrics.get("source_grounding_number_checked", 0))
            flagged = int(report.metrics.get("source_grounding_number_flagged", 0))
            lines.append(
                escape(
                    f"{tr(lang, 'lexical_numbers')}: "
                    + tr(lang, "lexical_value", present=present, checked=checked, flagged=flagged)
                )
            )
        return Panel("\n".join(lines), title=f"naskah-lint v{report.tool_version}", expand=False)

    def _issue_table(self, report: AuditReport) -> Table:
        lang = report.report_lang
        table = Table(show_lines=True, expand=True, title=tr(lang, "table_title"))
        table.add_column(tr(lang, "col_level"), no_wrap=True)
        table.add_column(tr(lang, "col_rule"), max_width=26)
        table.add_column(tr(lang, "col_finding"), ratio=1, min_width=30)
        for number, issue in enumerate(report.sorted_issues(), start=1):
            is_abstain = issue.rule_id == ABSTAIN_RULE
            style = ABSTAIN_STYLE if is_abstain else SEVERITY_STYLE[issue.severity]
            message, suggestion = localize_issue(issue, lang)
            detail = escape(message)
            if issue.excerpt:
                detail += f"\n[dim]{tr(lang, 'excerpt')}[/dim] {escape(issue.excerpt)}"
            if suggestion:
                tip = escape(' '.join(suggestion.split()))
                detail += f"\n[green]{tr(lang, 'suggestion')}[/green] {tip}"
            where = escape(issue.location.describe(lang) if issue.location else "-")
            table.add_row(
                f"{number}\n[{style}]{severity_label(lang, issue)}[/{style}]",
                f"{escape(issue.rule_id)}\n{where}",
                detail,
            )
        return table