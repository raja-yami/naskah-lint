"""Pydantic v2 schemas defining the 4-layer pipeline data contracts."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Severity(StrEnum):
    """Severity level for an audit finding."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        """Numeric weight for sorting (higher is more severe)."""
        return {"info": 0, "warning": 1, "error": 2, "critical": 3}[self.value]


class IssueCategory(StrEnum):
    """Analyzer category that produced an issue."""

    SLOP = "slop"
    CITATION_SYNC = "citation_sync"
    BIB_VERIFICATION = "bib_verification"
    SOURCE_GROUNDING = "source_grounding"
    SIMILARITY = "similarity"
    CLAIM_AUDIT = "claim_audit"


class DocumentFormat(StrEnum):
    """Supported manuscript file formats."""

    DOCX = "docx"
    PDF = "pdf"
    LATEX = "latex"
    MARKDOWN = "markdown"
    UNKNOWN = "unknown"


class SourceLocation(BaseModel):
    """Pinpoints where an issue or citation occurs in a document."""

    model_config = ConfigDict(extra="forbid")

    section: str | None = None
    paragraph_index: int | None = Field(default=None, ge=0)
    line_number: int | None = Field(default=None, ge=1)
    page_number: int | None = Field(default=None, ge=1)
    char_offset: int | None = Field(default=None, ge=0)

    def describe(self, lang: str = "id") -> str:
        """Return a short human-readable location such as 'baris 12 (Pendahuluan)'.

        ``lang="en"`` gives 'line 12 (Introduction)'; the default stays Indonesian.
        """
        line_word, para_word, page_word = (
            ("line", "paragraph", "p.") if lang == "en" else ("baris", "paragraf", "hlm.")
        )
        parts: list[str] = []
        if self.line_number is not None:
            parts.append(f"{line_word} {self.line_number}")
        elif self.paragraph_index is not None:
            parts.append(f"{para_word} {self.paragraph_index + 1}")
        if self.page_number is not None:
            parts.append(f"{page_word} {self.page_number}")
        label = " ".join(parts) if parts else "-"
        if self.section:
            label += f" ({self.section})"
        return label


class Paragraph(BaseModel):
    """Normalized paragraph unit extracted from a manuscript."""

    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0)
    text: str
    section: str | None = None
    page_number: int | None = Field(default=None, ge=1)
    is_heading: bool = False
    is_quote: bool = False


class Section(BaseModel):
    """Logical section or chapter in a manuscript."""

    model_config = ConfigDict(extra="forbid")

    title: str
    level: int = Field(default=1, ge=1)
    paragraphs: list[Paragraph] = Field(default_factory=list)


class Citation(BaseModel):
    """Represents either an in-text citation or a bibliography reference entry."""

    model_config = ConfigDict(extra="forbid")

    raw_text: str
    citation_key: str | None = None
    alias_keys: list[str] = Field(default_factory=list)
    """Kunci alternatif dari singkatan yang tertulis eksplisit di entri pustaka
    (mis. ``[BPS] Badan Pusat Statistik`` atau ``Nama Lengkap (SINGKATAN)``)."""
    authors: list[str] = Field(default_factory=list)
    year: int | None = Field(default=None, ge=1400, le=2100)
    title: str | None = None
    doi: str | None = None
    is_bibliography_entry: bool = False
    from_footnote: bool = False
    """True bila sitasi berasal dari isi catatan kaki/akhir (dihitung di paragraf perujuk)."""
    location: SourceLocation | None = None


class Document(BaseModel):
    """Normalized manuscript representation passed from Parsers to Analyzers."""

    model_config = ConfigDict(extra="forbid")

    path: Path
    format: DocumentFormat = DocumentFormat.UNKNOWN
    language: str = Field(default="id", min_length=2, max_length=10)
    title: str | None = None
    raw_text: str = ""
    sections: list[Section] = Field(default_factory=list)
    paragraphs: list[Paragraph] = Field(default_factory=list)
    in_text_citations: list[Citation] = Field(default_factory=list)
    bibliography_entries: list[Citation] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def word_count(self) -> int:
        """Return approximate word count across raw_text or paragraphs."""
        if self.raw_text.strip():
            return len(self.raw_text.split())
        return sum(len(p.text.split()) for p in self.paragraphs)

    def paragraph_line(self, index: int | None) -> int | None:
        """Return the 1-based source line of a paragraph, if the parser recorded it."""
        if index is None:
            return None
        lines = self.metadata.get("paragraph_lines", {})
        value = lines.get(index, lines.get(str(index)))
        return int(value) if value is not None else None

    def bibliography_paragraph_indices(self) -> set[int]:
        """Return indices of paragraphs that belong to the bibliography section."""
        return {int(i) for i in self.metadata.get("bibliography_paragraph_indices", [])}


class Issue(BaseModel):
    """A single finding reported by any analyzer."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str = Field(min_length=1)
    category: IssueCategory
    severity: Severity = Severity.WARNING
    message: str = Field(min_length=1)
    location: SourceLocation | None = None
    excerpt: str | None = None
    suggestion: str | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


class AuditSummary(BaseModel):
    """Aggregated counts and document metrics for an AuditReport."""

    model_config = ConfigDict(extra="forbid")

    total_issues: int = Field(default=0, ge=0)
    by_severity: dict[str, int] = Field(default_factory=dict)
    by_category: dict[str, int] = Field(default_factory=dict)
    word_count: int = Field(default=0, ge=0)
    paragraph_count: int = Field(default=0, ge=0)
    citation_count: int = Field(default=0, ge=0)
    bibliography_count: int = Field(default=0, ge=0)


class AuditReport(BaseModel):
    """Top-level report returned by the pipeline and consumed by Reporters."""

    model_config = ConfigDict(extra="forbid")

    tool_version: str = "0.2.1"
    document_path: Path
    profile: str = "skripsi"
    report_lang: Literal["id", "en"] = "id"
    """Bahasa tampilan laporan (``--report-lang``); mengatur reporter terminal dan HTML."""
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    issues: list[Issue] = Field(default_factory=list)
    summary: AuditSummary = Field(default_factory=AuditSummary)
    notes: list[str] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)

    def sorted_issues(self) -> list[Issue]:
        """Issues ordered by severity (high first), then by position in the document."""

        def key(issue: Issue) -> tuple[int, int, int]:
            loc = issue.location
            para = loc.paragraph_index if loc and loc.paragraph_index is not None else 10**9
            off = loc.char_offset if loc and loc.char_offset is not None else 0
            return (-issue.severity.rank, para, off)

        return sorted(self.issues, key=key)

    def recompute_summary(self, document: Document | None = None) -> AuditSummary:
        """Recalculate severity and category counts from current issues."""
        by_severity: dict[str, int] = {level.value: 0 for level in Severity}
        by_category: dict[str, int] = {cat.value: 0 for cat in IssueCategory}

        for issue in self.issues:
            by_severity[issue.severity.value] = by_severity.get(issue.severity.value, 0) + 1
            by_category[issue.category.value] = by_category.get(issue.category.value, 0) + 1

        self.summary = AuditSummary(
            total_issues=len(self.issues),
            by_severity=by_severity,
            by_category=by_category,
            word_count=document.word_count if document is not None else self.summary.word_count,
            paragraph_count=(
                len(document.paragraphs) if document is not None else self.summary.paragraph_count
            ),
            citation_count=(
                len(document.in_text_citations)
                if document is not None
                else self.summary.citation_count
            ),
            bibliography_count=(
                len(document.bibliography_entries)
                if document is not None
                else self.summary.bibliography_count
            ),
        )
        return self.summary
