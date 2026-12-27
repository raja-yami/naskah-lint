"""Langkah 7: ``similarity`` lokal (``SIM-002``) terhadap indeks ``./refs/`` (PDF sintetis)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from naskah_lint.analyzers.similarity import (
    LocalSimilarityAnalyzer,
    merge_chunk_texts,
    segment_text,
    shingles,
    similarity_score,
)
from naskah_lint.cli import app
from naskah_lint.config import load_profile
from naskah_lint.models.schemas import Issue, Severity
from naskah_lint.pipeline import run_check, select_parser
from naskah_lint.storage.refs_index import RefsIndex, fts5_available
from naskah_lint.storage.refs_indexer import RefsIndexer
from naskah_lint.storage.refs_resolver import RefsResolver
from naskah_lint.textutils import search_tokens
from pdf_factory import write_blank_pdf, write_text_pdf

SOURCE_METHOD = (
    "Proses sintesis katalis dilakukan dengan cara melarutkan garam logam dalam air suling "
    "kemudian mengendapkan campuran tersebut menggunakan larutan basa pada suhu kamar sambil "
    "diaduk secara terus menerus selama dua jam penuh sebelum disaring dan dikeringkan dalam oven."
)
SOURCE_TEST = (
    "Aktivitas katalitik diuji pada reaktor alir tetap dengan umpan campuran gas yang dialirkan "
    "melalui hamparan katalis setebal lima sentimeter sementara suhu reaktor dinaikkan bertahap "
    "dan komposisi produk dianalisis menggunakan kromatografi gas setiap lima belas menit."
)
UNCITED_SOURCE = (
    "Pengaruh tekanan terhadap laju adsorpsi dipelajari menggunakan isoterm Langmuir yang "
    "menunjukkan bahwa kapasitas penjerapan meningkat seiring kenaikan tekanan parsial gas "
    "sampai permukaan padatan jenuh oleh molekul teradsorpsi pada kondisi percobaan."
)
# Dua kata diganti: nyaris identik.
NEAR_COPY = SOURCE_METHOD.replace("garam", "senyawa").replace("kamar", "ruang")
# Isi serupa, kata-kata berbeda (parafrase wajar).
PARAPHRASE = (
    "Katalis dibuat lewat pelarutan senyawa logam ke dalam air, lalu campuran itu diendapkan "
    "memakai larutan basa tanpa pemanasan; setelah itu padatan dipisahkan, dicuci, dan "
    "dikeringkan di oven selama semalam."
)
UNRELATED = (
    "Kebijakan insentif bagi bank sampah komunitas dinilai belum cukup menjangkau rumah tangga "
    "berpenghasilan rendah sehingga partisipasi warga cenderung menurun pada tahun-tahun "
    "berikutnya menurut hasil wawancara dengan pengelola di tiga kelurahan."
)
BIB = "Sari, D. (2020). Judul Studi Katalis. Jurnal Kimia, 3(1), 1-10."


def _manuscript(*paragraphs: str, bibliography: tuple[str, ...] = (BIB,)) -> str:
    body = "\n\n".join(paragraphs)
    return f"# Metode\n\n{body}\n\n# Daftar Pustaka\n\n" + "\n\n".join(bibliography) + "\n"


@pytest.fixture
def refs(tmp_path: Path) -> Path:
    folder = tmp_path / "refs"
    write_text_pdf(folder / "sari-2020.pdf", [["Judul Studi Katalis", SOURCE_METHOD, SOURCE_TEST]])
    write_text_pdf(folder / "lain-2019.pdf", [[UNCITED_SOURCE]])
    write_blank_pdf(folder / "scan-2018.pdf")  # no_text: tidak boleh mengganggu
    return folder


def _analyze(
    tmp_path: Path,
    refs: Path,
    text: str,
    rules_dir: Path,
    *,
    use_fts: bool | None = None,
    profile: str = "skripsi",
) -> tuple[LocalSimilarityAnalyzer, list[Issue]]:
    index = RefsIndex(tmp_path / f"refs-{use_fts}.sqlite", use_fts=use_fts)
    RefsIndexer(index).sync(refs)
    path = tmp_path / "naskah.md"
    path.write_text(text, encoding="utf-8")
    document = select_parser(path).parse(path, "id")
    analyzer = LocalSimilarityAnalyzer(index, RefsResolver(index, refs))
    return analyzer, analyzer.analyze(document, load_profile(profile, rules_dir))


def _by_paragraph(issues: list[Issue]) -> dict[int, Issue]:
    return {
        i.location.paragraph_index: i for i in issues if i.location and i.location.paragraph_index
    }


# ---- penilaian murni -------------------------------------------------------------------------


def test_shingles_and_score_are_stable_and_bounded() -> None:
    tokens = search_tokens(SOURCE_METHOD)
    grams = shingles(tokens, 4)
    assert len(grams) == len(tokens) - 3
    assert shingles(tokens[:3], 4) == set()
    norm = " ".join(tokens)
    full, containment, fuzzy = similarity_score(tokens, norm, grams, 4)
    assert full == pytest.approx(1.0) and containment == 1.0 and fuzzy == pytest.approx(1.0)
    other = search_tokens(UNRELATED)
    low, low_c, low_f = similarity_score(tokens, " ".join(other), shingles(other, 4), 4)
    assert low < 0.1 and low_c == 0.0 and low_f == 0.0  # fuzzy tidak dihitung tanpa overlap


def test_segment_text_groups_sentences_and_keeps_tail_with_previous() -> None:
    sentences = " ".join(
        f"Kalimat nomor {n} berisi cukup banyak kata untuk diuji." for n in range(9)
    )
    segments = segment_text(sentences, min_words=25, target_words=20)
    assert len(segments) >= 3 and all(len(search_tokens(s)) >= 20 for s in segments)
    assert segment_text("Hanya satu kalimat pendek.", 25, 45) == ["Hanya satu kalimat pendek."]


def test_merge_chunk_texts_writes_overlap_once(tmp_path: Path) -> None:
    index = RefsIndex(tmp_path / "i.sqlite")
    pages = [[SOURCE_METHOD, SOURCE_TEST, UNCITED_SOURCE], [UNRELATED, PARAPHRASE, SOURCE_TEST]]
    write_text_pdf(tmp_path / "r" / "a-2020.pdf", pages)
    RefsIndexer(index).sync(tmp_path / "r")
    doc = index.list_docs()[0]
    chunks = index.chunk_window(doc.doc_id, 0, radius=5)
    assert [c.ord for c in chunks] == sorted(c.ord for c in chunks) and len(chunks) >= 2
    merged = merge_chunk_texts(chunks)
    assert merged.count("Proses sintesis katalis") == 1
    assert len(merged) <= sum(len(c.text) for c in chunks)
    assert all(search_tokens(c.text[:40]) and c.text[:40].strip() in merged for c in chunks)
    assert index.chunk_window(doc.doc_id, 0, radius=0)[0].ord == 0


# ---- deteksi ---------------------------------------------------------------------------------


def test_verbatim_and_near_copy_without_citation_are_flagged(
    tmp_path: Path, refs: Path, rules_dir: Path
) -> None:
    text = _manuscript(SOURCE_METHOD, NEAR_COPY, UNCITED_SOURCE)
    analyzer, issues = _analyze(tmp_path, refs, text, rules_dir)
    found = _by_paragraph(issues)
    assert {1, 2, 3} <= set(found)
    for issue in issues:
        assert issue.rule_id == "SIM-002" and issue.severity in {Severity.WARNING, Severity.INFO}
        assert issue.severity is not Severity.ERROR
        assert "plagiarisme" in issue.message and "Kemiripan teks tinggi" in issue.message
    first = found[1]
    assert first.severity is Severity.WARNING
    assert first.evidence["source_file"] == "sari-2020.pdf"
    assert first.evidence["cited"] is False
    assert first.evidence["similarity"] >= 0.99
    assert first.evidence["page_start"] == 1
    assert first.evidence["source_snippet"]
    assert found[2].severity is Severity.WARNING and found[2].evidence["similarity"] >= 0.72
    # sumber yang tidak disitir di mana pun tetap terdeteksi (bukan hanya yang disitir)
    assert found[3].evidence["source_file"] == "lain-2019.pdf"
    assert analyzer.last_metrics["similarity_flagged_warning"] == 3
    assert analyzer.last_metrics["similarity_sources_compared"] == 2


def test_paraphrase_and_unrelated_text_are_not_flagged(
    tmp_path: Path, refs: Path, rules_dir: Path
) -> None:
    text = _manuscript(PARAPHRASE, UNRELATED)
    analyzer, issues = _analyze(tmp_path, refs, text, rules_dir)
    assert issues == []
    assert analyzer.last_metrics["similarity_segments_checked"] == 2


def test_cited_source_is_marked_and_needs_near_verbatim_for_warning(
    tmp_path: Path, refs: Path, rules_dir: Path
) -> None:
    heavy = (
        SOURCE_METHOD.replace("garam", "senyawa")
        .replace("suling", "murni")
        .replace("basa", "alkali")
        .replace("kamar", "ruang")
        .replace("dua jam", "tiga jam")
    )
    text = _manuscript(f"{heavy} (Sari, 2020).", f"{SOURCE_TEST} (Sari, 2020).")
    _a, issues = _analyze(tmp_path, refs, text, rules_dir)
    found = _by_paragraph(issues)
    assert found[1].evidence["cited"] is True and found[1].severity is Severity.INFO
    assert found[1].evidence["cited_keys"] == ["sari2020"]
    assert found[2].evidence["cited"] is True and found[2].severity is Severity.WARNING
    assert "sudah disitir" in found[2].message


def test_cited_direct_quote_is_excluded_but_uncited_quote_is_still_compared(
    tmp_path: Path, refs: Path, rules_dir: Path
) -> None:
    cited = f'Menurut Sari (2020), "{SOURCE_METHOD}".'
    curly = f"Sari (2020) menulis \u201c{SOURCE_TEST}\u201d dalam laporannya."
    uncited = f'Seorang peneliti menulis "{UNCITED_SOURCE}" tanpa menyebut sumbernya.'
    analyzer, issues = _analyze(tmp_path, refs, _manuscript(cited, curly, uncited), rules_dir)
    found = _by_paragraph(issues)
    assert 1 not in found and 2 not in found
    assert found[3].evidence["source_file"] == "lain-2019.pdf"
    assert analyzer.last_metrics["similarity_quotes_excluded"] == 2


def test_bibliography_headings_short_and_numeric_text_are_skipped(
    tmp_path: Path, refs: Path, rules_dir: Path
) -> None:
    numeric = " ".join(f"{n},{n + 3}" for n in range(30, 60))
    short = "Proses sintesis katalis dilakukan dengan cara melarutkan garam logam dalam air."
    text = _manuscript(
        short, numeric, bibliography=(SOURCE_METHOD, SOURCE_TEST, BIB)
    )  # teks sumber di daftar pustaka
    analyzer, issues = _analyze(tmp_path, refs, text, rules_dir)
    assert issues == []
    assert analyzer.last_metrics["similarity_segments_skipped_short"] == 2
    assert analyzer.last_metrics["similarity_segments_checked"] == 0


def test_no_text_and_empty_index_do_not_disturb(tmp_path: Path, rules_dir: Path) -> None:
    only_scan = tmp_path / "scan_only"
    write_blank_pdf(only_scan / "scan-2018.pdf")
    analyzer, issues = _analyze(tmp_path, only_scan, _manuscript(SOURCE_METHOD), rules_dir)
    assert issues == []
    assert any("tidak ada PDF berstatus 'ok'" in n for n in analyzer.last_notes)


def test_issue_limit_and_threshold_overrides(tmp_path: Path, refs: Path, rules_dir: Path) -> None:
    text = _manuscript(SOURCE_METHOD, SOURCE_TEST, UNCITED_SOURCE)
    index = RefsIndex(tmp_path / "i.sqlite")
    RefsIndexer(index).sync(refs)
    path = tmp_path / "n.md"
    path.write_text(text, encoding="utf-8")
    document = select_parser(path).parse(path, "id")
    profile = load_profile("skripsi", rules_dir)
    profile.thresholds["similarity_max_issues"] = 1
    analyzer = LocalSimilarityAnalyzer(index, RefsResolver(index, refs))
    assert len(analyzer.analyze(document, profile)) == 1
    assert any("2 temuan SIM-002 lain tidak ditampilkan" in n for n in analyzer.last_notes)
    profile.thresholds["similarity_max_issues"] = 25
    profile.thresholds["local_similarity_warning"] = 1.01  # tidak ada yang mencapai WARNING
    profile.thresholds["local_similarity_cited_warning"] = 1.01
    levels = {i.severity for i in analyzer.analyze(document, profile)}
    assert levels == {Severity.INFO}


# ---- konsistensi mesin pencari ---------------------------------------------------------------


@pytest.mark.skipif(not fts5_available(), reason="SQLite tanpa FTS5")
def test_fts5_and_bm25_fallback_give_the_same_findings(
    tmp_path: Path, refs: Path, rules_dir: Path
) -> None:
    text = _manuscript(
        SOURCE_METHOD,
        NEAR_COPY,
        PARAPHRASE,
        f"{SOURCE_TEST} (Sari, 2020).",
        UNCITED_SOURCE,
        UNRELATED,
    )
    fts_analyzer, fts = _analyze(tmp_path, refs, text, rules_dir, use_fts=True)
    bm_analyzer, bm25 = _analyze(tmp_path, refs, text, rules_dir, use_fts=False)
    assert fts_analyzer.index.engine == "fts5" and bm_analyzer.index.engine == "bm25"

    def summary(issues: list[Issue]) -> list[tuple[int | None, str, float, str]]:
        return sorted(
            (
                i.location.paragraph_index if i.location else None,
                i.evidence["source_file"],
                i.evidence["similarity"],
                i.severity.value,
            )
            for i in issues
        )

    assert summary(fts) == summary(bm25) and len(fts) >= 4


# ---- pipeline dan CLI ------------------------------------------------------------------------


def test_run_check_with_refs_dir_runs_both_checks_after_one_sync(
    tmp_path: Path, refs: Path
) -> None:
    doc = tmp_path / "naskah.md"
    doc.write_text(_manuscript(SOURCE_METHOD, PARAPHRASE), encoding="utf-8")
    db = tmp_path / "idx.sqlite"
    progress: list[str] = []
    _d, report = run_check(
        doc,
        "skripsi",
        refs_dir=refs,
        refs_index_db=db,
        on_refs_progress=lambda _n, _t, name: progress.append(name),
    )
    assert sorted(progress) == ["lain-2019.pdf", "sari-2020.pdf", "scan-2018.pdf"]  # sekali saja
    assert [i.rule_id for i in report.issues if i.rule_id == "SIM-002"] == ["SIM-002"]
    [note] = [n for n in report.notes if n.startswith("--refs-dir")]
    assert "source_grounding" in note and "similarity" in note and "SIM-002" in note
    assert "belum tersedia" not in note
    assert report.metrics["similarity_flagged"] == 1
    assert report.metrics["similarity_engine"] in {"fts5", "bm25"}
    assert not any("claim_auditor" in n for n in report.notes)  # profil mematikannya


def test_profile_can_disable_similarity_independently(tmp_path: Path, refs: Path) -> None:
    rules = tmp_path / "rules"
    (rules / "profiles").mkdir(parents=True)
    (rules / "profiles" / "nosim.yaml").write_text(
        "name: nosim\nchecks:\n  slop_linter: false\n  similarity: false\n", encoding="utf-8"
    )
    doc = tmp_path / "naskah.md"
    doc.write_text(_manuscript(SOURCE_METHOD), encoding="utf-8")
    _d, report = run_check(
        doc, "nosim", rules, refs_dir=refs, refs_index_db=tmp_path / "idx.sqlite"
    )
    assert not any(i.rule_id == "SIM-002" for i in report.issues)
    assert any("similarity dinonaktifkan oleh profil" in n for n in report.notes)
    assert not any(k.startswith("similarity_") for k in report.metrics)


def test_without_refs_dir_nothing_changes_and_sim_001_still_works(tmp_path: Path) -> None:
    corpus = Path(__file__).parent / "fixtures" / "corpus" / "kontrol_duplikasi.md"
    db = tmp_path / "idx.sqlite"
    _d, report = run_check(corpus, "skripsi", None, "id", refs_index_db=db)
    assert not db.exists()
    assert not any(i.rule_id == "SIM-002" for i in report.issues)
    assert not any(k.startswith("similarity_") for k in report.metrics)
    assert not any("--refs-dir" in n for n in report.notes)
    assert report.metrics["duplicate_pairs"] == 1
    assert sum(1 for i in report.issues if i.rule_id == "SIM-001") == 1


def test_cli_check_json_and_help_state_that_both_checks_are_active(
    tmp_path: Path, refs: Path
) -> None:
    doc = tmp_path / "naskah.md"
    doc.write_text(_manuscript(SOURCE_METHOD), encoding="utf-8")
    out = tmp_path / "r.json"
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "check",
            str(doc),
            "-p",
            "skripsi",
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
    sims = [i for i in data["issues"] if i["rule_id"] == "SIM-002"]
    assert len(sims) == 1 and sims[0]["category"] == "similarity"
    assert {
        "source_file",
        "page_start",
        "page_end",
        "similarity",
        "cited",
        "source_snippet",
    } <= set(sims[0]["evidence"])
    flat = " ".join(runner.invoke(app, ["check", "--help"], env={"COLUMNS": "200"}).output.split())
    assert "Aktif untuk source_grounding dan" in flat and "BELUM tersedia" not in flat
