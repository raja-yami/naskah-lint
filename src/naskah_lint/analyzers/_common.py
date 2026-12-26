"""Small helpers shared by the offline draft-audit analyzers (GROUND-001, SIM-001)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from naskah_lint.models.schemas import Citation, Document, Paragraph, SourceLocation
from naskah_lint.textutils import normalize_ws, sentence_spans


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


@dataclass(frozen=True)
class CitedSentence:
    """Satu kalimat prosa yang bersitasi, dengan kunci sitasinya (urutan kemunculan, unik)."""

    paragraph: Paragraph
    start: int
    end: int
    text: str
    masked: str
    keys: tuple[str, ...]


def bibliography_key_map(document: Document) -> dict[str, tuple[int, ...]]:
    """Map every bibliography citation key and alias to unique bibliography entry indices.

    Primary key and aliases belonging to the same bibliography entry are counted once, so a
    single entry never marks itself ambiguous. More than one distinct index indicates a key
    collision.
    """
    mapping: dict[str, list[int]] = {}
    for index, entry in enumerate(document.bibliography_entries):
        seen_in_entry: set[str] = set()
        for key in (entry.citation_key, *entry.alias_keys):
            if not key or key in seen_in_entry:
                continue
            seen_in_entry.add(key)
            mapping.setdefault(key, []).append(index)
    return {key: tuple(indices) for key, indices in mapping.items()}


def _keys_between(citations: list[Citation], start: int, end: int) -> list[str]:
    keys: list[str] = []
    for citation in citations:
        offset = citation.location.char_offset if citation.location else None
        if offset is not None and start <= offset < end and citation.citation_key:
            keys.append(citation.citation_key)
    return keys


def cited_sentences(document: Document, *, footnote_fallback: bool = False) -> list[CitedSentence]:
    """Kalimat prosa bersitasi dalam urutan dokumen (tanpa heading, daftar pustaka, blockquote).

    Isi kutipan langsung ditopeng sebelum kalimat dipecah (pola sama dengan
    ``SourceGroundingAnalyzer``). Kunci sitasi non-footnote dipetakan lewat ``char_offset``.
    Dengan ``footnote_fallback=True``, kalimat tanpa kunci memakai kunci footnote paragraf itu
    bila paragraf punya tepat satu kunci footnote unik.
    """
    from naskah_lint.analyzers.source_grounding import mask_quotes  # hindari impor melingkar

    inline: dict[int, list[Citation]] = {}
    footnote: dict[int, list[str]] = {}
    for citation in document.in_text_citations:
        location = citation.location
        if not citation.citation_key or location is None or location.paragraph_index is None:
            continue
        if citation.from_footnote:
            footnote.setdefault(location.paragraph_index, []).append(citation.citation_key)
        else:
            inline.setdefault(location.paragraph_index, []).append(citation)
    bibliography = document.bibliography_paragraph_indices()
    result: list[CitedSentence] = []
    for paragraph in document.paragraphs:
        if paragraph.is_heading or paragraph.is_quote or paragraph.index in bibliography:
            continue
        own = inline.get(paragraph.index, [])
        fallback_keys = list(dict.fromkeys(footnote.get(paragraph.index, [])))
        use_fallback = footnote_fallback and len(fallback_keys) == 1
        if not own and not use_fallback:
            continue
        masked, _quotes = mask_quotes(paragraph.text)
        for start, end in sentence_spans(masked):
            keys = list(dict.fromkeys(_keys_between(own, start, end)))
            if not keys and use_fallback:
                keys = fallback_keys
            if not keys:
                continue
            result.append(
                CitedSentence(
                    paragraph=paragraph,
                    start=start,
                    end=end,
                    text=normalize_ws(paragraph.text[start:end]),
                    masked=masked[start:end],
                    keys=tuple(keys),
                )
            )
    return result
