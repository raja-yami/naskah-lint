"""Bibliography verifier querying open academic APIs (Crossref and OpenAlex)."""

from __future__ import annotations

from naskah_lint.models.schemas import Citation, Issue


class BibVerifier:
    """Verifies DOI, title, author, and publication year via Crossref and OpenAlex."""

    def verify_entries(
        self,
        entries: list[Citation],
        *,
        online: bool = False,
    ) -> list[Issue]:
        """Check bibliography entries against cached or live Crossref/OpenAlex metadata.

        Status: Stub awal (v0.1-alpha).
        """
        raise NotImplementedError(
            "BibVerifier.verify_entries belum diimplementasikan (roadmap v0.1)."
        )
