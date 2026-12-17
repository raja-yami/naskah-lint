"""Configuration loader for naskah-lint YAML rules, profiles, and runtime options."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from naskah_lint.models.schemas import Severity


class ProfileConfig(BaseModel):
    """Profile settings loaded from rules/profiles/*.yaml."""

    model_config = ConfigDict(extra="allow")

    name: str = "skripsi"
    description: str = ""
    languages: list[str] = Field(default_factory=lambda: ["id", "en"])
    enabled_rule_files: list[str] = Field(default_factory=list)
    thresholds: dict[str, Any] = Field(default_factory=dict)
    checks: dict[str, bool] = Field(default_factory=dict)


class RuntimeConfig(BaseModel):
    """Runtime execution options resolved from CLI flags and local defaults."""

    model_config = ConfigDict(extra="forbid")

    profile: str = "skripsi"
    language: str = "id"
    rules_dir: Path = Path("rules")
    refs_dir: Path = Path("refs")
    cache_path: Path = Path(".naskah-lint/cache.sqlite3")
    online_verification: bool = False
    semantic_audit: bool = False
    ollama_model: str = "llama3.1:8b"


MatchType = Literal["phrase", "regex", "sentence_start_cluster", "burstiness"]


class SlopRule(BaseModel):
    """One entry of a rules/**/*.yaml file. Unknown keys are rejected to catch typos."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    severity: Severity = Severity.WARNING
    match_type: MatchType
    case_sensitive: bool = False
    patterns: list[str] = Field(default_factory=list)
    pattern: str | None = None
    description: str = ""
    suggestion: str | None = None
    exceptions: list[str] = Field(default_factory=list)
    min_consecutive_or_density: int | None = Field(default=None, ge=2)
    max_allowed_per_1000_words: float | None = Field(default=None, ge=0)
    min_cluster_count: int | None = Field(default=None, ge=1)
    min_sentences: int | None = Field(default=None, ge=2)
    min_std_dev_words: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _check_match_type_requirements(self) -> SlopRule:
        if self.match_type in {"phrase", "sentence_start_cluster"} and not self.patterns:
            raise ValueError(f"{self.id}: match_type '{self.match_type}' butuh 'patterns'")
        if self.match_type == "regex":
            if not self.pattern:
                raise ValueError(f"{self.id}: match_type 'regex' butuh 'pattern'")
            try:
                re.compile(self.pattern)
            except re.error as exc:
                raise ValueError(f"{self.id}: regex tidak valid ({exc})") from exc
        if self.match_type == "burstiness" and self.min_std_dev_words is None:
            raise ValueError(f"{self.id}: match_type 'burstiness' butuh 'min_std_dev_words'")
        return self


class RuleFile(BaseModel):
    """A whole rules YAML file."""

    model_config = ConfigDict(extra="allow")

    version: str = "1.0"
    language: str
    category: str = ""
    description: str = ""
    rules: list[SlopRule] = Field(default_factory=list)


def _read_yaml_mapping(path: Path) -> dict[str, Any]:
    raw_data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw_data, dict):
        raise ValueError(f"Format YAML tidak valid (harus objek/mapping): {path}")
    return raw_data


def load_profile(profile_name: str, rules_dir: Path = Path("rules")) -> ProfileConfig:
    """Load a profile YAML file from rules/profiles/<profile_name>.yaml."""
    profile_path = rules_dir / "profiles" / f"{profile_name}.yaml"
    if not profile_path.exists():
        raise FileNotFoundError(f"Profil tidak ditemukan: {profile_path}")
    return ProfileConfig.model_validate(_read_yaml_mapping(profile_path))


def list_profiles(rules_dir: Path = Path("rules")) -> list[str]:
    """Return the names of all available profiles."""
    return sorted(p.stem for p in (rules_dir / "profiles").glob("*.yaml"))


def load_rule_file(path: Path) -> RuleFile:
    """Load and validate one rules YAML file."""
    if not path.exists():
        raise FileNotFoundError(f"File aturan tidak ditemukan: {path}")
    try:
        return RuleFile.model_validate(_read_yaml_mapping(path))
    except ValueError as exc:
        raise ValueError(f"Aturan tidak valid di {path}: {exc}") from exc


def resolve_rules_dir(explicit: Path | None = None) -> Path:
    """Find the rules directory: explicit path, ./rules, then the source checkout."""
    if explicit is not None:
        return explicit
    cwd_rules = Path("rules")
    if (cwd_rules / "profiles").is_dir():
        return cwd_rules
    checkout_rules = Path(__file__).resolve().parents[2] / "rules"
    if (checkout_rules / "profiles").is_dir():
        return checkout_rules
    return cwd_rules
