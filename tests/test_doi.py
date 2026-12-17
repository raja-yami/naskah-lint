"""Tes pembersihan/normalisasi DOI (artefak ekstraksi PDF di ujung DOI)."""

from __future__ import annotations

import pytest

from naskah_lint.doi import clean_doi, is_valid_doi, normalize_doi
from naskah_lint.parsers.citation_extractor import CitationExtractor
from naskah_lint.storage.cache import build_metadata_cache_key


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Regresi laporan Alfina: huruf non-ASCII buntut dari ekstraksi PDF.
        ("10.1016/j.jimonfin.2021.102395ï", "10.1016/j.jimonfin.2021.102395"),
        ("10.1016/j.jimonfin.2021.102395ï.", "10.1016/j.jimonfin.2021.102395"),
        ("10.1016/j.jimonfin.2021.102395.ï", "10.1016/j.jimonfin.2021.102395"),
        ("10.1016/j.x.2021.1\u00e9\u00e8", "10.1016/j.x.2021.1"),
        # Tanda baca penutup kalimat.
        ("10.1000/abc.123.", "10.1000/abc.123"),
        ("10.1000/abc.123,", "10.1000/abc.123"),
        ("10.1000/abc.123;", "10.1000/abc.123"),
        ("10.1000/abc.123:", "10.1000/abc.123"),
        ("10.1000/abc.123.),", "10.1000/abc.123"),
        ('10.1000/abc.123".', "10.1000/abc.123"),
        # Kurung tutup yatim (DOI dikurung di teks) dibuang.
        ("10.1000/abc.123)", "10.1000/abc.123"),
        ("10.1000/abc.123]", "10.1000/abc.123"),
        # Spasi, prefiks, dan karakter tak terlihat.
        ("  https://doi.org/10.1000/abc.123  ", "10.1000/abc.123"),
        ("doi: 10.1000/abc.123", "10.1000/abc.123"),
        ("DOI:10.1000/abc.123", "10.1000/abc.123"),
        ("https://dx.doi.org/10.1000/abc.123", "10.1000/abc.123"),
        ("doi.org/10.1000/abc.123", "10.1000/abc.123"),
        ("10.1000/abc.\u200b123\u00ad", "10.1000/abc.123"),
        ("10.1000/abc.123 Diakses 2024", "10.1000/abc.123"),
    ],
)
def test_clean_doi_strips_trailing_artifacts(raw: str, expected: str) -> None:
    assert clean_doi(raw) == expected


@pytest.mark.parametrize(
    "valid",
    [
        # Kurung seimbang di tengah/ujung harus utuh.
        "10.1016/S0140-6736(20)30183-5",
        "10.1016/0021-9681(87)90171-8",
        "10.1002/(SICI)1097-4571(199806)49:8<693::AID-ASI4>3.0.CO;2-O",
        "10.1002/1521-3773(20010316)40:6<1004::AID-ANIE1004>3.0.CO;2-N",
        "10.1000/abc(def)",
        "10.1000/abc[1]",
        "10.1175/1520-0493(1999)127<0001:ABC>2.0.CO;2",
        "10.1000/a.b_c-d;e:f/g",
    ],
)
def test_clean_doi_keeps_valid_symbols(valid: str) -> None:
    assert clean_doi(valid) == valid
    assert is_valid_doi(valid)


def test_clean_doi_keeps_parenthesis_but_drops_orphan_after_it() -> None:
    assert clean_doi("10.1016/S0140-6736(20)30183-5)") == "10.1016/S0140-6736(20)30183-5"
    assert clean_doi("10.1000/abc(def))") == "10.1000/abc(def)"


def test_clean_doi_does_not_destroy_garbage_or_empty() -> None:
    assert clean_doi("") == ""
    assert clean_doi("   ") == ""
    assert clean_doi("bukan doi") == "bukan"
    assert not is_valid_doi("bukan")


def test_normalize_doi_lowercases_and_matches_cache_key() -> None:
    assert normalize_doi("https://doi.org/10.1016/J.JimonFin.2021.102395ï") == (
        "10.1016/j.jimonfin.2021.102395"
    )
    assert build_metadata_cache_key(doi="10.1016/j.jimonfin.2021.102395ï") == (
        "doi:10.1016/j.jimonfin.2021.102395"
    )


def test_parse_reference_cleans_doi_with_trailing_artifact() -> None:
    entry = (
        "Pramudita, A. (2022). Paradoks inflasi. Journal of International Money and Finance, "
        "120, 102395. https://doi.org/10.1016/j.jimonfin.2021.102395ï"
    )
    assert CitationExtractor().parse_reference(entry).doi == "10.1016/j.jimonfin.2021.102395"


def test_parse_reference_keeps_balanced_parentheses_in_doi() -> None:
    entry = "Smith, J. (2020). Judul. Lancet. https://doi.org/10.1016/S0140-6736(20)30183-5)."
    assert CitationExtractor().parse_reference(entry).doi == "10.1016/S0140-6736(20)30183-5"
