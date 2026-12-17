"""LaTeX (.tex) and BibTeX-aware manuscript parser."""

from __future__ import annotations

from pathlib import Path

from naskah_lint.models.schemas import Document, DocumentFormat
from naskah_lint.parsers.base import BaseParser


class LatexParser(BaseParser):
    """Parses LaTeX (.tex) manuscripts while preserving equation and citation markers."""

    supported_format = DocumentFormat.LATEX

    def can_parse(self, path: Path) -> bool:
        """Return True for .tex files."""
        return path.suffix.lower() == ".tex"

    def parse(self, path: Path, language: str = "id") -> Document:
        """Strip non-prose LaTeX commands and extract sections, text, and cite keys.

        Status: Stub awal (v0.1-alpha).
        """
        raise NotImplementedError("LatexParser.parse belum diimplementasikan (roadmap v0.1).")
