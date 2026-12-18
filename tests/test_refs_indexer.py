"""Langkah 5: ingest ``./refs/`` inkremental (size/mtime_ns/sha256/extractor_version), PDF no_text."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from naskah_lint.parsers.pdf_parser import PdfPageText, PdfTextExtraction, extract_pdf_pages
from naskah_lint.storage import refs_indexer
from naskah_lint.storage.refs_index import RefsIndex
from naskah_lint.storage.refs_indexer import RefsIndexer, scan_refs_dir, sha256_file
from pdf_factory import write_blank_pdf, write_text_pdf

PAGE1 = [
    "Uji laju reaksi pada suhu tinggi. Persamaan Arrhenius menghubungkan suhu dan konstanta laju.",
    "Katalis heterogen menurunkan energi aktivasi reaksi tanpa ikut habis bereaksi di dalamnya.",
]
PAGE2 = ["Hasil percobaan menunjukkan kenaikan laju sebesar 45,5 persen pada 350 K."]


class CountingExtractor:
    """Pembungkus ekstraktor asli yang mencatat berkas apa saja yang diekstrak."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, path: Path) -> PdfTextExtraction:
        self.calls.append(path.name)
        return extract_pdf_pages(path)


def _setup(tmp_path: Path) -> tuple[Path, RefsIndex, CountingExtractor, RefsIndexer]:
    refs = tmp_path / "refs"
    refs.mkdir()
    index = RefsIndex(tmp_path / ".naskah-lint" / "refs.sqlite")
    counter = CountingExtractor()
    return refs, index, counter, RefsIndexer(index, counter)


def test_first_sync_indexes_pdfs_recursively_with_pages_and_search(tmp_path: Path) -> None:
    refs, index, counter, indexer = _setup(tmp_path)
    write_text_pdf(refs / "sari-2020.pdf", [PAGE1, PAGE2])
    write_text_pdf(refs / "sub" / "wijaya-2018.pdf", [["Pendidikan karakter di sekolah dasar."]])
    (refs / "catatan.txt").write_text("bukan pdf", encoding="utf-8")

    result = indexer.sync(refs)
    assert (result.scanned, result.added, result.updated, result.unchanged) == (2, 2, 0, 0)
    assert result.chunks_written >= 2 and not result.errors and not result.no_text
    docs = {d.path: d for d in index.list_docs()}
    assert set(docs) == {"sari-2020.pdf", "sub/wijaya-2018.pdf"}
    assert docs["sari-2020.pdf"].page_count == 2 and docs["sari-2020.pdf"].status == "ok"
    assert len(docs["sari-2020.pdf"].sha256) == 64
    assert docs["sari-2020.pdf"].extractor == "pdfplumber"

    hit = index.search("konstanta laju Arrhenius")[0]
    assert hit.path == "sari-2020.pdf" and hit.page_start == 1
    page2_hit = index.search("45,5 persen")[0]
    assert page2_hit.path == "sari-2020.pdf" and page2_hit.page_end == 2
    assert "45,5 persen" in page2_hit.text


def test_second_sync_skips_unchanged_files_without_extracting_or_hashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refs, _index, counter, indexer = _setup(tmp_path)
    write_text_pdf(refs / "a.pdf", [PAGE1])
    indexer.sync(refs)
    assert counter.calls == ["a.pdf"]

    def boom(_path: Path) -> str:
        raise AssertionError("tidak boleh menghitung sha256 untuk berkas yang tidak berubah")

    monkeypatch.setattr(refs_indexer, "sha256_file", boom)
    second = indexer.sync(refs)
    assert (second.added, second.updated, second.unchanged) == (0, 0, 1)
    assert counter.calls == ["a.pdf"]


def test_touched_mtime_with_same_content_updates_stat_but_does_not_reindex(
    tmp_path: Path,
) -> None:
    refs, index, counter, indexer = _setup(tmp_path)
    pdf = write_text_pdf(refs / "a.pdf", [PAGE1])
    indexer.sync(refs)
    stat = pdf.stat()
    new_ns = stat.st_mtime_ns + 5_000_000_000
    os.utime(pdf, ns=(new_ns, new_ns))
    second = indexer.sync(refs)
    assert second.unchanged == 1 and second.updated == 0 and counter.calls == ["a.pdf"]
    doc = index.get_doc_by_path("a.pdf")
    assert doc is not None and doc.mtime_ns == new_ns
    assert indexer.diff(refs).up_to_date


def test_changed_content_is_reindexed_and_old_chunks_disappear(tmp_path: Path) -> None:
    refs, index, counter, indexer = _setup(tmp_path)
    pdf = write_text_pdf(refs / "a.pdf", [PAGE1])
    indexer.sync(refs)
    assert index.search("arrhenius")
    write_text_pdf(pdf, [["Fotosintesis terjadi pada kloroplas daun tumbuhan hijau."]])
    assert indexer.diff(refs).changed == ["a.pdf"]
    result = indexer.sync(refs)
    assert (result.updated, result.added, result.removed) == (1, 0, 0)
    assert counter.calls == ["a.pdf", "a.pdf"]
    assert index.search("arrhenius") == []
    assert index.search("fotosintesis")[0].path == "a.pdf"
    assert len(index.list_docs()) == 1


def test_extractor_version_change_forces_reindex_of_everything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refs, index, counter, indexer = _setup(tmp_path)
    write_text_pdf(refs / "a.pdf", [PAGE1])
    write_text_pdf(refs / "b.pdf", [PAGE2])
    indexer.sync(refs)
    before = refs_indexer.extractor_version()
    assert before.startswith("r1+chunk800/100+pdfplumber")
    monkeypatch.setattr(refs_indexer, "EXTRACTOR_REVISION", "2")
    assert refs_indexer.extractor_version() != before
    assert sorted(indexer.diff(refs).changed) == ["a.pdf", "b.pdf"]
    result = indexer.sync(refs)
    assert result.updated == 2 and result.unchanged == 0
    assert {d.extractor_version for d in index.list_docs()} == {refs_indexer.extractor_version()}
    assert len(counter.calls) == 4


def test_force_reindexes_even_when_nothing_changed(tmp_path: Path) -> None:
    refs, _index, counter, indexer = _setup(tmp_path)
    write_text_pdf(refs / "a.pdf", [PAGE1])
    indexer.sync(refs)
    result = indexer.sync(refs, force=True)
    assert result.updated == 1 and counter.calls == ["a.pdf", "a.pdf"]


def test_deleted_files_are_removed_from_the_index_with_their_chunks(tmp_path: Path) -> None:
    refs, index, _counter, indexer = _setup(tmp_path)
    keep = write_text_pdf(refs / "keep.pdf", [PAGE2])
    gone = write_text_pdf(refs / "gone.pdf", [PAGE1])
    indexer.sync(refs)
    assert index.search("arrhenius")
    gone.unlink()
    assert indexer.diff(refs).removed == ["gone.pdf"]
    result = indexer.sync(refs)
    assert result.removed == 1 and result.unchanged == 1
    assert [d.path for d in index.list_docs()] == ["keep.pdf"]
    assert index.search("arrhenius") == []
    assert index.stats().chunks_total == len(index.chunks_for_doc(index.list_docs()[0].doc_id))
    assert keep.exists()


def test_renamed_file_keeps_its_chunks_without_re_extraction(tmp_path: Path) -> None:
    refs, index, counter, indexer = _setup(tmp_path)
    old = write_text_pdf(refs / "lama.pdf", [PAGE1])
    indexer.sync(refs)
    doc_before = index.get_doc_by_path("lama.pdf")
    old.rename(refs / "baru.pdf")
    result = indexer.sync(refs)
    assert (result.renamed, result.added, result.removed) == (1, 0, 0)
    assert counter.calls == ["lama.pdf"]
    doc_after = index.get_doc_by_path("baru.pdf")
    assert doc_before is not None and doc_after is not None
    assert doc_after.doc_id == doc_before.doc_id and index.get_doc_by_path("lama.pdf") is None
    assert index.search("arrhenius")[0].path == "baru.pdf"


def test_scanned_pdf_is_recorded_as_no_text_and_reported_as_info(tmp_path: Path) -> None:
    refs, index, _counter, indexer = _setup(tmp_path)
    write_blank_pdf(refs / "pindai.pdf", page_count=3)
    write_text_pdf(refs / "teks.pdf", [PAGE1])
    result = indexer.sync(refs)
    docs = {d.path: d for d in index.list_docs()}
    assert docs["pindai.pdf"].status == "no_text" and docs["pindai.pdf"].page_count == 3
    assert docs["pindai.pdf"].chunk_count == 0 and docs["teks.pdf"].status == "ok"
    assert result.no_text == ["pindai.pdf"] and not result.errors
    [message] = result.info_messages()
    assert message.startswith("INFO:") and "OCR belum didukung" in message
    assert "pindai.pdf" in message
    assert index.stats().docs_by_status == {"ok": 1, "no_text": 1}
    # status tersimpan: tidak diekstrak lagi pada run berikutnya
    assert indexer.sync(refs).unchanged == 2


def test_broken_pdf_is_recorded_as_error_and_does_not_stop_the_rest(tmp_path: Path) -> None:
    refs, index, _counter, indexer = _setup(tmp_path)
    (refs / "rusak.pdf").write_bytes(b"ini bukan pdf sama sekali")
    write_text_pdf(refs / "bagus.pdf", [PAGE1])
    result = indexer.sync(refs)
    docs = {d.path: d for d in index.list_docs()}
    assert docs["rusak.pdf"].status == "error" and docs["rusak.pdf"].error
    assert docs["bagus.pdf"].status == "ok"
    assert [p for p, _m in result.errors] == ["rusak.pdf"]
    assert any("gagal diekstrak" in m for m in result.info_messages())


def test_identical_content_under_two_names_is_indexed_once(tmp_path: Path) -> None:
    refs, index, _counter, indexer = _setup(tmp_path)
    write_text_pdf(refs / "a.pdf", [PAGE1])
    write_text_pdf(refs / "salinan_a.pdf", [PAGE1])
    result = indexer.sync(refs)
    assert result.added == 1 and result.duplicates == [("salinan_a.pdf", "a.pdf")]
    assert [d.path for d in index.list_docs()] == ["a.pdf"]
    assert any("tidak diindeks ganda" in m for m in result.info_messages())


def test_swapped_file_contents_are_both_reindexed_correctly(tmp_path: Path) -> None:
    refs, index, _counter, indexer = _setup(tmp_path)
    a = write_text_pdf(refs / "a.pdf", [PAGE1])
    b = write_text_pdf(refs / "b.pdf", [PAGE2])
    indexer.sync(refs)
    data_a, data_b = a.read_bytes(), b.read_bytes()
    a.write_bytes(data_b)
    b.write_bytes(data_a)
    result = indexer.sync(refs)
    assert not result.duplicates and result.updated == 2
    assert index.search("arrhenius")[0].path == "b.pdf"
    assert index.search("45,5")[0].path == "a.pdf"


def test_missing_refs_dir_raises_and_scan_is_case_insensitive_on_extension(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="Folder referensi"):
        scan_refs_dir(tmp_path / "tidak_ada")
    refs = tmp_path / "refs"
    write_text_pdf(refs / "Besar.PDF", [PAGE1])
    assert list(scan_refs_dir(refs)) == ["Besar.PDF"]


def test_sha256_file_streams_content(tmp_path: Path) -> None:
    path = tmp_path / "x.bin"
    path.write_bytes(b"abc")
    assert sha256_file(path) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_progress_callback_reports_each_pending_file(tmp_path: Path) -> None:
    refs, _index, _counter, indexer = _setup(tmp_path)
    write_text_pdf(refs / "a.pdf", [PAGE1])
    write_text_pdf(refs / "b.pdf", [PAGE2])
    seen: list[tuple[int, int, str]] = []
    indexer.sync(refs, on_progress=lambda n, total, name: seen.append((n, total, name)))
    assert seen == [(1, 2, "a.pdf"), (2, 2, "b.pdf")]


def test_fake_extractor_pages_flow_into_chunks_without_a_real_pdf(tmp_path: Path) -> None:
    refs = tmp_path / "refs"
    refs.mkdir()
    (refs / "x.pdf").write_bytes(b"%PDF-bukan-beneran")

    def fake(_path: Path) -> PdfTextExtraction:
        pages = (PdfPageText(1, ("Alfa beta gamma.",)), PdfPageText(7, ("Delta epsilon.",)))
        return PdfTextExtraction(page_count=7, pages=pages, has_text=True)

    index = RefsIndex(tmp_path / "refs.sqlite", use_fts=False)
    RefsIndexer(index, fake).sync(refs)
    [doc] = index.list_docs()
    assert doc.page_count == 7 and doc.status == "ok"
    [hit] = index.search("epsilon")
    assert (hit.page_start, hit.page_end) == (1, 7)  # satu potongan pendek mencakup kedua halaman
