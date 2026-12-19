"""``claim_retrieval`` (Fase 2b v0.4): retriever leksikal, helper, dan batas impor."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from naskah_lint.analyzers.claim_retrieval import (
    LexicalRetriever,
    RetrievalResult,
    _content_terms,
    _key_names,
    _narrative_names,
    claim_language,
    detect_document_language,
    find_back_matter_anchor,
    find_back_matter_heading,
    neutral_query_tokens,
    query_number_variants,
    reference_density,
    rrf_fuse,
)
from naskah_lint.analyzers.claim_triage import ClaimCandidate
from naskah_lint.storage.refs_index import ChunkHit, RefsIndex, StoredChunk
from naskah_lint.storage.refs_indexer import RefsIndexer
from pdf_factory import write_text_pdf

ID_FRONT = (
    "Penelitian ini membahas pengaruh suhu terhadap laju reaksi yang terjadi pada katalis "
    "dan hasil yang diperoleh dari percobaan di laboratorium untuk para peneliti serta "
    "mahasiswa yang akan melakukan kajian dengan metode yang sama dalam bidang ini."
)
EN_FRONT = (
    "This study examines the effect of temperature on the reaction rate of the catalyst and "
    "the results that were obtained from the experiments in the laboratory for the "
    "researchers who have used this method and are interested in the topic of this work."
)
ID_CLAIM = (
    "Konversi biomassa menjadi bioetanol meningkat pada fermentasi anaerobik "
    "yang dilakukan dengan ragi (Sari, 2020)."
)


def make_claim(text: str, *, lang: str = "auto") -> ClaimCandidate:
    return ClaimCandidate(
        paragraph_index=0,
        char_start=0,
        text=text,
        keys=("sari2020",),
        doc_ids=(1,),
        section="Pendahuluan",
        score=1,
        signals=(),
        lang=lang,
    )


def build_index(tmp_path: Path, pdfs: dict[str, list[list[str]]], **kwargs: bool) -> RefsIndex:
    refs = tmp_path / "refs"
    refs.mkdir(parents=True, exist_ok=True)
    for name, pages in pdfs.items():
        write_text_pdf(refs / name, pages)
    index = RefsIndex(tmp_path / "refs.sqlite", **kwargs)  # type: ignore[arg-type]
    RefsIndexer(index).sync(refs)
    return index


def doc_id_of(index: RefsIndex, name: str) -> int:
    return next(d.doc_id for d in index.list_docs() if d.path.endswith(name))


def stored(ord_: int, text: str) -> StoredChunk:
    return StoredChunk(
        chunk_id=ord_ + 100,
        doc_id=1,
        ord=ord_,
        page_start=1,
        page_end=1,
        char_start=0,
        char_end=len(text),
        text=text,
        text_norm=text.lower(),
        token_count=len(text.split()),
    )


BIO_PAGE = (
    "Fermentasi anaerobik oleh ragi mengubah biomassa menjadi bioetanol dengan efisiensi "
    "yang meningkat pada kondisi tanpa oksigen, sehingga konversi biomassa menjadi bioetanol "
    "menjadi lebih tinggi."
)
FILLER = "Pembahasan lain mengenai pemodelan jaringan listrik dan distribusi daya wilayah."


def id_pdf(*pages: str) -> list[list[str]]:
    return [[ID_FRONT, page] for page in pages]


class SpyIndex(RefsIndex):
    """Indeks pembungkus yang mencatat pemanggilan ``search`` dan ``front_matter``."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.search_calls = 0
        self.front_matter_calls = 0

    def search(
        self, query: str, *, limit: int = 10, doc_ids: Sequence[int] | None = None
    ) -> list[ChunkHit]:
        self.search_calls += 1
        return super().search(query, limit=limit, doc_ids=doc_ids)

    def front_matter(self, max_page: int = 2) -> dict[int, list[tuple[str, str]]]:
        self.front_matter_calls += 1
        return super().front_matter(max_page=max_page)


class FakeTranslator:
    def __init__(self, output: str | None = None, fail: bool = False) -> None:
        self.output = output
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    def translate(self, text: str, target_lang: str) -> str | None:
        self.calls.append((text, target_lang))
        if self.fail:
            raise RuntimeError("boom")
        return self.output


# ---- 1. satu bahasa -------------------------------------------------------------------------
def test_same_language_finds_right_chunk_with_pages(tmp_path: Path) -> None:
    index = build_index(tmp_path, {"a.pdf": id_pdf(FILLER, BIO_PAGE)})
    did = doc_id_of(index, "a.pdf")
    result = LexicalRetriever(index).retrieve(make_claim(ID_CLAIM), [did], top_k=2)
    assert result.status == "ok" and result.reason == ""
    top = result.evidence[0]
    assert "bioetanol" in top.text
    assert top.page_start is not None and top.page_end is not None
    assert top.doc_id == did


# ---- 2. varian desimal ----------------------------------------------------------------------
@pytest.mark.parametrize(("claim_num", "pdf_num"), [("12,5", "12.5"), ("12.5", "12,5")])
def test_decimal_variants_match(tmp_path: Path, claim_num: str, pdf_num: str) -> None:
    page = f"Efisiensi katalis mencapai {pdf_num}% pada percobaan kedua di laboratorium."
    index = build_index(tmp_path, {"a.pdf": id_pdf(FILLER, page)})
    did = doc_id_of(index, "a.pdf")
    claim = make_claim(f"Efisiensi katalis mencapai {claim_num}% pada percobaan (Sari, 2020).")
    result = LexicalRetriever(index).retrieve(claim, [did], top_k=2)
    assert result.status == "ok"
    assert any(pdf_num in e.text for e in result.evidence)


# ---- 3. query_number_variants ---------------------------------------------------------------
def test_query_number_variants() -> None:
    assert query_number_variants("12,5") == ("12,5", "12.5")
    assert query_number_variants("12.5") == ("12.5", "12,5")
    assert query_number_variants("1500") == ("1500", "1.500", "1,500")
    assert query_number_variants("7") == ("7",)


# ---- 4. rrf_fuse ----------------------------------------------------------------------------
def test_rrf_fuse_values_and_ties() -> None:
    fused = rrf_fuse([[1, 2], [2, 3]], k=60)
    assert fused[1] == pytest.approx(1 / 61)
    assert fused[2] == pytest.approx(1 / 62 + 1 / 61)
    assert fused[3] == pytest.approx(1 / 62)
    tied = rrf_fuse([[5], [4]], k=60)
    assert tied[5] == tied[4]
    ordered = sorted(tied.items(), key=lambda item: (-item[1], item[0]))
    assert [cid for cid, _ in ordered] == [4, 5]


# ---- 5. find_back_matter_anchor -------------------------------------------------------------
def _chunks_with(tail: str, tail_pos: int = 8, total: int = 10) -> list[StoredChunk]:
    chunks = [stored(i, f"Isi biasa nomor {i}.\nBaris kedua.") for i in range(total)]
    chunks[tail_pos] = stored(tail_pos, tail)
    return chunks


@pytest.mark.parametrize(
    "heading",
    [
        "Akhir pembahasan.\nReferences\nSmith, J. (2020).",
        "Akhir pembahasan.\n5. DAFTAR PUSTAKA\nSmith, J. (2020).",
        "Akhir pembahasan.\nAcknowledgements\nTerima kasih.",
    ],
)
def test_anchor_found(heading: str) -> None:
    assert find_back_matter_anchor(_chunks_with(heading), min_fraction=0.4) == 8


def test_anchor_ignores_midline_and_newlineless_and_early() -> None:
    mid = "Banyak references menunjukkan hal ini.\nBaris kedua."
    assert find_back_matter_anchor(_chunks_with(mid), min_fraction=0.4) is None
    flat = "Akhir pembahasan. References Smith, J. (2020)."
    assert find_back_matter_anchor(_chunks_with(flat), min_fraction=0.4) is None
    early = "Awal.\nReferences\nSmith."
    assert find_back_matter_anchor(_chunks_with(early, tail_pos=1), min_fraction=0.4) is None


# ---- 6. reference_density -------------------------------------------------------------------
def test_reference_density() -> None:
    refs = (
        "Smith, J., et al. (2019). Title. J. Chem., vol. 4, pp. 1-9. doi:10.1/x "
        "Lee, K. (2020). Other. https://doi.org/10.2/y"
    )
    prose = (
        "Fermentasi anaerobik oleh ragi mengubah biomassa menjadi bioetanol dengan efisiensi "
        "yang meningkat pada kondisi tanpa oksigen di dalam reaktor tertutup selama beberapa "
        "hari percobaan di laboratorium."
    )
    assert reference_density(refs) > 6.0
    assert reference_density(prose) < 6.0
    assert reference_density("") == 0.0


# ---- 7. penalti back matter -----------------------------------------------------------------
_POOL = (
    "turbin", "jaringan", "listrik", "distribusi", "daya", "wilayah", "pemodelan", "gardu",
    "kabel", "tegangan", "arus", "transformator", "beban", "frekuensi", "stabilitas", "sistem",
    "pembangkit", "cadangan", "kapasitas", "jadwal", "operasi", "gangguan", "pemeliharaan",
    "tarif", "pelanggan", "industri", "rumah", "kota", "desa", "pulau", "pantai", "gunung",
    "sungai", "bendungan", "batubara", "surya", "angin", "panas", "bumi", "air", "gas", "minyak",
    "nuklir",
)  # fmt: skip


def big_filler(i: int) -> str:
    """Paragraf ~600 karakter dengan kata berbeda per halaman (hindari penyaring header)."""
    words = [_POOL[(i * 7 + j * 3) % len(_POOL)] + str(i) for j in range(70)]
    return " ".join(words) + "."


def _penalty_pdf() -> list[list[str]]:
    pages = [[ID_FRONT, BIO_PAGE]] + [[big_filler(i)] for i in range(5)]
    dense = (
        "Fermentasi anaerobik bioetanol biomassa konversi ragi fermentasi anaerobik "
        "bioetanol biomassa konversi ragi bioetanol bioetanol bioetanol."
    )
    pages.append(["References", dense, dense, dense, dense])
    return pages


def test_back_matter_penalty(tmp_path: Path) -> None:
    index = build_index(tmp_path, {"a.pdf": _penalty_pdf()})
    did = doc_id_of(index, "a.pdf")
    claim = make_claim(ID_CLAIM)
    anchor = find_back_matter_anchor(index.chunks_for_doc(did), min_fraction=0.4)
    assert anchor is not None

    plain = LexicalRetriever(index, use_anchor=False, back_matter_penalty=1.0)
    plain_top = plain.retrieve(claim, [did], top_k=3).evidence
    assert plain_top[0].ord >= anchor  # tanpa jangkar/penalti, back matter padat menang

    default = LexicalRetriever(index).retrieve(claim, [did], top_k=3)
    assert default.status == "ok"
    assert default.evidence[0].ord < anchor
    assert "back_matter" not in default.evidence[0].flags
    flagged = [e for e in default.evidence if "back_matter" in e.flags]
    assert flagged and all(e.ord >= anchor for e in flagged)

    zero = LexicalRetriever(index, back_matter_penalty=0.0).retrieve(claim, [did], top_k=3)
    marks = [bool(e.flags) for e in zero.evidence]
    assert marks == sorted(marks)  # yang tidak ber-flag lebih dulu
    assert all(e.score == 0.0 for e in zero.evidence if e.flags)


# ---- 8. lintas bahasa tanpa penerjemah ------------------------------------------------------
def _en_index(tmp_path: Path) -> tuple[SpyIndex, int]:
    refs = tmp_path / "refs"
    refs.mkdir()
    page = "The conversion of biomass to bioethanol reached 12.5% in the CO2 fermentation."
    write_text_pdf(refs / "en.pdf", [[EN_FRONT, page, FILLER]])
    spy = SpyIndex(tmp_path / "refs.sqlite")
    RefsIndexer(spy).sync(refs)
    return spy, doc_id_of(spy, "en.pdf")


def test_cross_lingual_without_neutral_is_empty_and_no_search(tmp_path: Path) -> None:
    index, did = _en_index(tmp_path)
    result = LexicalRetriever(index).retrieve(make_claim(ID_CLAIM), [did], top_k=2)
    assert (result.status, result.reason) == ("empty", "cross_lingual_no_query")
    assert index.search_calls == 0


def test_cross_lingual_with_neutral_tokens_ok(tmp_path: Path) -> None:
    index, did = _en_index(tmp_path)
    claim = make_claim(
        "Konversi biomassa menjadi bioetanol mencapai 12,5% pada fermentasi yang dilakukan "
        "dengan ragi dan gas CO2 (Sari, 2020)."
    )
    result = LexicalRetriever(index).retrieve(claim, [did], top_k=2)
    assert result.status == "ok"
    assert "12.5" in result.evidence[0].text


# ---- 9. translator --------------------------------------------------------------------------
def test_translator_used_cross_lingual(tmp_path: Path) -> None:
    index, did = _en_index(tmp_path)
    translator = FakeTranslator("conversion biomass bioethanol fermentation")
    result = LexicalRetriever(index, translator=translator).retrieve(
        make_claim(ID_CLAIM), [did], top_k=2
    )
    assert translator.calls and translator.calls[0][1] == "en"
    assert "conversion biomass bioethanol fermentation" in result.queries
    assert result.status == "ok"


def test_translator_not_called_same_language(tmp_path: Path) -> None:
    index = build_index(tmp_path, {"a.pdf": id_pdf(BIO_PAGE)})
    translator = FakeTranslator("x")
    LexicalRetriever(index, translator=translator).retrieve(
        make_claim(ID_CLAIM), [doc_id_of(index, "a.pdf")], top_k=2
    )
    assert translator.calls == []


def test_translator_exception_becomes_warning(tmp_path: Path) -> None:
    index, did = _en_index(tmp_path)
    claim = make_claim(
        "Konversi biomassa menjadi bioetanol mencapai 12,5% pada fermentasi yang dilakukan "
        "dengan ragi dan gas CO2 (Sari, 2020)."
    )
    result = LexicalRetriever(index, translator=FakeTranslator(fail=True)).retrieve(
        claim, [did], top_k=2
    )
    assert result.status == "ok"
    assert any("translator_error" in w for w in result.warnings)


# ---- 10. gerbang relevansi ------------------------------------------------------------------
def test_relevance_gate(tmp_path: Path) -> None:
    page = "Ragi dipakai dalam pembuatan roti di dapur rumah tangga setiap pagi hari."
    index = build_index(tmp_path, {"a.pdf": id_pdf(page)})
    claim = make_claim(
        "Konversi biomassa menjadi bioetanol meningkat pada fermentasi yang dilakukan "
        "dengan ragi (Sari, 2020)."
    )
    result = LexicalRetriever(index).retrieve(claim, [doc_id_of(index, "a.pdf")], top_k=2)
    assert (result.status, result.reason) == ("empty", "below_relevance")


def test_no_sources_and_no_hits(tmp_path: Path) -> None:
    index = build_index(tmp_path, {"a.pdf": id_pdf(FILLER)})
    retriever = LexicalRetriever(index)
    assert retriever.retrieve(make_claim(ID_CLAIM), [], top_k=2).reason == "no_sources"
    claim = make_claim("Zebrafish xylophone quantum nebula pelangi melintas (Sari, 2020).")
    result = retriever.retrieve(claim, [doc_id_of(index, "a.pdf")], top_k=2)
    assert (result.status, result.reason) == ("empty", "no_hits")


# ---- 11. indeks melempar --------------------------------------------------------------------
def test_index_exception_returns_error(tmp_path: Path) -> None:
    class Broken(RefsIndex):
        def search(
            self, query: str, *, limit: int = 10, doc_ids: Sequence[int] | None = None
        ) -> list[ChunkHit]:
            raise RuntimeError("db rusak")

    refs = tmp_path / "refs"
    refs.mkdir()
    write_text_pdf(refs / "a.pdf", id_pdf(BIO_PAGE))
    index = Broken(tmp_path / "refs.sqlite")
    RefsIndexer(index).sync(refs)
    result = LexicalRetriever(index).retrieve(
        make_claim(ID_CLAIM), [doc_id_of(index, "a.pdf")], top_k=2
    )
    assert (result.status, result.reason) == ("error", "index_error")


# ---- 12. multi-dokumen ----------------------------------------------------------------------
def test_multi_document(tmp_path: Path) -> None:
    index = build_index(
        tmp_path,
        {
            "a.pdf": id_pdf(BIO_PAGE),
            "b.pdf": id_pdf(BIO_PAGE.replace("ragi", "khamir")),
            "c.pdf": id_pdf(FILLER),
        },
    )
    ids = [doc_id_of(index, n) for n in ("a.pdf", "b.pdf", "c.pdf")]
    result = LexicalRetriever(index).retrieve(make_claim(ID_CLAIM), ids, top_k=1)
    assert result.status == "ok"
    assert {e.doc_id for e in result.evidence} == set(ids[:2])
    assert [e.doc_id for e in result.evidence] == sorted(e.doc_id for e in result.evidence)


# ---- 13. jendela ----------------------------------------------------------------------------
def test_window_radius_and_max_chars(tmp_path: Path) -> None:
    pages = [[ID_FRONT]] + [[BIO_PAGE if i == 3 else big_filler(i)] for i in range(7)]
    index = build_index(tmp_path, {"a.pdf": pages})
    did = doc_id_of(index, "a.pdf")
    claim = make_claim(ID_CLAIM)
    narrow = LexicalRetriever(index, window_radius=0).retrieve(claim, [did], top_k=1)
    wide = LexicalRetriever(index, window_radius=2).retrieve(claim, [did], top_k=1)
    assert len(wide.evidence[0].text) > len(narrow.evidence[0].text)
    capped = LexicalRetriever(index, window_radius=2, max_window_chars=50).retrieve(
        claim, [did], top_k=1
    )
    assert len(capped.evidence[0].text) <= 50


# ---- 14. paritas mesin ----------------------------------------------------------------------
def test_engine_parity_top1(tmp_path: Path) -> None:
    pdfs = {"a.pdf": id_pdf(FILLER, BIO_PAGE)}
    default = build_index(tmp_path / "x", pdfs)
    bm25 = build_index(tmp_path / "y", pdfs, use_fts=False)
    claim = make_claim(ID_CLAIM)
    top_default = LexicalRetriever(default).retrieve(claim, [1], top_k=1).evidence[0]
    top_bm25 = LexicalRetriever(bm25).retrieve(claim, [1], top_k=1).evidence[0]
    assert (top_default.ord, top_default.text) == (top_bm25.ord, top_bm25.text)


# ---- 15. penjaga impor ----------------------------------------------------------------------
def test_import_guard_and_no_semantic_db(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    code = (
        "import sys, naskah_lint.analyzers.claim_retrieval;"
        "bad = [m for m in sys.modules if m.startswith('naskah_lint.llm') "
        "or m == 'naskah_lint.storage.semantic_cache'];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr

    index = build_index(tmp_path, {"a.pdf": id_pdf(BIO_PAGE)})
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    previous = Path.cwd()
    os.chdir(cwd)
    try:
        LexicalRetriever(index).retrieve(make_claim(ID_CLAIM), [doc_id_of(index, "a.pdf")], top_k=2)
    finally:
        os.chdir(previous)
    assert not list(tmp_path.rglob("semantic.sqlite"))
    assert not list(cwd.rglob("*"))


# ---- 16. determinisme -----------------------------------------------------------------------
def test_determinism(tmp_path: Path) -> None:
    index = build_index(tmp_path, {"a.pdf": _penalty_pdf()})
    retriever = LexicalRetriever(index)
    did = doc_id_of(index, "a.pdf")
    first: RetrievalResult = retriever.retrieve(make_claim(ID_CLAIM), [did], top_k=3)
    second = retriever.retrieve(make_claim(ID_CLAIM), [did], top_k=3)
    assert first == second


# ---- 17. nama penulis bukan penanda netral (3a) -----------------------------------------------
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Sari (2020) menemukan bahwa suhu berpengaruh.", {"sari"}),
        ("Sari dan Putra (2020) menemukan bahwa suhu berpengaruh.", {"sari", "putra"}),
        ("Sari et al. (2020) menemukan bahwa suhu berpengaruh.", {"sari"}),
        ("Sari & Putra (2020a) menemukan bahwa suhu berpengaruh.", {"sari", "putra"}),
    ],
)
def test_narrative_names_excluded(text: str, expected: set[str]) -> None:
    assert _narrative_names(text) == expected


def test_narrative_names_ignores_capitals_not_before_year() -> None:
    names = _narrative_names("Di Jakarta, Sari (2020) menemukan bahwa suhu di Bandung naik.")
    assert "jakarta" not in names and "bandung" not in names
    assert "sari" in names
    assert _narrative_names("Penelitian di Jakarta menunjukkan hasil yang baik.") == set()


def test_key_names() -> None:
    assert _key_names(("sari2020",)) == {"sari"}
    assert _key_names(("sari2020", "putra2019a")) == {"sari", "putra"}
    assert _key_names(("2020", "", "a2020", "ref-1", "[1]")) == set()


def test_narrative_claim_excludes_name_only_chunk(tmp_path: Path) -> None:
    name_only = " ".join(["Sari Dewi Lestari Fakultas Teknik Universitas Nusantara Jakarta"] * 12)
    pages = [[ID_FRONT], [name_only]] + [[big_filler(i)] for i in range(3)]
    pages.append([BIO_PAGE])
    index = build_index(tmp_path, {"a.pdf": pages})
    did = doc_id_of(index, "a.pdf")
    name_ords = {c.ord for c in index.chunks_for_doc(did) if c.text.startswith("Sari Dewi")}
    assert len(name_ords) == 1
    claim = make_claim(
        "Hasil penelitian Sari (2020) menunjukkan bahwa konversi biomassa menjadi bioetanol "
        "meningkat pada fermentasi anaerobik dengan ragi."
    )
    result = LexicalRetriever(index).retrieve(claim, [did], top_k=5)
    assert result.status == "ok"
    assert any("bioetanol" in e.text for e in result.evidence)
    assert not name_ords & {e.ord for e in result.evidence}


# ---- 18. anchor back matter ketat (3b) ----------------------------------------------------------
@pytest.mark.parametrize(
    "line",
    [
        "Funding was provided by the ministry.",
        "References are listed below.",
        "Appendix a typo",
        "Acknowledgements We thank our colleagues.",
    ],
)
def test_anchor_rejects_sentences(line: str) -> None:
    tail = f"Akhir pembahasan.\n{line}\nBaris lain."
    assert find_back_matter_anchor(_chunks_with(tail), min_fraction=0.4) is None


@pytest.mark.parametrize(
    "line",
    [
        "Funding",
        "References",
        "5. References",
        "REFERENCES [1] A. Author",
        "Acknowledgements:",
        "Appendix A",
        "Appendix A. Survey instrument",
        "LAMPIRAN 1",
    ],
)
def test_anchor_accepts_headings(line: str) -> None:
    tail = f"Akhir pembahasan.\n{line}\nBaris lain."
    assert find_back_matter_anchor(_chunks_with(tail), min_fraction=0.4) == 8


# ---- 19. no_query (3c) --------------------------------------------------------------------------
def test_no_query_when_claim_has_no_tokens(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    refs.mkdir()
    write_text_pdf(refs / "a.pdf", id_pdf(BIO_PAGE))
    spy = SpyIndex(tmp_path / "refs.sqlite")
    RefsIndexer(spy).sync(refs)
    claim = make_claim("Yang dan untuk dengan pada adalah ini itu.")
    result = LexicalRetriever(spy).retrieve(claim, [doc_id_of(spy, "a.pdf")], top_k=2)
    assert (result.status, result.reason) == ("empty", "no_query")
    assert result.evidence == () and result.queries == ()
    assert spy.search_calls == 0


# ---- 20. reference_like lewat retrieve() ---------------------------------------------------------
def test_reference_like_flag_and_demotion_via_retrieve(tmp_path: Path) -> None:
    ref_lines = [
        f"Author{i}, A. (2019). Fermentasi anaerobik bioetanol biomassa ragi {i}. "
        f"J. Energi, Vol. {i + 3}, pp. {i}-{i + 10}. doi:10.1000/x{i}"
        for i in range(8)
    ]
    pages = [[ID_FRONT, BIO_PAGE]] + [[big_filler(i)] for i in range(4)] + [ref_lines]
    index = build_index(tmp_path, {"a.pdf": pages})
    did = doc_id_of(index, "a.pdf")
    chunks = index.chunks_for_doc(did)
    assert find_back_matter_anchor(chunks, min_fraction=0.4) is None
    result = LexicalRetriever(index).retrieve(make_claim(ID_CLAIM), [did], top_k=4)
    assert result.status == "ok"
    flagged = [e for e in result.evidence if "reference_like" in e.flags]
    plain = [e for e in result.evidence if not e.flags]
    assert flagged and plain
    assert "back_matter" not in {f for e in result.evidence for f in e.flags}
    assert max(e.score for e in flagged) < max(e.score for e in plain)
    assert result.evidence[0].flags == ()


# ---- 21. multi-dokumen berbahasa campuran --------------------------------------------------------
def test_mixed_language_multi_document(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    refs.mkdir()
    write_text_pdf(refs / "id.pdf", id_pdf(BIO_PAGE))
    en_page = "The conversion of biomass to bioethanol rose in the anaerobic fermentation."
    write_text_pdf(refs / "en.pdf", [[EN_FRONT, en_page]])
    index = RefsIndex(tmp_path / "refs.sqlite")
    RefsIndexer(index).sync(refs)
    id_doc, en_doc = doc_id_of(index, "id.pdf"), doc_id_of(index, "en.pdf")
    translated = "conversion biomass bioethanol fermentation"
    translator = FakeTranslator(translated)
    result = LexicalRetriever(index, translator=translator).retrieve(
        make_claim(ID_CLAIM), [id_doc, en_doc], top_k=2
    )
    assert translator.calls == [(translator.calls[0][0], "en")]
    assert result.status == "ok"
    assert translated in result.queries
    assert len(result.queries) == len(set(result.queries)) == 2
    lexical = next(q for q in result.queries if q != translated)
    assert "bioetanol" in lexical
    by_doc = {e.doc_id for e in result.evidence}
    assert by_doc == {id_doc, en_doc}


# ---- 20. nama penulis bukan istilah konten (A1) -----------------------------------------------
def test_content_terms_exclude() -> None:
    text = "Sari menemukan dampak intervensi gizi"
    assert "sari" in _content_terms(text, 24)
    assert "sari" not in _content_terms(text, 24, frozenset({"sari"}))
    assert "intervensi" in _content_terms(text, 24, frozenset({"sari"}))


def test_author_name_not_counted_toward_relevance_gate(tmp_path: Path) -> None:
    name_term = " ".join(
        ["Sari Dewi Lestari intervensi Fakultas Teknik Universitas Nusantara"] * 12
    )
    good = "Dampak intervensi gizi pada anak balita terlihat nyata dalam kajian lapangan di desa."
    pages = [[ID_FRONT], [name_term]] + [[big_filler(i)] for i in range(3)] + [[good]]
    index = build_index(tmp_path, {"a.pdf": pages})
    did = doc_id_of(index, "a.pdf")
    name_ords = {c.ord for c in index.chunks_for_doc(did) if "Sari Dewi" in c.text}
    good_ords = {c.ord for c in index.chunks_for_doc(did) if "Dampak intervensi" in c.text}
    assert name_ords and len(good_ords) == 1
    claim = make_claim("Hasil penelitian Sari (2020) menunjukkan dampak intervensi gizi")
    result = LexicalRetriever(index).retrieve(claim, [did], top_k=5)
    assert result.status == "ok"
    ords = {e.ord for e in result.evidence}
    assert good_ords <= ords
    assert not name_ords & ords


# ---- 21. find_back_matter_heading (A2) ----------------------------------------------------------
def test_back_matter_heading_returns_ord_and_line() -> None:
    chunks = _chunks_with("Akhir pembahasan.\n5. DAFTAR PUSTAKA\nSmith, J. (2020).")
    assert find_back_matter_heading(chunks, min_fraction=0.4) == (8, "5. DAFTAR PUSTAKA")
    assert find_back_matter_anchor(chunks, min_fraction=0.4) == 8
    long_line = "Appendix A. " + "X" * 30
    found = find_back_matter_heading(_chunks_with(f"Akhir.\n  {long_line}\nIsi."), min_fraction=0.4)
    assert found is not None and found[0] == 8 and len(found[1]) <= 80
    assert found[1] == long_line
    assert find_back_matter_heading(_chunks_with("Tanpa judul.\nBaris."), min_fraction=0.4) is None


# ---- 22. detect_document_language (paket 5) ---------------------------------------------------
_ID_ABSTRACT = (
    "Kajian ini dilakukan untuk mengamati variasi suhu yang terjadi pada bahan uji dan hasil "
    "yang dicatat oleh tim peneliti di laboratorium serta dampak yang dapat muncul dalam proses "
    "tersebut karena faktor lingkungan yang telah diukur pada setiap tahap pengujian bagi "
    "pengembangan metode baru yang lebih baik untuk aplikasi industri dengan pengawasan ketat."
)
_EN_BODY = (
    "The experimental protocol was designed to verify the stability of the reaction under "
    "controlled temperature and pressure in the laboratory for the researchers who are "
    "evaluating the catalyst performance across multiple trials and conditions."
)
_EN_BIO = (
    "Anaerobic fermentation by yeast converts biomass into bioethanol with increased "
    "efficiency under oxygen free conditions in the reactor."
)
_EN_CLAIM_PLAIN = (
    "The anaerobic fermentation by yeast increases the conversion of biomass into bioethanol "
    "when the reaction occurs under oxygen free conditions in the laboratory (Sari, 2020)."
)


def test_detect_document_language_body_over_bilingual_front() -> None:
    id_body = f"{ID_FRONT} {BIO_PAGE}"
    chunks_id = [stored(0, EN_FRONT), stored(1, EN_FRONT)] + [
        stored(i, id_body) for i in range(2, 8)
    ]
    assert detect_document_language(chunks_id) == "id"
    assert detect_document_language(list(reversed(chunks_id))) == "id"

    chunks_en = [stored(0, id_body), stored(1, id_body)] + [
        stored(i, EN_FRONT) for i in range(2, 8)
    ]
    assert detect_document_language(chunks_en) == "en"

    mixed = [stored(i, f"{ID_FRONT} {BIO_PAGE} {EN_FRONT}") for i in range(8)]
    assert detect_document_language(mixed) == "auto"


@pytest.mark.parametrize("heading", ["References", "Daftar Pustaka"])
def test_detect_document_language_excludes_back_matter(heading: str) -> None:
    id_body = f"{ID_FRONT} {BIO_PAGE}"
    chunks = [stored(i, id_body) for i in range(4)]
    chunks.append(stored(4, f"Akhir pembahasan.\n{heading}\n{EN_FRONT}"))
    chunks.extend(stored(i, f"{EN_FRONT} {EN_FRONT} {EN_FRONT}") for i in range(5, 10))
    assert detect_document_language(chunks) == "id"


def test_detect_document_language_short_fallback_empty_and_determinism() -> None:
    assert detect_document_language([]) == "auto"

    short = [stored(0, ID_FRONT), stored(1, BIO_PAGE)]
    assert detect_document_language(short) == "id"

    sparse_middle = [
        stored(0, ID_FRONT),
        stored(1, "Alpha beta gamma delta 100."),
        stored(2, "Epsilon zeta eta theta 200."),
        stored(3, BIO_PAGE),
    ]
    assert detect_document_language(sparse_middle) == "id"
    assert detect_document_language(sparse_middle) == detect_document_language(sparse_middle)


_ID_BODY_PAGES = (
    "Pendahuluan penelitian ini menguraikan latar belakang masalah energi terbarukan yang "
    "semakin mendesak untuk dikaji oleh para akademisi di Indonesia dan seluruh dunia.",
    "Tinjauan pustaka memaparkan berbagai teori dasar serta temuan sebelumnya dari sejumlah "
    "jurnal ilmiah yang relevan dengan topik pengembangan bahan bakar hayati modern.",
    "Metodologi percobaan dirancang secara bertahap agar setiap variabel dapat diamati dengan "
    "cermat oleh tim peneliti di dalam laboratorium kimia terpadu.",
    "Pengukuran suhu dan tekanan dilakukan berkala selama reaksi berlangsung untuk memastikan "
    "bahwa kondisi operasi tetap berada pada rentang yang telah ditetapkan.",
    "Analisis data menunjukkan adanya peningkatan efisiensi yang cukup berarti apabila proses "
    "berjalan tanpa gangguan oksigen dari lingkungan luar reaktor.",
    "Pembahasan hasil membandingkan capaian percobaan dengan kajian terdahulu yang pernah "
    "diterbitkan oleh kelompok peneliti lain di kawasan Asia Tenggara.",
    "Evaluasi kelayakan teknis memberikan gambaran mengenai peluang penerapan metode ini pada "
    "skala industri menengah yang membutuhkan pasokan energi stabil.",
    "Kesimpulan merangkum temuan utama serta saran bagi penelitian lanjutan yang akan menguji "
    "kestabilan katalis dalam jangka waktu lebih panjang.",
)


def _bilingual_id_pdf() -> list[list[str]]:
    en_abs2 = (
        "This paper investigates how the catalyst behaves when the system operates under "
        "different thermal regimes that were recorded during the trials by the researchers who "
        "have analyzed the data from the laboratory."
    )
    id_abs2 = (
        "Makalah ini meneliti bagaimana katalis bekerja ketika sistem beroperasi pada kondisi "
        "suhu berbeda yang telah dicatat selama pengujian oleh para peneliti yang menganalisis "
        "data dari laboratorium."
    )
    pages = [
        [f"Abstrak satu. {EN_FRONT}", f"Ringkasan satu. {_ID_ABSTRACT}"],
        [f"Abstrak dua. {en_abs2}", f"Ringkasan dua. {id_abs2}"],
    ]
    for idx, prose in enumerate(_ID_BODY_PAGES):
        if idx == 4:
            pages.append([f"{prose} {big_filler(idx + 3)}", BIO_PAGE])
        else:
            pages.append([f"{prose} {big_filler(idx + 3)}"])
    pages.append(
        [
            "Daftar Pustaka",
            f"Smith, J. (2020). {EN_FRONT}",
            f"Brown, K. (2021). {en_abs2}",
        ]
    )
    return pages


def test_bilingual_front_id_pdf_cross_lingual_with_en_claim(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    refs.mkdir()
    write_text_pdf(refs / "jurnal_id.pdf", _bilingual_id_pdf())
    spy = SpyIndex(tmp_path / "refs.sqlite")
    RefsIndexer(spy).sync(refs)
    did = doc_id_of(spy, "jurnal_id.pdf")
    anchor = find_back_matter_anchor(spy.chunks_for_doc(did), min_fraction=0.4)
    assert anchor is not None

    no_trans = LexicalRetriever(spy).retrieve(make_claim(_EN_CLAIM_PLAIN), [did], top_k=3)
    assert (no_trans.status, no_trans.reason) == ("empty", "cross_lingual_no_query")
    assert spy.search_calls == 0

    translator = FakeTranslator("fermentasi anaerobik biomassa bioetanol ragi")
    res = LexicalRetriever(spy, translator=translator).retrieve(
        make_claim(_EN_CLAIM_PLAIN), [did], top_k=3
    )
    assert len(translator.calls) == 1
    assert translator.calls[0][1] == "id"
    assert "fermentasi anaerobik biomassa bioetanol ragi" in res.queries
    assert res.status == "ok"
    assert res.evidence[0].ord < anchor
    assert "bioetanol" in res.evidence[0].text
    assert spy.front_matter_calls == 0


def test_pure_english_doc_with_english_claim_skips_translator(tmp_path: Path) -> None:
    pages = [
        [f"Abstract {i}. {EN_FRONT}", f"Section {i}. {_EN_BODY}", big_filler(20 + i)]
        for i in range(4)
    ]
    pages.insert(2, [f"Results section. {_EN_BODY} {_EN_BIO}", big_filler(29)])
    pages.append(["References", f"Lee, M. (2021). {EN_FRONT}"])
    index = build_index(tmp_path, {"en_pure.pdf": pages})
    did = doc_id_of(index, "en_pure.pdf")
    translator = FakeTranslator("terjemahan tidak boleh dipakai")
    res = LexicalRetriever(index, translator=translator).retrieve(
        make_claim(_EN_CLAIM_PLAIN), [did], top_k=2
    )
    assert res.status == "ok"
    assert translator.calls == []


def test_retriever_never_calls_front_matter(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    refs.mkdir()
    write_text_pdf(refs / "id.pdf", id_pdf(BIO_PAGE))
    write_text_pdf(refs / "en.pdf", [[EN_FRONT, _EN_BIO, big_filler(40)]])
    write_text_pdf(refs / "bi.pdf", _bilingual_id_pdf())
    spy = SpyIndex(tmp_path / "refs.sqlite")
    RefsIndexer(spy).sync(refs)
    id_doc = doc_id_of(spy, "id.pdf")
    en_doc = doc_id_of(spy, "en.pdf")
    bi_doc = doc_id_of(spy, "bi.pdf")
    retriever = LexicalRetriever(spy, translator=FakeTranslator("bioetanol ragi"))

    retriever.retrieve(make_claim(ID_CLAIM), [id_doc], top_k=2)
    retriever.retrieve(make_claim(ID_CLAIM), [en_doc], top_k=2)
    retriever.retrieve(make_claim(_EN_CLAIM_PLAIN), [bi_doc], top_k=2)
    retriever.retrieve(make_claim("Yang dan untuk dengan."), [id_doc], top_k=2)
    assert spy.front_matter_calls == 0


# ---- 23. hint bahasa klaim (paket 6) ----------------------------------------------------------
_SHORT_ID_CLAIM = "Konversi biomassa menjadi bioetanol meningkat signifikan (Sari, 2020)."


def test_short_claim_uses_lang_hint_for_cross_lingual_translation(tmp_path: Path) -> None:
    from naskah_lint.langdetect import detect_language

    assert (
        detect_language("Konversi biomassa menjadi bioetanol meningkat signifikan.", min_words=4)
        == "auto"
    )
    index, did = _en_index(tmp_path)
    translator = FakeTranslator("conversion biomass bioethanol fermentation")
    res = LexicalRetriever(index, translator=translator).retrieve(
        make_claim(_SHORT_ID_CLAIM, lang="id"), [did], top_k=2
    )
    assert len(translator.calls) == 1
    assert translator.calls[0][1] == "en"
    assert res.status == "ok"
    assert "conversion biomass bioethanol fermentation" in res.queries


def test_short_claim_with_auto_hint_keeps_legacy_behavior(tmp_path: Path) -> None:
    index, did = _en_index(tmp_path)
    translator = FakeTranslator("conversion biomass bioethanol fermentation")
    res = LexicalRetriever(index, translator=translator).retrieve(
        make_claim(_SHORT_ID_CLAIM, lang="auto"), [did], top_k=2
    )
    assert translator.calls == []
    assert (res.status, res.reason) == ("empty", "no_hits")


def test_decisive_detection_beats_mismatched_hint(tmp_path: Path) -> None:
    pages = [[EN_FRONT, _EN_BIO, big_filler(30)]]
    index = build_index(tmp_path, {"en.pdf": pages})
    did = doc_id_of(index, "en.pdf")
    translator = FakeTranslator("terjemahan tidak boleh dipakai")
    res = LexicalRetriever(index, translator=translator).retrieve(
        make_claim(_EN_CLAIM_PLAIN, lang="id"), [did], top_k=2
    )
    assert translator.calls == []
    assert res.status == "ok"


def test_matching_hint_does_not_change_decisive_result(tmp_path: Path) -> None:
    index, did = _en_index(tmp_path)
    tr_auto = FakeTranslator("conversion biomass bioethanol fermentation")
    tr_hint = FakeTranslator("conversion biomass bioethanol fermentation")
    res_auto = LexicalRetriever(index, translator=tr_auto).retrieve(
        make_claim(ID_CLAIM, lang="auto"), [did], top_k=2
    )
    res_hint = LexicalRetriever(index, translator=tr_hint).retrieve(
        make_claim(ID_CLAIM, lang="id"), [did], top_k=2
    )
    assert res_auto == res_hint
    assert tr_auto.calls == tr_hint.calls


# ---- 24. fungsi publik claim_language & neutral_query_tokens (paket 9) ------------------------
def test_claim_language_public() -> None:
    assert claim_language(make_claim(_EN_CLAIM_PLAIN, lang="id")) == "en"
    assert claim_language(make_claim(ID_CLAIM, lang="en")) == "id"
    assert claim_language(make_claim(_SHORT_ID_CLAIM, lang="id")) == "id"
    assert claim_language(make_claim(_SHORT_ID_CLAIM, lang="en")) == "en"
    assert claim_language(make_claim(_SHORT_ID_CLAIM, lang="auto")) == "auto"


def test_neutral_query_tokens_public() -> None:
    claim = ClaimCandidate(
        paragraph_index=0,
        char_start=0,
        text=(
            "Menurut Sari (2020), konversi biomassa di Bandung mencapai 12,5% dengan gas CO2 "
            "pada uji CO2 berulang (Putra, 2020)."
        ),
        keys=("sari2020", "putra2020"),
        doc_ids=(1,),
        section="Hasil",
        score=3,
        signals=("number",),
        lang="id",
    )
    tokens = neutral_query_tokens(claim)
    assert tokens == neutral_query_tokens(claim)
    assert len(tokens) == len(set(tokens))
    assert "12,5" in tokens and "12.5" in tokens
    assert "co2" in tokens
    assert "bandung" in tokens
    lowered = {t.lower() for t in tokens}
    assert "sari" not in lowered
    assert "putra" not in lowered
    assert "sari2020" not in lowered
    assert neutral_query_tokens(make_claim(ID_CLAIM)) == []


def test_neutral_query_tokens_matches_retriever_cross_lingual(tmp_path: Path) -> None:
    class _QuerySpyIndex(SpyIndex):
        def __init__(self, path: Path) -> None:
            super().__init__(path)
            self.queries: list[str] = []

        def search(
            self, query: str, *, limit: int = 10, doc_ids: Sequence[int] | None = None
        ) -> list[ChunkHit]:
            self.queries.append(query)
            return super().search(query, limit=limit, doc_ids=doc_ids)

    refs = tmp_path / "refs"
    refs.mkdir()
    page = "The conversion of biomass to bioethanol reached 12.5% in the CO2 fermentation."
    write_text_pdf(refs / "en.pdf", [[EN_FRONT, page, FILLER]])
    spy = _QuerySpyIndex(tmp_path / "refs.sqlite")
    RefsIndexer(spy).sync(refs)
    did = doc_id_of(spy, "en.pdf")

    with_neutral = make_claim(
        "Konversi biomassa menjadi bioetanol mencapai 12,5% pada fermentasi yang dilakukan "
        "dengan ragi dan gas CO2 (Sari, 2020)."
    )
    res = LexicalRetriever(spy).retrieve(with_neutral, [did], top_k=2)
    assert res.status == "ok"
    assert spy.queries == [" ".join(neutral_query_tokens(with_neutral))]

    spy.queries.clear()
    spy.search_calls = 0
    no_neutral = make_claim(ID_CLAIM)
    assert neutral_query_tokens(no_neutral) == []
    res_empty = LexicalRetriever(spy).retrieve(no_neutral, [did], top_k=2)
    assert (res_empty.status, res_empty.reason) == ("empty", "cross_lingual_no_query")
    assert spy.search_calls == 0


# ---- 25. sitasi naratif berkoma sebelum et al./dkk. -------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "Firdaus, et al. (2022) menyatakan berbeda.",
        "Firdaus, dkk. (2022) menyatakan berbeda.",
        "Menurut Firdaus, et al. (2022), hasilnya berbeda.",
    ],
)
def test_narrative_names_comma_before_et_al_and_dkk(text: str) -> None:
    assert "firdaus" in _narrative_names(text)


def test_narrative_names_legacy_and_non_citation_and_connector_unchanged() -> None:
    assert _narrative_names("Firdaus et al. (2022) menyatakan berbeda.") == {"firdaus"}
    assert _narrative_names("Sari dan Putra (2020) menyatakan berbeda.") == {"sari", "putra"}
    assert _narrative_names("Sari & Putra (2020) menyatakan berbeda.") == {"sari", "putra"}
    names = _narrative_names("Di Jakarta, metode ini diuji oleh Firdaus, et al. (2022).")
    assert "firdaus" in names and "jakarta" not in names
    assert _narrative_names("Sari, dan Putra (2020)") == {"putra"}
