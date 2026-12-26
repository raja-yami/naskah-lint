"""``claim_triage`` (Fase 2a v0.4): pembuangan, skor, kuota, peta sumber, dan batas impor."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from naskah_lint.analyzers.claim_triage import (
    ClaimCandidate,
    SourceRef,
    analyze_claims,
    build_source_map,
    extract_claims,
    triage,
)
from naskah_lint.config import ProfileConfig
from naskah_lint.models.schemas import (
    Citation,
    Document,
    Paragraph,
    Section,
    SourceLocation,
)
from naskah_lint.pipeline import select_parser
from naskah_lint.storage.refs_index import RefsIndex
from naskah_lint.storage.refs_indexer import RefsIndexer
from naskah_lint.storage.refs_resolver import RefsResolver
from pdf_factory import write_blank_pdf, write_text_pdf

OK = {"sari2020": SourceRef(doc_id=7, category="ok")}
LONG = "tingkat partisipasi siswa dalam kegiatan pembelajaran daring selama masa pandemi"


def make_doc(sentences: list[tuple[str, str]], section: str = "Pendahuluan") -> Document:
    """Satu paragraf per kalimat; setiap kalimat diakhiri sitasi ``(Sari, 2020)``."""
    paragraphs: list[Paragraph] = []
    citations: list[Citation] = []
    for index, (text, key) in enumerate(sentences):
        paragraph = Paragraph(index=index, text=text, section=section)
        paragraphs.append(paragraph)
        citations.append(
            Citation(
                raw_text="(Sari, 2020)",
                citation_key=key,
                location=SourceLocation(paragraph_index=index, char_offset=len(text) - 2),
            )
        )
    return Document(
        path=Path("x.md"),
        paragraphs=paragraphs,
        in_text_citations=citations,
        sections=[Section(title=section, level=1, paragraphs=paragraphs)],
    )


def claims(text: str) -> list[ClaimCandidate]:
    return extract_claims(make_doc([(text, "sari2020")]), OK, thresholds={})


def counters_for(text: str) -> dict[str, int]:
    return analyze_claims(make_doc([(text, "sari2020")]), OK).counters


# ---- pembuangan -------------------------------------------------------------------------------


def test_quote_dominant_is_dropped() -> None:
    text = 'Sari menulis "laju reaksi meningkat tajam pada suhu tinggi sekali dalam katalis" (Sari, 2020).'
    assert claims(text) == []
    assert counters_for(text)["dropped_quote_dominant"] == 1


def test_small_quote_is_closed_not_dropped() -> None:
    text = (
        f"Hasil studi menunjukkan {LONG} cukup rendah, sebagaimana "
        '"laju reaksi meningkat tajam pada suhu" (Sari, 2020).'
    )
    result = claims(text)
    assert len(result) == 1
    assert counters_for(text)["dropped_quote_dominant"] == 0


def test_name_only_sentence_is_dropped() -> None:
    text = "Menurut Smith (2020)."
    # sitasi di akhir kalimat pendek; offset sitasi ada di dalam kalimat
    doc = make_doc([(text, "sari2020")])
    result = analyze_claims(doc, OK)
    assert result.selected == []
    assert result.counters["dropped_name_only"] == 1


def test_definition_is_dropped() -> None:
    text = f"Partisipasi adalah {LONG} yang diamati peneliti (Sari, 2020)."
    assert claims(text) == []
    assert counters_for(text)["dropped_definition"] == 1


def test_definition_with_number_or_causal_is_kept() -> None:
    with_number = f"Partisipasi adalah {LONG} sebesar 45,5% pada sampel (Sari, 2020)."
    with_causal = f"Partisipasi adalah {LONG} yang menyebabkan perubahan nilai (Sari, 2020)."
    assert len(claims(with_number)) == 1
    assert len(claims(with_causal)) == 1


# ---- skor -------------------------------------------------------------------------------------


def test_scores_and_signals() -> None:
    text = f"Semua {LONG} meningkatkan hasil hingga 45,5% lebih baik daripada kelas kontrol (Sari, 2020)."
    (candidate,) = claims(text)
    assert candidate.signals == ("number", "causal", "universal", "comparative")
    assert candidate.score == 3 + 3 + 2 + 1
    hedge = f"Mungkin {LONG} berubah setelah intervensi tambahan diberikan guru (Sari, 2020)."
    (hedged,) = claims(hedge)
    assert hedged.signals == ("hedge",)
    assert hedged.score == -1


# ---- kuota ------------------------------------------------------------------------------------


def numbered(count: int, section: str = "Pendahuluan") -> list[tuple[str, str]]:
    return [
        (f"Kalimat {LONG} nomor {i} mencapai {10 + i},5% pada sampel (Sari, 2020).", "sari2020")
        for i in range(count)
    ]


def profile(max_claims: int) -> ProfileConfig:
    return ProfileConfig(thresholds={"claim_auditor_max_claims": max_claims})


def test_never_exceeds_max_and_notes_truncation() -> None:
    result = analyze_claims(make_doc(numbered(10)), OK, profile(4))
    assert len(result.selected) == 4
    assert result.counters["selected"] == 4
    assert result.counters["not_selected_max_claims"] == 6
    assert result.notes == [
        "claim_triage: 6 klaim tidak diperiksa karena batas max_claims=4 "
        "(atur 'claim_auditor_max_claims' di profil)."
    ]
    assert [c.paragraph_index for c in result.selected] == sorted(
        c.paragraph_index for c in result.selected
    )


def test_tie_break_is_by_document_position() -> None:
    result = analyze_claims(make_doc(numbered(6)), OK, profile(3))
    assert [c.paragraph_index for c in result.selected] == [0, 1, 2]


def test_higher_score_wins_over_position() -> None:
    sentences = numbered(3) + [
        (f"Semua {LONG} meningkatkan hasil hingga 99,5% sekali (Sari, 2020).", "sari2020")
    ]
    result = analyze_claims(make_doc(sentences), OK, profile(2))
    assert [c.paragraph_index for c in result.selected] == [0, 3]


def _cand(index: int, section: str, score: int) -> ClaimCandidate:
    return ClaimCandidate(index, 0, f"k{index}", ("k",), (1,), section, score, ())


def test_per_section_quota_then_global_fill() -> None:
    cands = [_cand(0, "A", 1), _cand(1, "A", 1), _cand(2, "A", 1), _cand(3, "B", 0)]
    selected, truncated = triage(cands, max_claims=2)
    assert [c.paragraph_index for c in selected] == [0, 3]  # jatah 1 per bagian
    assert truncated == 2
    selected, _ = triage(cands, max_claims=3)  # jatah 2: A,A + B
    assert [c.paragraph_index for c in selected] == [0, 1, 3]
    selected, truncated = triage(cands, max_claims=10)
    assert len(selected) == 4 and truncated == 0


def test_quota_never_exceeds_max_with_many_sections() -> None:
    cands = [_cand(i, f"S{i}", i) for i in range(5)]
    selected, truncated = triage(cands, max_claims=2)
    assert len(selected) == 2 and truncated == 3
    assert [c.paragraph_index for c in selected] == [3, 4]
    assert triage(cands, max_claims=0) == ([], 5)


def test_deterministic_across_runs() -> None:
    doc = make_doc(numbered(12))
    first = analyze_claims(doc, OK, profile(5))
    second = analyze_claims(doc, OK, profile(5))
    assert first == second


def test_source_unavailable_does_not_use_quota() -> None:
    sentences = [
        (f"Kalimat {LONG} nomor {i} mencapai {10 + i},5% pada sampel (Sari, 2020).", "tanpa2020")
        for i in range(5)
    ] + numbered(2)
    # kalimat 5-6 memakai kunci sari2020 (ok); lima lainnya tanpa sumber
    sentences = [(t, "tanpa2020") for t, _ in sentences[:5]] + [
        (t, "sari2020") for t, _ in sentences[5:]
    ]
    source_map = {**OK, "tanpa2020": SourceRef(None, "unmatched")}
    result = analyze_claims(make_doc(sentences), source_map, profile(2))
    assert len(result.selected) == 2
    assert len(result.source_unavailable) == 5
    assert result.counters["source_unavailable"] == 5
    assert result.counters["not_selected_max_claims"] == 0
    assert all(c.doc_ids == () for c in result.source_unavailable)
    assert result.counters["extracted"] == 7
    assert set(result.counters) == {
        "extracted",
        "dropped_quote_dominant",
        "dropped_name_only",
        "dropped_definition",
        "source_unavailable",
        "not_selected_max_claims",
        "selected",
    }


def test_doc_ids_only_from_ok_keys() -> None:
    p = Paragraph(index=0, text=f"Kalimat {LONG} mencapai 45,5% pada sampel (A, 2020; B, 2021).")
    citations = [
        Citation(
            raw_text="x",
            citation_key=key,
            location=SourceLocation(paragraph_index=0, char_offset=offset),
        )
        for key, offset in (("a2020", 70), ("b2021", 78))
    ]
    doc = Document(path=Path("x.md"), paragraphs=[p], in_text_citations=citations)
    source_map = {"a2020": SourceRef(None, "no_text"), "b2021": SourceRef(3, "ok")}
    (candidate,) = extract_claims(doc, source_map, thresholds={})
    assert candidate.keys == ("a2020", "b2021")
    assert candidate.doc_ids == (3,)


def test_section_is_top_level_and_threshold_min_words() -> None:
    text = "Angka kecil mencapai 45,5% pada sampel (Sari, 2020)."
    doc = make_doc([(text, "sari2020")], section="Hasil")
    assert extract_claims(doc, OK, thresholds={}) == []
    (candidate,) = extract_claims(doc, OK, thresholds={"claim_auditor_min_content_words": 3})
    assert candidate.section == "Hasil"


# ---- build_source_map -------------------------------------------------------------------------


def test_build_source_map_categories(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    write_text_pdf(
        refs / "sari-2020.pdf",
        [["Heterogeneous Catalysis Study. The conversion reached 12.5% after two hours."]],
    )
    write_blank_pdf(refs / "tanto-2021.pdf")
    index = RefsIndex(tmp_path / "refs.sqlite")
    RefsIndexer(index).sync(refs)
    path = tmp_path / "naskah.md"
    path.write_text(
        "# Pendahuluan\n"
        "Konversi mencapai 12,5% setelah dua jam (Sari, 2020). "
        "Hasil lain dilaporkan (Tanto, 2021). Sumber lain (Budi, 2019).\n"
        "# Daftar Pustaka\n"
        "Sari, D. (2020). Heterogeneous Catalysis Study. Jurnal Kimia, 3(1), 1-10.\n"
        "Tanto, B. (2021). Studi pindai. Jurnal B, 2(1), 1-9.\n"
        "Budi, C. (2019). Tanpa berkas. Jurnal C, 1(1), 1-5.\n",
        encoding="utf-8",
    )
    document = select_parser(path).parse(path, "id")
    source_map = build_source_map(document, RefsResolver(index, refs))
    categories = {key: ref.category for key, ref in source_map.items()}
    assert categories["sari2020"] == "ok"
    assert categories["tanto2021"] == "no_text"
    assert categories["budi2019"] == "unmatched"
    assert source_map["sari2020"].doc_id is not None
    assert source_map["tanto2021"].doc_id is None
    assert source_map["budi2019"].doc_id is None


def test_build_source_map_handles_collisions_deterministically(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    write_text_pdf(refs / "sari-2020.pdf", [["Heterogeneous Catalysis Study."]])
    write_text_pdf(refs / "bps-2020.pdf", [["Statistik Nasional 2020."]])
    write_text_pdf(refs / "putra-2021.pdf", [["Valid study content here."]])
    index = RefsIndex(tmp_path / "refs_col.sqlite")
    RefsIndexer(index).sync(refs)
    resolver = RefsResolver(index, refs)

    called_keys: list[str | None] = []
    orig_resolve = resolver.resolve
    orig_resolve_key = resolver.resolve_key

    def spy_resolve(entry: Citation):  # type: ignore[no-untyped-def]
        called_keys.append(entry.citation_key)
        return orig_resolve(entry)

    def spy_resolve_key(key: str):  # type: ignore[no-untyped-def]
        called_keys.append(key)
        return orig_resolve_key(key)

    resolver.resolve = spy_resolve  # type: ignore[method-assign]
    resolver.resolve_key = spy_resolve_key  # type: ignore[method-assign]

    # C1 & C2: dua entri Sari 2020 dalam urutan normal & dibalik -> ambiguous tanpa panggil resolver
    for entries in (
        [
            Citation(raw_text="Sari A (2020).", citation_key="sari2020", is_bibliography_entry=True),
            Citation(raw_text="Sari B (2020).", citation_key="sari2020", is_bibliography_entry=True),
        ],
        [
            Citation(raw_text="Sari B (2020).", citation_key="sari2020", is_bibliography_entry=True),
            Citation(raw_text="Sari A (2020).", citation_key="sari2020", is_bibliography_entry=True),
        ],
    ):
        called_keys.clear()
        doc = Document(
            path=tmp_path / "c12.md",
            in_text_citations=[Citation(raw_text="(Sari, 2020)", citation_key="sari2020")],
            bibliography_entries=entries,
        )
        smap = build_source_map(doc, resolver)
        assert smap["sari2020"] == SourceRef(doc_id=None, category="ambiguous")
        assert called_keys == []

    # C3: entri tunggal dengan alias (termasuk duplikasi di entri yang sama) -> tetap resolve
    called_keys.clear()
    doc3 = Document(
        path=tmp_path / "c3.md",
        in_text_citations=[Citation(raw_text="(BPS, 2020)", citation_key="bps2020")],
        bibliography_entries=[
            Citation(
                raw_text="BPS (2020).",
                citation_key="bps2020",
                alias_keys=["bps2020"],
                is_bibliography_entry=True,
            )
        ],
    )
    smap3 = build_source_map(doc3, resolver)
    assert smap3["bps2020"].category == "ok" and smap3["bps2020"].doc_id is not None

    # C4: alias bentrok dua entri walau bps-2020.pdf cocok nama file + satu sumber valid lain
    called_keys.clear()
    doc4 = Document(
        path=tmp_path / "c4.md",
        in_text_citations=[
            Citation(raw_text="(BPS, 2020)", citation_key="bps2020"),
            Citation(raw_text="(Putra, 2021)", citation_key="putra2021"),
        ],
        bibliography_entries=[
            Citation(
                raw_text="Badan A [BPS] (2020).",
                citation_key="badana2020",
                alias_keys=["bps2020"],
                is_bibliography_entry=True,
            ),
            Citation(
                raw_text="Badan B [BPS] (2020).",
                citation_key="badanb2020",
                alias_keys=["bps2020"],
                is_bibliography_entry=True,
            ),
            Citation(
                raw_text="Putra C (2021).",
                citation_key="putra2021",
                is_bibliography_entry=True,
            ),
        ],
    )
    smap4 = build_source_map(doc4, resolver)
    assert smap4["bps2020"] == SourceRef(doc_id=None, category="ambiguous")
    assert smap4["putra2021"].category == "ok" and smap4["putra2021"].doc_id is not None
    assert called_keys == ["putra2021"]


# ---- batas impor ------------------------------------------------------------------------------


def test_import_does_not_load_llm_or_semantic_cache() -> None:
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    code = (
        "import sys, naskah_lint.analyzers.claim_triage;"
        "bad = [m for m in sys.modules if m.startswith('naskah_lint.llm') "
        "or m.startswith('naskah_lint.storage.semantic_cache')];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


# ---- hint bahasa klaim (paket 6) --------------------------------------------------------------


def test_claim_candidate_lang_from_document_and_defaults() -> None:
    sentence_ok = f"Kalimat {LONG} mencapai 45,5% pada sampel (Sari, 2020)."
    sentence_unavail = f"Kalimat {LONG} mencapai 12,5% pada sampel (Tanpa, 2020)."
    source_map = {**OK, "tanpa2020": SourceRef(None, "unmatched")}

    for doc_lang, expected in [("en", "en"), ("id", "id"), ("auto", "auto"), ("fr", "auto")]:
        doc = make_doc([(sentence_ok, "sari2020"), (sentence_unavail, "tanpa2020")]).model_copy(
            update={"language": doc_lang}
        )
        extracted = extract_claims(doc, source_map, thresholds={})
        assert [c.lang for c in extracted] == [expected]
        triaged = analyze_claims(doc, source_map)
        assert [c.lang for c in triaged.selected] == [expected]
        assert [c.lang for c in triaged.source_unavailable] == [expected]

    positional = _cand(0, "Pendahuluan", 1)
    assert positional.lang == "auto"
    keyword = ClaimCandidate(
        paragraph_index=0,
        char_start=0,
        text="x",
        keys=("k",),
        doc_ids=(1,),
        section="A",
        score=0,
        signals=(),
    )
    assert keyword.lang == "auto"
