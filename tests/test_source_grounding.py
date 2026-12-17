"""Initial unit tests for SourceGroundingAnalyzer and LocalSimilarityAnalyzer stubs."""

from __future__ import annotations

import unittest
from pathlib import Path

from naskah_lint.analyzers.similarity import LocalSimilarityAnalyzer
from naskah_lint.analyzers.source_grounding import SourceGroundingAnalyzer
from naskah_lint.models.schemas import Document, DocumentFormat


class TestSourceGroundingScaffold(unittest.TestCase):
    """Verify local ./refs/ analyzer interfaces."""

    def test_source_grounding_and_similarity_stubs(self) -> None:
        doc = Document(path=Path("skripsi.docx"), format=DocumentFormat.DOCX)
        grounding = SourceGroundingAnalyzer(Path("tests/fixtures/refs"))
        similarity = LocalSimilarityAnalyzer(Path("tests/fixtures/refs"))

        with self.assertRaises(NotImplementedError):
            grounding.analyze(doc)
        with self.assertRaises(NotImplementedError):
            similarity.analyze(doc)


if __name__ == "__main__":
    unittest.main()
