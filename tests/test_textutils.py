"""Tests for text helpers."""

from __future__ import annotations

from naskah_lint.textutils import (
    ascii_fold,
    count_words,
    make_excerpt,
    sentence_length_stats,
    split_sentences,
)


def test_split_sentences_handles_abbreviations() -> None:
    text = "Menurut Sari dkk. (2020), hasilnya baik. Lihat hlm. 5 untuk rinci! Apakah benar? Ya."
    assert split_sentences(text) == [
        "Menurut Sari dkk. (2020), hasilnya baik.",
        "Lihat hlm. 5 untuk rinci!",
        "Apakah benar?",
        "Ya.",
    ]


def test_split_sentences_keeps_decimals_and_initials() -> None:
    assert split_sentences("Nilainya 3.14 persen. D. Sari setuju.") == [
        "Nilainya 3.14 persen.",
        "D. Sari setuju.",
    ]
    assert split_sentences("   ") == []


def test_stats_and_helpers() -> None:
    count, mean, std = sentence_length_stats(["a b c d", "a b", "a b c d e f"])
    assert (count, mean) == (3, 4.0)
    assert round(std, 3) == 1.633
    assert sentence_length_stats([]) == (0, 0.0, 0.0)
    assert count_words("Uji coba, tiga-kata ini") == 4
    assert ascii_fold("Ÿüçel") == "yucel"
    assert make_excerpt("x" * 200, 100, 102, radius=3).startswith("...")
