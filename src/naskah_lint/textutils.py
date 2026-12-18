"""Small text helpers shared by parsers and analyzers (sentences, words, statistics)."""

from __future__ import annotations

import re
import statistics
import unicodedata

_ABBREVIATIONS = frozenset(
    {
        "dkk", "dsb", "dll", "dst", "hlm", "no", "vol", "vs", "al", "dr", "prof", "ir",
        "drs", "jl", "fig", "eq", "e.g", "i.e", "cf", "pp", "ed", "eds", "yg", "dgn",
        "spt", "a.n", "s.d", "sd", "mis", "st", "bpk", "tn", "tgl", "gbr", "tab",
    }
)  # fmt: skip
_BOUNDARY = re.compile(r"([.!?]+[\"')\]\u201d\u2019]*)\s+(?=[\"'(\[\u201c\u2018]*[A-ZÀ-Þ0-9])")
_LAST_TOKEN = re.compile(r"([\w.]+)\.[\"')\]\u201d\u2019]*$")
_WORD = re.compile(r"[\w'\u2019\-]+", re.UNICODE)


def normalize_ws(text: str) -> str:
    """Collapse all whitespace runs into single spaces."""
    return re.sub(r"\s+", " ", text).strip()


def count_words(text: str) -> int:
    """Count words in text."""
    return len(_WORD.findall(text))


def make_excerpt(text: str, start: int, end: int, radius: int = 60) -> str:
    """Return a short single-line excerpt around text[start:end]."""
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    prefix = "..." if left > 0 else ""
    suffix = "..." if right < len(text) else ""
    return prefix + normalize_ws(text[left:right]) + suffix


def ascii_fold(text: str) -> str:
    """Lowercase and strip diacritics, for stable citation keys."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


_SEARCH_TOKEN = re.compile(r"\d+(?:[.,]\d+)+|[^\W_]+", re.UNICODE)


def search_tokens(text: str) -> list[str]:
    """Token pencarian: huruf kecil tanpa aksen; angka desimal ("45,5") tetap satu token."""
    return _SEARCH_TOKEN.findall(ascii_fold(text))


def normalize_search_text(text: str) -> str:
    """Teks ternormalisasi untuk pencarian dan pencocokan kutipan (token dipisah satu spasi)."""
    return " ".join(search_tokens(text))


def _ends_with_abbreviation(chunk: str) -> bool:
    if not chunk.rstrip("\"')]\u201d\u2019").endswith("."):
        return False
    match = _LAST_TOKEN.search(chunk)
    if not match:
        return False
    token = match.group(1).lower()
    return token in _ABBREVIATIONS or (len(token) == 1 and token.isalpha())


def split_sentences(text: str) -> list[str]:
    """Split prose into sentences, tolerating common Indonesian/English abbreviations."""
    flat = normalize_ws(text)
    if not flat:
        return []
    sentences: list[str] = []
    start = 0
    for match in _BOUNDARY.finditer(flat):
        chunk = flat[start : match.end(1)]
        if _ends_with_abbreviation(chunk):
            continue
        sentences.append(chunk.strip())
        start = match.end()
    tail = flat[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """Rentang ``(awal, akhir)`` tiap kalimat pada ``text`` TANPA mengubah spasi (offset asli).

    Memakai aturan batas dan singkatan yang sama dengan ``split_sentences``; berguna untuk
    menghubungkan posisi karakter (mis. sitasi) dengan kalimatnya.
    """
    spans: list[tuple[int, int]] = []
    start = 0
    for match in _BOUNDARY.finditer(text):
        if _ends_with_abbreviation(text[start : match.end(1)]):
            continue
        spans.append((start, match.end(1)))
        start = match.end()
    if text[start:].strip():
        spans.append((start, len(text)))
    return spans


def sentence_length_stats(sentences: list[str]) -> tuple[int, float, float]:
    """Return (sentence_count, mean_words, population_std_dev_words)."""
    lengths = [count_words(s) for s in sentences if s.strip()]
    if not lengths:
        return 0, 0.0, 0.0
    return len(lengths), statistics.fmean(lengths), statistics.pstdev(lengths)
