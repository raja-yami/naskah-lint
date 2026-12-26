"""Handoff v1 offline dengan naskah dan referensi sintetis."""

import json
import sys
from pathlib import Path

import pytest
from docx import Document
from typer.testing import CliRunner

from naskah_lint.cli import app
from naskah_lint.pipeline import run_check
from naskah_lint.storage.refs_indexer import RefsIndexer
from pdf_factory import write_blank_pdf, write_text_pdf

CLAIM = "Efisiensi mencapai 75% dalam pengujian reaksi kimia pada suhu tinggi selama dua jam (Sari, 2020)."
SOURCE = "The sample contained 75 participants and the conversion efficiency was 12 percent."
BIB = "Sari, D. (2020). Studi reaksi kimia. Jurnal Kimia, 3(1), 1-10."


def handoff_case(
    tmp_path: Path, claims: list[str] | None = None, source: str = SOURCE, extra: str = ""
) -> Path:
    """Buat H1 dan kembalikan path naskah."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    draft = tmp_path / "draft.docx"
    doc = Document()
    doc.add_heading("Hasil", level=1)
    for text in [CLAIM] if claims is None else claims:
        doc.add_paragraph(text)
    table = doc.add_table(rows=2, cols=2)
    for row, values in zip(table.rows, [["Durasi", "Efisiensi"], ["2 jam", "75%"]], strict=True):
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = value
    doc.add_heading("Daftar Pustaka", level=1)
    doc.add_paragraph(BIB)
    if extra:
        for entry in extra.splitlines():
            doc.add_paragraph(entry)
    doc.save(draft)
    write_text_pdf(tmp_path / "refs/sari-2020.pdf", [[source]])
    return draft


def export(root: Path, name: str = "out", refs: bool = True, **kwargs: object) -> tuple[dict, list]:
    dest = root / name
    run_check(
        root / "draft.docx",
        refs_dir=root / "refs" if refs else None,
        refs_index_db=root / "index.db",
        export_handoff=dest,
        **kwargs,
    )
    assert sorted(p.name for p in dest.iterdir()) == [
        "claim-packets.jsonl",
        "manuscript.md",
        "preflight-audit.json",
    ]
    for file in dest.iterdir():
        raw = file.read_bytes()
        assert b"\r" not in raw and not raw.startswith(b"\xef\xbb\xbf")
        assert not raw or raw.endswith(b"\n")
    audit = json.loads((dest / "preflight-audit.json").read_text("utf-8"))
    packets = [
        json.loads(line) for line in (dest / "claim-packets.jsonl").read_text("utf-8").splitlines()
    ]
    c = audit["coverage"]
    assert (
        c["extracted"] == c["filtered"] + c["truncated"] + c["selected"] + c["source_unavailable"]
    )
    assert c["packets"] == len(packets) == c["selected"] + c["source_unavailable"]
    return audit, packets


def test_h1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    handoff_case(tmp_path)
    calls = []
    sync = RefsIndexer.sync

    def track(*args, **kwargs):
        calls.append(1)
        return sync(*args, **kwargs)

    monkeypatch.setattr(RefsIndexer, "sync", track)
    audit, packets = export(tmp_path)
    assert len(calls) == 1
    assert audit["mode"] == "thesis" and audit["stage"] == "unknown"
    assert audit["privacy_warnings"] == []
    assert list(audit["locations"]) == ["P001", "P002", "T001", "P003", "P004"]
    assert list(audit["locations"].values())[:3] == [0, 16, 122]
    assert (
        (tmp_path / "out/manuscript.md")
        .read_text("utf-8")
        .startswith(
            f"[P001]\n# Hasil\n\n[P002]\n{CLAIM}\n\n[T001]\n| Durasi | Efisiensi |\n| --- | --- |\n| 2 jam | 75% |\n\n[P003]\n"
        )
    )
    assert packets[0]["location_id"] == "P002"
    evidence = packets[0]["sources"][0]["evidence"][0]
    assert evidence["page_start"] == evidence["page_end"] == 1
    assert SOURCE in evidence["text"]
    export(tmp_path, "again")
    for file in (tmp_path / "out").iterdir():
        assert file.read_bytes() == (tmp_path / "again" / file.name).read_bytes()


def test_h2_without_refs(tmp_path: Path) -> None:
    handoff_case(tmp_path)
    audit, packets = export(tmp_path, refs=False)
    assert packets[0]["sources"][0]["status"] == "unmatched"
    assert audit["coverage"]["source_unavailable"] == 1


if __name__ == "__main__":
    handoff_case(Path(sys.argv[1]))


@pytest.mark.parametrize("case,expected", [(3, "no_text"), (4, "ambiguous"), (5, "ok")])
def test_h3_h4_h5(tmp_path: Path, case: int, expected: str) -> None:
    extra = "Sari, B. (2020). Studi lain. Jurnal Z, 2(3), 10-15."
    if case == 5:
        handoff_case(
            tmp_path,
            [CLAIM.replace("2020)", "2020; Budi, 2019)")],
            extra="Budi, A. (2019). Satu. Jurnal X.\nBudi, B. (2019). Dua. Jurnal Y.",
        )
        for suffix in ("a", "b"):
            write_text_pdf(
                tmp_path / f"refs/budi-2019-{suffix}.pdf",
                [[f"Independent study {suffix} of 75 participants."]],
            )
    else:
        handoff_case(tmp_path, extra=extra if case == 4 else "")
    if case == 3:
        write_blank_pdf(tmp_path / "refs/sari-2020.pdf")
    audit, packets = export(tmp_path)
    sources = packets[0]["sources"]
    assert sources[0]["status"] == expected
    if case == 3:
        assert sources[0]["source_id"] == "S001"
    assert bool(sources[0]["evidence"]) == (case == 5)
    if case == 5:
        assert [s["key"] for s in sources] == ["sari2020", "budi2019"]
        assert SOURCE in sources[0]["evidence"][0]["text"]
        assert sources[1]["status"] == "ambiguous" and not sources[1]["evidence"]
        assert audit["coverage"]["partial"] == 1


@pytest.mark.parametrize("limit,selected", [(None, 40), (0, 45), (7, 7)])
def test_h6_limits(tmp_path: Path, limit: int | None, selected: int) -> None:
    claims = [CLAIM.replace("dalam", f"pada percobaan {i} dalam") for i in range(45)]
    handoff_case(tmp_path, claims)
    audit, packets = export(tmp_path, **({} if limit is None else {"export_max_claims": limit}))
    c = audit["coverage"]
    assert c["selected"] == selected and c["truncated"] == 45 - selected and c["filtered"] == 0
    assert len({p["claim_id"] for p in packets}) == selected
    assert [p["text"] for p in packets] == claims[:selected]


@pytest.mark.parametrize(
    "claims",
    [[], ['"Hasil reaksi kimia pada suhu tinggi selama dua jam sangat berbeda" (Sari, 2020).']],
)
def test_h6_zero_h7(tmp_path: Path, claims: list[str]) -> None:
    handoff_case(tmp_path, claims)
    audit, packets = export(tmp_path, export_max_claims=0)
    assert audit["coverage"]["filtered"] == len(claims)
    assert not packets and (tmp_path / "out/claim-packets.jsonl").read_bytes() == b""


@pytest.mark.parametrize("strict", [False, True])
def test_h9_metadata(tmp_path: Path, strict: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    from naskah_lint.analyzers.source_grounding import SourceGroundingAnalyzer
    from naskah_lint.models.schemas import Issue, IssueCategory

    paths = ["/etc/private.conf", r"C:\Users\private.txt", r"\\server\private", "file:///private"]

    def inject(self, *args):
        return [
            Issue(
                rule_id="GROUND-004",
                category=next(iter(IssueCategory)),
                message=path,
                evidence={"nested": [path]},
                excerpt=path,
            )
            for path in paths
        ]

    monkeypatch.setattr(SourceGroundingAnalyzer, "analyze", inject)
    draft = handoff_case(tmp_path)
    result = CliRunner().invoke(
        app,
        [
            "check",
            str(draft),
            "--refs-dir",
            str(tmp_path / "refs"),
            "--index-db",
            str(tmp_path / "idx"),
            "--export-handoff",
            str(tmp_path / "out"),
            *(["--strict-privacy"] if strict else []),
        ],
    )
    assert result.exit_code == 0, result.output
    for path in paths:
        assert path not in result.stderr
    raw = "".join(p.read_text("utf-8") for p in (tmp_path / "out").iterdir())
    assert "private" not in raw and str(tmp_path) not in raw and "sari-2020.pdf" not in raw
    audit = json.loads((tmp_path / "out/preflight-audit.json").read_text("utf-8"))
    assert audit["privacy_warnings"] == [] and len(audit["issues"]) >= 4


@pytest.mark.parametrize(
    "manuscript,evidence",
    [
        ("/etc/nginx/nginx.conf", ""),
        ("", "/usr/bin/python"),
        ("/etc/nginx/nginx.conf", "/usr/bin/python"),
        (r"C:\Users\private.txt", r"\\server\share\private"),
        ("file:///etc/passwd", ""),
        ("https://example.org/etc/private", "https://example.org/usr/bin/python"),
    ],
)
def test_h9_source(tmp_path: Path, manuscript: str, evidence: str) -> None:
    draft = handoff_case(
        tmp_path,
        [CLAIM.replace("dalam", f"{manuscript} dalam").replace("  ", " ")],
        (SOURCE + " " + evidence).strip(),
    )
    audit, packets = export(tmp_path)
    warnings = audit["privacy_warnings"]
    expected = [
        loc
        for loc, value in [("P002", manuscript), ("E001", evidence)]
        if value and not value.startswith("https")
    ]
    assert [w["location_id"] for w in warnings] == expected
    assert all(set(w) == {"location_id", "origin", "code"} for w in warnings)
    assert manuscript in (tmp_path / "out/manuscript.md").read_text("utf-8")
    assert evidence in packets[0]["sources"][0]["evidence"][0]["text"]
    result = CliRunner().invoke(
        app,
        [
            "check",
            str(draft),
            "--refs-dir",
            str(tmp_path / "refs"),
            "--index-db",
            str(tmp_path / "idx"),
            "--export-handoff",
            str(tmp_path / "strict"),
            "--strict-privacy",
        ],
    )
    assert (result.exit_code != 0) == bool(expected)
    assert (tmp_path / "strict").exists() == (not expected)
    if expected:
        assert "LOCAL_PATH_IN_TEXT" in result.output
        assert not any(p in result.output for p in (manuscript, evidence, str(tmp_path)) if p)


def test_h8_write_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    handoff_case(tmp_path)
    original = Path.write_text

    def fail(path, *args, **kwargs):
        if path.name == "preflight-audit.json":
            raise OSError("disk full")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail)
    with pytest.raises(ValueError, match="Gagal menulis"):
        export(tmp_path)
    assert not (tmp_path / "out").exists()
    assert not list(tmp_path.glob(".out-*"))


def test_h10_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    draft = handoff_case(tmp_path)

    def reject(*args, **kwargs):
        pytest.fail("network access")

    monkeypatch.setattr(socket.socket, "connect", reject)
    doc, report = run_check(draft)
    assert doc.paragraphs and report.profile == "skripsi"
    export(tmp_path)
    with pytest.raises(ValueError, match="sudah ada"):
        export(tmp_path)


def test_index_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    handoff_case(tmp_path)

    def fail(*args, **kwargs):
        raise OSError("/private/cache.db")

    monkeypatch.setattr(RefsIndexer, "sync", fail)
    audit, packets = export(tmp_path)
    assert packets[0]["sources"][0]["status"] == "index_error"
    assert "index_error" in audit["coverage"]["limitations"]
    assert "/private" not in json.dumps(audit)


def test_h9_table_and_unicode_offsets(tmp_path: Path) -> None:
    draft = handoff_case(tmp_path, ["Uji suhu 25 °C — α", "[P999]", CLAIM])
    doc = Document(draft)
    doc.tables[0].cell(1, 0).text = "/etc/config /usr/local"
    doc.save(draft)
    audit, packets = export(tmp_path)
    assert audit["privacy_warnings"] == [
        {"code": "LOCAL_PATH_IN_TEXT", "origin": "manuscript", "location_id": "T001"}
    ]
    raw = (tmp_path / "out/manuscript.md").read_bytes()
    assert "P999" not in audit["locations"]
    for tag, offset in audit["locations"].items():
        assert raw.startswith(f"[{tag}]\n".encode(), offset)
    assert packets[0]["location_id"] == "P004"
    with pytest.raises(ValueError, match="LOCAL_PATH_IN_TEXT T001"):
        export(tmp_path, "strict", strict_privacy=True)
    assert not (tmp_path / "strict").exists()


def test_retrieval_without_other_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from naskah_lint import pipeline
    from naskah_lint.config import ProfileConfig

    handoff_case(tmp_path)
    config = ProfileConfig(name="makalah", checks={"source_grounding": False, "similarity": False})
    monkeypatch.setattr(pipeline, "load_profile", lambda *args: config)
    audit, packets = export(tmp_path)
    assert audit["mode"] == "coursework"
    assert packets[0]["sources"][0]["status"] == "ok"


def test_h6_negative_limit(tmp_path: Path) -> None:
    draft = handoff_case(tmp_path)
    result = CliRunner().invoke(
        app, ["check", str(draft), "--export-handoff", str(tmp_path / "out"), "--max-claims", "-1"]
    )
    assert result.exit_code == 2
    assert not (tmp_path / "out").exists() and not list(tmp_path.glob(".out-*"))


@pytest.mark.parametrize("precreate", [False, True])
def test_handoff_destination_success(tmp_path: Path, precreate: bool) -> None:
    handoff_case(tmp_path)
    if precreate:
        (tmp_path / "out").mkdir()
    audit, packets = export(tmp_path)
    assert audit["schema_version"] == 1
    assert len(packets) == 1


@pytest.mark.parametrize("entry", ["report.txt", ".keep", "subdir"])
def test_handoff_destination_not_empty(tmp_path: Path, entry: str) -> None:
    handoff_case(tmp_path)
    dest = tmp_path / "out"
    dest.mkdir()
    item = dest / entry
    if entry == "subdir":
        item.mkdir()
    else:
        item.write_bytes(b"original")
    with pytest.raises(ValueError, match="tidak kosong"):
        export(tmp_path)
    assert list(dest.iterdir()) == [item]
    if entry == "subdir":
        assert list(item.iterdir()) == []
    else:
        assert item.read_bytes() == b"original"


def test_handoff_destination_file(tmp_path: Path) -> None:
    handoff_case(tmp_path)
    dest = tmp_path / "out"
    dest.write_bytes(b"original")
    with pytest.raises(ValueError, match="bukan direktori"):
        export(tmp_path)
    assert dest.read_bytes() == b"original"


def test_handoff_destination_changes_during_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    handoff_case(tmp_path)
    dest = tmp_path / "out"
    dest.mkdir()
    original = Path.write_text

    def write(path, *args, **kwargs):
        if path.name == "claim-packets.jsonl":
            (dest / ".keep").write_bytes(b"original")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", write)
    with pytest.raises(ValueError, match="tidak kosong"):
        export(tmp_path)
    assert list(dest.iterdir()) == [dest / ".keep"]
    assert (dest / ".keep").read_bytes() == b"original"
    assert not list(tmp_path.glob(".out-*"))


@pytest.mark.parametrize("fail_retry", [False, True])
def test_handoff_destination_windows_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_retry: bool
) -> None:
    handoff_case(tmp_path)
    dest = tmp_path / "out"
    dest.mkdir()
    original = Path.rename

    def rename(path, target):
        if target == dest:
            if dest.exists():
                raise FileExistsError
            if fail_retry:
                raise OSError("rename failed")
        return original(path, target)

    monkeypatch.setattr(Path, "rename", rename)
    if fail_retry:
        with pytest.raises(ValueError, match="Gagal menulis"):
            export(tmp_path)
        assert list(dest.iterdir()) == []
    else:
        export(tmp_path)
    assert not list(tmp_path.glob(".out-*"))
