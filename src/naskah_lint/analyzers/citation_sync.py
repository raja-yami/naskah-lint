"""Synchronization checker between in-text citations and the bibliography."""

from __future__ import annotations

import re

from rapidfuzz import fuzz

from naskah_lint.models.schemas import (
    Citation,
    Document,
    Issue,
    IssueCategory,
    Severity,
)
from naskah_lint.parsers.citation_extractor import is_regulation_entry

_SUFFIXED = re.compile(r"^(\D+\d{4})[a-z]$")


def _base_key(key: str) -> str:
    match = _SUFFIXED.match(key)
    return match.group(1) if match else key


_SURNAME_YEAR = re.compile(r"^(?P<name>[a-z0-9]*?[a-z])(?P<year>(?:19|20)\d{2}[a-z]?|nd)$")
_TYPO_MIN_NAME = 4  # nama lebih pendek terlalu mudah mirip secara kebetulan
_TYPO_MIN_SIMILARITY = 85.0


def _split_key(key: str) -> tuple[str, str] | None:
    match = _SURNAME_YEAR.match(key)
    return (match.group("name"), _base_key(key)[len(match.group("name")) :]) if match else None


def _typo_candidates(key: str, entries: list[Citation]) -> list[tuple[Citation, float]]:
    """Entri pustaka bertahun sama dengan nama belakang mirip (salah ketik ringan), terbaik dulu.

    Hanya saran: tidak mengubah hasil pencocokan. Nama pendek (< 4 huruf), tahun berbeda, dan
    kunci angka (IEEE) tidak pernah disarankan.
    """
    parts = _split_key(key)
    if parts is None or len(parts[0]) < _TYPO_MIN_NAME:
        return []
    name, year = parts
    found: list[tuple[Citation, float]] = []
    for entry in entries:
        other = _split_key(entry.citation_key or "")
        if other is None or other[1] != year or other[0] == name:
            continue
        score = float(fuzz.ratio(name, other[0]))
        if score >= _TYPO_MIN_SIMILARITY:
            found.append((entry, score))
    found.sort(key=lambda item: -item[1])
    return found[:2]


def _describe(entry: Citation) -> str:
    names = [a for a in entry.authors if a][:2]
    who = " & ".join(names) if names else entry.raw_text[:40]
    return f"{who} ({entry.year})" if entry.year is not None else who


class CitationSyncAnalyzer:
    """Detects uncited bibliography entries and missing references for in-text citations.

    Kunci pencocokan: nama belakang penulis pertama + tahun (APA/Harvard) atau nomor
    (IEEE). Sitasi tanpa sufiks huruf ('sari2020') dianggap cocok dengan entri berhuruf
    ('sari2020a'). Gaya sitasi yang tidak dikenali oleh ekstraktor tidak dapat dicek.
    """

    def analyze(self, document: Document) -> list[Issue]:
        """Compare in_text_citations against bibliography_entries in Document."""
        citations = [c for c in document.in_text_citations if c.citation_key]
        entries = document.bibliography_entries
        issues: list[Issue] = []

        if citations and not document.bibliography_paragraph_indices():
            return [
                Issue(
                    rule_id="CITE-004",
                    category=IssueCategory.CITATION_SYNC,
                    severity=Severity.ERROR,
                    message=(
                        f"Ditemukan {len(citations)} sitasi di teks, tetapi bagian "
                        "'Daftar Pustaka' "
                        "atau 'References' tidak terdeteksi."
                    ),
                    location=citations[0].location,
                    excerpt=citations[0].raw_text,
                    suggestion=(
                        "Tambahkan bagian daftar pustaka dengan judul 'Daftar Pustaka' atau "
                        "'References' (sebagai heading) yang memuat seluruh sumber yang dikutip."
                    ),
                )
            ]

        keyed = [e for e in entries if e.citation_key]
        for entry in entries:
            if not entry.citation_key and not is_regulation_entry(entry.raw_text):
                issues.append(
                    Issue(
                        rule_id="CITE-005",
                        category=IssueCategory.CITATION_SYNC,
                        severity=Severity.INFO,
                        message=(
                            "Pola entri daftar pustaka ini tidak dikenali (penulis/tahun tidak "
                            "terbaca), sehingga tidak bisa dicocokkan dengan sitasi di teks."
                        ),
                        location=entry.location,
                        excerpt=entry.raw_text[:160],
                        suggestion="Gunakan format APA, Harvard, atau IEEE yang konsisten.",
                    )
                )

        in_numeric = [c.citation_key.isdigit() for c in citations if c.citation_key]
        bib_numeric = [e.citation_key.isdigit() for e in keyed if e.citation_key]
        if in_numeric and bib_numeric and all(in_numeric) != all(bib_numeric):
            issues.append(
                Issue(
                    rule_id="CITE-006",
                    category=IssueCategory.CITATION_SYNC,
                    severity=Severity.WARNING,
                    message=(
                        "Gaya sitasi di teks (numerik vs penulis-tahun) tidak sama dengan gaya "
                        "daftar pustaka, sehingga pencocokan otomatis dilewati."
                    ),
                    location=citations[0].location,
                    excerpt=citations[0].raw_text,
                    suggestion="Samakan gaya sitasi di teks dan di daftar pustaka.",
                )
            )
            return issues

        bib_by_key: dict[str, list[Citation]] = {}
        for entry in keyed:
            assert entry.citation_key is not None
            bib_by_key.setdefault(entry.citation_key, []).append(entry)
        # Kunci alias (singkatan eksplisit di entri pustaka) ikut mencocokkan sitasi.
        # Setiap kunci, utama maupun alias, dipetakan ke kunci utama entri.
        by_any_key: dict[str, set[str]] = {}
        by_any_base: dict[str, set[str]] = {}
        for entry in keyed:
            assert entry.citation_key is not None
            for any_key in (entry.citation_key, *entry.alias_keys):
                by_any_key.setdefault(any_key, set()).add(entry.citation_key)
                by_any_base.setdefault(_base_key(any_key), set()).add(entry.citation_key)

        for key, group in bib_by_key.items():
            if len(group) > 1 and not key.isdigit():
                issues.append(
                    Issue(
                        rule_id="CITE-003",
                        category=IssueCategory.CITATION_SYNC,
                        severity=Severity.WARNING,
                        message=(
                            f"{len(group)} entri daftar pustaka punya penulis pertama dan "
                            "tahun yang "
                            "sama, sehingga sitasi di teks ambigu."
                        ),
                        location=group[1].location,
                        excerpt=group[1].raw_text[:160],
                        suggestion=(
                            "Bedakan dengan sufiks huruf (2020a, 2020b) di teks dan daftar pustaka."
                        ),
                        evidence={"key": key, "entries": len(group)},
                    )
                )

        cited_keys: set[str] = set()
        orphans: dict[str, list[Citation]] = {}
        for citation in citations:
            assert citation.citation_key is not None
            key = citation.citation_key
            if key in by_any_key:
                cited_keys.update(by_any_key[key])
            elif key == _base_key(key) and key in by_any_base:
                cited_keys.update(by_any_base[key])
            else:
                orphans.setdefault(key, []).append(citation)

        for key, group in orphans.items():
            first = group[0]
            typos = _typo_candidates(key, keyed)
            suggestion = (
                "Tambahkan sumbernya ke daftar pustaka dari file asli di ./refs/, atau "
                "hapus sitasi ini bila sumbernya memang tidak pernah Anda baca."
            )
            evidence: dict[str, object] = {
                "key": key,
                "occurrences": len(group),
                "matched": first.raw_text,
            }
            if typos:
                guesses = "; ".join(_describe(entry) for entry, _score in typos)
                suggestion = (
                    f"Mungkin maksud Anda: {guesses}? Bila ya, perbaiki ejaan nama penulis di "
                    "teks atau di daftar pustaka. Bila bukan, "
                    + suggestion[0].lower()
                    + suggestion[1:]
                )
                evidence["did_you_mean"] = [
                    {
                        "key": entry.citation_key,
                        "reference": _describe(entry),
                        "similarity": round(score, 1),
                    }
                    for entry, score in typos
                ]
            issues.append(
                Issue(
                    rule_id="CITE-001",
                    category=IssueCategory.CITATION_SYNC,
                    severity=Severity.ERROR,
                    message=(
                        f"Sitasi '{first.raw_text}' ada di teks tetapi tidak ditemukan di daftar "
                        f"pustaka (dikutip {len(group)} kali)."
                    ),
                    location=first.location,
                    excerpt=first.raw_text,
                    suggestion=suggestion,
                    evidence=evidence,
                )
            )

        # Penanda catatan kaki hanya menurunkan CITE-002 bila ISI catatan tidak terbaca; bila
        # terbaca, sitasi di dalamnya sudah ikut dicocokkan seperti sitasi in-text biasa.
        has_footnotes = bool(document.metadata.get("footnote_paragraphs")) and not bool(
            document.metadata.get("footnote_content_readable", False)
        )
        for entry in keyed:
            assert entry.citation_key is not None
            if entry.citation_key not in cited_keys:
                message = (
                    "Entri daftar pustaka ini tidak ditemukan sebagai sitasi in-text formal "
                    "(penulis-tahun atau nomor) di naskah."
                )
                if has_footnotes:
                    message += (
                        " Naskah ini memiliki catatan kaki/akhir yang isinya belum dibaca; "
                        "sumber ini mungkin dikutip di sana."
                    )
                issues.append(
                    Issue(
                        rule_id="CITE-002",
                        category=IssueCategory.CITATION_SYNC,
                        severity=Severity.INFO if has_footnotes else Severity.WARNING,
                        message=message,
                        location=entry.location,
                        excerpt=entry.raw_text[:160],
                        suggestion=(
                            "Kutip di bagian yang relevan dengan sitasi in-text formal, atau "
                            "hapus dari daftar pustaka bila tidak dipakai. Abaikan bila sumber "
                            "ini dikutip lewat catatan kaki atau sebutan yang tidak dikenali "
                            "pemeriksa."
                        ),
                        evidence={"key": entry.citation_key, "footnotes_present": has_footnotes},
                    )
                )
        return issues
