"""Ingest PDF ``./refs/`` ke ``refs.sqlite``: ekstraksi, chunking, dan reindex inkremental.

Semua proses lokal (tanpa jaringan). Alur ``RefsIndexer.sync``:

1. Pindai ``*.pdf`` di folder (rekursif); path disimpan relatif dan memakai ``/``.
2. Cek cepat ``size`` + ``mtime_ns`` + ``extractor_version``. Hanya berkas yang berubah yang
   di-hash ``sha256``; bila hash sama, hanya cap waktu yang diperbarui (tanpa ekstraksi ulang).
3. Berkas yang diganti nama (hash sama dengan entri yang berkasnya hilang) cukup dipindah path-nya.
4. Berkas baru/berubah diekstrak, dipotong, dan disimpan per dokumen (satu transaksi per PDF,
   hemat memori). Entri yang berkasnya sudah dihapus dari folder dibersihkan.

Chunking: paragraf (per halaman, paragraf lintas halaman digabung) dipotong menjadi ~800
karakter dengan overlap ~100 karakter. ``char_start``/``char_end`` menunjuk ke *teks kanonik*
dokumen (semua paragraf digabung dengan baris kosong), sehingga
``text == kanonik[char_start:char_end]``.
``page_start``/``page_end`` adalah rentang halaman paragraf yang bersinggungan dengan potongan.
"""

from __future__ import annotations

import hashlib
import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import pdfplumber
from pydantic import BaseModel, ConfigDict, Field

from naskah_lint.parsers.pdf_parser import PdfPageText, PdfTextExtraction, extract_pdf_pages
from naskah_lint.storage.refs_index import ChunkRecord, DocStatus, RefsIndex, SourceDoc
from naskah_lint.textutils import normalize_search_text, normalize_ws, search_tokens

EXTRACTOR_NAME = "pdfplumber"
EXTRACTOR_REVISION = "1"  # naikkan bila logika ekstraksi/normalisasi berubah (memicu reindex)
TARGET_CHARS = 800
MAX_CHARS = 1000
MIN_CHARS = 200
OVERLAP_CHARS = 100
PARAGRAPH_SEPARATOR = "\n\n"
MAX_ERROR_CHARS = 500

_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")
_SENTENCE_END = re.compile(r"[.!?:;][\"')\]\u201d\u2019]*$")
_HYPHEN_END = re.compile(r"[A-Za-z\u00c0-\u00de\u00e0-\u00fe]-$")

Extractor = Callable[[Path], PdfTextExtraction]
ProgressCallback = Callable[[int, int, str], None]


def extractor_version() -> str:
    """Versi ekstraksi+chunking; berubah bila parameter chunk, revisi, atau pdfplumber berubah."""
    return (
        f"r{EXTRACTOR_REVISION}+chunk{TARGET_CHARS}/{OVERLAP_CHARS}"
        f"+pdfplumber{getattr(pdfplumber, '__version__', '?')}"
    )


@dataclass(frozen=True)
class PageParagraph:
    """Paragraf dengan rentang halaman (``page_end`` > ``page_start`` bila melintasi halaman)."""

    text: str
    page_start: int
    page_end: int


# ---- chunking ------------------------------------------------------------------------------


def _continues_previous(prev: str, curr: str) -> bool:
    if not curr:
        return False
    if _HYPHEN_END.search(prev) and curr[0].islower():
        return True
    return not _SENTENCE_END.search(prev) and curr[0].islower()


def _join(prev: str, curr: str) -> str:
    if _HYPHEN_END.search(prev) and curr[0].islower():
        return prev[:-1] + curr
    return f"{prev} {curr}"


def merge_page_paragraphs(pages: Sequence[PdfPageText]) -> list[PageParagraph]:
    """Susun paragraf dokumen; paragraf yang berlanjut di halaman berikutnya digabung."""
    merged: list[PageParagraph] = []
    for page in pages:
        for position, raw in enumerate(page.paragraphs):
            text = normalize_ws(raw)
            if not text:
                continue
            if (
                position == 0
                and merged
                and merged[-1].page_end == page.page - 1
                and _continues_previous(merged[-1].text, text)
            ):
                prev = merged[-1]
                merged[-1] = PageParagraph(_join(prev.text, text), prev.page_start, page.page)
            else:
                merged.append(PageParagraph(text, page.page, page.page))
    return merged


def canonical_text(paragraphs: Sequence[PageParagraph]) -> str:
    """Teks kanonik dokumen: semua paragraf digabung dengan baris kosong."""
    return PARAGRAPH_SEPARATOR.join(p.text for p in paragraphs)


def _split_long_paragraph(text: str) -> list[tuple[int, int]]:
    """Pecah paragraf > ``TARGET_CHARS`` pada batas kalimat, lalu pada spasi bila perlu."""
    length = len(text)
    bounds = sorted({0, length, *(m.end() for m in _SENTENCE_BREAK.finditer(text))})
    units: list[tuple[int, int]] = []
    cur = 0
    for i in range(1, len(bounds)):
        end = bounds[i]
        if end - cur <= TARGET_CHARS:
            continue
        prev = bounds[i - 1]
        if prev > cur:
            units.append((cur, prev))
            cur = prev
        while end - cur > TARGET_CHARS:
            cut = text.rfind(" ", cur + 1, cur + TARGET_CHARS + 1)
            if cut <= cur:
                cut = cur + TARGET_CHARS
            units.append((cur, cut))
            cur = cut
    if cur < length:
        units.append((cur, length))
    return units


def _next_start(stream: str, start: int, end: int) -> int:
    """Awal potongan berikutnya: mundur ``OVERLAP_CHARS`` dari ``end``, rapat ke awal kata."""
    pos = end - OVERLAP_CHARS
    if pos <= start:
        return end
    if not stream[pos - 1].isspace():
        gap = next((i for i in range(pos, end) if stream[i].isspace()), None)
        if gap is None:
            return end
        pos = gap
    while pos < end and stream[pos].isspace():
        pos += 1
    return pos if start < pos < end else end


def chunk_paragraphs(paragraphs: Sequence[PageParagraph]) -> list[ChunkRecord]:
    """Potong paragraf menjadi ``ChunkRecord`` (~800 karakter, overlap ~100, halaman terjaga)."""
    if not paragraphs:
        return []
    stream = canonical_text(paragraphs)
    total = len(stream)
    para_starts: list[int] = []
    unit_ends: list[int] = []
    offset = 0
    for paragraph in paragraphs:
        para_starts.append(offset)
        if len(paragraph.text) <= TARGET_CHARS:
            unit_ends.append(offset + len(paragraph.text))
        else:
            unit_ends.extend(offset + end for _s, end in _split_long_paragraph(paragraph.text))
        offset += len(paragraph.text) + len(PARAGRAPH_SEPARATOR)

    chunks: list[ChunkRecord] = []
    pos = 0
    while pos < total:
        idx = bisect_right(unit_ends, pos + TARGET_CHARS) - 1
        end = unit_ends[idx] if idx >= 0 and unit_ends[idx] > pos else 0
        if end - pos < MIN_CHARS and end < total:
            idx = bisect_right(unit_ends, pos + MAX_CHARS) - 1
            if idx >= 0 and unit_ends[idx] > end:
                end = unit_ends[idx]
        if end <= pos:  # tidak ada batas unit dalam jangkauan: potong keras pada spasi
            limit = min(pos + TARGET_CHARS, total)
            cut = stream.rfind(" ", pos + 1, limit + 1) if limit < total else limit
            end = cut if cut > pos else limit

        start, stop = pos, end
        while start < stop and stream[start].isspace():
            start += 1
        while stop > start and stream[stop - 1].isspace():
            stop -= 1
        text = stream[start:stop]
        norm = normalize_search_text(text)
        if text and norm:
            first = max(0, bisect_right(para_starts, start) - 1)
            last = max(first, bisect_left(para_starts, stop) - 1)
            chunks.append(
                ChunkRecord(
                    ord=len(chunks),
                    page_start=paragraphs[first].page_start,
                    page_end=paragraphs[last].page_end,
                    char_start=start,
                    char_end=stop,
                    text=text,
                    text_norm=norm,
                    token_count=len(search_tokens(text)),
                )
            )
        if end >= total:
            break
        pos = _next_start(stream, pos, end)
    return chunks


# ---- sinkronisasi folder ---------------------------------------------------------------------


class FileStat(BaseModel):
    """Berkas PDF di disk."""

    model_config = ConfigDict(extra="forbid")

    path: Path
    size: int
    mtime_ns: int


class SyncResult(BaseModel):
    """Ringkasan satu kali ``sync``."""

    model_config = ConfigDict(extra="forbid")

    scanned: int = 0
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    renamed: int = 0
    removed: int = 0
    chunks_written: int = 0
    no_text: list[str] = Field(default_factory=list)
    errors: list[tuple[str, str]] = Field(default_factory=list)
    duplicates: list[tuple[str, str]] = Field(default_factory=list)

    def info_messages(self) -> list[str]:
        """Ringkasan ``INFO`` untuk pengguna (PDF pindai, galat, duplikat); kosong bila bersih."""
        messages: list[str] = []
        if self.no_text:
            shown = ", ".join(self.no_text[:5]) + (", ..." if len(self.no_text) > 5 else "")
            messages.append(
                f"INFO: {len(self.no_text)} PDF tanpa lapisan teks (kemungkinan hasil pindai; "
                f"OCR belum didukung) tidak bisa dicari: {shown}."
            )
        if self.errors:
            shown = "; ".join(f"{p} ({m})" for p, m in self.errors[:3])
            messages.append(f"INFO: {len(self.errors)} PDF gagal diekstrak: {shown}.")
        if self.duplicates:
            shown = "; ".join(f"{a} = {b}" for a, b in self.duplicates[:3])
            messages.append(
                f"INFO: {len(self.duplicates)} PDF berisi sama dengan berkas lain dan tidak "
                f"diindeks ganda: {shown}."
            )
        return messages


class DiskDiff(BaseModel):
    """Selisih folder dan indeks menurut cek cepat (``size``/``mtime_ns``/versi, tanpa hash)."""

    model_config = ConfigDict(extra="forbid")

    new: list[str] = Field(default_factory=list)
    changed: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)

    @property
    def up_to_date(self) -> bool:
        """True bila tidak ada berkas baru, berubah, atau terhapus."""
        return not (self.new or self.changed or self.removed)


def scan_refs_dir(refs_dir: Path) -> dict[str, FileStat]:
    """Daftar ``*.pdf`` (rekursif) menurut path relatif posix. ``FileNotFoundError`` bila hilang."""
    if not refs_dir.is_dir():
        raise FileNotFoundError(f"Folder referensi tidak ditemukan: {refs_dir}")
    found: dict[str, FileStat] = {}
    for path in sorted(refs_dir.rglob("*")):
        if path.suffix.lower() != ".pdf" or not path.is_file():
            continue
        stat = path.stat()
        found[path.relative_to(refs_dir).as_posix()] = FileStat(
            path=path, size=stat.st_size, mtime_ns=stat.st_mtime_ns
        )
    return found


def sha256_file(path: Path) -> str:
    """SHA-256 isi berkas, dibaca per 1 MiB agar hemat memori."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class RefsIndexer:
    """Membangun dan memperbarui ``RefsIndex`` dari folder PDF secara inkremental."""

    def __init__(self, index: RefsIndex, extractor: Extractor = extract_pdf_pages) -> None:
        self.index = index
        self._extract = extractor

    def diff(self, refs_dir: Path) -> DiskDiff:
        """Bandingkan folder dengan indeks tanpa menulis apa pun (cek cepat, tanpa hash)."""
        disk = scan_refs_dir(refs_dir)
        version = extractor_version()
        docs = {d.path: d for d in self.index.list_docs()}
        changed = [
            rel
            for rel, stat in disk.items()
            if (doc := docs.get(rel)) is not None
            and (
                doc.size != stat.size
                or doc.mtime_ns != stat.mtime_ns
                or doc.extractor_version != version
            )
        ]
        return DiskDiff(
            new=[rel for rel in disk if rel not in docs],
            changed=changed,
            removed=sorted(p for p in docs if p not in disk),
        )

    def sync(
        self,
        refs_dir: Path,
        *,
        force: bool = False,
        on_progress: ProgressCallback | None = None,
    ) -> SyncResult:
        """Samakan indeks dengan folder; ``force`` mengindeks ulang semua berkas."""
        disk = scan_refs_dir(refs_dir)
        version = extractor_version()
        result = SyncResult(scanned=len(disk))
        docs = {d.path: d for d in self.index.list_docs()}
        stale = {p for p in docs if p not in disk}

        hashes: dict[str, str] = {}
        todo: list[str] = []
        for rel, stat in disk.items():
            doc = docs.get(rel)
            if (
                doc is not None
                and not force
                and doc.size == stat.size
                and doc.mtime_ns == stat.mtime_ns
                and doc.extractor_version == version
            ):
                result.unchanged += 1
                continue
            try:
                sha = sha256_file(stat.path)
            except OSError as exc:
                result.errors.append((rel, f"tidak bisa dibaca: {exc}"))
                continue
            if (
                doc is not None
                and not force
                and doc.sha256 == sha
                and doc.extractor_version == version
            ):
                self.index.touch_document(doc.doc_id, size=stat.size, mtime_ns=stat.mtime_ns)
                result.unchanged += 1
                continue
            hashes[rel] = sha
            todo.append(rel)

        # Berkas yang diganti nama: hash sama dengan entri yang berkasnya sudah tidak ada.
        reusable = {
            d.sha256: d
            for d in (docs[p] for p in stale)
            if d.extractor_version == version and not force
        }
        pending: list[str] = []
        for rel in todo:
            donor = reusable.pop(hashes[rel], None) if rel not in docs else None
            if donor is not None:
                stat = disk[rel]
                self.index.rename_document(
                    donor.doc_id, path=rel, size=stat.size, mtime_ns=stat.mtime_ns
                )
                stale.discard(donor.path)
                result.renamed += 1
            else:
                pending.append(rel)

        # Hapus entri usang dan entri yang isinya berubah sebelum menulis ulang.
        result.removed = self.index.delete_documents(sorted(stale))
        self.index.delete_documents(sorted(rel for rel in pending if rel in docs))

        for number, rel in enumerate(pending, start=1):
            if on_progress is not None:
                on_progress(number, len(pending), rel)
            self._index_file(
                rel, disk[rel], hashes[rel], version, is_update=rel in docs, result=result
            )
        return result

    def _index_file(
        self,
        rel: str,
        stat: FileStat,
        sha: str,
        version: str,
        *,
        is_update: bool,
        result: SyncResult,
    ) -> None:
        twin = self.index.get_doc_by_sha(sha)
        if twin is not None and twin.path != rel:
            result.duplicates.append((rel, twin.path))
            return
        status: DocStatus = "ok"
        error: str | None = None
        page_count = 0
        chunks: list[ChunkRecord] = []
        try:
            extraction = self._extract(stat.path)
            page_count = extraction.page_count
            if extraction.has_text:
                chunks = chunk_paragraphs(merge_page_paragraphs(extraction.pages))
            if not chunks:
                status = "no_text"
        except Exception as exc:  # satu PDF rusak tidak boleh menghentikan seluruh indeks
            status, error = "error", str(exc)[:MAX_ERROR_CHARS]
        self.index.replace_document(
            path=rel,
            sha256=sha,
            size=stat.size,
            mtime_ns=stat.mtime_ns,
            page_count=page_count,
            extractor=EXTRACTOR_NAME,
            extractor_version=version,
            status=status,
            error=error,
            chunks=chunks,
        )
        result.chunks_written += len(chunks)
        if is_update:
            result.updated += 1
        else:
            result.added += 1
        if status == "no_text":
            result.no_text.append(rel)
        elif status == "error":
            result.errors.append((rel, error or "galat tidak diketahui"))


def describe_doc_status(doc: SourceDoc) -> str:
    """Label status satu dokumen untuk tampilan CLI."""
    if doc.status == "ok":
        return f"ok ({doc.chunk_count} potongan, {doc.page_count} hlm.)"
    if doc.status == "no_text":
        return "tanpa teks (pindai; OCR belum didukung)"
    return f"galat: {doc.error or '-'}"
