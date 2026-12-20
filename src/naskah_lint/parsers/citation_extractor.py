"""Extractor for in-text citations (APA, Harvard, IEEE) and bibliography entries.

Pola yang dikenali adalah heuristik dasar (best-effort), bukan parser gaya sitasi lengkap.
Kunci pencocokan (`Citation.citation_key`) dibentuk dari nama belakang penulis pertama
dan tahun (mis. ``sari2020``), atau nomor untuk gaya IEEE (mis. ``3``).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from naskah_lint.doi import clean_doi
from naskah_lint.models.schemas import Citation, Document, Paragraph, SourceLocation
from naskah_lint.parsers.bibtitle import is_bibliography_title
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
        "banjir", "gempa",
    }
)  # fmt: skip


_PAREN = re.compile(r"\(([^()]{2,250}?)\)")
_YTOK = rf"(?:{_YEAR}[a-z]?|n\.d\.|t\.t\.)"
# Daftar tahun: "2018a,b", "1999, 2000", "2019a, 2019b" (huruf sufiks tunggal, bukan "hlm"/"p.").
_YLIST = rf"{_YTOK}(?:\s*,\s*(?:{_YTOK}|[a-z](?![\w.])))*"
_PART = re.compile(
    rf"^(?P<authors>[^\d()]*?)(?:\s*,\s*|\s+)(?P<years>{_YLIST})(?:\s*[,:]\s*[^()]*)?$"
)
_LEAD_WORDS = re.compile(r"^(?:lihat|see|cf\.?|e\.g\.,?|misalnya|bandingkan)\s+", re.IGNORECASE)
_NARRATIVE = re.compile(
    rf"\b(?P<name>{_NAME})(?:,?\s+(?:dkk\.?|et\s+al\.?)|\s+(?:&|dan|and)\s+{_NAME})?,?\s*"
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
# Tahun dalam kurung, dengan tanggal web opsional: "(2026)", "(2026, 4 Juni)", "(2026, June 4)".
_YEAR_PAREN = re.compile(rf"\(\s*({_YEAR}[a-z]?|n\.d\.|t\.t\.)(?:\s*,\s*[^()]{{1,30}})?\s*\)")
_YEAR_DOT = re.compile(rf"[\s.,]({_YEAR}[a-z]?)[.,]\s")
_DITTO_DASH = re.compile(r"^\s*(?:[-–—]{3,}|_{3,})\s*")
_ORG_SUFFIXES = "RI|PT|CV|UN|EU|UK|US|ID"  # bukan inisial orang
# Bentuk penulis di pustaka: "Sari, D." | "Youd T.L." | "Garrett JJ" (gaya IPB) | mononim
# "Sugandi, & Alexander, E." (nama tunggal sebelum penghubung).
_AUTHOR_FORM = re.compile(
    rf"(?P<s>{_PARTICLE_RE}{_NAME}(?:\s{_NAME})*)"
    rf"(?:,\s*(?:[A-ZÀ-Þ]\.(?:\s*-?\s*)?)+"
    rf"|\s+(?:[A-ZÀ-Þ]\.){{1,4}}"
    rf"|(?=\s*,\s*(?:&|dan|and)\s))"
    # Gaya IPB: satu kata nama + 1-2 huruf kapital tanpa titik ("Ardiansyah HI", "Marpaung H"),
    # hanya di awal blok atau setelah pemisah penulis. Singkatan 3 huruf (UGM) dan akhiran
    # organisasi (RI, PT) tidak dibaca sebagai inisial.
    rf"|(?:^\s*|(?<=,\s)|(?<=;\s)|(?<=&\s)|(?<=\sdan\s)|(?<=\sand\s))"
    rf"(?P<c>{_NAME})\s+(?!(?:{_ORG_SUFFIXES})(?!\w))[A-ZÀ-Þ]{{1,2}}(?!\w)"
    rf"(?=\s*[.,&]|\s*$|\s+(?:dan|and)\b)"
)
# Satu kata nama penulis (partikel boleh): penjangkaran penulis pertama ke segmen koma pertama.
_SINGLE_NAME = re.compile(rf"{_PARTICLE_RE}{_NAME}")
_NO_FIRST_AUTHOR = re.compile(r"\s*[,;&]")  # entri terpotong: ", J.L., & Mc. Clusky, ..."
_BRACKET_ABBR = re.compile(r"^\[([^\]]{2,20})\]\s*(.*)$")  # "[BPS] Badan Pusat Statistik"
_PAREN_ABBR = re.compile(r"^(.*?)\s*\(([A-Z]{2,10})\)$")  # "Nama Lengkap (FAO)"
_ACRONYM_FIRST = re.compile(r"^([A-Z]{2,10})\s*\((.{4,80})\)$")  # "JRA (Japan Rail Association)"
_YEAR_SEG = re.compile(rf"^({_YEAR}[a-z]?)\.?$")
_INITIAL_TOKEN = re.compile(r"(?:[A-ZÀ-Þ]\.?){1,4}")
_CONNECTOR_SEG = re.compile(r"^(?:dan|and|&)\s+(.+)$", re.IGNORECASE)
_NAME_CONTINUATION = re.compile(
    r"^(?:(?:[A-ZÀ-Þ]\.?){1,4}|\S+\s+[A-ZÀ-Þ]\.?|(?:dan|and|&)\s+.+|dkk\.?|et\s+al\.?)$"
)
_REGULATION = re.compile(
    r"^\s*(?:undang[\s-]*undang(?:\s+dasar)?|uud|uu|peraturan\s+\w+|keputusan\s+\w+|"
    r"instruksi\s+\w+|perpres|permen\w*|perda|pp)\b.*\b(?:nomor|no\.?\s*\d|dasar)",
    re.IGNORECASE,
)
_BIB_SUBHEADING = re.compile(
    r"^\s*(?:literatur|buku|jurnal|artikel(?:\s+jurnal)?|peraturan(?:\s+perundang[\s-]*undangan)?|"
    r"perundang[\s-]*undangan|undang[\s-]*undang|internet|website|sumber\s+internet|"
    r"sumber\s+lain|dokumen|lain[\s-]*lain)\s*:?\s*$",
    re.IGNORECASE,
)
_QUOTED_TITLE = re.compile(r"[\"\u201c](.+?)[,.]?[\"\u201d]")
# Catatan kaki/akhir: "Ibid.", "Op. cit.", "Loc. cit.", dan gaya hukum
# "Nama, Judul (Kota: Penerbit, 2014)".
_IBID = re.compile(r"^\s*(?:(?i:ibid(?:em)?)\b|Id\.)")
_OP_CIT = re.compile(
    rf"^\s*(?:(?P<a>{_PARTICLE_RE}{_NAME}(?:\s+{_NAME}){{0,3}})\s*,?\s+)?"
    r"(?i:op\.?\s*cit|loc\.?\s*cit)\b"
)
_LEGAL_PAREN = re.compile(
    rf"^\s*(?P<a>{_PARTICLE_RE}{_NAME}(?:\s+{_NAME}){{0,3}}"
    rf"(?:\s+(?:dan|and|&)\s+{_NAME}(?:\s+{_NAME}){{0,2}})?)\s*,\s*"
    rf"(?P<t>[^()]{{3,200}}?)\s*\([^():]{{2,60}}:[^()]*?(?P<y>{_YEAR}[a-z]?)[^()]*\)"
)
_EDITION_YEAR = re.compile(rf"^(?:[a-z]+\s+){{1,3}}({_YEAR})\.?$")
_KEY_SURNAME = re.compile(rf"^(.*?)(?:{_YEAR}[a-z]?|nd)$")


# Kata pembuka nama lembaga. Frasa berawalan kata ini (>= 2 kata) diperlakukan sebagai satu
# penulis institusi: kuncinya gabungan seluruh kata bermakna, bukan token terakhir yang rapuh
# ("Indonesia" bentrok antara "Bank Indonesia" dan "Kementerian Keuangan Republik Indonesia").
_ORG_KEYWORDS = frozenset(
    {
        "dewan", "kementerian", "badan", "bank", "lembaga", "komisi", "departemen", "dinas",
        "pemerintah", "universitas", "institut", "politeknik", "pusat", "balai", "direktorat",
        "majelis", "kantor", "perhimpunan", "ikatan", "asosiasi", "yayasan", "persatuan",
        "world", "international", "united", "national", "european", "asian", "federal",
        "ministry", "department", "agency", "organization", "organisation", "council",
        "commission", "bureau", "institute", "university", "office", "centre", "center",
        "association", "society", "foundation",
    }
)  # fmt: skip
_ORG_STOPWORDS = frozenset({"dan", "and", "of", "for", "untuk", "the", "di", "dari", "&"})
_ORG_TAIL = ("republik indonesia", "ri")
_ORG_LEAD = "|".join(sorted((w.capitalize() for w in _ORG_KEYWORDS), key=len, reverse=True))
# "Dewan Energi Nasional (2023)" / "Kementerian Energi dan Sumber Daya Mineral (2022)" di narasi.
_NARRATIVE_ORG = re.compile(
    rf"\b(?P<org>(?:{_ORG_LEAD})(?:\s+(?:[A-ZÀ-Þ][\w'’\-]*|dan|and|of|for|untuk))+?)\s*,?\s*"
    rf"\(\s*(?P<years>{_YLIST})(?:\s*[,:][^)]*)?\)"
)


def _org_tokens(phrase: str) -> list[str] | None:
    """Token bermakna nama lembaga (huruf kecil tanpa aksen), atau None bila bukan lembaga."""
    cleaned = _ET_AL.sub("", phrase.strip(" .,;"))
    if "&" in cleaned or "," in cleaned:
        return None
    words = cleaned.split()
    if len(words) < 2 or ascii_fold(words[0]).lower() not in _ORG_KEYWORDS:
        return None
    content = [w for w in words if w.lower() not in _ORG_STOPWORDS]
    if len(content) < 2 or not all(w[:1].isupper() for w in content):
        return None
    tokens = [re.sub(r"[^a-z0-9]", "", ascii_fold(w).lower()) for w in content]
    tokens = [tok for tok in tokens if tok]
    tail = " ".join(tokens[-2:])
    if len(tokens) >= 4 and tail == _ORG_TAIL[0]:
        tokens = tokens[:-2]
    elif len(tokens) >= 3 and tokens[-1] == _ORG_TAIL[1]:
        tokens = tokens[:-1]
    return tokens if len(tokens) >= 2 else None


def org_slug(phrase: str) -> str | None:
    """Kunci lembaga dari semua kata bermakna, mis. "dewanenerginasional"."""
    tokens = _org_tokens(phrase)
    return "".join(tokens) if tokens else None


def _surname_key(phrase: str) -> str:
    """Kunci nama belakang (huruf kecil tanpa aksen) dari frasa nama penulis."""
    words = phrase.strip(" .,;").split()
    return re.sub(r"[^a-z0-9]", "", ascii_fold(words[-1])) if words else ""


def _key_surname(key: str | None) -> str:
    match = _KEY_SURNAME.match(key or "")
    return match.group(1) if match else ""


def _copy_citation(source: Citation, raw_text: str) -> Citation:
    """Salin sitasi yang dirujuk ulang oleh "Ibid."/"Op. cit." dengan teks catatan baru."""
    return source.model_copy(update={"raw_text": raw_text, "from_footnote": True})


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


def is_regulation_entry(text: str) -> bool:
    """Return True for a bibliography line that is a statute/regulation (UU, PP, Permen...)."""
    return bool(_REGULATION.match(normalize_ws(text)[:300]))


def _continues_name(segment: str) -> bool:
    """True if a comma segment continues an author block (initials, 'dan X', 'dkk')."""
    return bool(segment) and bool(_NAME_CONTINUATION.match(segment))


def make_key(surname_phrase: str, year: str) -> str | None:
    """Build a matching key like 'sari2020' from the last word of a surname phrase.

    Frasa lembaga (berawalan "Dewan", "Kementerian", "World", ...) memakai gabungan seluruh kata
    bermakna, mis. 'dewanenerginasional2023'.
    """
    words = _ET_AL.sub("", surname_phrase.strip(" .,;&")).split()
    if not words:
        return None
    surname = org_slug(surname_phrase) or re.sub(
        r"[^a-z0-9]", "", ascii_fold(re.sub(r"['’]s$", "", words[-1]))
    )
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

        for match in _NARRATIVE_ORG.finditer(text):
            if overlaps(match.start(), match.end()):
                continue
            org = match.group("org")
            produced = False
            for year in _expand_years(match.group("years")):
                key = make_key(org, year)
                if key is None:
                    continue
                citation = Citation(
                    raw_text=match.group(0),
                    citation_key=key,
                    authors=[org],
                    year=int(year[:4]) if year[:4].isdigit() else None,
                )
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
        names = [authors_raw] if org_slug(authors_raw) else _split_authors(authors_raw)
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
        results.extend(self._extract_from_notes(document))
        return results

    # ---- catatan kaki / akhir ------------------------------------------------------

    def _extract_from_notes(self, document: Document) -> list[Citation]:
        """Sitasi dari isi catatan kaki/akhir, dihitung di paragraf yang merujuknya.

        Catatan diproses menurut urutan rujukan di naskah supaya ``Ibid.`` (catatan
        sebelumnya) dan ``Op. cit.``/``Loc. cit.`` (penulis yang sama sebelumnya) terselesaikan.
        """
        raw_notes = document.metadata.get("footnote_notes") or {}
        if not raw_notes:
            return []
        source_lines = bool(document.metadata.get("line_numbers_are_source", True))
        previous: list[Citation] = []
        by_surname: dict[str, Citation] = {}
        results: list[Citation] = []
        for index in sorted(int(i) for i in raw_notes):
            paragraph = document.paragraphs[index]
            for note in raw_notes.get(index, raw_notes.get(str(index), [])):
                found = self.note_citations(note, previous, by_surname)
                for citation in found:
                    citation.from_footnote = True
                    citation.location = SourceLocation(
                        section=paragraph.section,
                        paragraph_index=paragraph.index,
                        line_number=document.paragraph_line(index) if source_lines else None,
                        page_number=paragraph.page_number,
                        char_offset=0,
                    )
                    surname = _key_surname(citation.citation_key)
                    if surname:
                        by_surname[surname] = citation
                results.extend(found)
                if found:
                    previous = found
        return results

    def note_citations(
        self,
        note: str,
        previous: Sequence[Citation] = (),
        by_surname: dict[str, Citation] | None = None,
    ) -> list[Citation]:
        """Sitasi dalam satu isi catatan: gaya APA, "Ibid.", "Op. cit.", dan gaya hukum."""
        text = normalize_ws(note)
        if not text:
            return []
        short = text if len(text) <= 120 else text[:117] + "..."
        by_surname = by_surname if by_surname is not None else {}

        if _IBID.match(text):
            return [_copy_citation(c, short) for c in previous]
        op_cit = _OP_CIT.match(text)
        if op_cit:
            author = op_cit.group("a")
            target = (
                by_surname.get(_surname_key(author))
                if author
                else (previous[0] if previous else None)
            )
            return [_copy_citation(target, short)] if target is not None else []

        if _LEGAL_PAREN.match(_LEAD_WORDS.sub("", text)):
            # "Nama, Judul (Kota: Penerbit, 2008)": isi kurung adalah penerbit, bukan penulis.
            return self._legal_note_citation(text, short)
        parsed = [citation for _o, citation in self.find_citations(text) if citation.citation_key]
        if parsed:
            for citation in parsed:
                citation.raw_text = citation.raw_text[:120]
            return parsed
        legal = self._legal_note_citation(text, short)
        if legal:
            return legal
        return self._reference_note_citation(text, short)

    def _reference_note_citation(self, text: str, short: str) -> list[Citation]:
        """Catatan berisi entri pustaka lengkap ("Nama, I., & Nama, I. (2020). Judul ...")."""
        entry = self.parse_reference(_LEAD_WORDS.sub("", text))
        if not (entry.citation_key and entry.authors and entry.year):
            return []
        first_segment = ascii_fold(_LEAD_WORDS.sub("", text).split(",", 1)[0]).lower()
        if _key_surname(entry.citation_key) not in re.sub(r"[^a-z0-9]", "", first_segment):
            return []  # nama pada kunci harus berasal dari segmen penulis di awal catatan
        return [
            Citation(
                raw_text=short,
                citation_key=entry.citation_key,
                authors=entry.authors,
                year=entry.year,
                title=entry.title,
            )
        ]

    def _legal_note_citation(self, text: str, short: str) -> list[Citation]:
        """Gaya hukum: "Nama, Judul, Penerbit, Kota, Tahun, hlm. N"
        atau "Nama, Judul (Kota: Penerbit, 2014)"."""
        body = _LEAD_WORDS.sub("", text)
        paren = _LEGAL_PAREN.match(body)
        if paren:
            names = [
                self._person_surname_phrase(part)
                for part in re.split(r"\s+(?:dan|and)\s+|\s*&\s*", paren.group("a"))
            ]
            authors = [n for n in names if n]
            key = make_key(authors[0], paren.group("y")) if authors else None
            if key:
                return [
                    Citation(
                        raw_text=short,
                        citation_key=key,
                        authors=authors,
                        year=int(paren.group("y")[:4]),
                        title=paren.group("t").strip(" .,"),
                    )
                ]
        comma = self._parse_comma_style(body)
        if comma is None:
            # "Nama, Judul, Penerbit, edisi revisi 2009, hlm. 110": tahun menempel pada
            # keterangan edisi/cetakan berhuruf kecil.
            segs = [s.strip() for s in body.split(",")]
            first = segs[0] if segs else ""
            if re.fullmatch(rf"{_NAME}(?:\s+{_NAME}){{0,3}}", first):
                for seg in segs[2:]:
                    edition = _EDITION_YEAR.match(seg)
                    if edition:
                        comma = (edition.group(1), [first], [], segs[1].strip(" .") or None)
                        break
        if comma is not None:
            year, authors, _aliases, title = comma
            key = make_key(authors[0], year) if authors else None
            if key:
                return [
                    Citation(
                        raw_text=short,
                        citation_key=key,
                        authors=authors,
                        year=int(year[:4]),
                        title=title,
                    )
                ]
        return []

    # ---- bibliography ------------------------------------------------------------

    def parse_reference(
        self, text: str, *, fallback_authors: Sequence[str] | None = None
    ) -> Citation:
        """Parse one bibliography entry into a Citation (best-effort)."""
        raw = normalize_ws(text)
        doi_match = _DOI.search(raw)
        doi = (clean_doi(doi_match.group(1)) or None) if doi_match else None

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

        authors: list[str] = []
        first_phrase = ""
        alias_phrases: list[str] = []
        title: str | None = None
        resolved = False

        paren = _YEAR_PAREN.search(working[:250])
        if paren:
            year_str = paren.group(1)
            prefix, after = working[: paren.start()], working[paren.end() :]
        else:
            comma = self._parse_comma_style(working)
            if comma is not None:
                year_str, authors, alias_phrases, title = comma
                first_phrase = authors[0] if authors else ""
                resolved = True
            else:
                dotted = _YEAR_DOT.search(working[:250])
                if dotted:
                    year_str = dotted.group(1)
                    prefix, after = working[: dotted.start()], working[dotted.end() :]

        if resolved:
            if is_ditto:
                authors = list(fallback_authors or [])
                first_phrase = authors[0] if authors else ""
                alias_phrases = []
        elif is_ditto and year_str:
            if fallback_authors:
                authors = list(fallback_authors)
                first_phrase = authors[0]
        elif year_str and prefix and len(prefix) <= 250 and not _NO_FIRST_AUTHOR.match(prefix):
            matches = list(_AUTHOR_FORM.finditer(prefix))
            authors = [(m.group("s") or m.group("c")).strip() for m in matches]
            anchored = self._anchored_first_author(prefix, matches)
            if anchored is not None:
                authors = [anchored, *(a for a in authors if a != anchored)]
            if authors:
                first_phrase = authors[0]
            else:
                authors, alias_phrases = self._organisation_authors(prefix)
                first_phrase = authors[0] if authors else ""

        key = make_key(first_phrase, year_str) if first_phrase and year_str else None
        alias_keys: list[str] = []
        if key and year_str:
            for phrase in alias_phrases:
                alias = make_key(phrase, year_str)
                if alias and alias != key and alias not in alias_keys:
                    alias_keys.append(alias)
        if title is None and year_str and not resolved:
            title = self._guess_title(after)
        year_int = int(year_str[:4]) if year_str and year_str[:4].isdigit() else None
        return Citation(
            raw_text=raw,
            citation_key=key,
            alias_keys=alias_keys,
            authors=authors,
            year=year_int,
            title=title,
            doi=doi,
            is_bibliography_entry=True,
        )

    @staticmethod
    def _organisation_authors(prefix: str) -> tuple[list[str], list[str]]:
        """Return (authors, alias_phrases) for an organisation-style author block.

        Singkatan eksplisit: ``[BPS] Badan Pusat Statistik``, ``Nama Lengkap (SINGKATAN)`` atau
        ``SINGKATAN (Nama Lengkap)``. Tidak ada tebakan dari huruf awal. Nama lembaga berawalan
        kata baku ("Dewan", "World", ...) tidak dipecah di "dan"/"&"; kuncinya dari seluruh nama.
        """
        organisation = prefix.strip(" .,&")
        aliases: list[str] = []
        bracket = _BRACKET_ABBR.match(organisation)
        if bracket:
            organisation = bracket.group(2).strip(" .,&") or bracket.group(1)
            if bracket.group(2).strip(" .,&"):
                aliases.append(bracket.group(1))
        paren_abbr = _PAREN_ABBR.match(organisation)
        acronym_first = _ACRONYM_FIRST.match(organisation)
        if paren_abbr:
            organisation = paren_abbr.group(1).strip(" .,&")
            aliases.append(paren_abbr.group(2))
        elif acronym_first:
            organisation = acronym_first.group(1)
            aliases.append(acronym_first.group(2))
        if not organisation:
            return [], []
        if org_slug(organisation):
            return [organisation], aliases  # nama lembaga tidak dipecah di dan/&
        parts = [
            seg.strip(" .,&")
            for seg in re.split(r"\s+(?:dan|and)\s+|\s*&\s*", organisation)
            if seg.strip(" .,&")
        ]
        return parts or [organisation], aliases

    @staticmethod
    def _person_surname_phrase(segment: str) -> str:
        """Drop trailing initials ("Youd T.L." -> "Youd", "Garrett JJ" -> "Garrett")."""
        phrase = segment.strip(" .,;")
        if re.fullmatch(r"[A-Z][a-z]{3,}[A-Z][a-z]{3,}", phrase) and not phrase.startswith(
            ("Mc", "Mac")
        ):
            phrase = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", phrase)  # "KrisnaHarahap"
        tokens = phrase.split()
        while len(tokens) > 1:
            token = tokens[-1]
            dotted_or_single = bool(_INITIAL_TOKEN.fullmatch(token)) and (
                "." in token or len(token) == 1
            )
            caps_initials = len(tokens) == 2 and bool(re.fullmatch(r"[A-ZÀ-Þ]{2,3}", token))
            if not (dotted_or_single or caps_initials):
                break
            tokens.pop()
        return " ".join(tokens)

    def _parse_comma_style(
        self, working: str
    ) -> tuple[str, list[str], list[str], str | None] | None:
        """Parse "Penulis, [Inisial,] Tahun, Judul..." and "Penulis, Judul, Penerbit, Kota, Tahun".

        The year is the first comma segment that is exactly a year. The first author is
        always the first segment (never a later co-author). Returns
        (year, authors, alias_phrases, title) or None if the entry is not in this style.
        """
        segs = [s.strip() for s in working.split(",")]
        year_idx = next((i for i, s in enumerate(segs) if i > 0 and _YEAR_SEG.match(s)), None)
        if year_idx is None:
            return None
        year_match = _YEAR_SEG.match(segs[year_idx])
        assert year_match is not None
        year = year_match.group(1)
        first = segs[0]
        if first and (len(first.split()) > 8 or re.search(r"\d", first)):
            return None
        end = 1
        while end < year_idx and _continues_name(segs[end]):
            end += 1
        authors: list[str] = []
        aliases: list[str] = []
        if first and (first[0].isupper() or first[0] == "["):
            if first.startswith("[") or "(" in first:
                authors, aliases = self._organisation_authors(first)
            else:
                for part in re.split(r"\s+(?:dan|and)\s+|\s*&\s*", first):
                    phrase = self._person_surname_phrase(part)
                    if phrase:
                        authors.append(phrase)
            for seg in segs[1:end]:
                connector = _CONNECTOR_SEG.match(seg)
                if connector:
                    other = self._person_surname_phrase(connector.group(1))
                    if other:
                        authors.append(other)
        elif first:
            return None  # bukan pola penulis ("...", huruf kecil): biarkan jalur lain
        title_idx = year_idx + 1 if year_idx == end else end
        title_seg = segs[title_idx] if title_idx < len(segs) else ""
        title = title_seg.strip(' .,*_"\u201c\u201d') or None
        return year, authors, aliases, title

    @staticmethod
    def _anchored_first_author(prefix: str, matches: Sequence[re.Match[str]]) -> str | None:
        """Penulis pertama dari segmen koma pertama prefix bila hasil cocok pertama menyimpang.

        Berlaku untuk "Nama, NamaDepan., ..." (nama depan lengkap) dan inisial dua huruf
        ("Nama, Ab. C., ..."): bentuk itu tidak dikenali ``_AUTHOR_FORM`` sehingga hasil cocok
        pertama berasal dari penulis lain atau tidak ada. Syarat: prefix berkoma tanpa kurung
        atau siku, segmen pertama satu kata nama (partikel boleh, tanpa digit, bukan kata label),
        dan hasil cocok pertama tidak berawal di segmen itu.
        """
        if "(" in prefix or "[" in prefix:
            return None
        head, comma, _ = prefix.partition(",")
        segment = head.strip()
        if not comma or not segment or re.search(r"\d", segment):
            return None
        if segment.lower() in _NOT_AUTHORS or segment.lower() in _LABEL_WORDS:
            return None
        if not _SINGLE_NAME.fullmatch(segment):
            return None
        if matches and matches[0].start() < len(head):
            return None
        return CitationExtractor._person_surname_phrase(segment) or None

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
        """Extract structured entries from the Daftar Pustaka / References section.

        Untuk PDF (``metadata["bibliography_split_inline"]``), paragraf pustaka yang menyatukan
        dua entri dipecah di titik batas entri baru. Entri .docx/.md tidak disentuh.
        """
        entries: list[Citation] = []
        last_authors: list[str] = []
        source_lines = bool(document.metadata.get("line_numbers_are_source", True))
        split_inline = bool(document.metadata.get("bibliography_split_inline", False))
        for index in sorted(document.bibliography_paragraph_indices()):
            paragraph = document.paragraphs[index]
            if paragraph.is_heading or not paragraph.text.strip():
                continue
            if _BIB_SUBHEADING.match(normalize_ws(paragraph.text)):
                last_authors = []  # sub-judul ("Literatur:", "Peraturan Perundang-Undangan")
                continue
            texts = split_merged_entries(paragraph.text) if split_inline else [paragraph.text]
            for text in texts:
                entry = self.parse_reference(text, fallback_authors=last_authors)
                if entry.authors and entry.citation_key:
                    last_authors = list(entry.authors)  # hanya penulis sah yang boleh di-ditto
                entry.location = SourceLocation(
                    section=paragraph.section,
                    paragraph_index=paragraph.index,
                    line_number=document.paragraph_line(index) if source_lines else None,
                    page_number=paragraph.page_number,
                )
                entries.append(entry)
        return entries


_MERGED_START = re.compile(
    rf"(?<=\.)\s+(?={_PARTICLE_RE}{_NAME}(?:\s{_NAME}){{0,2}},\s*"
    rf"(?:[A-ZÀ-Þ]\.\s*-?\s*){{1,4}}(?:,|&|\s+\())"
)
_ANY_YEAR = re.compile(rf"{_YEAR}|n\.d\.|t\.t\.")


def split_merged_entries(text: str) -> list[str]:
    """Pecah paragraf pustaka yang memuat dua entri atau lebih ("... Research. Isnaini, W., ...").

    Titik pecah hanya sesudah ". " yang diikuti pola awal entri ("Nama, I.") bila bagian
    sebelumnya sudah memuat tahun dan bagian sesudahnya memuat tahun dalam 300 karakter pertama.
    """
    pieces: list[str] = []
    start = 0
    for match in _MERGED_START.finditer(text):
        head = text[start : match.start()]
        tail = text[match.end() :]
        if len(head) >= 40 and _ANY_YEAR.search(head) and _ANY_YEAR.search(tail[:300]):
            pieces.append(head.strip())
            start = match.end()
    pieces.append(text[start:].strip())
    return [piece for piece in pieces if piece]
