"""Configuration loader for naskah-lint YAML rules, profiles, and runtime options."""

from __future__ import annotations

import atexit
import re
import shutil
import tempfile
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from naskah_lint.models.schemas import Severity


class ProfileConfig(BaseModel):
    """Profile settings loaded from rules/profiles/*.yaml."""

    model_config = ConfigDict(extra="allow")

    name: str = "skripsi"
    description: str = ""
    languages: list[str] = Field(default_factory=lambda: ["id", "en"])
    enabled_rule_files: list[str] = Field(default_factory=list)
    grounding_rule_files: list[str] = Field(default_factory=list)
    grounding_exempt_sections: list[str] = Field(default_factory=list)
    grounding_exempt_numeric_sections: list[str] = Field(default_factory=list)
    duplication_exempt_sections: list[str] = Field(default_factory=list)
    thresholds: dict[str, Any] = Field(default_factory=dict)
    checks: dict[str, bool] = Field(default_factory=dict)

    @field_validator(
        "grounding_exempt_sections",
        "grounding_exempt_numeric_sections",
        "duplication_exempt_sections",
    )
    @classmethod
    def _validate_section_patterns(cls, values: list[str]) -> list[str]:
        for value in values:
            try:
                re.compile(value)
            except re.error as exc:
                raise ValueError(f"regex judul bagian tidak valid '{value}' ({exc})") from exc
        return values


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
    # Opsi LLM untuk --semantic (v0.4; belum terhubung ke CLI sampai Fase 3). Netral provider.
    llm_provider: Literal["ollama", "openai"] = "ollama"
    llm_model: str = "llama3.1:8b"
    llm_endpoint: str | None = None
    llm_allow_remote: bool = False


# Salinan ringan dari storage.semantic_cache.DEFAULT_SEMANTIC_DB_PATH (dijaga sama oleh tes) agar
# mengimpor CLI/pipeline tidak memuat modul LLM atau cache semantik pada jalur offline.
DEFAULT_SEMANTIC_DB_PATH = Path(".naskah-lint/semantic.sqlite")
DEFAULT_SEMANTIC_MAX_CLAIMS = 10
DEFAULT_SEMANTIC_TIMEOUT = 30.0


class SemanticOptions(BaseModel):
    """Opsi ``--semantic`` (audit klaim via LLM). Tanpa objek ini tidak ada panggilan LLM."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["ollama", "openai"] = "ollama"
    model: str | None = None
    base_url: str | None = None
    allow_remote: bool = False
    max_claims: int = Field(default=DEFAULT_SEMANTIC_MAX_CLAIMS, ge=1)
    timeout: float = Field(default=DEFAULT_SEMANTIC_TIMEOUT, gt=0)
    db_path: Path = DEFAULT_SEMANTIC_DB_PATH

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


GroundingKind = Literal[
    "external_study",
    "numeric_claim",
    "self_reference",
    "cross_reference",
    "legal_reference",
    "similarity_ignore",
    "numeric_ignore",
]
_TRIGGER_KINDS = frozenset({"external_study", "numeric_claim"})


class GroundingPattern(BaseModel):
    """One regex entry of a rules/**/grounding_signals.yaml file.

    `external_study` dan `numeric_claim` adalah pemicu GROUND-001. `self_reference`,
    `cross_reference`, dan `legal_reference` membatalkan pemicu pada kalimat yang sama.
    `similarity_ignore` membuang frasa baku sebelum SIM-001 membandingkan paragraf.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    kind: GroundingKind
    pattern: str = Field(min_length=1)
    description: str = ""
    suggestion: str | None = None

    @model_validator(mode="after")
    def _check_pattern(self) -> GroundingPattern:
        try:
            re.compile(self.pattern)
        except re.error as exc:
            raise ValueError(f"{self.id}: regex tidak valid ({exc})") from exc
        if self.kind in _TRIGGER_KINDS and not self.suggestion:
            raise ValueError(f"{self.id}: pemicu '{self.kind}' wajib punya 'suggestion'")
        return self


class GroundingRuleFile(BaseModel):
    """A whole grounding_signals YAML file (v0.2a, offline)."""

    model_config = ConfigDict(extra="forbid")

    version: str = "1.0"
    language: str
    description: str = ""
    patterns: list[GroundingPattern] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_unique_ids(self) -> GroundingRuleFile:
        seen: set[str] = set()
        for item in self.patterns:
            if item.id in seen:
                raise ValueError(f"id pola duplikat: {item.id}")
            seen.add(item.id)
        return self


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


def load_grounding_file(path: Path) -> GroundingRuleFile:
    """Load and validate one grounding_signals YAML file."""
    if not path.exists():
        raise FileNotFoundError(f"File aturan tidak ditemukan: {path}")
    try:
        return GroundingRuleFile.model_validate(_read_yaml_mapping(path))
    except ValueError as exc:
        raise ValueError(f"Aturan grounding tidak valid di {path}: {exc}") from exc


def load_grounding_patterns(
    profile: ProfileConfig,
    rules_dir: Path,
    language: str = "auto",
) -> list[GroundingPattern]:
    """Load patterns from the profile's grounding_rule_files, filtered by language if given.

    ID pola harus unik di seluruh file yang dimuat.
    """
    patterns: list[GroundingPattern] = []
    seen: dict[str, str] = {}
    for relative in profile.grounding_rule_files:
        rule_file = load_grounding_file(rules_dir / relative)
        if language not in {"auto", ""} and rule_file.language != language:
            continue
        for item in rule_file.patterns:
            if item.id in seen:
                raise ValueError(f"id pola duplikat '{item.id}' di {relative} dan {seen[item.id]}")
            seen[item.id] = relative
            patterns.append(item)
    return patterns


def packaged_rules_dir() -> Path:
    """Return the default rules directory bundled inside the installed package.

    Dibaca lewat `importlib.resources` agar berfungsi untuk instalasi wheel maupun editable.
    """
    resource = resources.files("naskah_lint").joinpath("rules")
    if isinstance(resource, Path):
        return resource
    # Fallback untuk loader non-filesystem (mis. zipimport): ekstrak ke folder sementara.
    return _extract_packaged_rules(resource)


def _extract_packaged_rules(resource: Traversable) -> Path:
    """Copy bundled rules from a non-filesystem resource into a temp dir cleaned at exit."""
    temp_root = Path(tempfile.mkdtemp(prefix="naskah-lint-rules-"))
    atexit.register(shutil.rmtree, temp_root, ignore_errors=True)

    def copy(node: Traversable, target: Path) -> None:
        target.mkdir(parents=True, exist_ok=True)
        for child in node.iterdir():
            if child.is_dir():
                copy(child, target / child.name)
            elif child.name.endswith(".yaml"):
                (target / child.name).write_bytes(child.read_bytes())

    copy(resource, temp_root)
    return temp_root


def resolve_rules_dir(explicit: Path | None = None) -> Path:
    """Find the rules directory.

    Prioritas: `--rules-dir` eksplisit, lalu `./rules` di folder kerja (bila berisi `profiles/`),
    lalu aturan bawaan yang dikemas di dalam package.
    """
    if explicit is not None:
        return explicit
    cwd_rules = Path("rules")
    if (cwd_rules / "profiles").is_dir():
        return cwd_rules
    return packaged_rules_dir()
