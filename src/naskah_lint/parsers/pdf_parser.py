"""PDF parser for manuscripts and local ./refs/ PDFs using pypdf and pdfplumber."""

from __future__ import annotations

from pathlib import Path

from naskah_lint.models.schemas import Document, DocumentFormat
from naskah_lint.parsers.base import BaseParser


class PdfParser(BaseParser):
    """Extracts page-aware text from PDF manuscripts and reference documents."""

    supported_format = DocumentFormat.PDF

    def can_parse(self, path: Path) -> bool:
        """Return True for .pdf files."""
        return path.suffix.lower() == ".pdf"

    def parse(self, path: Path, language: str = "id") -> Document:
        """Extract page-indexed text from a PDF using pypdf/pdfplumber (no AGPL fitz).

        Status: Stub awal (v0.1-alpha).
        """
        raise NotImplementedError("PdfParser.parse belum diimplementasikan (roadmap v0.1/v0.2).")
