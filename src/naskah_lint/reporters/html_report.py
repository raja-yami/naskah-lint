"""Standalone HTML report generator for interactive student review."""

from __future__ import annotations

import re
from html import escape
from pathlib import Path

from naskah_lint.models.schemas import AuditReport, Issue, Severity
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
from naskah_lint.reporters.terminal import claim_summary_text

_CSS = """
:root{--ink:#1d2330;--muted:#4a5568;--line:#d7dbe3;--bg:#f7f6f2;--card:#ffffff;
--crit:#6b0f1a;--err:#8f1d1d;--errbg:#fdeaea;--warn:#7a4b00;--warnbg:#fff3d6;
--info:#1f4f7a;--infobg:#e6f0fa;--mark:#ffe58a}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:16px/1.55 "Segoe UI",system-ui,-apple-system,Roboto,Helvetica,Arial,sans-serif}
main,header,footer{max-width:62rem;margin:0 auto;padding:1rem 1.25rem}
header{padding-top:2rem}
h1{font-size:1.6rem;margin:0 0 .25rem}
h2{font-size:1.2rem;margin:2rem 0 .75rem}
.sub{color:var(--muted);margin:0;overflow-wrap:anywhere}
.counts{display:flex;flex-wrap:wrap;gap:.75rem;margin:0;padding:0;list-style:none}
.counts li{background:var(--card);border:1px solid var(--line);border-radius:6px;
padding:.6rem .9rem;min-width:7.5rem}
.counts b{display:block;font-size:1.5rem;line-height:1.1}
dl.meta{display:grid;grid-template-columns:max-content 1fr;gap:.25rem 1rem;margin:1rem 0}
dl.meta dt{color:var(--muted)} dl.meta dd{margin:0;overflow-wrap:anywhere}
article.issue{background:var(--card);border:1px solid var(--line);border-radius:6px;
padding:.9rem 1rem;margin:0 0 .75rem}
article.issue header{padding:0;margin:0 0 .4rem;display:flex;flex-wrap:wrap;gap:.5rem;align-items:center}
.badge{font-weight:700;font-size:.8rem;padding:.1rem .5rem;border-radius:4px;border:1px solid currentColor}
.sev-critical{color:#fff;background:var(--crit);border-color:var(--crit)}
.sev-error{color:var(--err);background:var(--errbg)}
.sev-warning{color:var(--warn);background:var(--warnbg)}
.sev-info{color:var(--info);background:var(--infobg)}
.rule,.loc{color:var(--muted);font-size:.9rem}
.msg{margin:.25rem 0}
blockquote.excerpt{margin:.5rem 0;padding:.4rem .75rem;border-left:3px solid var(--line);
background:#fafafa;overflow-wrap:anywhere}
mark{background:var(--mark);color:inherit;padding:0 .1rem}
.tip{margin:.5rem 0 0;color:#14532d}
.sev-abstain{color:#4c2a85;background:#f1ecf8}
.status{font-weight:600;font-size:.9rem}
article.issue[data-kind="claim"]{border-left:6px solid var(--info);padding:1rem 1.1rem}
article.issue[data-verdict="contradicted"]{border-left-color:var(--err)}
article.issue[data-verdict="partially_supported"]{border-left-color:#b45309}
article.issue[data-verdict="unsupported"]{border-left-color:var(--info)}
article.issue[data-verdict="insufficient_evidence"]{border-left-color:#7c4dbd;background:#fbf9fe}
.claim-part{margin:.7rem 0 0}
.claim-part h3{margin:0 0 .2rem;font-size:.78rem;letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
.finding{margin:.1rem 0 0;font-weight:600}
.srcline{font-size:.9rem;color:var(--muted);margin:.1rem 0 .3rem;overflow-wrap:anywhere}
.srcline b{color:var(--ink)}
blockquote.quote{margin:.2rem 0;padding:.45rem .8rem;border-left:3px solid #7c9a6a;background:#f4f8f1;
overflow-wrap:anywhere}
.socratic{margin:.8rem 0 0;padding:.65rem .9rem;border-radius:6px;background:#eef6ee;
border:1px solid #bcd8bc;color:#14532d;font-weight:600}
.socratic span{display:block;font-size:.78rem;letter-spacing:.06em;text-transform:uppercase;
font-weight:700;margin-bottom:.15rem}
.tip b{color:#14532d}
ul.notes{margin:0;padding-left:1.2rem}
.empty{background:var(--card);border:1px solid var(--line);border-radius:6px;padding:1rem}
footer{color:var(--muted);font-size:.9rem;padding-bottom:2rem}
@media print{body{background:#fff}article.issue{break-inside:avoid}}
"""


def _highlight(excerpt: str, matched: str | None) -> str:
    if not matched:
        return escape(excerpt)
    found = re.search(re.escape(matched), excerpt, re.IGNORECASE)
    if not found:
        return escape(excerpt)
    return (
        escape(excerpt[: found.start()])
        + "<mark>"
        + escape(excerpt[found.start() : found.end()])
        + "</mark>"
        + escape(excerpt[found.end() :])
    )


class HtmlReporter:
    """Exports an AuditReport into a self-contained local HTML file (no external assets)."""

    def render(self, report: AuditReport) -> str:
        """Return the full HTML document as a string."""
        lang = report.report_lang
        s = report.summary
        severity_labels = SEVERITY_LABELS.get(lang, SEVERITY_LABELS["id"])
        category_labels = CATEGORY_LABELS.get(lang, CATEGORY_LABELS["id"])
        abstained = sum(1 for i in report.issues if i.rule_id == ABSTAIN_RULE)
        counts = "".join(
            f"<li><b>{s.by_severity.get(sev.value, 0) - (abstained if sev == Severity.INFO else 0)}"
            f"</b>{severity_labels[sev]}</li>"
            for sev in (Severity.CRITICAL, Severity.ERROR, Severity.WARNING, Severity.INFO)
        )
        if abstained:
            counts += f"<li><b>{abstained}</b>ABSTAIN</li>"
        stats = report.metrics.get("sentence_length", {}).get("document")
        stats_row = ""
        if stats and stats.get("sentences"):
            value = tr(
                lang,
                "sentence_var_html",
                mean=stats["mean_words"],
                std=stats["std_words"],
                n=stats["sentences"],
            )
            stats_row = f"<dt>{tr(lang, 'html_sentence_var')}</dt><dd>{value}</dd>"
        docx_tables_row = ""
        docx_tables = report.metrics.get("docx_tables")
        if isinstance(docx_tables, dict):
            total = int(docx_tables.get("total", 0))
            complete = int(docx_tables.get("complete", 0))
            partial = int(docx_tables.get("partial", 0))
            failed = int(docx_tables.get("failed", 0))
            table_text = tr(lang, "docx_tables_value", c=complete, t=total, p=partial, f=failed)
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
                table_text += tr(lang, "docx_manual", items=items)
            docx_tables_row = f"<dt>{tr(lang, 'docx_tables')}</dt><dd>{escape(table_text)}</dd>"
        lexical_numbers_row = ""
        if "source_grounding_number_present_lexical" in report.metrics:
            present = int(report.metrics.get("source_grounding_number_present_lexical", 0))
            checked = int(report.metrics.get("source_grounding_number_checked", 0))
            flagged = int(report.metrics.get("source_grounding_number_flagged", 0))
            lexical_text = tr(
                lang, "lexical_value", present=present, checked=checked, flagged=flagged
            )
            lexical_numbers_row = (
                f"<dt>{tr(lang, 'lexical_numbers')}</dt><dd>{escape(lexical_text)}</dd>"
            )
        claim_text = claim_summary_text(report)
        claim_row = (
            f"<dt>{tr(lang, 'claim_summary')}</dt><dd>{escape(claim_text)}</dd>"
            if claim_text
            else ""
        )
        categories = ", ".join(
            f"{escape(category_labels.get(name, name))}: {count}"
            for name, count in s.by_category.items()
            if count
        )
        issues = report.sorted_issues()
        body = "".join(self._issue(n, i, lang) for n, i in enumerate(issues, start=1)) or (
            f'<p class="empty">{tr(lang, "no_findings")}</p>'
        )
        notes = ""
        if report.notes:
            items = "".join(f"<li>{escape(localize_note(n, lang))}</li>" for n in report.notes)
            notes = (
                f'<section aria-labelledby="notes-h"><h2 id="notes-h">{tr(lang, "notes")}</h2>'
                f'<ul class="notes">{items}</ul></section>'
            )
        title = escape(tr(lang, "html_title", name=report.document_path.name))
        content = tr(
            lang,
            "content_value",
            words=s.word_count,
            paras=s.paragraph_count,
            cites=s.citation_count,
            bib=s.bibliography_count,
        )
        footer_privacy = tr(
            lang,
            "html_footer_remote" if report.metrics.get("semantic_remote") is True else "html_footer",
        )
        generated = tr(
            lang,
            "html_generated_value",
            when=escape(report.generated_at.strftime("%Y-%m-%d %H:%M UTC")),
            version=escape(report.tool_version),
        )
        return f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{_CSS}</style>
</head>
<body>
<header>
<h1>{tr(lang, "html_h1")}</h1>
<p class="sub">{escape(str(report.document_path))}</p>
</header>
<main>
<section aria-labelledby="sum-h">
<h2 id="sum-h">{tr(lang, "html_summary")}</h2>
<ul class="counts" aria-label="{tr(lang, "html_counts_label")}">{counts}</ul>
<dl class="meta">
<dt>{tr(lang, "total")}</dt><dd>{s.total_issues}</dd>
<dt>{tr(lang, "profile")}</dt><dd>{escape(report.profile)}</dd>
<dt>{tr(lang, "html_content")}</dt><dd>{content}</dd>
{f"<dt>{tr(lang, 'html_by_category')}</dt><dd>{categories}</dd>" if categories else ""}
{claim_row}
{stats_row}
{docx_tables_row}
{lexical_numbers_row}
<dt>{tr(lang, "html_generated")}</dt><dd>{generated}</dd>
</dl>
</section>
<section aria-labelledby="find-h">
<h2 id="find-h">{tr(lang, "html_findings")}</h2>
{body}
</section>
{notes}
</main>
<footer>
<p>{escape(DISCLAIMERS.get(lang, DISCLAIMERS["id"]))} {footer_privacy}</p>
</footer>
</body>
</html>
"""

    def _issue(self, number: int, issue: Issue, lang: str = "id") -> str:
        if issue.category.value == "claim_audit" and "status_label" in issue.evidence:
            return self._claim_card(number, issue, lang)
        loc = escape(issue.location.describe(lang)) if issue.location else "-"
        message, suggestion = localize_issue(issue, lang)
        excerpt = ""
        if issue.excerpt:
            matched = issue.evidence.get("matched")
            excerpt = f'<blockquote class="excerpt">{_highlight(issue.excerpt, str(matched) if matched else None)}</blockquote>'
        tip = ""
        if suggestion:
            tip = f'<p class="tip"><b>{tr(lang, "suggestion")}</b> {escape(" ".join(suggestion.split()))}</p>'
        return (
            '<article class="issue">'
            "<header>"
            f'<span class="badge sev-{issue.severity.value}">{severity_label(lang, issue)}</span>'
            f'<span class="rule">#{number} &middot; {escape(issue.rule_id)}</span>'
            f'<span class="loc">{loc}</span>'
            "</header>"
            f'<p class="msg">{escape(message)}</p>{excerpt}{tip}'
            "</article>"
        )

    def _claim_card(self, number: int, issue: Issue, lang: str) -> str:
        """Kartu ``CLAIM-*``: kalimat penulis, bukti sumber (berkas, halaman, kutipan), pertanyaan."""
        ev = issue.evidence
        loc = escape(issue.location.describe(lang)) if issue.location else "-"
        is_abstain = issue.rule_id == ABSTAIN_RULE
        badge_class = "sev-abstain" if is_abstain else f"sev-{issue.severity.value}"
        parts = [
            f'<article class="issue" data-kind="claim" data-verdict="{escape(str(ev.get("verdict", "")))}">',
            "<header>",
            f'<span class="badge {badge_class}">{severity_label(lang, issue)}</span>',
            f'<span class="status">{escape(str(ev.get("status_label", "")))}</span>',
            f'<span class="rule">#{number} &middot; {escape(issue.rule_id)}</span>',
            f'<span class="loc">{loc}</span>',
            "</header>",
        ]
        if ev.get("finding"):
            parts.append(f'<p class="finding">{escape(str(ev["finding"]))}</p>')
        if issue.excerpt:
            parts.append(
                f'<div class="claim-part"><h3>{tr(lang, "your_sentence")}</h3>'
                f'<blockquote class="excerpt">{escape(issue.excerpt)}</blockquote></div>'
            )
        source_file = ev.get("source_file")
        quote = ev.get("quote")
        if source_file or quote:
            pages = _page_text(ev.get("page_start"), ev.get("page_end"), lang)
            src = f"<b>{escape(Path(str(source_file)).name)}</b>" if source_file else ""
            if pages:
                src += f" &middot; {escape(pages)}"
            block = f'<div class="claim-part"><h3>{tr(lang, "source_evidence")}</h3>'
            if src:
                block += f'<p class="srcline">{src}</p>'
            block += (
                f'<blockquote class="quote">&ldquo;{escape(str(quote))}&rdquo;</blockquote>'
                if quote
                else f'<p class="srcline">{tr(lang, "no_quote")}</p>'
            )
            parts.append(block + "</div>")
        why = ev.get("reason") or ev.get("abstain_text")
        if ev.get("abstain_text") and ev.get("abstain_reason") != "insufficient_evidence":
            why = ev["abstain_text"]
        if why:
            parts.append(
                f'<div class="claim-part"><h3>{tr(lang, "why")}</h3><p class="msg">{escape(str(why))}</p></div>'
            )
        question = ev.get("socratic_question") or issue.suggestion
        if question:
            parts.append(
                f'<div class="socratic"><span>{tr(lang, "question")}</span>'
                f"{escape(' '.join(str(question).split()))}</div>"
            )
        parts.append("</article>")
        return "".join(parts)

    def write(self, report: AuditReport, output_path: Path) -> Path:
        """Render and save a standalone HTML audit report."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(self.render(report), encoding="utf-8")
        return output_path


def _page_text(start: object, end: object, lang: str) -> str:
    if not isinstance(start, int):
        return ""
    word = "hlm." if lang == "id" else ("p." if end in {None, start} else "pp.")
    if isinstance(end, int) and end != start:
        return f"{word} {start}-{end}"
    return f"{word} {start}"
