"""Optional semantic claim & summary auditor using local LLM (Ollama) or BYOK."""

from __future__ import annotations

from pathlib import Path

from naskah_lint.models.schemas import Document, Issue


class ClaimAuditor:
    """Audits whether cited summaries faithfully reflect source PDF passages."""

    def __init__(
        self,
        refs_dir: Path = Path("refs"),
        model: str = "llama3.1:8b",
    ) -> None:
        self.refs_dir = refs_dir
        self.model = model

    def analyze(self, document: Document) -> list[Issue]:
        """Compare paraphrased claims in the draft against retrieved ./refs/ passages.

        Status: Stub awal (v0.3). Membutuhkan fitur opsional [semantic].
        """
        raise NotImplementedError("ClaimAuditor.analyze belum diimplementasikan (roadmap v0.3).")
