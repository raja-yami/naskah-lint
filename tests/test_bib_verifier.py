"""Initial unit tests for BibVerifier and JsonReporter contracts."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from naskah_lint.analyzers.bib_verifier import BibVerifier
from naskah_lint.models.schemas import AuditReport, Citation
from naskah_lint.reporters.json_report import JsonReporter


class TestBibVerifierScaffold(unittest.TestCase):
    """Verify BibVerifier stub contract and JSON serialization."""

    def test_bib_verifier_stub_raises_not_implemented(self) -> None:
        verifier = BibVerifier()
        entry = Citation(
            raw_text="Sari, D. (2024). Uji Kinerja. Jurnal Informatika.",
            authors=["Sari, D."],
            year=2024,
            is_bibliography_entry=True,
        )
        with self.assertRaises(NotImplementedError):
            verifier.verify_entries([entry], online=False)

    def test_json_reporter_serializes_audit_report(self) -> None:
        report = AuditReport(document_path=Path("makalah.docx"), profile="makalah")
        payload = json.loads(JsonReporter().to_json(report))
        self.assertEqual(payload["profile"], "makalah")
        self.assertEqual(payload["summary"]["total_issues"], 0)


if __name__ == "__main__":
    unittest.main()
