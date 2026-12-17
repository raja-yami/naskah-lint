"""Pembersihan dan normalisasi DOI.

DOI yang diekstrak dari PDF/DOCX sering membawa sisa: spasi, karakter tak terlihat, huruf
non-ASCII buntut (misalnya ``ï`` dari artefak ekstraksi), tanda baca penutup kalimat, atau
kurung tutup yatim. Modul ini membuang sisa di ujung saja. Karakter di bagian tengah tidak
disentuh, sehingga DOI sah seperti ``10.1016/S0140-6736(20)30183-5`` atau
``10.1002/(SICI)1097-4571(199806)49:8<693::AID-ASI4>3.0.CO;2-O`` tetap utuh.
"""

from __future__ import annotations

import re

_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
# Karakter tak terlihat: zero-width, soft hyphen, BOM, word joiner.
_INVISIBLE = re.compile("[\u200b\u200c\u200d\u2060\ufeff\u00ad]")
_VALID = re.compile(r"^10\.\d{4,9}/\S+$")
_TRAILING_PUNCT = ".,;:!?'\"*"
_PAIRS = {")": "(", "]": "[", "}": "{"}


def clean_doi(raw: str) -> str:
    """Bersihkan DOI tanpa mengubah huruf besar/kecil.

    Urutan: buang karakter tak terlihat, potong pada spasi pertama, buang prefiks URL/``doi:``,
    lalu kupas ujung berulang kali (huruf non-ASCII, tanda baca penutup kalimat, dan kurung
    tutup yatim yang tidak berpasangan di dalam DOI). Bila hasilnya bukan DOI yang valid,
    kembalikan teks yang sudah dibersihkan seadanya agar tidak merusak masukan aneh.
    """
    text = _INVISIBLE.sub("", raw).strip()
    text = _PREFIX.sub("", text).strip()
    parts = text.split()
    text = parts[0] if parts else ""
    while text:
        last = text[-1]
        if (
            ord(last) > 0x7F
            or last in _TRAILING_PUNCT
            or last in _PAIRS
            and text.count(last) > text.count(_PAIRS[last])
        ):
            text = text[:-1]
        else:
            break
    return text


def normalize_doi(raw: str) -> str:
    """DOI bersih dalam huruf kecil (DOI tidak peka huruf besar/kecil), untuk kunci dan API."""
    return clean_doi(raw).lower()


def is_valid_doi(value: str) -> bool:
    """True bila ``value`` berbentuk ``10.<4-9 digit>/<akhiran>`` tanpa spasi."""
    return bool(_VALID.match(value))
