"""Shared pytest fixtures: sample Markdown, a generated .docx, and the rules directory."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document as new_docx
from docx.oxml import parse_xml

FIXTURES = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parents[1]
_OMML = (
    '<m:oMathPara xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
    "<m:oMath><m:r><m:t>E=mc^2</m:t></m:r></m:oMath></m:oMathPara>"
)


@pytest.fixture
def rules_dir() -> Path:
    return REPO_ROOT / "src" / "naskah_lint" / "rules"


@pytest.fixture
def sample_md() -> Path:
    return FIXTURES / "sample_slop.md"


@pytest.fixture(autouse=True)
def _no_forced_terminal_colors(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep Typer's --help output free of ANSI escape codes.

    GitHub Actions (GITHUB_ACTIONS, FORCE_COLOR, PY_COLORS) makes typer.rich_utils force a color
    terminal at import time, which splits option names such as --title-search with ANSI codes and
    breaks plain-substring assertions on --help output.
    """
    import typer.rich_utils as rich_utils

    monkeypatch.setattr(rich_utils, "FORCE_TERMINAL", False, raising=False)


def build_sample_docx(path: Path) -> Path:
    """Create a small .docx with slop phrases, an orphan citation, and an OMML equation."""
    doc = new_docx()
    doc.core_properties.title = "Draf Uji Docx"
    doc.add_heading("Pendahuluan", level=1)
    doc.add_paragraph(
        "Di era digital yang berkembang pesat, kajian ini penting (Sari, 2020). "
        "Selain itu, ada rujukan lain (Hidayat, 2021)."
    )
    doc.add_paragraph("Penting untuk dicatat bahwa kutipan blok tidak diperiksa.", style="Quote")
    equation = doc.add_paragraph("Persamaan dasar:")
    equation._p.append(parse_xml(_OMML))
    doc.add_heading("Daftar Pustaka", level=1)
    doc.add_paragraph("Sari, D. (2020). Uji laju reaksi. Jurnal Kimia, 5(2), 10-20.")
    doc.add_paragraph("Wijaya, B. (2018). Dasar kinetika kimia. Penerbit Contoh.")
    doc.save(str(path))
    return path


@pytest.fixture
def sample_docx(tmp_path: Path) -> Path:
    return build_sample_docx(tmp_path / "sample.docx")
