"""Pembuat PDF teks sintetis minimal (tanpa dependensi) untuk menguji ingest ``./refs/``.

Setiap halaman berisi daftar paragraf; paragraf dibungkus manual menjadi baris Helvetica 11 pt
dengan jarak antarparagraf lebih besar supaya pembaca PDF memisahkannya sebagai paragraf.
Hanya karakter Latin-1 yang didukung.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

_LINE_HEIGHT = 14
_PARAGRAPH_GAP = 14
_TOP = 780
_LEFT = 72
_WRAP = 85


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _page_stream(paragraphs: list[str]) -> bytes:
    y = _TOP
    parts: list[str] = []
    for paragraph in paragraphs:
        for line in textwrap.wrap(paragraph, _WRAP) or [""]:
            parts.append(f"BT /F1 11 Tf 1 0 0 1 {_LEFT} {y} Tm ({_escape(line)}) Tj ET")
            y -= _LINE_HEIGHT
        y -= _PARAGRAPH_GAP
    return "\n".join(parts).encode("latin-1")


def build_pdf(pages: list[list[str]]) -> bytes:
    """Bangun bytes PDF dari ``pages`` (satu daftar paragraf per halaman)."""
    objects: list[bytes] = []
    page_ids = [4 + 2 * i for i in range(len(pages))]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    for index, paragraphs in enumerate(pages):
        content_id = page_ids[index] + 1
        objects.append(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
            ).encode()
        )
        stream = _page_stream(paragraphs)
        objects.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n"
    ).encode()
    return bytes(out)


def write_text_pdf(path: Path, pages: list[list[str]]) -> Path:
    """Tulis PDF teks sintetis ke ``path`` dan kembalikan path-nya."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(build_pdf(pages))
    return path


def write_blank_pdf(path: Path, page_count: int = 2) -> Path:
    """Tulis PDF tanpa lapisan teks (meniru hasil pindai tanpa OCR)."""
    return write_text_pdf(path, [[] for _ in range(page_count)])
