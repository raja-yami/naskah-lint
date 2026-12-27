"""Packaging tests: bundled YAML rules resolve via importlib.resources and ship in the wheel."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from naskah_lint.config import list_profiles, packaged_rules_dir, resolve_rules_dir

REPO_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_RULE_FILES = {
    "en/ai_slop_phrases.yaml",
    "en/grounding_signals.yaml",
    "id/ai_slop_phrases.yaml",
    "id/formatting_signals.yaml",
    "id/grounding_signals.yaml",
    "id/rigid_transitions.yaml",
    "profiles/laporan_praktikum.yaml",
    "profiles/makalah.yaml",
    "profiles/skripsi.yaml",
}


def _make_rules_dir(path: Path) -> Path:
    (path / "profiles").mkdir(parents=True)
    (path / "profiles" / "custom.yaml").write_text("name: custom\n", encoding="utf-8")
    return path


def test_packaged_rules_contain_all_default_files() -> None:
    root = packaged_rules_dir()
    found = {p.relative_to(root).as_posix() for p in root.rglob("*.yaml")}
    assert found == EXPECTED_RULE_FILES


def test_default_resolution_uses_packaged_rules_outside_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    resolved = resolve_rules_dir()
    assert resolved == packaged_rules_dir()
    assert "skripsi" in list_profiles(resolved)


def test_local_rules_dir_overrides_packaged_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_rules_dir(tmp_path / "rules")
    monkeypatch.chdir(tmp_path)
    assert resolve_rules_dir() == Path("rules")


def test_explicit_rules_dir_beats_local_and_packaged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_rules_dir(tmp_path / "rules")
    explicit = _make_rules_dir(tmp_path / "elsewhere")
    monkeypatch.chdir(tmp_path)
    assert resolve_rules_dir(explicit) == explicit


@pytest.mark.skipif(
    importlib.util.find_spec("setuptools") is None or importlib.util.find_spec("wheel") is None,
    reason="setuptools/wheel tidak terpasang (build tanpa isolasi butuh keduanya)",
)
def test_built_wheel_bundles_rules_and_runs_outside_repo(tmp_path: Path) -> None:
    """Build a wheel, unpack it, and run `check` from an unrelated folder with no --rules-dir."""
    source = tmp_path / "source"
    shutil.copytree(REPO_ROOT / "src", source / "src", ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copy(REPO_ROOT / name, source / name)
    wheel_dir = tmp_path / "wheel"
    build = subprocess.run(
        [
            sys.executable, "-m", "pip", "wheel", str(source),
            "--no-deps", "--no-build-isolation", "-w", str(wheel_dir),
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    assert build.returncode == 0, build.stderr[-2000:]
    wheel = next(wheel_dir.glob("naskah_lint-*.whl"))

    with zipfile.ZipFile(wheel) as archive:
        bundled = {
            n.removeprefix("naskah_lint/rules/")
            for n in archive.namelist()
            if n.startswith("naskah_lint/rules/") and n.endswith(".yaml")
        }
        assert bundled == EXPECTED_RULE_FILES
        site = tmp_path / "site"
        archive.extractall(site)

    workdir = tmp_path / "elsewhere"
    workdir.mkdir()
    manuscript = workdir / "draf.md"
    manuscript.write_text(
        "# Pendahuluan\n\nDi era digital yang berkembang pesat, kajian ini penting.\n",
        encoding="utf-8",
    )
    code = "from naskah_lint.cli import app; app()"
    env = {"PYTHONPATH": str(site), "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        [sys.executable, "-c", code, "check", str(manuscript)],
        cwd=workdir, env={**os.environ, **env}, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    assert "Profil tidak ditemukan" not in result.stdout + result.stderr
    assert result.returncode in (0, 1), result.stderr[-2000:]
    assert str(site) in subprocess.run(
        [sys.executable, "-c", "import naskah_lint; print(naskah_lint.__file__)"],
        cwd=workdir, env={**os.environ, **env}, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    ).stdout

