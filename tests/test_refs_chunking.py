"""Langkah 5: chunking paragraf ``./refs/`` (~800 karakter, overlap ~100, halaman terjaga)."""

from __future__ import annotations

from naskah_lint.parsers.pdf_parser import PdfPageText
from naskah_lint.storage.refs_indexer import (
    MAX_CHARS,
    OVERLAP_CHARS,
    PageParagraph,
    canonical_text,
    chunk_paragraphs,
    merge_page_paragraphs,
)
from naskah_lint.textutils import normalize_search_text, search_tokens


def _paras(count: int, words: int = 60, start_page: int = 1) -> list[PageParagraph]:
    out = []
    for i in range(count):
        text = " ".join(f"kata{i}x{j}" for j in range(words)) + "."
        page = start_page + i // 3
        out.append(PageParagraph(text, page, page))
    return out


def test_chunks_slice_the_canonical_text_exactly_and_respect_size_limits() -> None:
    paragraphs = _paras(12)
    stream = canonical_text(paragraphs)
    chunks = chunk_paragraphs(paragraphs)
    assert len(chunks) > 3
    for expected_ord, chunk in enumerate(chunks):
        assert chunk.ord == expected_ord
        assert stream[chunk.char_start : chunk.char_end] == chunk.text
        assert 0 < len(chunk.text) <= MAX_CHARS
    assert chunks[0].char_start == 0
    assert chunks[-1].char_end == len(stream)


def test_chunks_cover_everything_with_overlap_between_neighbours() -> None:
    paragraphs = _paras(10)
    chunks = chunk_paragraphs(paragraphs)
    for prev, nxt in zip(chunks, chunks[1:], strict=False):
        assert nxt.char_start < prev.char_end, "potongan harus tumpang tindih"
        assert prev.char_end - nxt.char_start <= OVERLAP_CHARS + 25
        assert nxt.char_start > prev.char_start
        assert nxt.text[0] != " "  # mulai di awal kata


def test_page_range_is_preserved_per_chunk() -> None:
    paragraphs = [
        PageParagraph("Halaman satu. " * 30, 1, 1),
        PageParagraph("Halaman dua. " * 30, 2, 2),
        PageParagraph("Halaman tiga. " * 30, 3, 3),
    ]
    chunks = chunk_paragraphs(paragraphs)
    assert chunks[0].page_start == 1
    assert chunks[-1].page_end == 3
    assert all(c.page_start is not None and c.page_end is not None for c in chunks)
    assert all(c.page_start <= c.page_end for c in chunks if c.page_start and c.page_end)
    spanning = [c for c in chunks if c.page_end != c.page_start]
    assert spanning, "potongan yang melintasi halaman harus mencatat rentangnya"
    pages_seen = {p for c in chunks for p in (c.page_start, c.page_end)}
    assert pages_seen == {1, 2, 3}


def test_oversized_paragraph_is_split_at_sentence_or_word_boundaries() -> None:
    sentence = "Ini kalimat panjang tentang kinetika reaksi kimia pada suhu tinggi. "
    long_text = (sentence * 40).strip()
    no_space = "x" * 2500
    chunks = chunk_paragraphs([PageParagraph(long_text, 1, 1), PageParagraph(no_space, 2, 2)])
    assert all(len(c.text) <= MAX_CHARS for c in chunks)
    stream = canonical_text([PageParagraph(long_text, 1, 1), PageParagraph(no_space, 2, 2)])
    assert all(stream[c.char_start : c.char_end] == c.text for c in chunks)
    first_pass = [c for c in chunks if c.page_end == 1]
    assert all(c.text.endswith(".") for c in first_pass[:-1]), "dipotong di batas kalimat"
    for prev, nxt in zip(chunks, chunks[1:], strict=False):
        assert nxt.char_start <= prev.char_end, "tidak boleh ada celah antarpotongan"
    assert chunks[-1].char_end == len(stream)


def test_short_document_yields_a_single_chunk_and_empty_input_none() -> None:
    chunks = chunk_paragraphs([PageParagraph("Satu paragraf pendek saja.", 4, 4)])
    assert len(chunks) == 1
    assert (chunks[0].page_start, chunks[0].page_end) == (4, 4)
    assert chunk_paragraphs([]) == []


def test_paragraph_continuing_across_a_page_break_is_merged_with_page_range() -> None:
    pages = [
        PdfPageText(1, ("Judul bab.", "Kalimat ini belum selesai karena terpotong di akhir")),
        PdfPageText(2, ("halaman dan dilanjutkan di halaman berikutnya.", "Paragraf baru.")),
        PdfPageText(3, ("Anti-", "Paragraf lain.")),
    ]
    merged = merge_page_paragraphs(pages)
    texts = [p.text for p in merged]
    assert (
        "Kalimat ini belum selesai karena terpotong di akhir halaman dan dilanjutkan "
        "di halaman berikutnya." in texts
    )
    joined = next(p for p in merged if p.text.startswith("Kalimat ini belum"))
    assert (joined.page_start, joined.page_end) == (1, 2)
    assert "Paragraf baru." in texts
    # Paragraf berhuruf kapital di awal halaman baru tidak digabung.
    assert next(p for p in merged if p.text == "Paragraf lain.").page_start == 3


def test_text_norm_folds_case_diacritics_and_keeps_decimal_numbers() -> None:
    assert normalize_search_text("Café Müller: Naïve ﬁnding, 45,5% dan 3.14!") == (
        "cafe muller naive finding 45,5 dan 3.14"
    )
    paragraphs = [PageParagraph("Hasil: kenaikan 45,5 persen (Ångström).", 1, 1)]
    [chunk] = chunk_paragraphs(paragraphs)
    assert chunk.text == "Hasil: kenaikan 45,5 persen (Ångström)."
    assert chunk.text_norm == "hasil kenaikan 45,5 persen angstrom"
    assert chunk.token_count == len(search_tokens(chunk.text)) == 5
