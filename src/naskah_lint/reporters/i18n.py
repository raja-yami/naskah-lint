"""String UI dua bahasa (``id`` bawaan, ``en``) untuk reporter terminal dan HTML.

Cakupan ``--report-lang en``: label antarmuka, tingkat keparahan, kategori, badge ABSTAIN, pesan
``CLAIM-*`` (dibuat sudah dalam bahasa laporan oleh ``ClaimAuditor``), pesan ``CITE-001..003``,
dan catatan run yang paling sering muncul. Pesan analyzer lain (mis. deskripsi aturan YAML dan
``GROUND-*``) ditampilkan apa adanya; aturan bahasa Inggris di YAML sudah berbahasa Inggris.
Teks bahasa Indonesia di sini identik dengan keluaran sebelum ada ``--report-lang``.
"""
from __future__ import annotations

import re
from typing import Any

from naskah_lint.models.schemas import Issue, Severity

LANGS: tuple[str, ...] = ("id", "en")
ABSTAIN_RULE = "CLAIM-000"
ABSTAIN_BADGE = "ABSTAIN"

SEVERITY_LABELS: dict[str, dict[Severity, str]] = {
    "id": {
        Severity.CRITICAL: "KRITIS",
        Severity.ERROR: "ERROR",
        Severity.WARNING: "PERINGATAN",
        Severity.INFO: "INFO",
    },
    "en": {
        Severity.CRITICAL: "CRITICAL",
        Severity.ERROR: "ERROR",
        Severity.WARNING: "WARNING",
        Severity.INFO: "INFO",
    },
}

CATEGORY_LABELS: dict[str, dict[str, str]] = {
    "id": {
        "slop": "Gaya tulisan (slop)",
        "citation_sync": "Sinkronisasi sitasi",
        "bib_verification": "Verifikasi pustaka",
        "source_grounding": "Kecocokan sumber",
        "similarity": "Kemiripan lokal",
        "claim_audit": "Audit klaim",
    },
    "en": {
        "slop": "Writing style (slop)",
        "citation_sync": "Citation sync",
        "bib_verification": "Bibliography verification",
        "source_grounding": "Source match",
        "similarity": "Local similarity",
        "claim_audit": "Claim audit",
    },
}

DISCLAIMERS = {
    "id": (
        "Hasil ini alat bantu refleksi, bukan vonis. Penulis tetap bertanggung jawab atas "
        "isi, data, rumus, dan sitasi."
    ),
    "en": (
        "These results are a reflection aid, not a verdict. The author remains responsible for "
        "the content, data, formulas, and citations."
    ),
}

STRINGS: dict[str, dict[str, str]] = {
    "id": {
        "manuscript": "Naskah",
        "profile": "Profil",
        "content": "Isi",
        "content_value": "{words} kata, {paras} paragraf, {cites} sitasi di teks, {bib} entri pustaka",
        "total": "Total temuan",
        "sentence_var": "Variasi panjang kalimat: rata-rata {mean} kata, simpangan baku {std} ({n} kalimat)",
        "sentence_var_html": "rata-rata {mean} kata, simpangan baku {std} ({n} kalimat)",
        "docx_tables": "Tabel DOCX",
        "docx_tables_value": "{c} dari {t} terbaca lengkap, {p} parsial, {f} gagal",
        "docx_manual": "; perlu pemeriksaan manual: tabel {items}",
        "docx_check": "periksa",
        "lexical_numbers": "Angka ditemukan secara leksikal",
        "lexical_value": "{present} dari {checked} unit ({flagged} ditandai; tidak menilai variabel, satuan, atau makna)",
        "claim_summary": "Audit klaim",
        "claim_summary_value": "{n} dinilai; {contradicted} bertentangan, {partial} sebagian, {unsupported} tidak didukung, {abstain} ABSTAIN, {supported} didukung",
        "table_title": "Temuan",
        "col_level": "# / Tingkat",
        "col_rule": "Aturan / lokasi",
        "col_finding": "Temuan dan saran",
        "excerpt": "Cuplikan:",
        "suggestion": "Saran:",
        "no_findings": "Tidak ada temuan dari pemeriksaan yang tersedia.",
        "notes": "Catatan",
        "html_title": "Laporan naskah-lint: {name}",
        "html_h1": "Laporan audit naskah",
        "html_summary": "Ringkasan",
        "html_counts_label": "Jumlah temuan per tingkat",
        "html_by_category": "Per kategori",
        "html_sentence_var": "Variasi kalimat",
        "html_content": "Isi naskah",
        "html_generated": "Dibuat",
        "html_generated_value": "{when} oleh naskah-lint v{version}",
        "html_findings": "Daftar temuan",
        "html_footer": "Laporan ini dibuat di komputer Anda dan tidak mengirim isi naskah ke mana pun.",
        "html_footer_remote": "Laporan ini dibuat di komputer Anda, tetapi pemeriksaan semantik memakai model jarak jauh: kutipan naskah dan sumber telah dikirim ke penyedia model tersebut.",
        "your_sentence": "Kalimat Anda",
        "source_evidence": "Bukti dari sumber",
        "why": "Alasan",
        "question": "Pertanyaan untuk Anda",
        "source": "Sumber",
        "no_quote": "Tidak ada kutipan sumber yang dapat diverifikasi.",
    },
    "en": {
        "manuscript": "Manuscript",
        "profile": "Profile",
        "content": "Content",
        "content_value": "{words} words, {paras} paragraphs, {cites} in-text citations, {bib} bibliography entries",
        "total": "Total findings",
        "sentence_var": "Sentence-length variation: mean {mean} words, std dev {std} ({n} sentences)",
        "sentence_var_html": "mean {mean} words, std dev {std} ({n} sentences)",
        "docx_tables": "DOCX tables",
        "docx_tables_value": "{c} of {t} fully read, {p} partial, {f} failed",
        "docx_manual": "; needs manual check: tables {items}",
        "docx_check": "check",
        "lexical_numbers": "Numbers found lexically",
        "lexical_value": "{present} of {checked} units ({flagged} flagged; does not judge variables, units, or meaning)",
        "claim_summary": "Claim audit",
        "claim_summary_value": "{n} checked; {contradicted} contradicted, {partial} partially supported, {unsupported} unsupported, {abstain} ABSTAIN, {supported} supported",
        "table_title": "Findings",
        "col_level": "# / Level",
        "col_rule": "Rule / location",
        "col_finding": "Finding and suggestion",
        "excerpt": "Excerpt:",
        "suggestion": "Suggestion:",
        "no_findings": "No findings from the available checks.",
        "notes": "Notes",
        "html_title": "naskah-lint report: {name}",
        "html_h1": "Manuscript audit report",
        "html_summary": "Summary",
        "html_counts_label": "Findings by level",
        "html_by_category": "By category",
        "html_sentence_var": "Sentence variation",
        "html_content": "Manuscript",
        "html_generated": "Generated",
        "html_generated_value": "{when} by naskah-lint v{version}",
        "html_findings": "Findings",
        "html_footer": "This report was generated on your computer and sends no manuscript text anywhere.",
        "html_footer_remote": "This report was generated on your computer, but the semantic check used a remote model: manuscript and source excerpts were sent to that model provider.",
        "your_sentence": "Your sentence",
        "source_evidence": "Source evidence",
        "why": "Why",
        "question": "Question for you",
        "source": "Source",
        "no_quote": "No verifiable source quote is available.",
    },
}


def tr(lang: str, key: str, **values: Any) -> str:
    """Ambil string UI ``key`` untuk ``lang`` (``id`` bila bahasa tak dikenal)."""
    table = STRINGS.get(lang, STRINGS["id"])
    return table[key].format(**values) if values else table[key]


def severity_label(lang: str, issue: Issue) -> str:
    """Label tingkat; temuan ``CLAIM-000`` memakai badge ``ABSTAIN`` alih-alih ``INFO``."""
    if issue.rule_id == ABSTAIN_RULE:
        return ABSTAIN_BADGE
    return SEVERITY_LABELS.get(lang, SEVERITY_LABELS["id"])[issue.severity]


# ---- lokalisasi pesan analyzer yang sering muncul ------------------------------------------


def localize_issue(issue: Issue, lang: str) -> tuple[str, str | None]:
    """Kembalikan ``(message, suggestion)`` untuk ``lang``; ``id`` selalu apa adanya."""
    if lang != "en":
        return issue.message, issue.suggestion
    ev = issue.evidence
    if issue.rule_id == "CITE-001":
        raw = issue.excerpt or str(ev.get("matched", ""))
        count = int(ev.get("occurrences", 1))
        message = (
            f"Citation '{raw}' appears in the text but was not found in the bibliography "
            f"(cited {count} time{'s' if count != 1 else ''})."
        )
        suggestion = (
            "Add the source to the bibliography from the original file in ./refs/, or remove "
            "this citation if you never read the source."
        )
        guesses = ev.get("did_you_mean")
        if isinstance(guesses, list) and guesses:
            names = "; ".join(str(g.get("reference", "")) for g in guesses if isinstance(g, dict))
            suggestion = (
                f"Did you mean: {names}? If so, fix the author spelling in the text or in the "
                "bibliography. If not, " + suggestion[0].lower() + suggestion[1:]
            )
        return message, suggestion
    if issue.rule_id == "CITE-002":
        message = (
            "This bibliography entry is not cited as a formal in-text citation "
            "(author-year or numeric) in the manuscript."
        )
        if ev.get("footnotes_present"):
            message += (
                " The manuscript has footnotes/endnotes whose content could not be read; "
                "this source may be cited there."
            )
        suggestion = (
            "Cite it where relevant with a formal in-text citation, or remove it from the "
            "bibliography if unused. Ignore this if the source is cited through a footnote or "
            "a form the checker does not recognise."
        )
        return message, suggestion
    if issue.rule_id == "CITE-003":
        message = (
            f"{int(ev.get('entries', 2))} bibliography entries share the same first author and "
            "year, so the in-text citation is ambiguous."
        )
        return message, "Distinguish them with letter suffixes (2020a, 2020b) in the text and bibliography."
    return issue.message, issue.suggestion


_NOTE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"^source_grounding: (\d+) dari (\d+) sumber yang disitasi tidak bisa diverifikasi ke "
            r"PDF lokal \((.*)\)\. Ini BUKAN temuan salah: .*? Sumber: (.*?)\. Jalankan "
            r"'naskah-lint refs-status.*$",
            re.DOTALL,
        ),
        "source_grounding: {0} of {1} cited sources could not be verified against a local PDF "
        "({2}). This is NOT a finding: quotes and numbers citing these sources were skipped. "
        "Sources: {3}. Run 'naskah-lint refs-status --manuscript <manuscript>' to see the "
        "mapping, or complete refs/index.yaml.",
    ),
    (
        re.compile(
            r"^claim_triage: (\d+) klaim tidak diperiksa karena batas max_claims=(\d+) "
            r"\(atur 'claim_auditor_max_claims' di profil\)\.$"
        ),
        "claim_triage: {0} claim(s) were not checked because of the max_claims={1} limit "
        "(set 'claim_auditor_max_claims' in the profile or use --max-claims).",
    ),
    (
        re.compile(r"^Bahasa naskah terdeteksi otomatis: (\w+)\. Gunakan --lang untuk menimpa deteksi ini\.$"),
        "Manuscript language auto-detected: {0}. Use --lang to override.",
    ),
    (
        re.compile(r"^BibVerifier: (\d+) entri tanpa DOI dilewati \(pencarian judul nonaktif\);.*$", re.DOTALL),
        "BibVerifier: {0} entries without a DOI were skipped (title search is off); run with "
        "--title-search to look up their titles in Crossref/OpenAlex (strict matching, "
        "findings at most WARNING).",
    ),
    (
        re.compile(
            r"^BibVerifier \(mode offline\): (\d+) dari (\d+) entri daftar pustaka belum ada di "
            r"cache lokal\. Jalankan dengan --online.*$",
            re.DOTALL,
        ),
        "BibVerifier (offline mode): {0} of {1} bibliography entries are not in the local cache "
        "yet. Run with --online to check Crossref/OpenAlex.",
    ),
    (
        re.compile(
            r"^--refs-dir '(.*)' aktif untuk source_grounding \(.*\) dan similarity \(.*\)\. "
            r"Semuanya 100% lokal.*$",
            re.DOTALL,
        ),
        "--refs-dir '{0}' is active for source_grounding (GROUND-003 direct quotes, GROUND-004 "
        "numbers) and similarity (SIM-002 local text similarity). Everything is 100% local and "
        "only a hint to review, not a plagiarism judgment; this tool does not replace "
        "Turnitin/iThenticate.",
    ),
    (
        re.compile(
            r"^Indeks \./refs/ disinkronkan dari '(.*)': (\d+) PDF dipindai, (\d+) baru, "
            r"(\d+) diperbarui, (\d+) diganti nama, (\d+) dihapus dari indeks, "
            r"(\d+) tidak berubah \(dilewati\)\.$"
        ),
        "Index of ./refs/ synced from '{0}': {1} PDFs scanned, {2} new, {3} updated, {4} "
        "renamed, {5} removed from index, {6} unchanged (skipped).",
    ),
)


def localize_note(note: str, lang: str) -> str:
    """Terjemahkan catatan run yang dikenal ke bahasa Inggris; selebihnya apa adanya."""
    if lang != "en":
        return note
    for pattern, template in _NOTE_PATTERNS:
        match = pattern.match(note)
        if match:
            groups = [g.replace("tidak ada PDF yang cocok", "no matching PDF") for g in match.groups()]
            return template.format(*groups)
    return note
