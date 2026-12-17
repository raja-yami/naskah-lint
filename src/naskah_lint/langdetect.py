"""Tiny offline language detector (Indonesian vs English) based on function-word counts.

Tidak memakai model atau jaringan. Hanya menghitung kata fungsi yang paling sering muncul
pada tiap bahasa. Bila teks terlalu pendek atau sinyalnya seimbang, hasilnya ``"auto"``
(ragu) sehingga pemanggil tetap memakai perilaku lama (semua aturan bahasa).
"""

from __future__ import annotations

import re

AUTO = "auto"

# Kata fungsi khas; kata yang ada di kedua bahasa sengaja tidak dimasukkan.
_ID_WORDS = frozenset(
    {
        "yang", "dan", "di", "ke", "dari", "untuk", "dengan", "pada", "adalah", "ini", "itu",
        "tidak", "dalam", "atau", "akan", "juga", "oleh", "sebagai", "karena", "dapat", "bahwa",
        "serta", "telah", "para", "antara", "lebih", "sudah", "saat", "sehingga", "terhadap",
        "tersebut", "merupakan", "dilakukan", "menjadi", "masih", "bagi", "hanya", "setiap",
    }
)  # fmt: skip
_EN_WORDS = frozenset(
    {
        "the", "and", "of", "to", "in", "is", "that", "for", "with", "as", "on", "by", "are",
        "was", "this", "be", "from", "or", "which", "were", "have", "has", "not", "it", "at",
        "these", "their", "been", "can", "its", "than", "also", "such", "between", "into",
    }
)  # fmt: skip
_TOKEN = re.compile(r"[a-zà-ÿ']+")

MIN_FUNCTION_WORDS = 20
"""Jumlah minimum kata fungsi (Indonesia + Inggris) agar keputusan dianggap cukup yakin."""
DECISIVE_SHARE = 0.75
"""Porsi minimum salah satu bahasa terhadap seluruh kata fungsi yang cocok."""


def detect_language(text: str, min_words: int = MIN_FUNCTION_WORDS) -> str:
    """Return ``"id"`` or ``"en"``, or ``"auto"`` when the text is too short or ambiguous.

    ``min_words`` dapat diturunkan untuk unit pendek (mis. satu kalimat di GROUND-002);
    bawaannya tetap ``MIN_FUNCTION_WORDS`` untuk deteksi tingkat dokumen.
    """
    id_hits = en_hits = 0
    for token in _TOKEN.findall(text.lower()):
        if token in _ID_WORDS:
            id_hits += 1
        elif token in _EN_WORDS:
            en_hits += 1
    total = id_hits + en_hits
    if total < min_words:
        return AUTO
    if id_hits / total >= DECISIVE_SHARE:
        return "id"
    if en_hits / total >= DECISIVE_SHARE:
        return "en"
    return AUTO
