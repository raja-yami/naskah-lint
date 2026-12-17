"""JSON reporter for machine-readable AuditReport exports and AI agent integration."""

from __future__ import annotations

from pathlib import Path

from naskah_lint.models.schemas import AuditReport


class JsonReporter:
    """Serializes AuditReport to structured JSON using Pydantic v2."""

    def to_json(self, report: AuditReport) -> str:
        """Return pretty-printed JSON string from an AuditReport."""
        return report.model_dump_json(indent=2)

    def write(self, report: AuditReport, output_path: Path) -> Path:
        """Write AuditReport JSON to output_path."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(self.to_json(report), encoding="utf-8")
        return output_path
