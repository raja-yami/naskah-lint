"""Pemetaan deterministik entri pustaka/kunci sitasi ke dokumen PDF di indeks ``./refs/``.

Tiga tingkat, dicoba berurutan; tingkat pertama yang menghasilkan jawaban menang:

1. **Override eksplisit** ``refs/index.yaml`` (diedit manual, selalu menang)::

       version: 1
       map:
         sari2020: sari-laju-reaksi.pdf          # kunci sitasi (sama dengan kunci di naskah)
         10.1016/j.example.2020.01.001: a/b.pdf  # atau DOI

2. **Otomatis dari isi PDF** (potongan teks yang seluruhnya berada di dua halaman awal, diekstrak
   saat ingest): DOI entri yang tertulis di halaman awal, lalu judul entri (urutan kata utuh,
   minimal 4 kata) di halaman awal.
3. **Konvensi nama berkas** ``penulis-tahun.pdf`` (mis. ``sari-2020.pdf``,
   ``Dewan_Energi_Nasional_2023.pdf``): token nama penulis sama dengan kunci entri dan tahun sama.

Bila satu tingkat menemukan lebih dari satu dokumen, hasilnya ``ambiguous`` (tidak ditebak dan
tidak turun ke tingkat berikutnya). Hasil ``unmatched`` berarti tidak ada tingkat yang cocok.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from naskah_lint.doi import clean_doi, is_valid_doi, normalize_doi
from naskah_lint.models.schemas import Citation
from naskah_lint.parsers.citation_extractor import make_key
from naskah_lint.storage.refs_index import DocStatus, RefsIndex, SourceDoc
from naskah_lint.textutils import ascii_fold, search_tokens

OVERRIDE_FILENAME = "index.yaml"
FRONT_MATTER_PAGES = 2
MIN_TITLE_TOKENS = 4

ResolutionMethod = Literal["override", "doi_first_page", "title_first_page", "filename", "none"]
ResolutionStatus = Literal["resolved", "ambiguous", "missing_file", "unmatched"]

_DOI_IN_TEXT = re.compile(r"10\.\d{4,9}/[^\s\"<>]+")
_YEAR = r"(?:1[4-9]|20)\d{2}"
_KEY_PARTS = re.compile(rf"^(?P<name>.*?)(?P<year>{_YEAR}[a-z]?|nd)$")
_FILE_TOKEN = re.compile(rf"(?P<year>{_YEAR}[a-z]?)(?![a-z0-9])|[a-z]+|\d+")
_NAME_STOPWORDS = frozenset({"dkk", "et", "al", "etal", "dan", "and", "pdf"})


class RefsOverrideFile(BaseModel):
    """Isi ``refs/index.yaml``. Kunci tak dikenal ditolak agar salah ketik terlihat."""

    model_config = ConfigDict(extra="forbid")

    version: int = 1
    map: dict[str, str] = Field(default_factory=dict)


class Resolution(BaseModel):
    """Hasil pemetaan satu entri/kunci ke dokumen indeks."""

    model_config = ConfigDict(extra="forbid")

    key: str | None = None
    method: ResolutionMethod = "none"
    status: ResolutionStatus = "unmatched"
    doc_id: int | None = None
    path: str | None = None
    doc_status: DocStatus | None = None
    candidates: list[str] = Field(default_factory=list)
    detail: str = ""

    @property
    def resolved(self) -> bool:
        """True bila tepat satu dokumen terpilih."""
        return self.status == "resolved"


def load_overrides(refs_dir: Path) -> RefsOverrideFile | None:
    """Baca ``refs/index.yaml``; ``None`` bila tidak ada. ``ValueError`` bila isinya tidak valid."""
    path = refs_dir / OVERRIDE_FILENAME
    if not path.is_file():
        return None
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path}: tidak bisa dibaca sebagai YAML ({exc})") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: isi harus berupa mapping YAML.")
    if isinstance(raw.get("map"), dict):
        raw["map"] = {str(k): v for k, v in raw["map"].items()}
    try:
        return RefsOverrideFile.model_validate(raw)
    except ValidationError as exc:
        raise ValueError(f"{path}: skema tidak valid ({exc.errors()[0]['msg']}).") from exc


def _is_doi_like(value: str) -> bool:
    lowered = value.strip().lower()
    return lowered.startswith(("10.", "doi:")) or "doi.org/" in lowered


def _norm_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", ascii_fold(value))


def _norm_path(value: str) -> str:
    return posixpath.normpath(value.strip().replace("\\", "/")).lstrip("/").casefold()


def parse_filename(stem: str) -> tuple[list[str], str | None]:
    """Pecah nama berkas menjadi (token nama penulis, tahun) menurut konvensi ``penulis-tahun``."""
    names: list[str] = []
    year: str | None = None
    for match in _FILE_TOKEN.finditer(ascii_fold(stem)):
        if match.group("year"):
            year = year or match.group("year")
        elif match.group(0).isalpha() and match.group(0) not in _NAME_STOPWORDS:
            names.append(match.group(0))
    return names, year


def _key_pairs(entry: Citation) -> list[tuple[str, str]]:
    """Pasangan (nama, tahun) dari kunci entri, kunci alias, atau penulis pertama + tahun."""
    keys = [k for k in [entry.citation_key, *entry.alias_keys] if k]
    if not keys and entry.authors and entry.year is not None:
        generated = make_key(entry.authors[0].split(",")[0], str(entry.year))
        keys = [generated] if generated else []
    pairs: list[tuple[str, str]] = []
    for key in keys:
        match = _KEY_PARTS.match(key)
        if match and match.group("name") and match.group("year") != "nd":
            pairs.append((match.group("name"), match.group("year")))
    return pairs


def _filename_matches(names: list[str], file_year: str | None, name: str, year: str) -> bool:
    if not file_year or file_year[:4] != year[:4]:
        return False
    if file_year[4:] and year[4:] and file_year[4:] != year[4:]:
        return False
    return name in names or name == "".join(names)


class _Profile:
    """Isi halaman awal satu dokumen: DOI yang tertulis dan teks ternormalisasi."""

    def __init__(self, texts: Sequence[tuple[str, str]]) -> None:
        self.dois: set[str] = set()
        for raw, _norm in texts:
            for found in _DOI_IN_TEXT.findall(raw):
                cleaned = clean_doi(found).lower()
                if is_valid_doi(cleaned):
                    self.dois.add(cleaned)
        self.norm_text = f" {' '.join(norm for _raw, norm in texts)} "


class RefsResolver:
    """Memetakan entri pustaka atau kunci sitasi ke ``SourceDoc`` di ``RefsIndex``."""

    def __init__(self, index: RefsIndex, refs_dir: Path | None = None) -> None:
        self.index = index
        self.warnings: list[str] = []
        self._docs: list[SourceDoc] = index.list_docs()
        self._by_path = {_norm_path(d.path): d for d in self._docs}
        self._by_id = {d.doc_id: d for d in self._docs}
        self._override_keys: dict[str, str] = {}
        self._override_dois: dict[str, str] = {}
        self._profiles: dict[int, _Profile] | None = None
        if refs_dir is not None:
            try:
                overrides = load_overrides(refs_dir)
            except ValueError as exc:
                self.warnings.append(f"{exc} Override diabaikan.")
                overrides = None
            for raw_key, value in (overrides.map if overrides else {}).items():
                if _is_doi_like(raw_key):
                    self._override_dois[normalize_doi(raw_key)] = value
                else:
                    self._override_keys[_norm_key(raw_key)] = value

    # ---- API publik ----------------------------------------------------------------------

    def resolve(self, entry: Citation) -> Resolution:
        """Petakan satu entri pustaka (atau sitasi) ke dokumen; lihat tingkat di docstring modul."""
        key = entry.citation_key
        for tier in (self._by_override, self._by_front_matter, self._by_filename):
            outcome = tier(entry, key)
            if outcome is not None:
                return outcome
        return Resolution(key=key, detail="Tidak ada tingkat pemetaan yang cocok.")

    def resolve_key(self, key: str) -> Resolution:
        """Petakan kunci sitasi saja (tingkat 1 dan 3; tingkat 2 butuh DOI/judul entri)."""
        return self.resolve(Citation(raw_text=key, citation_key=key))

    def resolve_all(self, entries: Sequence[Citation]) -> list[tuple[Citation, Resolution]]:
        """Petakan semua entri."""
        return [(entry, self.resolve(entry)) for entry in entries]

    # ---- tingkat -------------------------------------------------------------------------

    def _result(
        self, key: str | None, method: ResolutionMethod, docs: Sequence[SourceDoc], detail: str
    ) -> Resolution:
        if len(docs) == 1:
            doc = docs[0]
            return Resolution(
                key=key,
                method=method,
                status="resolved",
                doc_id=doc.doc_id,
                path=doc.path,
                doc_status=doc.status,
                detail=detail,
            )
        return Resolution(
            key=key,
            method=method,
            status="ambiguous",
            candidates=sorted(d.path for d in docs),
            detail=f"{len(docs)} dokumen cocok ({detail}); tambahkan di {OVERRIDE_FILENAME}.",
        )

    def _by_override(self, entry: Citation, key: str | None) -> Resolution | None:
        target: str | None = None
        origin = ""
        if entry.doi:
            target = self._override_dois.get(normalize_doi(entry.doi))
            origin = f"DOI {normalize_doi(entry.doi)}"
        if target is None:
            for candidate in [entry.citation_key, *entry.alias_keys]:
                if candidate and _norm_key(candidate) in self._override_keys:
                    target = self._override_keys[_norm_key(candidate)]
                    origin = f"kunci {candidate}"
                    break
        if target is None:
            return None
        doc = self._by_path.get(_norm_path(target))
        if doc is None:
            return Resolution(
                key=key,
                method="override",
                status="missing_file",
                detail=(
                    f"{OVERRIDE_FILENAME} memetakan {origin} ke '{target}', tetapi berkas itu "
                    "tidak ada di indeks (periksa nama berkas atau jalankan index-refs)."
                ),
            )
        return self._result(key, "override", [doc], f"{OVERRIDE_FILENAME}: {origin}")

    def _front_matter_profiles(self) -> dict[int, _Profile]:
        if self._profiles is None:
            raw = self.index.front_matter(FRONT_MATTER_PAGES)
            self._profiles = {
                doc_id: _Profile(texts) for doc_id, texts in raw.items() if doc_id in self._by_id
            }
        return self._profiles

    def _by_front_matter(self, entry: Citation, key: str | None) -> Resolution | None:
        profiles = self._front_matter_profiles()
        if entry.doi:
            wanted = normalize_doi(entry.doi)
            matches = [self._by_id[i] for i, p in sorted(profiles.items()) if wanted in p.dois]
            if matches:
                return self._result(key, "doi_first_page", matches, f"DOI {wanted} di halaman awal")
        tokens = search_tokens(entry.title or "")
        if len(tokens) >= MIN_TITLE_TOKENS:
            phrase = f" {' '.join(tokens)} "
            matches = [self._by_id[i] for i, p in sorted(profiles.items()) if phrase in p.norm_text]
            if matches:
                return self._result(key, "title_first_page", matches, "judul di halaman awal")
        return None

    def _by_filename(self, entry: Citation, key: str | None) -> Resolution | None:
        pairs = _key_pairs(entry)
        if not pairs:
            return None
        matches: list[SourceDoc] = []
        for doc in self._docs:
            names, file_year = parse_filename(Path(doc.path).stem)
            if any(_filename_matches(names, file_year, n, y) for n, y in pairs):
                matches.append(doc)
        if not matches:
            return None
        return self._result(key, "filename", matches, "nama berkas penulis-tahun")
