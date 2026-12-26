"""Standalone HTML report generator for interactive student review."""

from __future__ import annotations

import re
from html import escape
from pathlib import Path

from naskah_lint.models.schemas import AuditReport, Issue, Severity
from naskah_lint.reporters.terminal import CATEGORY_LABEL, DISCLAIMER, SEVERITY_LABEL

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
        s = report.summary
        counts = "".join(
            f"<li><b>{s.by_severity.get(sev.value, 0)}</b>{SEVERITY_LABEL[sev]}</li>"
            for sev in (Severity.CRITICAL, Severity.ERROR, Severity.WARNING, Severity.INFO)
        )
        stats = report.metrics.get("sentence_length", {}).get("document")
        stats_row = ""
        if stats and stats.get("sentences"):
            stats_row = (
                "<dt>Variasi kalimat</dt><dd>rata-rata "
                f"{stats['mean_words']} kata, simpangan baku {stats['std_words']} "
                f"({stats['sentences']} kalimat)</dd>"
            )
        docx_tables_row = ""
        docx_tables = report.metrics.get("docx_tables")
        if isinstance(docx_tables, dict):
            total = int(docx_tables.get("total", 0))
            complete = int(docx_tables.get("complete", 0))
            partial = int(docx_tables.get("partial", 0))
            failed = int(docx_tables.get("failed", 0))
            table_text = (
                f"{complete} dari {total} terbaca lengkap, {partial} parsial, {failed} gagal"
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
                table_text += f"; perlu pemeriksaan manual: tabel {items}"
            docx_tables_row = f"<dt>Tabel DOCX</dt><dd>{escape(table_text)}</dd>"
        lexical_numbers_row = ""
        if "source_grounding_number_present_lexical" in report.metrics:
            present = int(report.metrics.get("source_grounding_number_present_lexical", 0))
            checked = int(report.metrics.get("source_grounding_number_checked", 0))
            flagged = int(report.metrics.get("source_grounding_number_flagged", 0))
            lexical_text = (
                f"{present} dari {checked} unit ({flagged} ditandai; tidak menilai variabel, "
                "satuan, atau makna)"
            )
            lexical_numbers_row = (
                f"<dt>Angka ditemukan secara leksikal</dt><dd>{escape(lexical_text)}</dd>"
            )
        categories = ", ".join(
            f"{escape(CATEGORY_LABEL.get(name, name))}: {count}"
            for name, count in s.by_category.items()
            if count
        )
        issues = report.sorted_issues()
        body = "".join(self._issue(n, i) for n, i in enumerate(issues, start=1)) or (
            '<p class="empty">Tidak ada temuan dari pemeriksaan yang tersedia.</p>'
        )
        notes = ""
        if report.notes:
            items = "".join(f"<li>{escape(n)}</li>" for n in report.notes)
            notes = f'<section aria-labelledby="notes-h"><h2 id="notes-h">Catatan</h2><ul class="notes">{items}</ul></section>'

        return f"""<!DOCTYPE html>
<html lang="id">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Laporan naskah-lint: {escape(report.document_path.name)}</title>
<style>{_CSS}</style>
</head>
<body>
<header>
<h1>Laporan audit naskah</h1>
<p class="sub">{escape(str(report.document_path))}</p>
</header>
<main>
<section aria-labelledby="sum-h">
<h2 id="sum-h">Ringkasan</h2>
<ul class="counts" aria-label="Jumlah temuan per tingkat">{counts}</ul>
<dl class="meta">
<dt>Total temuan</dt><dd>{s.total_issues}</dd>
<dt>Profil</dt><dd>{escape(report.profile)}</dd>
<dt>Isi naskah</dt><dd>{s.word_count} kata, {s.paragraph_count} paragraf, {s.citation_count} sitasi di teks, {s.bibliography_count} entri pustaka</dd>
{f"<dt>Per kategori</dt><dd>{categories}</dd>" if categories else ""}
{stats_row}
{docx_tables_row}
{lexical_numbers_row}
<dt>Dibuat</dt><dd>{escape(report.generated_at.strftime("%Y-%m-%d %H:%M UTC"))} oleh naskah-lint v{escape(report.tool_version)}</dd>
</dl>
</section>
<section aria-labelledby="find-h">
<h2 id="find-h">Daftar temuan</h2>
{body}
</section>
{notes}
</main>
<footer>
<p>{escape(DISCLAIMER)} Laporan ini dibuat di komputer Anda dan tidak mengirim isi naskah ke mana pun.</p>
</footer>
</body>
</html>
"""

    def _issue(self, number: int, issue: Issue) -> str:
        loc = escape(issue.location.describe()) if issue.location else "-"
        excerpt = ""
        if issue.excerpt:
            matched = issue.evidence.get("matched")
            excerpt = f'<blockquote class="excerpt">{_highlight(issue.excerpt, str(matched) if matched else None)}</blockquote>'
        tip = ""
        if issue.suggestion:
            tip = f'<p class="tip"><b>Saran:</b> {escape(" ".join(issue.suggestion.split()))}</p>'
        return (
            '<article class="issue">'
            "<header>"
            f'<span class="badge sev-{issue.severity.value}">{SEVERITY_LABEL[issue.severity]}</span>'
            f'<span class="rule">#{number} &middot; {escape(issue.rule_id)}</span>'
            f'<span class="loc">{loc}</span>'
            "</header>"
            f'<p class="msg">{escape(issue.message)}</p>{excerpt}{tip}'
            "</article>"
        )

    def write(self, report: AuditReport, output_path: Path) -> Path:
        """Render and save a standalone HTML audit report."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(self.render(report), encoding="utf-8")
        return output_path
