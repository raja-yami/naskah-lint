"""Ekspor lokal Handoff v1 dari hasil audit dan indeks yang sama."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from naskah_lint.analyzers.claim_retrieval import LexicalRetriever
from naskah_lint.analyzers.claim_triage import SourceRef, analyze_claims, build_source_map
from naskah_lint.config import ProfileConfig
from naskah_lint.models.schemas import AuditReport, Document, DocumentFormat
from naskah_lint.parsers.base import PREAMBLE_TITLE
from naskah_lint.storage.refs_index import RefsIndex
from naskah_lint.storage.refs_resolver import RefsResolver


@dataclass
class _Manuscript:
    blocks: dict[str, str] = field(default_factory=dict)
    locations: dict[str, int] = field(default_factory=dict)
    paragraphs: dict[int, str] = field(default_factory=dict)
    limitations: set[str] = field(default_factory=set)
    text: str = ""


def render_manuscript(document: Document) -> _Manuscript:
    """Bentuk blok dan indeks byte bersama, tanpa menafsirkan tag dalam prosa."""
    result = _Manuscript()
    meta = document.metadata
    tables = defaultdict(list)
    for table in meta.get("tables", []):
        tables[table["after_paragraph"]].append(table["markdown"])
        result.limitations.add("table_cells_not_triaged")
        if table.get("partial"):
            result.limitations.add("partial_table")
    if document.format == DocumentFormat.MARKDOWN and any(
        line.lstrip().startswith("|") for line in document.raw_text.splitlines()
    ):
        result.limitations.add("markdown_tables_skipped")
    if not document.paragraphs or any(
        "dilewati" in w or "tidak terbaca" in w for w in meta.get("parse_warnings", [])
    ):
        result.limitations.add("possible_text_loss")
    if meta.get("footnote_paragraphs") and not meta.get("footnote_content_readable"):
        result.limitations.add("notes_unavailable")
    equations = defaultdict(list)
    for eq in meta.get("equations", []):
        equations[eq["after_paragraph"]].append(eq["text"])
        if eq["text"] == "[persamaan OMML]":
            result.limitations.add("equation_placeholder")
    headings = iter(s.level for s in document.sections if s.title != PREAMBLE_TITLE)
    counters = {"P": 0, "T": 0}
    chunks = []
    offset = 0

    def add(kind: str, text: str) -> str:
        nonlocal offset
        counters[kind] += 1
        tag = f"{kind}{counters[kind]:03d}"
        body = text.replace("\r\n", "\n").replace("\r", "\n")
        result.locations[tag] = offset
        result.blocks[tag] = body
        chunk = f"[{tag}]\n{body}\n"
        chunks.append(chunk)
        offset += len(chunk.encode("utf-8")) + 1
        return tag

    def insert_after(index: int) -> None:
        for markdown in tables[index]:
            add("T", markdown)
        for equation in equations[index]:
            add("P", equation)

    insert_after(-1)
    for para in document.paragraphs:
        prefix = "#" * next(headings, 1) + " " if para.is_heading else ""
        notes = meta.get("footnote_notes", {}).get(para.index, [])
        result.paragraphs[para.index] = add("P", "\n".join([prefix + para.text, *notes]))
        insert_after(para.index)
    result.text = "\n".join(chunks)
    return result


def build_packets(
    document: Document,
    manuscript: _Manuscript,
    config: ProfileConfig,
    index: RefsIndex | None,
    resolver: RefsResolver | None,
    *,
    index_error: bool,
    max_claims: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Ambil bukti per dokumen, lalu kaitkan hanya ke kunci yang sesuai."""
    refs = build_source_map(document, resolver, retain_unreadable_ids=True) if resolver else {}
    result = analyze_claims(document, refs, config, export_max_claims=max_claims)
    claims = sorted(
        result.selected + result.source_unavailable, key=lambda c: (c.paragraph_index, c.char_start)
    )
    retriever = LexicalRetriever(index, translator=None) if index else None
    ids: dict[int, str] = {}
    packets = []
    evidence_count = with_evidence = partial = 0
    fallback = SourceRef(None, "index_error" if index_error else "unmatched")
    if index_error:
        manuscript.limitations.add("index_error")
    for number, claim in enumerate(claims, 1):
        hits = (
            {doc: retriever.retrieve(claim, [doc], top_k=3) for doc in claim.doc_ids}
            if retriever
            else {}
        )
        sources = []
        for key in claim.keys:
            ref = refs.get(key, fallback)
            status = ref.category
            sid = None
            evidence = []
            if ref.doc_id is not None:
                sid = ids.setdefault(ref.doc_id, f"S{len(ids) + 1:03d}")
            if ref.category == "ok" and ref.doc_id is not None:
                hit = hits[ref.doc_id]
                status = "index_error" if hit.reason == "index_error" else hit.status
                for item in hit.evidence:
                    if item.doc_id != ref.doc_id:
                        raise ValueError("Dokumen bukti tidak cocok.")
                    start, end = item.page_start, item.page_end
                    if start is None or end is None:
                        start = end = None
                        manuscript.limitations.add("page_unavailable")
                    evidence_count += 1
                    evidence.append(
                        {
                            "id": f"E{evidence_count:03d}",
                            "page_start": start,
                            "page_end": end,
                            "text": item.text,
                        }
                    )
            sources.append({"key": key, "status": status, "source_id": sid, "evidence": evidence})
        present = sum(bool(s["evidence"]) for s in sources)
        with_evidence += int(present > 0)
        partial += int(0 < present < len(sources))
        packets.append(
            {
                "claim_id": f"C{number:03d}",
                "location_id": manuscript.paragraphs[claim.paragraph_index],
                "text": claim.text,
                "sources": sources,
            }
        )
    counters = result.counters
    dropped = {k: v for k, v in counters.items() if k.startswith("dropped_") and v}
    coverage = {
        "max_claims": max_claims,
        "extracted": counters["extracted"],
        "filtered": sum(dropped.values()),
        **dropped,
        "truncated": counters["not_selected_max_claims"],
        "selected": len(result.selected),
        "source_unavailable": len(result.source_unavailable),
        "packets": len(packets),
        "with_evidence": with_evidence,
        "partial": partial,
        "tables_exported": len(document.metadata.get("tables", [])),
        "limitations": sorted(manuscript.limitations),
    }
    return packets, coverage


_HTTPS = re.compile(r"""https://[^\s<>"'\\]+""", re.I)
_LOCAL = re.compile(r"""file:/{1,3}|[a-z]:[\\/]|\\\\[^\\\s]+\\|(?<![\w.])/(?!\s|$)""", re.I)


def _local(text: str) -> bool:
    return bool(_LOCAL.search(_HTTPS.sub("", text)))


def _check_metadata(data: Any) -> None:
    if isinstance(data, dict):
        for name, value in data.items():
            _check_metadata(name)
            _check_metadata(value)
    elif isinstance(data, list):
        for item in data:
            _check_metadata(item)
    elif isinstance(data, str) and _local(data):
        raise ValueError("LOCAL_PATH_IN_METADATA")


def _warnings(m: _Manuscript, packets: list[dict[str, Any]]) -> list[dict[str, str]]:
    affected: dict[str, str] = {}

    def scan(origin: str, tag: str, text: str) -> None:
        if _local(text):
            affected[tag] = origin

    for tag, body in m.blocks.items():
        scan("manuscript", tag, body)
    for packet in packets:
        scan("manuscript", packet["location_id"], packet["text"])
        for source in packet["sources"]:
            for item in source["evidence"]:
                scan("evidence", item["id"], item["text"])
    return [
        {"code": "LOCAL_PATH_IN_TEXT", "origin": origin, "location_id": tag}
        for tag, origin in affected.items()
    ]


def _preflight(
    document: Document,
    report: AuditReport,
    m: _Manuscript,
    coverage: dict[str, Any],
    warnings: list[dict[str, str]],
) -> dict[str, Any]:
    issues = []
    for issue in report.issues:
        index = issue.location.paragraph_index if issue.location else None
        message = issue.message
        if _local(message) or re.search(r"\.(?:pdf|docx|sqlite|db)\b", message, re.I):
            message = "REVIEW_REQUIRED"
        issues.append(
            {
                "rule_id": issue.rule_id,
                "severity": issue.severity.value,
                "category": issue.category.value,
                "message": message,
                "location_id": m.paragraphs.get(index) if index is not None else None,
            }
        )
    modes = {"skripsi": "thesis", "laporan_praktikum": "coursework", "makalah": "coursework"}
    mode = document.metadata.get("mode", modes.get(report.profile, "unknown"))
    stage = document.metadata.get("stage", "unknown")
    safe = (
        "source_grounding_number_present_lexical",
        "source_grounding_number_checked",
        "source_grounding_number_flagged",
        "source_grounding_quote_verified",
    )
    metrics = {key: report.metrics[key] for key in safe if type(report.metrics.get(key)) is int}
    return {
        "schema_version": 1,
        "profile": report.profile,
        "mode": mode if mode in ("thesis", "coursework", "journal") else "unknown",
        "stage": stage if stage in ("proposal", "final") else "unknown",
        "locations": m.locations,
        "issues": issues,
        "privacy_warnings": warnings,
        "metrics": metrics,
        "coverage": coverage,
    }


def _require(valid: bool) -> None:
    if not valid:
        raise ValueError("INVALID_HANDOFF")


def _validate(raw: bytes, audit: dict[str, Any], packets: list[dict[str, Any]]) -> None:
    _check_metadata(audit)
    _require(type(audit["schema_version"]) is int and audit["schema_version"] == 1)
    locations = audit["locations"]
    counters = {"P": 0, "T": 0}
    previous = -1
    for tag, pos in locations.items():
        counters[tag[0]] += 1
        _require(tag == f"{tag[0]}{counters[tag[0]]:03d}")
        _require(pos > previous and raw.startswith(f"[{tag}]\n".encode(), pos))
        _require(pos == 0 if previous < 0 else raw[pos - 2 : pos] == b"\n\n")
        previous = pos
    for issue in audit["issues"]:
        _require(issue["location_id"] is None or issue["location_id"] in locations)
    c = audit["coverage"]
    _require(all(type(v) is int and v >= 0 for k, v in c.items() if k != "limitations"))
    _require(c["tables_exported"] == counters["T"])
    _require(c["packets"] == len(packets) == c["selected"] + c["source_unavailable"])
    _require(c["extracted"] == len(packets) + c["truncated"] + c["filtered"])
    seen: set[str] = set()
    statuses = {
        "ok",
        "unmatched",
        "ambiguous",
        "missing_file",
        "no_text",
        "empty",
        "error",
        "index_error",
    }
    for packet in packets:
        _require(packet["location_id"] in locations and packet["claim_id"] not in seen)
        seen.add(packet["claim_id"])
        for source in packet["sources"]:
            _check_metadata(source["key"])
            _require(source["status"] in statuses)
            _require(bool(source["evidence"]) == (source["status"] == "ok"))
            for e in source["evidence"]:
                _require(e["id"] not in seen and source["source_id"] is not None)
                seen.add(e["id"])
                a, b = e["page_start"], e["page_end"]
                _require(
                    (a is None and b is None and "page_unavailable" in c["limitations"])
                    or (type(a) is int and type(b) is int and 1 <= a <= b)
                )
    for warning in audit["privacy_warnings"]:
        _require(warning["location_id"] in locations or warning["location_id"] in seen)


def validate_destination(dest: Path) -> None:
    """Izinkan hanya tujuan baru atau direktori kosong tanpa tautan."""
    if dest.is_symlink() or getattr(dest, "is_junction", lambda: False)():
        raise ValueError("Tujuan handoff tidak boleh berupa tautan.")
    if not dest.exists():
        return
    if not dest.is_dir():
        raise ValueError("Tujuan handoff sudah ada dan bukan direktori.")
    if any(dest.iterdir()):
        raise ValueError("Tujuan handoff sudah ada dan tidak kosong.")


def _publish(dest: Path, text: str, audit: dict[str, Any], packets: list[dict[str, Any]]) -> None:
    files = {
        "manuscript.md": text,
        "preflight-audit.json": json.dumps(audit, ensure_ascii=False, indent=2) + "\n",
        "claim-packets.jsonl": "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in packets),
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(dir=dest.parent, prefix=f".{dest.name}-"))
    try:
        for name, content in files.items():
            path = stage / name
            path.write_text(content, encoding="utf-8", newline="\n")
        _require({p.name for p in stage.iterdir()} == files.keys())
        for name, content in files.items():
            path = stage / name
            _require(path.is_file() and not path.is_symlink())
            raw = path.read_bytes()
            _require(
                raw == content.encode("utf-8")
                and b"\r" not in raw
                and not raw.startswith(b"\xef\xbb\xbf")
            )
        _validate(
            (stage / "manuscript.md").read_bytes(),
            json.loads((stage / "preflight-audit.json").read_bytes()),
            [
                json.loads(line)
                for line in (stage / "claim-packets.jsonl").read_bytes().splitlines()
            ],
        )
        validate_destination(dest)
        try:
            stage.rename(dest)
        except FileExistsError:
            # Windows tidak bisa mengganti direktori kosong lewat rename.
            validate_destination(dest)
            dest.rmdir()
            try:
                stage.rename(dest)
            except OSError:
                dest.mkdir(exist_ok=True)
                raise
    except BaseException:
        shutil.rmtree(stage)
        raise


def write_handoff(
    dest: Path,
    document: Document,
    report: AuditReport,
    config: ProfileConfig,
    index: RefsIndex | None,
    resolver: RefsResolver | None,
    *,
    index_error: bool,
    max_claims: int,
    strict_privacy: bool,
) -> None:
    """Validasi data dan terbitkan tiga berkas UTF-8 LF bersama-sama."""
    m = render_manuscript(document)
    packets, coverage = build_packets(
        document, m, config, index, resolver, index_error=index_error, max_claims=max_claims
    )
    warnings = _warnings(m, packets)
    if strict_privacy and warnings:
        raise ValueError("LOCAL_PATH_IN_TEXT " + " ".join(w["location_id"] for w in warnings))
    audit = _preflight(document, report, m, coverage, warnings)
    _validate(m.text.encode("utf-8"), audit, packets)
    _publish(dest, m.text, audit, packets)
