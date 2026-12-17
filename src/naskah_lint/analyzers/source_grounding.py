"""Local PDF source grounding for quotes, numbers, and equations against ./refs/."""

from __future__ import annotations

from pathlib import Path

from naskah_lint.models.schemas import Document, Issue


class SourceGroundingAnalyzer:
    """Verifies direct quotes, numerical figures, and formulas against local ./refs/ PDFs."""

    def __init__(self, refs_dir: Path = Path("refs")) -> None:
        self.refs_dir = refs_dir

    def analyze(self, document: Document) -> list[Issue]:
        """Match cited claims, quotes, numbers, and equations against indexed local PDFs.

        Status: Stub awal (roadmap v0.2).
        """
        raise NotImplementedError(
            "SourceGroundingAnalyzer.analyze belum diimplementasikan (roadmap v0.2)."
        )
