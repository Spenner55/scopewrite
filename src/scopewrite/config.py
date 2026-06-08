"""Config loading: global (~/.scopewrite/config.yml) then project (.scopewrite/config.yml)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field


class AgentConfig(BaseModel):
    preferred: Literal["claude-code", "codex", "manual"] = "claude-code"
    claude_code_cmd: str = "claude"
    codex_cmd: str = "codex"
    ollama_model: str = "llama3"
    ollama_host: str = "http://localhost:11434"


class GitConfig(BaseModel):
    auto_commit: bool = False
    require_approval: bool = True
    branch_prefix: str = "sw/"


class SafetyConfig(BaseModel):
    block_env_creation: bool = True
    require_blueprint_approval: bool = True
    require_task_approval: bool = True
    require_commit_approval: bool = True


class AnthropicConfig(BaseModel):
    model: str = "claude-opus-4-8"
    max_tokens: int = 4096


class ValidationConfig(BaseModel):
    cmd: str = ""


class ScopeWriteConfig(BaseModel):
    version: str = "1"
    agent: AgentConfig = Field(default_factory=AgentConfig)
    git: GitConfig = Field(default_factory=GitConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    anthropic: AnthropicConfig = Field(default_factory=AnthropicConfig)
    validation: ValidationConfig = Field(default_factory=ValidationConfig)


GLOBAL_CONFIG_DIR = Path.home() / ".scopewrite"
GLOBAL_CONFIG_FILE = GLOBAL_CONFIG_DIR / "config.yml"
PROJECT_STATE_DIR = ".scopewrite"
PROJECT_CONFIG_FILE = ".scopewrite/config.yml"


def _load_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open() as f:
        return yaml.safe_load(f) or {}


def load_config(project_root: Path | None = None) -> ScopeWriteConfig:
    """Merge global config with project-level overrides."""
    data = _load_yaml(GLOBAL_CONFIG_FILE)

    if project_root is None:
        project_root = Path(os.getcwd())

    project_cfg = project_root / PROJECT_CONFIG_FILE
    if project_cfg.exists():
        project_data = _load_yaml(project_cfg)
        data = _deep_merge(data, project_data)

    return ScopeWriteConfig.model_validate(data)


def _deep_merge(base: dict, override: dict) -> dict:
    result = base.copy()
    for key, val in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(val, dict):
            result[key] = _deep_merge(result[key], val)
        else:
            result[key] = val
    return result


def ensure_global_config() -> None:
    """Write default global config if it doesn't exist."""
    GLOBAL_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if not GLOBAL_CONFIG_FILE.exists():
        default = ScopeWriteConfig()
        with GLOBAL_CONFIG_FILE.open("w") as f:
            yaml.dump(default.model_dump(), f, default_flow_style=False)
