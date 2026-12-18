"""``cited_sentences``: pemetaan kalimat bersitasi + paritas dengan SourceGroundingAnalyzer."""

from __future__ import annotations

from pathlib import Path

import pytest

from naskah_lint.analyzers._common import cited_sentences
from naskah_lint.analyzers.source_grounding import (
    SourceGroundingAnalyzer,
    claim_numbers,
)
from naskah_lint.models.schemas import (
    Citation,
    Document,
    Paragraph,
    SourceLocation,
)
from naskah_lint.pipeline import select_parser
from naskah_lint.storage.refs_index import RefsIndex
from naskah_lint.storage.refs_resolver import RefsResolver
from naskah_lint.textutils import normalize_ws

CORPUS = Path(__file__).parent / "fixtures" / "corpus"


def cite(paragraph: Paragraph, marker: str, key: str, *, footnote: bool = False) -> Citation:
    """Sitasi dengan offset di akhir ``marker`` pertama pada paragraf."""
    offset = paragraph.text.index(marker) + len(marker) - 1 if not footnote else None
    return Citation(
        raw_text=marker,
        citation_key=key,
        from_footnote=footnote,
        location=SourceLocation(paragraph_index=paragraph.index, char_offset=offset),
    )


def make_doc(paragraphs: list[Paragraph], citations: list[Citation]) -> Document:
    return Document(path=Path("x.md"), paragraphs=paragraphs, in_text_citations=citations)


def test_keys_map_to_their_own_sentence() -> None:
    p = Paragraph(
        index=0,
        text="Kalimat satu (Sari, 2020). Kalimat dua tanpa sitasi. Kalimat tiga (Tanto, 2021).",
    )
    doc = make_doc(
        [p], [cite(p, "(Sari, 2020)", "sari2020"), cite(p, "(Tanto, 2021)", "tanto2021")]
    )
    result = cited_sentences(doc)
    assert [s.keys for s in result] == [("sari2020",), ("tanto2021",)]
    assert result[0].text == "Kalimat satu (Sari, 2020)."
    assert result[1].text == "Kalimat tiga (Tanto, 2021)."


def test_keys_are_unique_in_order_of_appearance() -> None:
    p = Paragraph(index=0, text="Hasil (B, 2020; A, 2019; B, 2020) sama.")
    doc = make_doc(
        [p],
        [
            Citation(
                raw_text="x",
                citation_key=key,
                location=SourceLocation(paragraph_index=0, char_offset=offset),
            )
            for key, offset in (("b2020", 8), ("a2019", 18), ("b2020", 28))
        ],
    )
    assert cited_sentences(doc)[0].keys == ("b2020", "a2019")


def test_masked_quote_does_not_split_sentence() -> None:
    p = Paragraph(
        index=0,
        text='Sari (2020) menulis "laju reaksi naik. Lalu stabil sekali." dalam laporan itu.',
    )
    doc = make_doc([p], [cite(p, "(2020)", "sari2020")])
    result = cited_sentences(doc)
    assert len(result) == 1
    assert "Lalu stabil" in result[0].text
    assert "Lalu stabil" not in result[0].masked
    assert len(result[0].masked) == result[0].end - result[0].start


def test_heading_bibliography_and_block_quote_are_skipped() -> None:
    heading = Paragraph(index=0, text="Judul (Sari, 2020)", is_heading=True)
    quote = Paragraph(index=1, text="Kutipan blok (Sari, 2020).", is_quote=True)
    prose = Paragraph(index=2, text="Teks biasa (Sari, 2020).")
    bib_head = Paragraph(index=3, text="Daftar Pustaka", is_heading=True, section="Daftar Pustaka")
    bib = Paragraph(index=4, text="Sari, D. (2020). Judul. Jurnal.", section="Daftar Pustaka")
    doc = make_doc(
        [heading, quote, prose, bib_head, bib],
        [cite(p, "(Sari, 2020)", "sari2020") for p in (heading, quote, prose)]
        + [cite(bib, "(2020)", "sari2020")],
    )
    doc.metadata["bibliography_paragraph_indices"] = [3, 4]
    result = cited_sentences(doc)
    assert [s.paragraph.index for s in result] == [2]


def _footnote_doc(keys: list[str]) -> Document:
    p = Paragraph(index=0, text="Kalimat pertama tanpa kunci. Kalimat kedua juga.")
    return make_doc([p], [cite(p, "Kalimat", key, footnote=True) for key in keys])


def test_footnote_fallback_single_key_is_used() -> None:
    result = cited_sentences(_footnote_doc(["sari2020", "sari2020"]), footnote_fallback=True)
    assert [s.keys for s in result] == [("sari2020",), ("sari2020",)]


def test_footnote_fallback_two_keys_is_rejected() -> None:
    assert cited_sentences(_footnote_doc(["a2020", "b2021"]), footnote_fallback=True) == []


def test_footnote_fallback_default_false_ignores_footnotes() -> None:
    assert cited_sentences(_footnote_doc(["sari2020"])) == []


def test_inline_key_wins_over_footnote_fallback() -> None:
    p = Paragraph(index=0, text="Satu (Sari, 2020). Dua tanpa kunci.")
    doc = make_doc(
        [p], [cite(p, "(Sari, 2020)", "sari2020"), cite(p, "Satu", "fn2021", footnote=True)]
    )
    result = cited_sentences(doc, footnote_fallback=True)
    assert [s.keys for s in result] == [("sari2020",), ("fn2021",)]


# ---- paritas dengan SourceGroundingAnalyzer._units --------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["kontrol_duplikasi", "laporan_praktikum_teknik", "makalah_hukum_footnote", "makalah_sosial"],
)
def test_sanity_no_diff_on_corpus_without_inline_numeric_sentences(
    name: str, tmp_path: Path
) -> None:
    """Sanity saja: tidak ada selisih pada fixture yang (saat ini) tanpa kalimat berangka inline.

    Kedua himpunan kosong pada fixture ini, jadi tes ini BUKAN bukti paritas angka. Paritas
    bermakna diuji oleh ``test_parity_with_synthetic_numeric_manuscript``.
    """
    path = CORPUS / f"{name}.md"
    document = select_parser(path).parse(path, "id")
    index = RefsIndex(tmp_path / "refs.sqlite")
    analyzer = SourceGroundingAnalyzer(index, RefsResolver(index, tmp_path))
    from naskah_lint.analyzers.source_grounding import _Stats

    _quotes, number_units = analyzer._units(document, _Stats())
    expected = {(unit.sentence, tuple(unit.keys)) for unit in number_units}
    actual = {
        (normalize_ws(s.text), s.keys)
        for s in cited_sentences(document, footnote_fallback=False)
        if claim_numbers(s.masked)
    }
    assert actual == expected


# ---- paritas non-vakum dengan naskah sintetis -------------------------------------------------

S_A = "Sebanyak 45,5 persen responden setuju dengan kebijakan itu (Sari, 2020)."
S_B = "Kenaikan sebesar 12 persen tercatat dalam dua studi (Sari, 2020; Putra, 2019)."
S_C = "Pendekatan ini banyak dipakai dalam penelitian pendidikan (Putra, 2019)."
S_D = "Teori itu dibahas oleh Sari (2020)."
S_E = "Sebanyak 300 siswa mengikuti survei tersebut di tiga sekolah."
S_F1 = "Hasil awal menunjukkan 75 persen peserta lulus."
S_F2 = "Angka ini sejalan dengan 60 persen temuan terdahulu (Putra, 2019)."
S_G = 'Sari (2020) menyebut "angka putus sekolah turun 8 persen" dalam laporannya.'
S_I = "Rata-rata nilai ujian mencapai 7,8 pada kelompok eksperimen (Putra, 2019)."
S_H = "Sengketa tanah meningkat sebesar 35 persen dalam satu dekade."

_BIB = (
    "## Daftar Pustaka\n"
    "Sari, D. (2020). Media sosial dan remaja. Jurnal Pendidikan Sosial, 4(1), 1-12.\n"
    "Putra, A. (2019). Waktu layar dan belajar mandiri. Jurnal Psikologi Remaja, 3(2), 20-31.\n"
)


def _synthetic_manuscript(*, with_footnote: bool) -> str:
    body = [
        "# Naskah Uji",
        "## Pembahasan",
        S_A,
        S_B,
        S_C,
        S_D,
        S_E,
        f"{S_F1} {S_F2}",
        S_G,
        S_I,
    ]
    if with_footnote:
        body.append(S_H + "[^1]")
    text = "\n\n".join(body) + "\n\n" + _BIB
    if with_footnote:
        text += "\n[^1]: Lihat Sari (2020), hlm. 14.\n"
    return text


def _parse_synthetic(
    tmp_path: Path, *, with_footnote: bool
) -> tuple[Document, SourceGroundingAnalyzer]:
    path = tmp_path / "naskah.md"
    path.write_text(_synthetic_manuscript(with_footnote=with_footnote), encoding="utf-8")
    document = select_parser(path).parse(path, "id")
    index = RefsIndex(tmp_path / "refs.sqlite")
    return document, SourceGroundingAnalyzer(index, RefsResolver(index, tmp_path))


def test_parity_with_synthetic_numeric_manuscript(tmp_path: Path) -> None:
    from naskah_lint.analyzers.source_grounding import _Stats

    document, analyzer = _parse_synthetic(tmp_path, with_footnote=False)
    _quotes, number_units = analyzer._units(document, _Stats())
    b = {(unit.sentence, tuple(unit.keys)) for unit in number_units}
    cited = cited_sentences(document, footnote_fallback=False)
    a = {(normalize_ws(s.text), s.keys) for s in cited if claim_numbers(s.masked)}

    assert len(a) >= 4, f"tes vakum: hanya {len(a)} kalimat berangka bersitasi: {sorted(a)}"
    assert a == b
    cited_texts = {normalize_ws(s.text) for s in cited}
    assert {sentence for sentence, _ in a} <= cited_texts
    assert S_C in cited_texts
    assert S_C not in {sentence for sentence, _ in a}
    for absent in (S_D, S_E, S_F1):
        assert absent not in {sentence for sentence, _ in a | b}
    assert (S_B, ("sari2020", "putra2019")) in a
    assert (S_F2, ("putra2019",)) in a  # kunci hanya milik kalimat kedua
    assert (S_A, ("sari2020",)) in a
    assert (S_I, ("putra2019",)) in a
    # (g) angka hanya di dalam kutipan langsung: tersamar, jadi bukan kalimat berangka
    assert S_G in cited_texts
    assert S_G not in {sentence for sentence, _ in a | b}


def test_footnote_fallback_on_synthetic_manuscript(tmp_path: Path) -> None:
    document, _analyzer = _parse_synthetic(tmp_path, with_footnote=True)
    without = {normalize_ws(s.text): s.keys for s in cited_sentences(document)}
    assert S_H not in without
    with_fb = {
        normalize_ws(s.text): s.keys for s in cited_sentences(document, footnote_fallback=True)
    }
    assert S_H in with_fb
    assert len(with_fb[S_H]) == 1
