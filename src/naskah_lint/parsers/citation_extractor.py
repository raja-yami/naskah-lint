"""Extractor for in-text citations (APA, Harvard, IEEE) and bibliography entries.

Pola yang dikenali adalah heuristik dasar (best-effort), bukan parser gaya sitasi lengkap.
Kunci pencocokan (`Citation.citation_key`) dibentuk dari nama belakang penulis pertama
dan tahun (mis. ``sari2020``), atau nomor untuk gaya IEEE (mis. ``3``).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from naskah_lint.models.schemas import Citation, Document, Paragraph, SourceLocation
from naskah_lint.textutils import ascii_fold, normalize_ws

_YEAR = r"(?:19|20)\d{2}"
_NAME = r"[A-ZÀ-Þ][\w'’\-]+"
_PARTICLES = (
    "van",
    "von",
    "de",
    "der",
    "den",
    "di",
    "da",
    "del",
    "la",
    "le",
    "bin",
    "binti",
    "al",
    "el",
)
_PARTICLE_RE = r"(?:(?:" + "|".join(_PARTICLES) + r")\s+)*"
_NOT_AUTHORS = frozenset(
    {
        "gambar", "tabel", "persamaan", "bab", "figure", "fig", "table", "eq", "equation",
        "pasal", "tahun", "sejak", "pada", "sekitar", "mulai", "hingga", "sampai", "periode",
        "antara", "kurun", "section", "bagian", "halaman", "lampiran",
        "peneliti", "penulis", "diolah", "olahan",
    }
)  # fmt: skip
# Label sumber tabel/gambar ("Sumber: Data Diolah (2025)", "Peneliti (2025)") bukan sitasi.
_LABEL_WORDS = frozenset(
    {"peneliti", "penulis", "diolah", "olahan", "data", "sendiri", "pribadi", "penelitian"}
)
# Kata penanda tempat/peristiwa tepat sebelum nama: "TPA Leuwigajah (2005)" bukan sitasi.
_PLACE_MARKERS = frozenset(
    {
        "tpa", "kota", "kabupaten", "kab", "provinsi", "desa", "kecamatan", "kelurahan",
        "sungai", "gunung", "danau", "pulau", "tragedi", "bencana", "longsor", "peristiwa",
        "banjir", "gempa", "di", "ke",
    }
)  # fmt: skip

_BIB_TITLE = re.compile(
    r"^\s*(?:bab\s+[\divxlc]+\s*[.:\-]?\s*)?(?:\d+(?:\.\d+)*\.?\s+)?"
    r"(?:daftar\s+pustaka|daftar\s+referensi|daftar\s+rujukan|referensi|rujukan|"
    r"references?|bibliography|works\s+cited|literature\s+cited)\s*:?\s*$",
    re.IGNORECASE,
)

_PAREN = re.compile(r"\(([^()]{2,250}?)\)")
_YTOK = rf"(?:{_YEAR}[a-z]?|n\.d\.|t\.t\.)"
# Daftar tahun: "2018a,b", "1999, 2000", "2019a, 2019b" (huruf sufiks tunggal, bukan "hlm"/"p.").
_YLIST = rf"{_YTOK}(?:\s*,\s*(?:{_YTOK}|[a-z](?![\w.])))*"
_PART = re.compile(
    rf"^(?P<authors>[^\d()]*?)(?:\s*,\s*|\s+)(?P<years>{_YLIST})(?:\s*[,:]\s*[^()]*)?$"
)
_LEAD_WORDS = re.compile(r"^(?:lihat|see|cf\.?|e\.g\.,?|misalnya|bandingkan)\s+", re.IGNORECASE)
_NARRATIVE = re.compile(
    rf"\b(?P<name>{_NAME})(?:\s+(?:dkk\.?|et\s+al\.?|(?:&|dan|and)\s+{_NAME}))?,?\s*"
    rf"\(\s*(?P<years>{_YLIST})(?:\s*[,:][^)]*)?\)"
)
_PREV_WORD = re.compile(r"([\w'’]+)\s+$")
_LABEL_PREFIX = re.compile(r"(?:sumber|keterangan|catatan)\s*:\s*(?:[\w'’]+\s+){0,3}$", re.I)
_NUMERIC = re.compile(r"\[\s*(\d{1,3}(?:\s*[,;\u2013\u2014\-]\s*\d{1,3})*)\s*\]")
_SPLIT_AUTHORS = re.compile(r"\s*(?:&|\bdan\b|\band\b|,|;)\s*", re.IGNORECASE)
_ET_AL = re.compile(r"\s+(?:dkk\.?|et\s+al\.?)\s*$", re.IGNORECASE)

_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.IGNORECASE)
_IEEE_LEAD = re.compile(r"^\s*\[(\d{1,4})\]\s*")
_NUM_LEAD = re.compile(r"^\s*(\d{1,3})[.)]\s+")
_YEAR_PAREN = re.compile(rf"\(\s*({_YEAR}[a-z]?|n\.d\.|t\.t\.)\s*\)")
_YEAR_DOT = re.compile(rf"[\s.,]({_YEAR}[a-z]?)[.,]\s")
_DITTO_DASH = re.compile(r"^\s*(?:[-–—]{3,}|_{3,})\s*")
_SURNAME_INITIALS = re.compile(
    rf"({_PARTICLE_RE}{_NAME}(?:\s{_NAME})*),\s*(?:[A-ZÀ-Þ]\.(?:\s*-?\s*)?)+"
)
_QUOTED_TITLE = re.compile(r"[\"\u201c](.+?)[,.]?[\"\u201d]")


def is_bibliography_title(text: str) -> bool:
    """Return True if text looks like a 'Daftar Pustaka' / 'References' heading."""
    return bool(_BIB_TITLE.match(text))


def find_bibliography_indices(
    paragraphs: Sequence[Paragraph], heading_levels: dict[int, int] | None = None
) -> tuple[int | None, set[int]]:
    """Locate the bibliography section.

    Returns (marker_paragraph_index, indices_of_entry_paragraphs). A real heading is
    preferred; a short stand-alone line such as 'Daftar Pustaka' is used as a fallback
    (common in .docx files that do not use heading styles).
    """
    levels = heading_levels or {}
    marker: Paragraph | None = None
    for p in paragraphs:
        if p.is_heading and is_bibliography_title(p.text):
            marker = p
            break
    if marker is None:
        for p in paragraphs:
            if not p.is_heading and len(p.text) <= 40 and is_bibliography_title(p.text):
                marker = p
    if marker is None:
        return None, set()

    marker_level = levels.get(marker.index, 1) if marker.is_heading else 1
    entries: set[int] = set()
    for p in paragraphs:
        if p.index <= marker.index:
            continue
        if p.is_heading and levels.get(p.index, 1) <= marker_level:
            break
        if not p.is_heading:
            entries.add(p.index)
    return marker.index, entries


def make_key(surname_phrase: str, year: str) -> str | None:
    """Build a matching key like 'sari2020' from the last word of a surname phrase."""
    words = _ET_AL.sub("", surname_phrase.strip(" .,;&")).split()
    if not words:
        return None
    surname = re.sub(r"[^a-z0-9]", "", ascii_fold(re.sub(r"['’]s$", "", words[-1])))
    year_key = re.sub(r"[^a-z0-9]", "", year.lower())
    if year_key == "tt":  # "t.t." (tanpa tahun) disetarakan dengan "n.d."
        year_key = "nd"
    if not surname or not year_key:
        return None
    return f"{surname}{year_key}"


def _split_authors(authors: str) -> list[str]:
    cleaned = _ET_AL.sub("", authors.strip(" ,;"))
    return [a.strip() for a in _SPLIT_AUTHORS.split(cleaned) if a.strip()]


def _expand_years(year_list: str) -> list[str]:
    """Expand "2018a,b" / "1999, 2000" / "2019a, 2019b" into one year token per citation."""
    years: list[str] = []
    digits = ""
    for token in re.split(r"\s*,\s*", year_list.strip()):
        if len(token) == 1 and token.isalpha() and digits:
            years.append(digits + token)
            continue
        years.append(token)
        head = re.match(r"\d{4}", token)
        digits = head.group(0) if head else ""
    return years


def _expand_numbers(raw: str) -> list[str]:
    keys: list[str] = []
    for token in re.split(r"[,;]", raw):
        token = token.strip()
        range_match = re.fullmatch(r"(\d+)\s*[\u2013\u2014\-]\s*(\d+)", token)
        if range_match:
            lo, hi = int(range_match.group(1)), int(range_match.group(2))
            if lo <= hi and hi - lo <= 100:
                keys.extend(str(n) for n in range(lo, hi + 1))
        elif token.isdigit():
            keys.append(str(int(token)))
    return keys


class CitationExtractor:
    """Identifies in-text citations and bibliography entries from a Document."""

    # ---- in-text -----------------------------------------------------------------

    def find_citations(self, text: str) -> list[tuple[int, Citation]]:
        """Return (char_offset, Citation) pairs found in one piece of prose."""
        found: list[tuple[int, int, Citation]] = []
        taken: list[tuple[int, int]] = []

        def overlaps(start: int, end: int) -> bool:
            return any(start < e and s < end for s, e in taken)

        for match in _PAREN.finditer(text):
            inner = match.group(1)
            if not re.search(_YEAR + r"|n\.d\.|t\.t\.", inner):
                continue
            produced = False
            for part in inner.split(";"):
                for citation in self._parse_parenthetical_part(part):
                    found.append((match.start(), match.end(), citation))
                    produced = True
            if produced:
                taken.append((match.start(), match.end()))

        for match in _NARRATIVE.finditer(text):
            surname = match.group("name")
            if surname.lower() in _NOT_AUTHORS or overlaps(match.start(), match.end()):
                continue
            before = text[: match.start()]
            if _LABEL_PREFIX.search(before) and surname.lower() in _LABEL_WORDS:
                continue
            previous = _PREV_WORD.search(before)
            if previous and previous.group(1).lower() in _PLACE_MARKERS:
                continue
            produced = False
            for year in _expand_years(match.group("years")):
                key = make_key(surname, year)
                if key is None:
                    continue
                citation = Citation(
                    raw_text=match.group(0),
                    citation_key=key,
                    authors=[surname],
                    year=int(year[:4]) if year[:4].isdigit() else None,
                )
                found.append((match.start(), match.end(), citation))
                produced = True
            if produced:
                taken.append((match.start(), match.end()))

        for match in _NUMERIC.finditer(text):
            if overlaps(match.start(), match.end()):
                continue
            for number in _expand_numbers(match.group(1)):
                found.append(
                    (
                        match.start(),
                        match.end(),
                        Citation(raw_text=match.group(0), citation_key=number),
                    )
                )

        found.sort(key=lambda item: item[0])
        return [(start, citation) for start, _end, citation in found]

    def _parse_parenthetical_part(self, part: str) -> list[Citation]:
        part = _LEAD_WORDS.sub("", part.strip())
        match = _PART.match(part)
        if not match:
            return []
        authors_raw = match.group("authors").strip(" ,")
        words = authors_raw.split()
        if not words or len(words) > 12:
            return []
        first = words[0]
        if first.lower() in _NOT_AUTHORS:
            return []
        if not (first[0].isupper() or first.lower() in _PARTICLES):
            return []
        if all(w.strip(".,").lower() in _LABEL_WORDS for w in words):
            return []  # label tabel/gambar: "(Peneliti, 2025)", "(Data Diolah, 2025)"
        names = _split_authors(authors_raw)
        if not names:
            return []
        citations: list[Citation] = []
        for year in _expand_years(match.group("years")):
            key = make_key(names[0], year)
            if key is None:
                continue
            year_int = int(year[:4]) if year[:4].isdigit() else None
            citations.append(
                Citation(raw_text=part, citation_key=key, authors=names, year=year_int)
            )
        return citations

    def extract_in_text(self, document: Document) -> list[Citation]:
        """Extract author-year (APA/Harvard) and numeric (IEEE) citations from the body.

        Heading dan bagian daftar pustaka dilewati. Setiap sitasi diberi lokasi paragraf.
        """
        bib = document.bibliography_paragraph_indices()
        source_lines = bool(document.metadata.get("line_numbers_are_source", True))
        results: list[Citation] = []
        for paragraph in document.paragraphs:
            if paragraph.is_heading or paragraph.index in bib:
                continue
            for offset, citation in self.find_citations(paragraph.text):
                line = document.paragraph_line(paragraph.index) if source_lines else None
                citation.location = SourceLocation(
                    section=paragraph.section,
                    paragraph_index=paragraph.index,
                    line_number=line,
                    page_number=paragraph.page_number,
                    char_offset=offset,
                )
                results.append(citation)
        return results

    # ---- bibliography ------------------------------------------------------------

    def parse_reference(
        self, text: str, *, fallback_authors: Sequence[str] | None = None
    ) -> Citation:
        """Parse one bibliography entry into a Citation (best-effort)."""
        raw = normalize_ws(text)
        doi_match = _DOI.search(raw)
        doi = doi_match.group(1).rstrip(".,;)") if doi_match else None

        ieee = _IEEE_LEAD.match(raw)
        numbered = _NUM_LEAD.match(raw)
        has_paren_year = bool(_YEAR_PAREN.search(raw[:250]))
        if ieee or (numbered and not has_paren_year):
            lead = ieee or numbered
            assert lead is not None
            return self._parse_ieee(raw, lead.group(1), raw[lead.end() :], doi)
        if numbered:
            raw = raw[numbered.end() :]
        return self._parse_author_year(raw, doi, fallback_authors=fallback_authors)

    def _parse_ieee(self, raw: str, number: str, rest: str, doi: str | None) -> Citation:
        quoted = _QUOTED_TITLE.search(rest)
        title = quoted.group(1).strip() if quoted else None
        prefix = rest[: quoted.start()] if quoted else rest.split(",", 1)[0]
        names = [seg.strip() for seg in re.split(r",|\band\b|&", prefix) if seg.strip()]
        authors = [n.split()[-1].strip(".") for n in names if n.split()]
        years = re.findall(_YEAR, rest)
        year = int(years[-1]) if years else None
        return Citation(
            raw_text=raw,
            citation_key=str(int(number)),
            authors=authors,
            year=year,
            title=title,
            doi=doi,
            is_bibliography_entry=True,
        )

    def _parse_author_year(
        self,
        raw: str,
        doi: str | None,
        *,
        fallback_authors: Sequence[str] | None = None,
    ) -> Citation:
        year_str: str | None = None
        prefix = ""
        after = ""
        is_ditto = False
        working = raw
        ditto_match = _DITTO_DASH.match(raw)
        if ditto_match:
            is_ditto = True
            working = " " + raw[ditto_match.end() :]

        paren = _YEAR_PAREN.search(working[:250])
        if paren:
            year_str = paren.group(1)
            prefix, after = working[: paren.start()], working[paren.end() :]
        else:
            dotted = _YEAR_DOT.search(working[:250])
            if dotted:
                year_str = dotted.group(1)
                prefix, after = working[: dotted.start()], working[dotted.end() :]

        authors: list[str] = []
        first_phrase = ""
        if is_ditto and year_str:
            if fallback_authors:
                authors = list(fallback_authors)
                first_phrase = authors[0]
        elif year_str and prefix and len(prefix) <= 250:
            authors = [m.group(1).strip() for m in _SURNAME_INITIALS.finditer(prefix)]
            if authors:
                first_phrase = authors[0]
            else:
                organisation = prefix.strip(" .,&")
                if organisation:
                    split_org = [
                        seg.strip(" .,&")
                        for seg in re.split(r"\s+(?:dan|and)\s+|\s*&\s*", organisation)
                        if seg.strip(" .,&")
                    ]
                    authors = split_org or [organisation]
                    first_phrase = authors[0]

        key = make_key(first_phrase, year_str) if first_phrase and year_str else None
        title = self._guess_title(after) if year_str else None
        year_int = int(year_str[:4]) if year_str and year_str[:4].isdigit() else None
        return Citation(
            raw_text=raw,
            citation_key=key,
            authors=authors,
            year=year_int,
            title=title,
            doi=doi,
            is_bibliography_entry=True,
        )

    @staticmethod
    def _guess_title(after_year: str) -> str | None:
        text = after_year.lstrip(" .,)")
        if not text:
            return None
        end = re.search(r"\.(?:\s|$)", text)
        title = text[: end.start()] if end else text
        title = title.strip(' .,*_"\u201c\u201d')
        return title or None

    def extract_bibliography(self, document: Document) -> list[Citation]:
        """Extract structured entries from the Daftar Pustaka / References section."""
        entries: list[Citation] = []
        last_authors: list[str] = []
        source_lines = bool(document.metadata.get("line_numbers_are_source", True))
        for index in sorted(document.bibliography_paragraph_indices()):
            paragraph = document.paragraphs[index]
            if paragraph.is_heading or not paragraph.text.strip():
                continue
            entry = self.parse_reference(paragraph.text, fallback_authors=last_authors)
            if entry.authors:
                last_authors = list(entry.authors)
            entry.location = SourceLocation(
                section=paragraph.section,
                paragraph_index=paragraph.index,
                line_number=document.paragraph_line(index) if source_lines else None,
                page_number=paragraph.page_number,
            )
            entries.append(entry)
        return entries
