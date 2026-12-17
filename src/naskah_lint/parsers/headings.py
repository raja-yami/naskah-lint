"""Pola heading bernomor dan judul bagian baku yang dipakai bersama parser PDF dan DOCX.

Modul ini hanya berisi pola dan fungsi murni (tanpa I/O). Perilaku heading PDF tidak berubah
sejak dipindahkan dari ``pdf_parser.py``; parser DOCX memakai pola yang sama untuk heading
tanpa style (lihat ``classify_unstyled_heading``).
"""

from __future__ import annotations

import re

from naskah_lint.parsers.base import Block
from naskah_lint.parsers.bibtitle import is_bibliography_title

BAB_HEADING = re.compile(r"^\s*bab\s+(?:[ivxlc]+|\d+)\b", re.IGNORECASE)
NUM_HEADING = re.compile(r"^\s*(\d+(?:\.\d+)*)\.?\s+([A-ZÀ-Þ].+)$")
ALPHA_HEADING = re.compile(r"^\s*([A-Z])\.\s+([A-ZÀ-Þ].+)$")
ROMAN_HEADING = re.compile(r"^\s*([IVXLC]+)\.\s+([A-ZÀ-Þ].+)$")
ID_NUMBER = re.compile(r"\bN[IP]M\b|\d{6,}")

COMMON_HEADINGS = frozenset(
    {
        "abstrak",
        "abstract",
        "pendahuluan",
        "latar belakang",
        "rumusan masalah",
        "tujuan penelitian",
        "tinjauan pustaka",
        "landasan teori",
        "kajian pustaka",
        "metode",
        "metode penelitian",
        "metodologi",
        "metodologi penelitian",
        "hasil dan pembahasan",
        "hasil penelitian",
        "pembahasan",
        "kesimpulan",
        "simpulan",
        "kesimpulan dan saran",
        "saran",
        "penutup",
        "ucapan terima kasih",
        "acknowledgments",
        "acknowledgements",
        "lampiran",
    }
)

# Judul bagian baku tambahan yang hanya dipakai untuk heading DOCX tanpa style (PDF tidak
# memakainya supaya perilaku PDF tetap sama).
EXTRA_TITLES = frozenset(
    {
        "hasil",
        "tujuan",
        "manfaat penelitian",
        "kerangka teori",
        "dasar teori",
        "alat dan bahan",
        "prosedur",
        "prosedur kerja",
        "data pengamatan",
        "analisis data",
        "daftar isi",
        "kata pengantar",
        "introduction",
        "methods",
        "methodology",
        "results",
        "results and discussion",
        "discussion",
        "conclusion",
        "conclusions",
        "references",
    }
)


def match_heading_pattern(stripped: str, *, in_bibliography: bool = False) -> tuple[bool, int]:
    """Cocokkan pola heading bernomor/baku pada baris yang sudah di-strip.

    Mengembalikan ``(is_heading, level)``. Tidak memeriksa panjang maksimum, titik pengisi
    daftar isi, atau judul daftar pustaka (itu tanggung jawab pemanggil).
    """
    if BAB_HEADING.match(stripped) and len(stripped.split()) <= 10:
        return True, 1
    num_match = NUM_HEADING.match(stripped)
    if num_match and not ID_NUMBER.search(stripped):
        first_num = int(num_match.group(1).split(".")[0])
        rest = num_match.group(2).strip()
        has_long_colon_clause = ":" in rest and len(rest.split(":", 1)[1].split()) >= 3
        if (
            first_num < 50
            and len(rest.split()) <= 12
            and not has_long_colon_clause
            and not stripped.endswith((".", ",", ";"))
        ):
            return True, min(3, num_match.group(1).count(".") + 1)
    alpha_match = ALPHA_HEADING.match(stripped)
    if (
        not in_bibliography
        and alpha_match
        and len(stripped.split()) <= 10
        and not stripped.endswith((".", ",", ";"))
        and not _BIB_YEAR_PATTERN.search(stripped)
    ):
        return True, 2
    roman_match = ROMAN_HEADING.match(stripped)
    if roman_match and len(stripped.split()) <= 10 and not stripped.endswith((".", ",", ";")):
        return True, 1
    if stripped.lower().rstrip(":") in COMMON_HEADINGS and not stripped.endswith("."):
        return True, 1
    return False, 1


_BIB_YEAR_PATTERN = re.compile(r"(?:^|[.(,\s])(?:19|20)\d{2}[a-z]?(?:[.)\s,]|$)")
_TRAILING_PAGE_NUMBER = re.compile(r"\s\d{1,4}$")
_UNSTYLED_MAX_WORDS = 12
_UNSTYLED_MAX_CHARS = 110


def classify_unstyled_heading(
    text: str, *, all_bold: bool, larger_than_body: bool
) -> tuple[bool, int]:
    """Putuskan apakah paragraf DOCX tanpa style heading adalah heading (utamakan presisi).

    Semua sinyal harus terpenuhi: pendek, tanpa tanda baca penutup kalimat, seluruhnya tebal
    ATAU berfont lebih besar dari isi, DAN berpola ``BAB I`` / ``1.2 Judul`` / ``II. Judul``
    / judul bagian baku. Baris daftar isi (titik pengisi, tab, nomor halaman) ditolak.
    """
    stripped = text.strip()
    words = stripped.split()
    if not words or len(words) > _UNSTYLED_MAX_WORDS or len(stripped) > _UNSTYLED_MAX_CHARS:
        return False, 1
    if stripped.endswith((".", ",", ";", "?", "!")) or "\t" in text:
        return False, 1
    if re.search(r"(?:[.\u2026\u00b7]\s?){4,}", stripped):
        return False, 1  # titik pengisi daftar isi
    # Judul daftar pustaka berdiri sendiri hampir pasti heading walau tidak tebal/berstyle;
    # tanpa ini entri pustaka ikut menjadi isi bagian sebelumnya (mis. Kesimpulan).
    if is_bibliography_title(stripped):
        return True, 1
    if not (all_bold or larger_than_body):
        return False, 1
    if re.search(r"(?:[.\u2026\u00b7]\s?){4,}", stripped):
        return False, 1  # titik pengisi daftar isi
    is_bab = bool(BAB_HEADING.match(stripped))
    if _TRAILING_PAGE_NUMBER.search(stripped) and not is_bab:
        return False, 1  # judul + nomor halaman (daftar isi)
    if is_bab:
        return True, 1
    num_match = NUM_HEADING.match(stripped)
    roman_match = ROMAN_HEADING.match(stripped)
    if num_match or roman_match:
        found, level = match_heading_pattern(stripped)
        return found, level
    normalized = stripped.lower().rstrip(":")
    if normalized in COMMON_HEADINGS or normalized in EXTRA_TITLES:
        return True, 1
    return False, 1


def top_level_number(block: Block) -> int | None:
    """Nomor heading bernomor satu tingkat ("5. Hasil"); None untuk selainnya."""
    if block.kind != "heading":
        return None
    match = NUM_HEADING.match(block.text)
    if match and "." not in match.group(1):
        return int(match.group(1))
    return None


def demote_list_runs(blocks: list[Block]) -> list[Block]:
    """Gabungkan >= 3 butir bernomor berurutan tanpa isi di antaranya menjadi satu paragraf.

    Pola seperti skala hedonik "1. Putih 2. Putih kekuningan ... 5. Coklat" atau daftar nama
    pada sampul adalah butir daftar, bukan heading bagian.
    """
    result: list[Block] = []
    idx = 0
    while idx < len(blocks):
        number = top_level_number(blocks[idx])
        if number is not None and len(blocks[idx].text.split()) <= 6:
            end = idx + 1
            previous = number
            while end < len(blocks):
                following = top_level_number(blocks[end])
                if (
                    following is None
                    or following != previous + 1
                    or len(blocks[end].text.split()) > 6
                ):
                    break
                previous = following
                end += 1
            if end - idx >= 3:
                result.append(
                    Block(
                        text=" ".join(b.text for b in blocks[idx:end]),
                        kind="paragraph",
                        level=1,
                        page=blocks[idx].page,
                    )
                )
                idx = end
                continue
        result.append(blocks[idx])
        idx += 1
    return result


def assign_heading_levels(blocks: list[Block]) -> list[Block]:
    """Heading bernomor yang nomornya mundur menjadi anak heading sebelumnya.

    Contoh: "1. Sebelum pemanggangan" setelah "5. Hasil Pengamatan > A. Tahap 1" bukan bagian
    level 1 baru, sehingga rantai bagian induk (dipakai pengecualian profil) tidak terputus.
    Heading level 1 tak bernomor (BAB, Daftar Pustaka, ...) mengulang penghitungan nomor.
    """
    last_top: int | None = None
    last_child: int | None = None
    child_level = 2
    previous_level: int | None = None
    for block in blocks:
        if block.kind != "heading":
            continue
        number = top_level_number(block)
        if number is not None:
            if last_child is not None and number == last_child + 1:
                block.level = child_level  # lanjutan daftar anak yang sama
                last_child = number
            elif last_top is None or number > last_top or previous_level is None:
                last_top = number
                last_child = None
            else:
                child_level = min(3, previous_level + 1)
                block.level = child_level
                last_child = number
        else:
            last_child = None
            if block.level == 1:
                last_top = None
        previous_level = block.level
    return blocks
