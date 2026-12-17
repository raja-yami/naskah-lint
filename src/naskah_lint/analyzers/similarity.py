"""100% local similarity & patchwriting pre-check against ./refs/ PDFs."""

from __future__ import annotations

from pathlib import Path

from naskah_lint.models.schemas import Document, Issue


class LocalSimilarityAnalyzer:
    """Checks n-gram, TF-IDF, BM25, and fuzzy overlap against local reference PDFs."""

    def __init__(self, refs_dir: Path = Path("refs")) -> None:
        self.refs_dir = refs_dir

    def analyze(self, document: Document, threshold: float = 0.78) -> list[Issue]:
        """Detect potential patchwriting or verbatim copying relative to ./refs/ PDFs.

        Status: Stub (roadmap v0.3). Duplikasi internal antar paragraf naskah (SIM-001)
        sudah aktif di `internal_similarity.py`.
        """
        raise NotImplementedError(
            "LocalSimilarityAnalyzer.analyze belum diimplementasikan (roadmap v0.3)."
        )
