"""Pengenal judul bagian daftar pustaka (modul kecil tanpa dependensi, bebas siklus impor)."""

from __future__ import annotations

import re

# Judul bagian daftar pustaka (opsional diawali "BAB V"/nomor). Dipakai untuk mengenali heading
# DOCX tanpa style Heading dan oleh ekstraktor sitasi untuk mencari awal daftar pustaka.
BIBLIOGRAPHY_TITLE = re.compile(
    r"^\s*(?:bab\s+[\divxlc]+\s*[.:\-]?\s*)?(?:\d+(?:\.\d+)*\.?\s+)?"
    r"(?:daftar\s+pustaka|daftar\s+referensi|daftar\s+rujukan|daftar\s+acuan|referensi|rujukan|"
    r"references?|reference\s+list|bibliography|works\s+cited|literature\s+cited)\s*:?\s*$",
    re.IGNORECASE,
)


def is_bibliography_title(text: str) -> bool:
    """True bila ``text`` hanya berisi judul daftar pustaka ("DAFTAR PUSTAKA", dst.)."""
    return bool(BIBLIOGRAPHY_TITLE.match(text))
