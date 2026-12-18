"""Langkah 5: pemetaan bertingkat entri pustaka ke dokumen ./refs/ (override, DOI/judul, nama)."""

from __future__ import annotations

from pathlib import Path

import pytest

from naskah_lint.models.schemas import Citation
from naskah_lint.storage.refs_index import RefsIndex
from naskah_lint.storage.refs_indexer import RefsIndexer
from naskah_lint.storage.refs_resolver import (
    RefsResolver,
    load_overrides,
    parse_filename,
)
from pdf_factory import write_blank_pdf, write_text_pdf

TITLE = "Analisis Laju Reaksi Katalis Heterogen pada Suhu Tinggi"
FILLER = "Isi artikel membahas kinetika kimia dan perilaku katalis pada berbagai kondisi uji."


def _entry(
    key: str | None,
    *,
    doi: str | None = None,
    title: str | None = None,
    year: int | None = 2020,
    authors: list[str] | None = None,
    alias_keys: list[str] | None = None,
) -> Citation:
    return Citation(
        raw_text=key or "entri",
        citation_key=key,
        doi=doi,
        title=title,
        year=year,
        authors=authors or [],
        alias_keys=alias_keys or [],
        is_bibliography_entry=True,
    )


@pytest.fixture
def corpus(tmp_path: Path) -> tuple[Path, RefsIndex]:
    refs = tmp_path / "refs"
    # nama berkas tidak informatif; identitas hanya dari isi halaman awal
    write_text_pdf(
        refs / "unduhan_001.pdf",
        [[TITLE, "Sari, D. https://doi.org/10.1234/abc.2020.01.", FILLER]],
    )
    write_text_pdf(
        refs / "unduhan_002.pdf", [["Judul lain sama sekali.", "doi: 10.5555/xyz.99", FILLER]]
    )
    # DOI hanya muncul di halaman 3 (daftar pustaka): bukan identitas dokumen
    write_text_pdf(
        refs / "unduhan_003.pdf",
        [["Halaman satu.", FILLER], ["Halaman dua.", FILLER], ["Rujukan: 10.7777/lain.1"]],
    )
    write_text_pdf(refs / "sari-2020.pdf", [["Bahasan pendidikan karakter di sekolah.", FILLER]])
    write_text_pdf(refs / "Dewan_Energi_Nasional_2023.pdf", [["Outlook energi nasional.", FILLER]])
    write_text_pdf(refs / "rahman-2021a.pdf", [["Rahman satu.", FILLER]])
    write_text_pdf(refs / "rahman-2021b.pdf", [["Rahman dua.", FILLER]])
    write_text_pdf(refs / "tanto-2022.pdf", [["Tanto pertama.", FILLER]])
    write_text_pdf(refs / "tanto-2022-lanjutan.pdf", [["Tanto kedua.", FILLER]])
    write_blank_pdf(refs / "bps-2020.pdf")
    index = RefsIndex(tmp_path / "refs.sqlite", use_fts=False)
    RefsIndexer(index).sync(refs)
    return refs, index


def test_parse_filename_convention() -> None:
    assert parse_filename("sari-2020") == (["sari"], "2020")
    assert parse_filename("Sari_Dkk_2020a") == (["sari"], "2020a")
    assert parse_filename("Dewan_Energi_Nasional_2023") == (["dewan", "energi", "nasional"], "2023")
    assert parse_filename("2019-Müller") == (["muller"], "2019")
    assert parse_filename("sari2020") == (["sari"], "2020")
    assert parse_filename("catatan_kuliah") == (["catatan", "kuliah"], None)
    assert parse_filename("laporan_20201") == (["laporan"], None)


def test_tier3_filename_matches_surname_and_year(corpus: tuple[Path, RefsIndex]) -> None:
    refs, index = corpus
    resolver = RefsResolver(index, refs)
    res = resolver.resolve(_entry("sari2020", authors=["Sari, D."]))
    assert (res.method, res.status, res.path) == ("filename", "resolved", "sari-2020.pdf")
    assert res.doc_status == "ok" and res.doc_id is not None
    org = resolver.resolve(_entry("dewanenerginasional2023", year=2023))
    assert (org.status, org.path) == ("resolved", "Dewan_Energi_Nasional_2023.pdf")
    alias = resolver.resolve(_entry("badanpusatstatistik2020", alias_keys=["bps2020"]))
    assert alias.status == "resolved" and alias.path == "bps-2020.pdf"
    assert alias.doc_status == "no_text", "dokumen pindai tetap dipetakan, statusnya terlihat"
    assert resolver.resolve_key("sari2020").path == "sari-2020.pdf"


def test_filename_requires_same_year_and_respects_letter_suffix(
    corpus: tuple[Path, RefsIndex],
) -> None:
    refs, index = corpus
    resolver = RefsResolver(index, refs)
    assert resolver.resolve(_entry("sari2019")).status == "unmatched"
    assert resolver.resolve(_entry("rahman2021a")).path == "rahman-2021a.pdf"
    assert resolver.resolve(_entry("rahman2021b")).path == "rahman-2021b.pdf"
    assert resolver.resolve(_entry("rahman2021c")).status == "unmatched"
    assert resolver.resolve(_entry("sarind")).status == "unmatched"
    assert resolver.resolve(_entry(None, year=None)).status == "unmatched"
    # tanpa kunci: dibentuk dari penulis pertama + tahun
    generated = resolver.resolve(_entry(None, authors=["Sari, D."], year=2020))
    assert generated.path == "sari-2020.pdf"


def test_filename_ambiguity_is_reported_not_guessed(corpus: tuple[Path, RefsIndex]) -> None:
    refs, index = corpus
    res = RefsResolver(index, refs).resolve(_entry("rahman2021"))
    assert res.status == "ambiguous" and not res.resolved and res.path is None
    assert res.candidates == ["rahman-2021a.pdf", "rahman-2021b.pdf"]
    assert "index.yaml" in res.detail
    tanto = RefsResolver(index, refs).resolve(_entry("tanto2022"))
    assert tanto.status == "ambiguous" and len(tanto.candidates) == 2


def test_tier2_doi_on_first_pages_identifies_a_document_with_any_filename(
    corpus: tuple[Path, RefsIndex],
) -> None:
    refs, index = corpus
    resolver = RefsResolver(index, refs)
    res = resolver.resolve(_entry("sari2020", doi="https://doi.org/10.1234/ABC.2020.01."))
    assert (res.method, res.status, res.path) == ("doi_first_page", "resolved", "unduhan_001.pdf")
    other = resolver.resolve(_entry("xyz1999", doi="10.5555/xyz.99"))
    assert other.path == "unduhan_002.pdf" and other.method == "doi_first_page"
    # DOI yang hanya tampil di halaman 3 bukan identitas dokumen
    assert resolver.resolve(_entry("zzz2000", doi="10.7777/lain.1")).status == "unmatched"


def test_tier2_title_phrase_on_first_page(corpus: tuple[Path, RefsIndex]) -> None:
    refs, index = corpus
    resolver = RefsResolver(index, refs)
    res = resolver.resolve(_entry("noname2020", title=TITLE.lower() + "."))
    assert (res.method, res.path) == ("title_first_page", "unduhan_001.pdf")
    assert resolver.resolve(_entry("a2020", title="Laju Reaksi")).status == "unmatched"  # < 4 kata
    assert resolver.resolve(_entry("b2020", title="Judul yang tidak ada dimana pun")).status == (
        "unmatched"
    )


def test_tiers_are_tried_in_order_and_ambiguity_does_not_fall_through(
    corpus: tuple[Path, RefsIndex],
) -> None:
    refs, index = corpus
    resolver = RefsResolver(index, refs)
    # kunci cocok nama berkas sari-2020.pdf, tetapi DOI (tingkat 2) lebih dulu
    res = resolver.resolve(_entry("sari2020", doi="10.1234/abc.2020.01"))
    assert res.path == "unduhan_001.pdf"
    # tingkat 2 tidak menemukan apa pun -> turun ke tingkat 3
    fallback = resolver.resolve(_entry("sari2020", doi="10.9999/tidak.ada"))
    assert (fallback.method, fallback.path) == ("filename", "sari-2020.pdf")

    write_text_pdf(refs / "unduhan_004.pdf", [["Salinan lain.", "10.1234/abc.2020.01", FILLER]])
    RefsIndexer(index).sync(refs)
    dup = RefsResolver(index, refs).resolve(_entry("sari2020", doi="10.1234/abc.2020.01"))
    assert dup.status == "ambiguous" and dup.method == "doi_first_page"
    assert dup.candidates == ["unduhan_001.pdf", "unduhan_004.pdf"]


def test_tier1_override_by_key_and_doi_wins_over_everything(
    corpus: tuple[Path, RefsIndex],
) -> None:
    refs, index = corpus
    (refs / "index.yaml").write_text(
        "version: 1\n"
        "map:\n"
        "  Sari2020: unduhan_002.pdf\n"
        "  rahman2021: rahman-2021b.pdf\n"
        "  tanto2022: sub/../tanto-2022-lanjutan.pdf\n"
        "  doi:10.5555/XYZ.99: unduhan_003.pdf\n"
        "  hilang2000: tidak_ada.pdf\n",
        encoding="utf-8",
    )
    resolver = RefsResolver(index, refs)
    assert resolver.warnings == []
    key = resolver.resolve(_entry("sari2020"))
    assert (key.method, key.path) == ("override", "unduhan_002.pdf")
    # override menyelesaikan ambiguitas nama berkas
    assert resolver.resolve(_entry("rahman2021")).path == "rahman-2021b.pdf"
    assert resolver.resolve(_entry("tanto2022")).path == "tanto-2022-lanjutan.pdf"
    # DOI override mengalahkan DOI halaman awal (tingkat 2)
    by_doi = resolver.resolve(_entry("xyz1999", doi="https://doi.org/10.5555/xyz.99"))
    assert (by_doi.method, by_doi.path) == ("override", "unduhan_003.pdf")
    # override yang menunjuk berkas yang tidak ada: jujur, tanpa menebak
    missing = resolver.resolve(_entry("hilang2000"))
    assert (missing.method, missing.status, missing.path) == ("override", "missing_file", None)
    assert "tidak_ada.pdf" in missing.detail and "index-refs" in missing.detail


def test_invalid_override_file_is_reported_and_ignored(corpus: tuple[Path, RefsIndex]) -> None:
    refs, index = corpus
    (refs / "index.yaml").write_text("map: [bukan, mapping]\nlain: 1\n", encoding="utf-8")
    resolver = RefsResolver(index, refs)
    assert len(resolver.warnings) == 1 and "index.yaml" in resolver.warnings[0]
    assert "Override diabaikan" in resolver.warnings[0]
    assert resolver.resolve(_entry("sari2020")).path == "sari-2020.pdf"
    (refs / "index.yaml").write_text("map: {a: [1, 2]}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="skema tidak valid"):
        load_overrides(refs)
    (refs / "index.yaml").write_text("{ tidak: valid: yaml", encoding="utf-8")
    with pytest.raises(ValueError, match="YAML"):
        load_overrides(refs)
    (refs / "index.yaml").unlink()
    assert load_overrides(refs) is None


def test_resolve_all_preserves_entry_order(corpus: tuple[Path, RefsIndex]) -> None:
    refs, index = corpus
    entries = [_entry("sari2020"), _entry("zzz1900"), _entry("rahman2021")]
    pairs = RefsResolver(index, refs).resolve_all(entries)
    assert [e.citation_key for e, _r in pairs] == ["sari2020", "zzz1900", "rahman2021"]
    assert [r.status for _e, r in pairs] == ["resolved", "unmatched", "ambiguous"]
