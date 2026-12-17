"""Language detector tests: Indonesian/English function-word heuristic and parser wiring."""

from __future__ import annotations

from pathlib import Path

from naskah_lint.langdetect import detect_language
from naskah_lint.parsers.markdown_parser import MarkdownParser
from naskah_lint.pipeline import run_check

ID_TEXT = (
    "Penelitian ini bertujuan untuk mengetahui pengaruh suhu terhadap laju reaksi yang terjadi "
    "pada larutan tersebut. Data diperoleh dari hasil pengamatan di laboratorium dan dianalisis "
    "dengan metode yang sesuai. Hasilnya menunjukkan bahwa kenaikan suhu dapat mempercepat "
    "reaksi serta menurunkan waktu yang diperlukan. Selain itu, peneliti juga mencatat bahwa "
    "sebagian sampel tidak menunjukkan perubahan karena konsentrasinya terlalu rendah. Oleh karena itu, pengujian ulang akan dilakukan pada tahap berikutnya."
)
EN_TEXT = (
    "This study aims to investigate the effect of temperature on the reaction rate of the "
    "solution that was prepared in the laboratory. The data were collected from the "
    "experiments and analysed with a method that is suitable for this purpose. The results "
    "show that an increase in temperature can accelerate the reaction and reduce the time "
    "required for it to complete."
)


def test_detects_indonesian_and_english() -> None:
    assert detect_language(ID_TEXT) == "id"
    assert detect_language(EN_TEXT) == "en"


def test_short_or_empty_text_stays_auto() -> None:
    assert detect_language("") == "auto"
    assert detect_language("Judul Laporan Praktikum Kimia") == "auto"
    assert detect_language("Penelitian ini dan yang itu.") == "auto"


def test_balanced_bilingual_text_stays_auto() -> None:
    assert detect_language(ID_TEXT + " " + EN_TEXT) == "auto"


def test_parser_fills_language_only_when_auto(tmp_path: Path) -> None:
    source = f"# Pendahuluan\n\n{ID_TEXT}\n"
    parser = MarkdownParser()
    assert parser.parse_text(source, tmp_path / "a.md", "auto").language == "id"
    assert parser.parse_text(f"# Intro\n\n{EN_TEXT}\n", tmp_path / "b.md", "auto").language == "en"
    assert parser.parse_text(source, tmp_path / "c.md", "en").language == "en"  # tidak ditimpa
    assert (
        parser.parse_text("# Intro\n\nSingkat saja.\n", tmp_path / "d.md", "auto").language
        == "auto"
    )


def test_english_references_do_not_flip_an_indonesian_body(tmp_path: Path) -> None:
    refs = " ".join(
        "Smith, J. (2020). The effect of the temperature on the rate of the reaction. Journal."
        for _ in range(8)
    )
    source = f"# Pendahuluan\n\n{ID_TEXT}\n\n## Daftar Pustaka\n\n{refs}\n"
    assert MarkdownParser().parse_text(source, tmp_path / "e.md", "auto").language == "id"


def test_id_rules_do_not_run_on_english_document_in_auto_mode(
    rules_dir: Path, tmp_path: Path
) -> None:
    body = EN_TEXT + " Well \u2014 and so \u2014 on \u2014 and \u2014 on \u2014 again."
    path = tmp_path / "paper.md"
    path.write_text(f"# Results\n\n{body}\n", encoding="utf-8")
    cache = tmp_path / "c.sqlite3"

    _doc, auto = run_check(path, "skripsi", rules_dir, "auto", cache_db=cache)
    assert not [i for i in auto.issues if i.rule_id.startswith("ID-")]
    assert any("terdeteksi otomatis: en" in n for n in auto.notes)

    # --lang eksplisit tetap dihormati: pengguna bisa memaksa aturan Indonesia.
    _doc, forced = run_check(path, "skripsi", rules_dir, "id", cache_db=cache)
    assert any(i.rule_id == "ID-FMT-001" for i in forced.issues)
