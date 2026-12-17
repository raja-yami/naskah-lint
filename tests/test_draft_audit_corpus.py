"""Hand-labelled mini corpus: expected v0.2a findings per manuscript (false-positive guard)."""

from __future__ import annotations

from pathlib import Path

import pytest

from naskah_lint.models.schemas import Issue, Severity
from naskah_lint.pipeline import run_check

CORPUS = Path(__file__).parent / "fixtures" / "corpus"


def audit(name: str, profile: str, rules_dir: Path, tmp_path: Path) -> list[Issue]:
    _doc, report = run_check(
        CORPUS / name, profile, rules_dir, "id", cache_db=tmp_path / "cache.sqlite3"
    )
    return [i for i in report.issues if i.rule_id in {"GROUND-001", "SIM-001", "CITE-002"}]


def test_makalah_sosial_flags_only_the_uncited_study_in_pembahasan(
    rules_dir: Path, tmp_path: Path
) -> None:
    found = audit("makalah_sosial.md", "makalah", rules_dir, tmp_path)
    # Abstrak dan Kesimpulan dikecualikan, data wawancara sendiri tidak ditandai,
    # paragraf bersitasi tercakup. Satu-satunya temuan: studi eksternal tanpa sitasi di Pembahasan.
    assert [(i.rule_id, i.severity) for i in found] == [("GROUND-001", Severity.INFO)]
    assert found[0].location is not None and found[0].location.section == "Pembahasan"
    assert found[0].evidence["has_numeric_signal"] is False


def test_makalah_hukum_with_footnotes_is_not_spammed(rules_dir: Path, tmp_path: Path) -> None:
    found = audit("makalah_hukum_footnote.md", "makalah", rules_dir, tmp_path)
    ground = [i for i in found if i.rule_id == "GROUND-001"]
    # v0.2b: isi [^n] dibaca. [^1] Hadikusuma, [^2] Sumardjono, [^4] Ibid. (= Sumardjono)
    # menahan paragrafnya; putusan MK dibatalkan oleh rujukan hukum. [^3] hanya catatan
    # penjelasan ("Data diolah ..."), jadi klaim "35 persen" di paragrafnya kini ditandai.
    assert len(ground) == 1
    assert "35 persen" in (ground[0].excerpt or "")
    # Kedua entri dikutip lewat catatan kaki, jadi tidak ada CITE-002.
    assert [i for i in found if i.rule_id == "CITE-002"] == []


def test_laporan_praktikum_has_no_false_positives(rules_dir: Path, tmp_path: Path) -> None:
    found = audit("laporan_praktikum_teknik.md", "laporan_praktikum", rules_dir, tmp_path)
    # Prosedur identik antar percobaan, data pengamatan, dan hipotesis paralel (Ho/Ha) sah.
    assert [i for i in found if i.rule_id in {"GROUND-001", "SIM-001"}] == []


def test_laporan_praktikum_procedure_would_be_flagged_under_skripsi(
    rules_dir: Path, tmp_path: Path
) -> None:
    found = audit("laporan_praktikum_teknik.md", "skripsi", rules_dir, tmp_path)
    sim = [i for i in found if i.rule_id == "SIM-001"]
    # Bukti bahwa pengecualian profil yang menahan temuan, bukan algoritmanya yang buta.
    assert len(sim) == 1 and sim[0].severity == Severity.WARNING


def test_control_manuscript_with_real_duplication(rules_dir: Path, tmp_path: Path) -> None:
    found = audit("kontrol_duplikasi.md", "skripsi", rules_dir, tmp_path)
    by_id = {i.rule_id: i for i in found}
    assert sorted(by_id) == ["GROUND-001", "SIM-001"]
    assert by_id["SIM-001"].severity == Severity.WARNING
    assert by_id["SIM-001"].evidence["matched_sentences"] == 3
    # Pembahasan hanya membebaskan pemicu angka (keputusan 4): "45 persen" diabaikan,
    # sinyal studi eksternal tetap ada sehingga severity INFO, bukan WARNING.
    assert by_id["GROUND-001"].severity == Severity.INFO
    assert by_id["GROUND-001"].evidence["has_study_signal"] is True
    assert by_id["GROUND-001"].evidence["has_numeric_signal"] is False


@pytest.mark.parametrize("profile", ["skripsi", "makalah", "laporan_praktikum"])
def test_corpus_never_raises_and_reports_metrics(
    profile: str, rules_dir: Path, tmp_path: Path
) -> None:
    for path in sorted(CORPUS.glob("*.md")):
        _doc, report = run_check(
            path, profile, rules_dir, "auto", cache_db=tmp_path / "cache.sqlite3"
        )
        assert "grounding_flagged" in report.metrics and "duplicate_pairs" in report.metrics
