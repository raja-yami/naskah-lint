"""Small helpers shared by the offline draft-audit analyzers (GROUND-001, SIM-001)."""

from __future__ import annotations

import re
from collections.abc import Iterable

from naskah_lint.models.schemas import Document, Paragraph, SourceLocation


def compile_section_patterns(patterns: Iterable[str]) -> list[re.Pattern[str]]:
    """Compile section-title regexes (case-insensitive) taken from a profile."""
    return [re.compile(p, re.IGNORECASE | re.UNICODE) for p in patterns]


def section_paths(document: Document) -> dict[int, tuple[str, ...]]:
    """Map paragraph index -> chain of heading titles from the top-level section down.

    Memakai `Document.sections` (judul + level) agar subbab mewarisi pengecualian dari
    bab induknya, misalnya subbab "Teknik Analisis Data" di bawah "Metode". Bila dokumen
    dibuat tanpa `sections`, dipakai judul `Paragraph.section` saja.
    """
    paths: dict[int, tuple[str, ...]] = {}
    stack: list[tuple[int, str]] = []
    for section in document.sections:
        while stack and stack[-1][0] >= section.level:
            stack.pop()
        stack.append((section.level, section.title))
        chain = tuple(title for _level, title in stack)
        for paragraph in section.paragraphs:
            paths[paragraph.index] = chain
    for paragraph in document.paragraphs:
        if paragraph.index not in paths and paragraph.section:
            paths[paragraph.index] = (paragraph.section,)
    return paths


def title_matches(chain: tuple[str, ...], patterns: list[re.Pattern[str]]) -> bool:
    """Return True if any title in the chain matches any of the patterns."""
    return any(p.search(title) for title in chain for p in patterns)


def prose_paragraphs(document: Document) -> list[Paragraph]:
    """Paragraphs eligible for prose analysis: no headings, quotes, or bibliography."""
    bibliography = document.bibliography_paragraph_indices()
    return [
        p
        for p in document.paragraphs
        if not p.is_heading and not p.is_quote and p.index not in bibliography
    ]


def paragraph_location(document: Document, paragraph: Paragraph) -> SourceLocation:
    """Build a SourceLocation for a paragraph (line numbers only if they are real)."""
    source = bool(document.metadata.get("line_numbers_are_source", True))
    return SourceLocation(
        section=paragraph.section,
        paragraph_index=paragraph.index,
        line_number=document.paragraph_line(paragraph.index) if source else None,
        page_number=paragraph.page_number,
    )
