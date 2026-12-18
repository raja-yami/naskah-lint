"""Tes skrip pembungkus scripts/audit_dua_pass.py (tanpa menjalankan CLI sungguhan)."""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "audit_dua_pass.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("audit_dua_pass", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["audit_dua_pass"] = module
    spec.loader.exec_module(module)
    return module


dp = _load()


def _issue(rule: str, severity: str = "warning", para: int = 0, **evidence: Any) -> dict[str, Any]:
    return {
        "rule_id": rule,
        "category": "similarity" if rule.startswith("SIM-") else "slop",
        "severity": severity,
        "message": "m",
        "location": {"paragraph_index": para},
        "evidence": evidence,
    }


def _env(tmp_path: Path) -> argparse.Namespace:
    (tmp_path / "a").mkdir(exist_ok=True)
    (tmp_path / "b").mkdir(exist_ok=True)
    (tmp_path / "naskah.md").write_text("# Judul\n\nIsi.\n", encoding="utf-8")
    return dp.build_parser().parse_args(
        [
            str(tmp_path / "naskah.md"),
            "--refs-dir",
            str(tmp_path / "a"),
            "--index-db",
            str(tmp_path / "a.sqlite"),
            "--refs-dir-teman",
            str(tmp_path / "b"),
            "--index-db-teman",
            str(tmp_path / "b.sqlite"),
            "--out",
            str(tmp_path / "out" / "hasil.json"),
        ]
    )


def test_pass_b_never_gets_network_or_semantic_flags(tmp_path: Path) -> None:
    args = dp.build_parser().parse_args(
        [
            str(tmp_path / "n.md"),
            "--online",
            "--title-search",
            "--abstract-grounding",
            "--semantic",
            "--cache-db",
            "x.db",
            "--profile",
            "makalah",
            "--lang",
            "id",
        ]
    )
    cmd_a = dp.build_pass_a_command(args, tmp_path / "a.json")
    cmd_b = dp.build_pass_b_command(args, tmp_path / "b.json")
    for flag in ("--online", "--title-search", "--abstract-grounding", "--semantic", "--cache-db"):
        assert flag in cmd_a
        assert flag not in cmd_b
    assert cmd_b[cmd_b.index("--refs-dir") + 1] == str(args.refs_dir_teman)
    assert cmd_b[cmd_b.index("--index-db") + 1] == str(args.index_db_teman)
    assert cmd_b[cmd_b.index("--profile") + 1] == "makalah"
    assert cmd_a[cmd_a.index("--refs-dir") + 1] == str(args.refs_dir)


def test_validate_rejects_shared_folder_or_index(tmp_path: Path) -> None:
    args = _env(tmp_path)
    args.refs_dir_teman = args.refs_dir
    with pytest.raises(dp.ScriptError, match="folder yang sama"):
        dp.validate_paths(args)
    args = _env(tmp_path)
    args.index_db_teman = args.index_db
    with pytest.raises(dp.ScriptError, match="tidak boleh sama"):
        dp.validate_paths(args)


def test_validate_rejects_missing_inputs(tmp_path: Path) -> None:
    args = _env(tmp_path)
    args.refs_dir_teman = tmp_path / "tidak-ada"
    with pytest.raises(dp.ScriptError, match="teman"):
        dp.validate_paths(args)
    args = _env(tmp_path)
    args.manuscript = tmp_path / "hilang.md"
    with pytest.raises(dp.ScriptError, match="naskah"):
        dp.validate_paths(args)


def test_merge_tags_pools_and_keeps_only_sim_from_teman() -> None:
    report_a = {
        "tool_version": "0.3.0",
        "issues": [_issue("SLOP-001", "info", 3), _issue("SIM-002", "warning", 1)],
        "notes": ["catatan A"],
    }
    report_b = {
        "issues": [
            _issue("SIM-002", "warning", 2, source_file="t.pdf", similarity=0.8),
            _issue("GROUND-003", "warning", 0),
            _issue("SLOP-001", "info", 0),
        ],
        "notes": [],
    }
    meta = {
        "manuscript": "n.md",
        "profile": "skripsi",
        "lang": "auto",
        "passes": {"baseline": {"refs_dir": "a"}, "teman": {"refs_dir": "b"}},
    }
    merged = dp.merge_reports(report_a, report_b, meta)
    pools = [(i["ref_pool"], i["rule_id"]) for i in merged["issues"]]
    assert ("teman", "GROUND-003") not in pools and ("teman", "SLOP-001") not in pools
    assert pools.count(("teman", "SIM-002")) == 1
    assert pools.count(("baseline", "SLOP-001")) == 1 and pools.count(("baseline", "SIM-002")) == 1
    assert merged["passes"]["teman"]["issues_total"] == 3
    assert merged["passes"]["teman"]["issues_kept"] == 1
    assert merged["passes"]["teman"]["issues_dropped"] == 2
    assert merged["summary"]["by_pool"] == {"baseline": 2, "teman": 1}
    assert merged["summary"]["total_issues"] == 3
    # warning lebih dulu daripada info
    assert merged["issues"][-1]["severity"] == "info"


def test_run_end_to_end_with_fake_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    args = _env(tmp_path)
    calls: list[list[str]] = []

    def fake_cli(cmd: list[str]) -> None:
        calls.append(cmd)
        is_b = cmd[cmd.index("--refs-dir") + 1] == str(args.refs_dir_teman)
        issues = (
            [_issue("SIM-002", "warning", 1, source_file="t.pdf", similarity=0.9),
             _issue("CITE-001", "error", 0)]
            if is_b
            else [_issue("SLOP-001", "info", 0)]
        )
        report = {"tool_version": "0.3.0", "issues": issues, "notes": []}
        Path(cmd[cmd.index("--json") + 1]).write_text(json.dumps(report), encoding="utf-8")

    monkeypatch.setattr(dp, "_run_cli", fake_cli)
    out = dp.run(args)
    assert len(calls) == 2
    data = json.loads(out.read_text(encoding="utf-8"))
    assert out == tmp_path / "out" / "hasil.json"
    assert data["summary"]["by_pool"] == {"baseline": 1, "teman": 1}
    assert {i["ref_pool"] for i in data["issues"]} == {"baseline", "teman"}
    assert data["wrapper"]["schema_version"] == dp.SCHEMA_VERSION


def test_main_reports_errors_without_traceback(tmp_path: Path) -> None:
    assert dp.main([str(tmp_path / "tidak-ada.md")]) == 1
