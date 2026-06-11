"""Config loading: global (~/.scopewrite/config.yml) then project (.scopewrite/config.yml)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal, Optional

import yaml
from pydantic import BaseModel, Field, field_validator

from scopewrite.defaults import (
    BLUEPRINT_GENERATOR,
    BLUEPRINT_ANTHROPIC_MODEL,
    BRANCH_GENERATOR,
    COMMIT_GENERATOR,
    CodexReasoningEffort,
    PLAN_GENERATOR,
    PLAN_ANTHROPIC_MODEL,
    ROUTER_HIGH_CLAUDE_MODEL,
    ROUTER_HIGH_CODEX_EFFORT,
    ROUTER_LOW_CLAUDE_MODEL,
    ROUTER_LOW_CODEX_EFFORT,
    ROUTER_MEDIUM_CLAUDE_MODEL,
    ROUTER_MEDIUM_CODEX_EFFORT,
    RUN_ADAPTER,
    RUN_CLAUDE_MODEL,
)


class AgentConfig(BaseModel):
    preferred: Literal["claude-code", "codex", "manual"] = "claude-code"

    # Per-command generator/adapter defaults.
    # Change the source values in src/scopewrite/defaults.py, or override in config.yml.
    blueprint_generator: str = BLUEPRINT_GENERATOR
    plan_generator: str = PLAN_GENERATOR
    run_adapter: str = RUN_ADAPTER
    commit_generator: str = COMMIT_GENERATOR
    branch_generator: str = BRANCH_GENERATOR

    # Anthropic model used when --claude is passed to blueprint/plan generate.
    blueprint_anthropic_model: str = BLUEPRINT_ANTHROPIC_MODEL
    plan_anthropic_model: str = PLAN_ANTHROPIC_MODEL
    run_claude_model: str = RUN_CLAUDE_MODEL

    # Model passed to the Codex run adapter (None = Codex CLI default)
    run_codex_model: Optional[str] = None

    # Permission mode for Claude Code (default | plan | acceptEdits | bypassPermissions)
    claude_permission_mode: str = "acceptEdits"

    # Optional run timeout in seconds; None means no timeout
    run_timeout_seconds: Optional[int] = None

    # Max transcript file size in bytes before truncation
    transcript_max_bytes: int = 5_000_000

    # Approval bridge: interactive stdin bridge for agent command-approval prompts
    approval_bridge_enabled: bool = True
    approval_prompt_timeout_seconds: int = 300
    approval_unknown_prompt_policy: Literal["fail", "wait"] = "fail"
    # WARNING: setting this to "approve" auto-approves any agent command that
    # times out without a human response.  Only use for unattended demo runs in
    # a fully sandboxed environment where you accept the risks.
    approval_default_response: Literal["deny", "approve"] = "deny"

    @field_validator("approval_prompt_timeout_seconds")
    @classmethod
    def _positive_timeout(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("approval_prompt_timeout_seconds must be positive")
        return v

    # Tool configuration
    claude_code_cmd: str = "claude"
    codex_cmd: str = "codex"
    ollama_model: str = "llama3"
    ollama_host: str = "http://localhost:11434"
    ollama_timeout_seconds: int = 300

    @field_validator("ollama_timeout_seconds")
    @classmethod
    def _positive_ollama_timeout(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("ollama_timeout_seconds must be positive")
        return v


class RouterTierConfig(BaseModel):
    """Execution settings for one difficulty tier."""

    # Claude Code model used when run_adapter is claude-code.
    claude_model: str
    # Codex model (None = Codex CLI default) and reasoning effort.
    codex_model: Optional[str] = None
    codex_reasoning_effort: CodexReasoningEffort = "medium"


class RouterConfig(BaseModel):
    """Ollama-powered task difficulty classifier and model router.

    When enabled, sw run asks a local Ollama model to rate each task's
    difficulty (low/medium/high) and routes execution to the matching tier
    instead of the static agent.run_* models.
    """

    enabled: bool = False
    # Classifier model; empty string means use agent.ollama_model.
    classifier_model: str = ""
    low: RouterTierConfig = Field(
        default_factory=lambda: RouterTierConfig(
            claude_model=ROUTER_LOW_CLAUDE_MODEL,
            codex_reasoning_effort=ROUTER_LOW_CODEX_EFFORT,
        )
    )
    medium: RouterTierConfig = Field(
        default_factory=lambda: RouterTierConfig(
            claude_model=ROUTER_MEDIUM_CLAUDE_MODEL,
            codex_reasoning_effort=ROUTER_MEDIUM_CODEX_EFFORT,
        )
    )
    high: RouterTierConfig = Field(
        default_factory=lambda: RouterTierConfig(
            claude_model=ROUTER_HIGH_CLAUDE_MODEL,
            codex_reasoning_effort=ROUTER_HIGH_CODEX_EFFORT,
        )
    )


class AutoConfig(BaseModel):
    """Settings for the fully autonomous pipeline loop (sw auto)."""

    # How completion is judged once the pipeline has no steps left:
    #   ai       — ask a model whether the blueprints' demo scope is met
    #   criteria — run acceptance_cmds from the project root; all must exit 0
    #   none     — pipeline completion (every task committed) is enough
    completion_judge: Literal["ai", "criteria", "none"] = "ai"
    # Acceptance criteria commands (run with the shell from the project root).
    acceptance_cmds: list[str] = Field(default_factory=list)
    acceptance_timeout_seconds: int = 300
    # Generator backend for the AI judge; empty means agent.blueprint_generator.
    judge_generator: str = ""
    # Model when the judge generator is 'anthropic'; empty means agent.blueprint_anthropic_model.
    judge_anthropic_model: str = ""
    # Max plan → run → judge cycles before sw auto gives up.
    max_iterations: int = 3
    # Times the same pipeline step may run without advancing before aborting.
    max_step_attempts: int = 2

    @field_validator("acceptance_timeout_seconds", "max_iterations", "max_step_attempts")
    @classmethod
    def _positive(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("must be positive")
        return v


class SafetyConfig(BaseModel):
    require_blueprint_approval: bool = True
    require_task_approval: bool = True
    require_commit_approval: bool = True
    prompt_review_required: bool = True
    audit_before_commit_required: bool = True


class AnthropicConfig(BaseModel):
    max_tokens: int = 4096


class ValidationConfig(BaseModel):
    cmd: str = ""
    timeout_seconds: int = 60
    max_output_bytes: int = 1_000_000
    shell: bool = False


class ScopeWriteConfig(BaseModel):
    version: str = "1"
    agent: AgentConfig = Field(default_factory=AgentConfig)
    auto: AutoConfig = Field(default_factory=AutoConfig)
    router: RouterConfig = Field(default_factory=RouterConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    anthropic: AnthropicConfig = Field(default_factory=AnthropicConfig)
    validation: ValidationConfig = Field(default_factory=ValidationConfig)


GLOBAL_CONFIG_DIR = Path.home() / ".scopewrite"
GLOBAL_CONFIG_FILE = GLOBAL_CONFIG_DIR / "config.yml"
PROJECT_STATE_DIR = ".scopewrite"
PROJECT_CONFIG_FILE = ".scopewrite/config.yml"


def _load_yaml(path: Path) -> dict[str, Any]:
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


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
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


_PROJECT_CONFIG_TEMPLATE = """\
# ScopeWrite project config — edit to override defaults.
version: "1"

safety:
  # Require explicit approval before running agent prompts.
  prompt_review_required: true

  # Block commit-msg/pr-desc generation until sw audit run passes.
  audit_before_commit_required: true

  # Require approval before applying a blueprint or task plan.
  require_blueprint_approval: true
  require_task_approval: true
  require_commit_approval: true
"""


def write_project_config(project_root: Path) -> None:
    """Write .scopewrite/config.yml with MVP safe defaults if it doesn't exist."""
    config_path = project_root / PROJECT_CONFIG_FILE
    if config_path.exists():
        return
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(_PROJECT_CONFIG_TEMPLATE)
