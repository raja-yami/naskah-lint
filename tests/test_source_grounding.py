"""Langkah 6: ``source_grounding`` (GROUND-003 kutipan langsung, GROUND-004 angka) vs PDF lokal."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from naskah_lint.analyzers.source_grounding import (
    SourceGroundingAnalyzer,
    all_numbers,
    claim_numbers,
    numeric_variants,
    quote_fragments,
    squash,
)
from naskah_lint.cli import app
from naskah_lint.config import ProfileConfig
from naskah_lint.models.schemas import (
    Citation,
    Document,
    Issue,
    IssueCategory,
    Paragraph,
    Section,
    Severity,
    SourceLocation,
)
from naskah_lint.pipeline import run_check, select_parser
from naskah_lint.storage.refs_index import ChunkRecord, RefsIndex
from naskah_lint.storage.refs_indexer import RefsIndexer
from naskah_lint.storage.refs_resolver import RefsResolver
from naskah_lint.textutils import normalize_search_text, search_tokens
from pdf_factory import write_blank_pdf, write_text_pdf

QUOTE_EXACT = "reaction rate increases markedly at elevated temperature in heterogeneous catalysis"
FILLER = "The experimental section describes catalyst preparation and the apparatus in detail."
SOURCE_PAGE_1 = [
    "Heterogeneous Catalysis Study",
    FILLER,
    f"The authors observed that the {QUOTE_EXACT} under all tested conditions.",
    "The conversion reached 12.5% after two hours, and 1,500 samples were analysed.",
]
SOURCE_PAGE_2 = [
    "Further discussion of mechanisms follows here with additional supporting evidence.",
    "The selectivity remained near 87.3% across the whole temperature range examined.",
]

MANUSCRIPT = """# Pendahuluan

Menurut Sari (2020) "reaction rate increases markedly at elevated temperature in heterogeneous catalysis".

Sari (2020) menyatakan "reaction rate increases sharply at elevated temperature in heterogeneous catalysis".

Konversi mencapai 12,5% dengan 1.500 sampel (Sari, 2020).

Konversi mencapai 45,7% dengan 2.750 sampel (Sari, 2020).

Katalis lain dipakai (Tanto, 2021), dengan hasil 99,9% menurut sumber itu.

Tanto (2021) menulis "completely different words that appear nowhere in any source document here".

# Daftar Pustaka

Sari, D. (2020). Heterogeneous Catalysis Study. Jurnal Kimia, 3(1), 1-10.

Tanto, B. (2021). Studi lain tanpa berkas. Jurnal B, 2(1), 1-9.
"""


@pytest.fixture
def corpus(tmp_path: Path) -> tuple[Path, Path]:
    refs = tmp_path / "refs"
    write_text_pdf(refs / "sari-2020.pdf", [SOURCE_PAGE_1, SOURCE_PAGE_2])
    return refs, tmp_path / "refs.sqlite"


def _analyze(
    tmp_path: Path, refs: Path, db: Path, text: str, *, use_fts: bool | None = None
) -> tuple[SourceGroundingAnalyzer, list[Issue]]:
    index = RefsIndex(db, use_fts=use_fts)
    RefsIndexer(index).sync(refs)
    path = tmp_path / "naskah.md"
    path.write_text(text, encoding="utf-8")
    document = select_parser(path).parse(path, "id")
    analyzer = SourceGroundingAnalyzer(index, RefsResolver(index, refs))
    return analyzer, analyzer.analyze(document)


# ---- normalisasi -----------------------------------------------------------------------------


def test_numeric_variants_cross_format() -> None:
    assert numeric_variants("12,5") == numeric_variants("12.5") == frozenset({"12.5"})
    assert numeric_variants("1.500") == numeric_variants("1,500") == frozenset({"1500", "1.5"})
    assert numeric_variants("1.234.567") == frozenset({"1234567"})
    assert numeric_variants("1.234,56") == numeric_variants("1,234.56") == frozenset({"1234.56"})
    assert numeric_variants("45") == frozenset({"45"})


def test_claim_numbers_excludes_years_labels_citations_and_small_integers() -> None:
    sentence = (
        "Pada tahun 2019 (Sari, 2020, hlm. 14) Tabel 3 dan Gambar 2 menunjukkan 3 faktor, "
        "tanggal 15 Maret 2020, dengan 12,5% dan 1.500 sampel serta 45 responden [3]."
    )
    raws = [n.raw for n in claim_numbers(sentence)]
    assert raws == ["12,5%", "1.500", "45"]


def test_quote_fragments_split_on_ellipsis_and_brackets() -> None:
    quote = "laju reaksi meningkat pada [...] suhu tinggi sekali ... dan tetap stabil"
    assert quote_fragments(quote) == [
        "laju reaksi meningkat pada",
        "suhu tinggi sekali",
        "dan tetap stabil",
    ]
    assert squash("reac-\ntion “Rate”") == squash("reaction rate")  # ligature/hyphen/space tolerant


# ---- kutipan langsung ------------------------------------------------------------------------


def test_exact_quote_matches_and_changed_quote_is_flagged(
    tmp_path: Path, corpus: tuple[Path, Path]
) -> None:
    refs, db = corpus
    analyzer, issues = _analyze(tmp_path, refs, db, MANUSCRIPT)
    quotes = [i for i in issues if i.rule_id == "GROUND-003"]
    assert len(quotes) == 1  # kutipan identik lolos; Tanto tidak punya PDF -> dilewati, bukan salah
    issue = quotes[0]
    assert issue.severity is Severity.WARNING
    assert issue.category is IssueCategory.SOURCE_GROUNDING
    assert issue.evidence["match"] == "approximate"  # hanya kata 'markedly' -> 'sharply'
    assert issue.evidence["citation_key"] == "sari2020"
    assert issue.evidence["source_file"] == "sari-2020.pdf"
    assert issue.evidence["nearest_page"] == 1
    assert "increases sharply" in issue.evidence["quote"]
    assert issue.location is not None and issue.location.paragraph_index is not None
    assert analyzer.last_metrics["source_grounding_quote_verified"] == 1
    assert analyzer.last_metrics["source_grounding_quote_flagged"] == 1


def test_wholly_different_quote_is_not_found_and_never_an_error(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    write_text_pdf(refs / "sari-2020.pdf", [SOURCE_PAGE_1])
    text = MANUSCRIPT.replace(
        "Tanto (2021) menulis", "Sari (2020) menulis"
    )  # kutipan asing kini bersitasi sumber yang ada
    _a, issues = _analyze(tmp_path, refs, tmp_path / "i.sqlite", text)
    flagged = [i for i in issues if i.rule_id == "GROUND-003"]
    assert {i.evidence["match"] for i in flagged} == {"approximate", "not_found"}
    assert all(i.severity is Severity.WARNING for i in flagged)
    assert not any(i.severity.rank >= Severity.ERROR.rank for i in issues)


def test_quote_survives_line_wraps_hyphenation_and_curly_quotes(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    long_line = (
        "Analisis menunjukkan bahwa penggunaan katalis heterogen pada suhu tinggi secara "
        "konsisten meningkatkan laju reaksi kimia di seluruh sampel yang diuji."
    )
    write_text_pdf(refs / "sari-2020.pdf", [[long_line, "Paragraf penutup yang tidak relevan."]])
    text = (
        "# Bab\n\nSari (2020) menulis \u201cpenggunaan katalis  heterogen pada suhu tinggi "
        "secara konsisten meningkatkan laju reaksi kimia\u201d dalam laporannya.\n\n"
        "# Daftar Pustaka\n\nSari, D. (2020). Judul. Jurnal, 1(1), 1-2.\n"
    )
    _a, issues = _analyze(tmp_path, refs, tmp_path / "i.sqlite", text)
    assert issues == []  # teks PDF terbungkus beberapa baris; kutipan tetap cocok


def test_quote_crossing_chunk_boundary_is_found(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    sentences = [
        f"Kalimat pengisi nomor {n} membahas topik kimia yang berbeda-beda." for n in range(40)
    ]
    write_text_pdf(refs / "sari-2020.pdf", [[" ".join(sentences)]])
    probe = RefsIndex(tmp_path / "probe.sqlite", use_fts=False)
    RefsIndexer(probe).sync(refs)
    chunks = probe.chunks_for_doc(probe.list_docs()[0].doc_id)
    first, second = chunks[0], chunks[1]
    canonical = first.text + second.text[first.char_end - second.char_start :]
    span = canonical[first.char_end - 140 : first.char_end + 60]
    quote = " ".join(span.split()[1:-1])  # mulai dan berakhir pada batas kata
    assert not any(quote in c.text for c in chunks), "kutipan harus melintasi batas potongan"
    text = (
        f'# Bab\n\nSari (2020) menulis "{quote}".\n\n'
        "# Daftar Pustaka\n\nSari, D. (2020). Judul. Jurnal, 1(1), 1-2.\n"
    )
    _a, issues = _analyze(tmp_path, refs, tmp_path / "i2.sqlite", text, use_fts=False)
    assert issues == []


def test_block_quote_is_checked(tmp_path: Path, corpus: tuple[Path, Path]) -> None:
    refs, db = corpus
    text = (
        "# Bab\n\nSari (2020) menjelaskan:\n\n"
        f"> {QUOTE_EXACT}.\n\n"
        "Sari (2020) menjelaskan lagi:\n\n"
        "> reaction rate collapses entirely at elevated temperature in homogeneous systems.\n\n"
        "# Daftar Pustaka\n\nSari, D. (2020). Heterogeneous Catalysis Study. J, 1(1), 1-2.\n"
    )
    a, issues = _analyze(tmp_path, refs, db, text)
    assert [i.rule_id for i in issues] == ["GROUND-003"]
    assert a.last_metrics["source_grounding_quote_verified"] == 1


def test_short_scare_quotes_and_foreign_language_quotes_are_skipped(
    tmp_path: Path, corpus: tuple[Path, Path]
) -> None:
    refs, db = corpus
    text = (
        '# Bab\n\nIstilah "katalis heterogen" dipakai Sari (2020) di sini.\n\n'
        'Sari (2020) menyatakan "laju reaksi yang meningkat tajam pada suhu tinggi dan tekanan '
        'yang rendah sekali di dalam sistem ini" dalam bahasa Indonesia.\n\n'
        "# Daftar Pustaka\n\nSari, D. (2020). Heterogeneous Catalysis Study. J, 1(1), 1-2.\n"
    )
    a, issues = _analyze(tmp_path, refs, db, text)
    assert issues == []
    assert a.last_metrics["source_grounding_quote_skipped_short"] == 1
    assert a.last_metrics["source_grounding_quote_skipped_other_language"] == 1
    assert any("bahasanya berbeda" in n for n in a.last_notes)


# ---- angka -----------------------------------------------------------------------------------


def test_numbers_match_across_formats_and_missing_numbers_are_info(
    tmp_path: Path, corpus: tuple[Path, Path]
) -> None:
    refs, db = corpus
    _a, issues = _analyze(tmp_path, refs, db, MANUSCRIPT)
    numeric = [i for i in issues if i.rule_id == "GROUND-004"]
    assert len(numeric) == 1  # "12,5% / 1.500" cocok dengan "12.5% / 1,500"; 45,7% dan 2.750 tidak
    issue = numeric[0]
    assert issue.severity is Severity.INFO
    assert issue.evidence["numbers_missing"] == ["45,7%", "2.750"]
    assert issue.evidence["citation_keys"] == ["sari2020"]
    assert "tabel/gambar" in issue.message and "perhitungan" in issue.message


def test_partially_found_numbers_report_supporting_page(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    padding = [f"Paragraf pengisi {n}. " + FILLER * 3 for n in range(6)]
    write_text_pdf(refs / "sari-2020.pdf", [SOURCE_PAGE_1 + padding, padding + SOURCE_PAGE_2])
    text = (
        "# Bab\n\nKonversi 12,5% dan selektivitas 87,3% serta angka 64,2% tercatat (Sari, 2020).\n\n"
        "# Daftar Pustaka\n\nSari, D. (2020). Heterogeneous Catalysis Study. J, 1(1), 1-2.\n"
    )
    _a, issues = _analyze(tmp_path, refs, tmp_path / "i.sqlite", text)
    [issue] = issues
    assert issue.evidence["numbers_missing"] == ["64,2%"]
    assert issue.evidence["numbers_found_on_page"] == {"12,5%": 1, "87,3%": 2}


# ---- sumber tidak terverifikasi --------------------------------------------------------------


def test_unverifiable_sources_never_raise_findings_and_are_summarised(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    write_text_pdf(refs / "rahman-2021a.pdf", [[FILLER]])
    write_text_pdf(refs / "rahman-2021b.pdf", [[FILLER, "Isi berbeda sekali."]])
    write_blank_pdf(refs / "bps-2020.pdf")
    text = (
        "# Bab\n\n"
        'Rahman (2021) menulis "kutipan yang tidak mungkin ditemukan di berkas apa pun juga" di sini.\n\n'
        "Hasilnya 88,8% menurut (Zeta, 2019) dalam studi itu.\n\n"
        "Angka 77,7% dilaporkan (BPS, 2020).\n\n"
        'Kutipan: Yusuf (2022) "kalimat panjang yang sama sekali tidak ada dalam sumber manapun".\n\n'
        "# Daftar Pustaka\n\n"
        "Rahman, A. (2021). Katalis. Jurnal B, 2(1), 1-9.\n\n"
        "Zeta, Z. (2019). Judul Zeta. Jurnal Z, 1(1), 1-2.\n\n"
        "BPS. (2020). Statistik. Jakarta.\n\n"
        "Yusuf, M. (2022). Judul Yusuf. Jurnal Y, 1(1), 1-2.\n"
    )
    a, issues = _analyze(tmp_path, refs, tmp_path / "i.sqlite", text)
    assert issues == []
    assert a.last_metrics["source_grounding_sources_verifiable"] == 0
    assert a.last_metrics["source_grounding_sources_unverifiable"] >= 3
    [summary] = [n for n in a.last_notes if "tidak bisa diverifikasi" in n]
    assert "BUKAN temuan salah" in summary
    assert "refs-status --manuscript" in summary and "index.yaml" in summary
    for category in ("ambiguous", "unmatched", "no_text"):
        assert category in summary


def test_mixed_verifiable_and_unverifiable_sources_in_one_sentence_are_skipped(
    tmp_path: Path, corpus: tuple[Path, Path]
) -> None:
    refs, db = corpus
    text = (
        "# Bab\n\nAngka 45,7% dilaporkan sebelumnya (Sari, 2020; Zeta, 2019).\n\n"
        "# Daftar Pustaka\n\nSari, D. (2020). Heterogeneous Catalysis Study. J, 1(1), 1-2.\n\n"
        "Zeta, Z. (2019). Judul Zeta. Jurnal Z, 1(1), 1-2.\n"
    )
    a, issues = _analyze(tmp_path, refs, db, text)
    assert issues == []
    assert a.last_metrics["source_grounding_number_skipped_partial_sources"] == 1
    assert any("sebagian sumber" in n for n in a.last_notes)


def test_bm25_fallback_gives_same_findings(tmp_path: Path, corpus: tuple[Path, Path]) -> None:
    refs, db = corpus
    _a, fts = _analyze(tmp_path, refs, db, MANUSCRIPT)
    _b, bm25 = _analyze(tmp_path, refs, tmp_path / "bm25.sqlite", MANUSCRIPT, use_fts=False)
    assert [(i.rule_id, i.location) for i in fts] == [(i.rule_id, i.location) for i in bm25]


# ---- pipeline dan CLI ------------------------------------------------------------------------


def test_run_check_without_refs_dir_is_unchanged_and_touches_no_index(tmp_path: Path) -> None:
    doc = tmp_path / "naskah.md"
    doc.write_text(MANUSCRIPT, encoding="utf-8")
    db = tmp_path / "idx.sqlite"
    _d, report = run_check(doc, "makalah", refs_index_db=db)
    assert not db.exists()
    assert not any("--refs-dir" in n or "source_grounding" in n for n in report.notes)
    assert not any(i.rule_id in {"GROUND-003", "GROUND-004"} for i in report.issues)


def test_run_check_with_refs_dir_syncs_incrementally_and_reports(
    tmp_path: Path, corpus: tuple[Path, Path]
) -> None:
    refs, _db = corpus
    doc = tmp_path / "naskah.md"
    doc.write_text(MANUSCRIPT, encoding="utf-8")
    db = tmp_path / "idx.sqlite"
    progress: list[str] = []
    _d, first = run_check(
        doc,
        "makalah",
        refs_dir=refs,
        refs_index_db=db,
        on_refs_progress=lambda _n, _t, name: progress.append(name),
    )
    assert progress == ["sari-2020.pdf"]
    assert first.metrics["refs_reindexed"] == 1
    assert {"GROUND-003", "GROUND-004"} <= {i.rule_id for i in first.issues}
    notes = "\n".join(first.notes)
    assert "aktif untuk source_grounding" in notes and "SIM-002" in notes
    assert "1 baru" in notes and "tidak bisa diverifikasi" in notes

    progress.clear()
    _d, second = run_check(
        doc,
        "makalah",
        refs_dir=refs,
        refs_index_db=db,
        on_refs_progress=lambda _n, _t, name: progress.append(name),
    )
    assert progress == []  # tidak berubah -> dilewati, tanpa ekstraksi ulang
    assert second.metrics["refs_reindexed"] == 0 and second.metrics["refs_unchanged"] == 1
    assert [i.rule_id for i in second.issues] == [i.rule_id for i in first.issues]

    write_text_pdf(refs / "baru-2022.pdf", [["PDF baru ditambahkan setelah run pertama."]])
    _d, third = run_check(doc, "makalah", refs_dir=refs, refs_index_db=db)
    assert third.metrics["refs_reindexed"] == 1 and third.metrics["refs_unchanged"] == 1


def test_profile_can_disable_source_grounding(tmp_path: Path, corpus: tuple[Path, Path]) -> None:
    refs, _db = corpus
    rules = tmp_path / "rules"
    (rules / "profiles").mkdir(parents=True)
    (rules / "profiles" / "nogrnd.yaml").write_text(
        "name: nogrnd\nchecks:\n  slop_linter: false\n  source_grounding: false\n", encoding="utf-8"
    )
    doc = tmp_path / "naskah.md"
    doc.write_text(MANUSCRIPT, encoding="utf-8")
    _d, report = run_check(
        doc, "nogrnd", rules, refs_dir=refs, refs_index_db=tmp_path / "idx.sqlite"
    )
    assert not any(
        i.rule_id.startswith("GROUND-00") and i.rule_id > "GROUND-002" for i in report.issues
    )
    assert any("dinonaktifkan oleh profil" in n for n in report.notes)


def test_cli_check_with_refs_dir_writes_json_and_help_is_honest(
    tmp_path: Path, corpus: tuple[Path, Path]
) -> None:
    refs, _db = corpus
    doc = tmp_path / "naskah.md"
    doc.write_text(MANUSCRIPT, encoding="utf-8")
    out = tmp_path / "r.json"
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "check",
            str(doc),
            "-p",
            "makalah",
            "--refs-dir",
            str(refs),
            "--index-db",
            str(tmp_path / "idx.sqlite"),
            "--json",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    data = json.loads(out.read_text(encoding="utf-8"))
    assert {"GROUND-003", "GROUND-004"} <= {i["rule_id"] for i in data["issues"]}

    helped = runner.invoke(app, ["check", "--help"]).output
    flat = " ".join(helped.split())
    assert "source_grounding" in flat and "similarity" in flat and "BELUM tersedia" not in flat

    missing = runner.invoke(app, ["check", str(doc), "--refs-dir", str(tmp_path / "tidak_ada")])
    assert missing.exit_code == 1 and "tidak ditemukan" in missing.output


# ---- Checkpoint 1A: NL-01 (urutan fragmen & overlap chunk) -----------------------------------


def test_quote_fragments_require_order_and_separate_occurrences(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    frag_a = "catalytic activity rises sharply"
    frag_b = "thermal stability persists longer"
    write_text_pdf(
        refs / "sari-2020.pdf",
        [[f"In our experiment, {frag_a} during testing and {frag_b} across cycles."]],
    )
    # Q1: urutan benar -> lolos
    ok_text = (
        f'# Bab\n\nSari (2020) mencatat "{frag_a} [...] {frag_b}".\n\n'
        "# Daftar Pustaka\n\nSari, D. (2020). Catalysis. J, 1(1), 1-2.\n"
    )
    a_ok, issues_ok = _analyze(tmp_path, refs, tmp_path / "q1.sqlite", ok_text)
    assert [i for i in issues_ok if i.rule_id == "GROUND-003"] == []
    assert a_ok.last_metrics["source_grounding_quote_verified"] == 1

    # Q2: urutan terbalik -> GROUND-003
    rev_text = (
        f'# Bab\n\nSari (2020) mencatat "{frag_b} [...] {frag_a}".\n\n'
        "# Daftar Pustaka\n\nSari, D. (2020). Catalysis. J, 1(1), 1-2.\n"
    )
    a_rev, issues_rev = _analyze(tmp_path, refs, tmp_path / "q2.sqlite", rev_text)
    assert len([i for i in issues_rev if i.rule_id == "GROUND-003"]) == 1
    assert a_rev.last_metrics["source_grounding_quote_verified"] == 0

    # Q3: fragmen sama dua kali, sumber hanya sekali -> GROUND-003
    dup_text = (
        f'# Bab\n\nSari (2020) mencatat "{frag_a} ... {frag_a}".\n\n'
        "# Daftar Pustaka\n\nSari, D. (2020). Catalysis. J, 1(1), 1-2.\n"
    )
    a_dup, issues_dup = _analyze(tmp_path, refs, tmp_path / "q3.sqlite", dup_text)
    assert len([i for i in issues_dup if i.rule_id == "GROUND-003"]) == 1
    assert a_dup.last_metrics["source_grounding_quote_verified"] == 0


def test_quote_repeated_fragment_passes_when_twice_but_fails_in_overlap(tmp_path: Path) -> None:
    frag = "reaction equilibrium shifts markedly"
    # Q4: sumber benar-benar memuat fragmen dua kali -> lolos
    refs_twice = tmp_path / "refs_twice"
    write_text_pdf(
        refs_twice / "sari-2020.pdf",
        [[f"First finding shows {frag} here. Later finding confirms {frag} again."]],
    )
    quote_twice = (
        f'# Bab\n\nSari (2020) menulis "{frag} ... {frag}".\n\n'
        "# Daftar Pustaka\n\nSari, D. (2020). Equilibrium. J, 1(1), 1-2.\n"
    )
    a4, issues4 = _analyze(tmp_path, refs_twice, tmp_path / "q4.sqlite", quote_twice)
    assert [i for i in issues4 if i.rule_id == "GROUND-003"] == []
    assert a4.last_metrics["source_grounding_quote_verified"] == 1

    # Q5: fragmen hanya muncul SEKALI tepat di zona overlap chunk -> wajib GROUND-003
    refs_ov = tmp_path / "refs_ov"
    unique_words = [f"term{n:03d}" for n in range(220)]
    write_text_pdf(refs_ov / "sari-2020.pdf", [[" ".join(unique_words)]])
    db_ov = tmp_path / "q5.sqlite"
    probe = RefsIndex(db_ov, use_fts=False)
    RefsIndexer(probe).sync(refs_ov)
    chunks = probe.chunks_for_doc(probe.list_docs()[0].doc_id)
    assert len(chunks) >= 2
    first, second = chunks[0], chunks[1]
    assert second.char_start < first.char_end
    overlap = first.text[second.char_start - first.char_start :]
    overlap_words = overlap.split()
    assert len(overlap_words) >= 4
    ov_frag = " ".join(overlap_words[:4])
    assert ov_frag in first.text and ov_frag in second.text
    quote_ov = (
        f'# Bab\n\nSari (2020) menulis "{ov_frag} ... {ov_frag}".\n\n'
        "# Daftar Pustaka\n\nSari, D. (2020). Overlap. J, 1(1), 1-2.\n"
    )
    a5, issues5 = _analyze(tmp_path, refs_ov, db_ov, quote_ov, use_fts=False)
    assert len([i for i in issues5 if i.rule_id == "GROUND-003"]) == 1
    assert a5.last_metrics["source_grounding_quote_verified"] == 0


def test_quote_fragments_do_not_combine_across_different_pdfs(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    frag_a = "catalytic activity rises sharply"
    frag_b = "thermal stability persists longer"
    write_text_pdf(refs / "sari-2020.pdf", [[f"Study one found {frag_a} in reactor tests."]])
    write_text_pdf(refs / "putra-2021.pdf", [[f"Study two found {frag_b} in field tests."]])
    text = (
        f'# Bab\n\nPenulis (2020; 2021) menulis "{frag_a} [...] {frag_b}" (Sari, 2020; Putra, 2021).\n\n'
        "# Daftar Pustaka\n\n"
        "Sari, D. (2020). Study one. J, 1(1), 1-2.\n\n"
        "Putra, C. (2021). Study two. J, 1(1), 1-2.\n"
    )
    _a, issues = _analyze(tmp_path, refs, tmp_path / "cross.sqlite", text)
    assert len([i for i in issues if i.rule_id == "GROUND-003"]) == 1


# ---- Checkpoint 1A: NL-02 (present_lexical & hapus number_verified) --------------------------


def test_number_present_lexical_metric_replaces_number_verified(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    write_text_pdf(
        refs / "sari-2020.pdf",
        [["Penelitian melibatkan 75 peserta dengan efisiensi 12%."]],
    )
    # N1 & N2 + multi-token kalimat dihitung 1 unit present_lexical
    text = (
        "# Bab\n\n"
        "Efisiensi mencapai 75% (Sari, 2020).\n\n"
        "Peserta berjumlah 75 orang dengan efisiensi 12% (Sari, 2020).\n\n"
        "Efisiensi mencapai 87% (Sari, 2020).\n\n"
        "Sumber tanpa PDF mencatat 99% (Zeta, 2019).\n\n"
        "# Daftar Pustaka\n\n"
        "Sari, D. (2020). Efisiensi. J, 1(1), 1-2.\n\n"
        "Zeta, Z. (2019). Tanpa PDF. J, 1(1), 1-2.\n"
    )
    a, issues = _analyze(tmp_path, refs, tmp_path / "n12.sqlite", text)
    num_issues = [i for i in issues if i.rule_id == "GROUND-004"]
    assert len(num_issues) == 1
    assert num_issues[0].severity is Severity.INFO
    assert num_issues[0].evidence["numbers_missing"] == ["87%"]

    m = a.last_metrics
    assert "source_grounding_number_verified" not in m
    assert "source_grounding_quote_verified" in m
    assert m["source_grounding_number_present_lexical"] == 2
    assert m["source_grounding_number_flagged"] == 1
    assert m["source_grounding_number_checked"] == 3
    assert m["source_grounding_number_skipped_unverifiable_source"] == 1
    assert (
        m["source_grounding_number_checked"]
        == m["source_grounding_number_present_lexical"] + m["source_grounding_number_flagged"]
    )

    # Zero-issue case: kunci lama tetap tidak muncul
    clean_text = (
        "# Bab\n\nEfisiensi mencapai 75% (Sari, 2020).\n\n"
        "# Daftar Pustaka\n\nSari, D. (2020). Efisiensi. J, 1(1), 1-2.\n"
    )
    a_zero, issues_zero = _analyze(tmp_path, refs, tmp_path / "nzero.sqlite", clean_text)
    assert issues_zero == []
    assert "source_grounding_number_verified" not in a_zero.last_metrics
    assert a_zero.last_metrics["source_grounding_number_present_lexical"] == 1

    # Dengan batas source_grounding_max_issues: hitungan sebelum pembatasan tampilan tetap konsisten
    capped_text = (
        "# Bab\n\n"
        "Nilai 75% tercatat (Sari, 2020).\n\n"
        "Nilai 81% tidak ada (Sari, 2020).\n\n"
        "Nilai 82% tidak ada (Sari, 2020).\n\n"
        "Nilai 83% tidak ada (Sari, 2020).\n\n"
        "# Daftar Pustaka\n\nSari, D. (2020). Efisiensi. J, 1(1), 1-2.\n"
    )
    index = RefsIndex(tmp_path / "ncap.sqlite")
    RefsIndexer(index).sync(refs)
    p = tmp_path / "capped.md"
    p.write_text(capped_text, encoding="utf-8")
    doc = select_parser(p).parse(p, "id")
    a_cap = SourceGroundingAnalyzer(index, RefsResolver(index, refs))
    capped_issues = a_cap.analyze(doc, ProfileConfig(thresholds={"source_grounding_max_issues": 1}))
    assert len(capped_issues) == 1
    mc = a_cap.last_metrics
    assert "source_grounding_number_verified" not in mc
    assert mc["source_grounding_number_checked"] == (
        mc["source_grounding_number_present_lexical"] + mc["source_grounding_number_flagged"]
    )
    assert mc["source_grounding_number_flagged"] == 3


# ---- Checkpoint 1A: NL-03 (angka bertanda & rentang) -----------------------------------------


def test_signed_numbers_variants_and_ranges() -> None:
    # N3–N6
    assert numeric_variants("-12.5") == numeric_variants("\u221212,5") == frozenset({"-12.5"})
    assert numeric_variants("+12.5") == frozenset({"12.5"})
    assert numeric_variants("+12.5") != numeric_variants("-12.5")
    assert numeric_variants("-1.500") == frozenset({"-1500", "-1.5"})
    assert all_numbers("rentang 10-12") == {"10", "12"}
    assert "-12" not in all_numbers("rentang 10-12")

    # N7–N9
    mixed = "Pada tahun 2020, tanggal 2020-10-12, Tabel 12 menunjukkan \u221212.5 dan 12.5."
    found = claim_numbers(mixed)
    assert [n.raw for n in found] == ["\u221212.5", "12.5"]
    assert found[0].variants == frozenset({"-12.5"})
    assert found[1].variants == frozenset({"12.5"})
    assert all_numbers("rentang 10-12 dan tanggal 2020-10-12") == {"10", "12", "2020"}
    assert not any(v.startswith("-") for v in all_numbers("rentang 10-12 dan tanggal 2020-10-12"))


def test_signed_numbers_fixture_against_fresh_and_legacy_chunks(tmp_path: Path) -> None:
    fixture = Path(__file__).parent / "fixtures" / "grounding-signed.md"
    doc = select_parser(fixture).parse(fixture, "id")

    # (a) PDF segar ASCII berisi -12.5 dan rentang 10-12 (tanpa positif 12.5)
    refs_fresh = tmp_path / "refs_fresh"
    write_text_pdf(
        refs_fresh / "sari-2020.pdf",
        [["Delta temperature was -12.5 in range 10-12 under controlled trials."]],
    )
    idx_fresh = RefsIndex(tmp_path / "fresh.sqlite")
    RefsIndexer(idx_fresh).sync(refs_fresh)
    a_fresh = SourceGroundingAnalyzer(idx_fresh, RefsResolver(idx_fresh, refs_fresh))
    issues_fresh = a_fresh.analyze(doc)
    missing_fresh = [
        item for i in issues_fresh if i.rule_id == "GROUND-004" for item in i.evidence["numbers_missing"]
    ]
    assert "+12.5" in missing_fresh or "12.5" in missing_fresh
    assert "-12.5" not in missing_fresh
    assert "\u221212,5" not in missing_fresh

    # (b) Indeks lama berisi teks chunk dengan U+2212 langsung
    idx_legacy = RefsIndex(tmp_path / "legacy.sqlite")
    chunk_text = "Perubahan suhu tercatat \u221212,5 pada rentang 10-12."
    idx_legacy.replace_document(
        path="sari-2020.pdf",
        sha256="legacy-signed-sha",
        size=100,
        mtime_ns=1,
        page_count=1,
        extractor="pdfplumber",
        extractor_version="r0-legacy",
        status="ok",
        error=None,
        chunks=[
            ChunkRecord(
                ord=0,
                page_start=1,
                page_end=1,
                char_start=0,
                char_end=len(chunk_text),
                text=chunk_text,
                text_norm=normalize_search_text(chunk_text),
                token_count=len(search_tokens(chunk_text)),
            )
        ],
    )
    a_legacy = SourceGroundingAnalyzer(idx_legacy, RefsResolver(idx_legacy))
    issues_legacy = a_legacy.analyze(doc)
    missing_legacy = [
        item
        for i in issues_legacy
        if i.rule_id == "GROUND-004"
        for item in i.evidence["numbers_missing"]
    ]
    assert "-12.5" not in missing_legacy
    assert "\u221212,5" not in missing_legacy
    assert "12.5" in missing_legacy


# ---- Checkpoint 1A: NL-06 (collision kunci & alias di SourceGroundingAnalyzer) ---------------


def test_source_grounding_collision_and_order_independence(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    write_text_pdf(refs / "sari-2020.pdf", [["Nilai tercatat 12.5% pada uji eksperimen laboratorium."]])
    write_text_pdf(refs / "bps-2020.pdf", [["Statistik nasional mencatat pertumbuhan sebesar 30%."]])
    write_text_pdf(refs / "putra-2021.pdf", [["Laporan penelitian valid memuat angka sebesar 40%."]])
    index = RefsIndex(tmp_path / "c.sqlite")
    RefsIndexer(index).sync(refs)

    # C1 & C2: dua entri Sari 2020 (urutan normal & dibalik) -> keduanya ambiguous
    for entries in (
        [
            Citation(raw_text="Sari, A. (2020). Satu.", citation_key="sari2020", is_bibliography_entry=True),
            Citation(raw_text="Sari, B. (2020). Dua.", citation_key="sari2020", is_bibliography_entry=True),
        ],
        [
            Citation(raw_text="Sari, B. (2020). Dua.", citation_key="sari2020", is_bibliography_entry=True),
            Citation(raw_text="Sari, A. (2020). Satu.", citation_key="sari2020", is_bibliography_entry=True),
        ],
    ):
        p = Paragraph(index=0, text="Hasil sebesar 99% dilaporkan (Sari, 2020).", section="Bab")
        doc = Document(
            path=tmp_path / "c12.md",
            paragraphs=[p],
            sections=[Section(title="Bab", level=1, paragraphs=[p])],
            in_text_citations=[
                Citation(
                    raw_text="(Sari, 2020)",
                    citation_key="sari2020",
                    location=SourceLocation(paragraph_index=0, char_offset=30),
                )
            ],
            bibliography_entries=entries,
        )
        a = SourceGroundingAnalyzer(index, RefsResolver(index, refs))
        issues = a.analyze(doc)
        assert issues == []
        assert a.last_metrics["source_grounding_sources_ambiguous"] == 1
        assert a.last_metrics["source_grounding_sources_verifiable"] == 0

    # C3: entri tunggal dengan alias (dan duplikasi kunci pada entri yang sama) -> tetap resolve
    p3 = Paragraph(index=0, text="Hasil sebesar 99% dilaporkan (BPS, 2020).", section="Bab")
    doc3 = Document(
        path=tmp_path / "c3.md",
        paragraphs=[p3],
        sections=[Section(title="Bab", level=1, paragraphs=[p3])],
        in_text_citations=[
            Citation(
                raw_text="(BPS, 2020)",
                citation_key="bps2020",
                location=SourceLocation(paragraph_index=0, char_offset=30),
            )
        ],
        bibliography_entries=[
            Citation(
                raw_text="Badan Pusat Statistik [BPS]. (2020).",
                citation_key="bps2020",
                alias_keys=["bps2020"],
                is_bibliography_entry=True,
            )
        ],
    )
    a3 = SourceGroundingAnalyzer(index, RefsResolver(index, refs))
    issues3 = a3.analyze(doc3)
    assert [i.rule_id for i in issues3] == ["GROUND-004"]
    assert a3.last_metrics["source_grounding_sources_verifiable"] == 1

    # C4: alias bentrok dua entri walau bps-2020.pdf cocok nama file + satu sumber valid lain
    p4 = Paragraph(index=0, text="Hasil 99% menurut (BPS, 2020; Putra, 2021).", section="Bab")
    doc4 = Document(
        path=tmp_path / "c4.md",
        paragraphs=[p4],
        sections=[Section(title="Bab", level=1, paragraphs=[p4])],
        in_text_citations=[
            Citation(
                raw_text="(BPS, 2020)",
                citation_key="bps2020",
                location=SourceLocation(paragraph_index=0, char_offset=20),
            ),
            Citation(
                raw_text="(Putra, 2021)",
                citation_key="putra2021",
                location=SourceLocation(paragraph_index=0, char_offset=32),
            ),
        ],
        bibliography_entries=[
            Citation(
                raw_text="Badan A [BPS]. (2020).",
                citation_key="badana2020",
                alias_keys=["bps2020"],
                is_bibliography_entry=True,
            ),
            Citation(
                raw_text="Badan B [BPS]. (2020).",
                citation_key="badanb2020",
                alias_keys=["bps2020"],
                is_bibliography_entry=True,
            ),
            Citation(
                raw_text="Putra, C. (2021).",
                citation_key="putra2021",
                is_bibliography_entry=True,
            ),
        ],
    )
    a4 = SourceGroundingAnalyzer(index, RefsResolver(index, refs))
    issues4 = a4.analyze(doc4)
    assert issues4 == []
    assert a4.last_metrics["source_grounding_sources_ambiguous"] == 1
    assert a4.last_metrics["source_grounding_sources_verifiable"] == 1
    assert a4.last_metrics["source_grounding_number_skipped_partial_sources"] == 1


def test_source_grounding_cache_isolated_between_documents(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    write_text_pdf(refs / "sari-2020.pdf", [["Nilai tercatat 12.5% pada uji."]])
    index = RefsIndex(tmp_path / "iso.sqlite")
    RefsIndexer(index).sync(refs)
    analyzer = SourceGroundingAnalyzer(index, RefsResolver(index, refs))

    p = Paragraph(index=0, text="Hasil sebesar 99% dilaporkan (Sari, 2020).", section="Bab")
    cite = Citation(
        raw_text="(Sari, 2020)",
        citation_key="sari2020",
        location=SourceLocation(paragraph_index=0, char_offset=30),
    )
    doc_amb = Document(
        path=tmp_path / "amb.md",
        paragraphs=[p],
        sections=[Section(title="Bab", level=1, paragraphs=[p])],
        in_text_citations=[cite],
        bibliography_entries=[
            Citation(raw_text="Sari A (2020).", citation_key="sari2020", is_bibliography_entry=True),
            Citation(raw_text="Sari B (2020).", citation_key="sari2020", is_bibliography_entry=True),
        ],
    )
    doc_ok = Document(
        path=tmp_path / "ok.md",
        paragraphs=[p],
        sections=[Section(title="Bab", level=1, paragraphs=[p])],
        in_text_citations=[cite],
        bibliography_entries=[
            Citation(raw_text="Sari A (2020).", citation_key="sari2020", is_bibliography_entry=True),
        ],
    )
    assert analyzer.analyze(doc_amb) == []
    assert analyzer.last_metrics["source_grounding_sources_ambiguous"] == 1

    issues_ok = analyzer.analyze(doc_ok)
    assert [i.rule_id for i in issues_ok] == ["GROUND-004"]
    assert analyzer.last_metrics["source_grounding_sources_verifiable"] == 1
