"""Per-command AI backend defaults.

This is the single place to change which generator or adapter runs each command
by default. Override per-project in .scopewrite/config.yml or globally in
~/.scopewrite/config.yml under the matching key in the 'agent' section.

  agent:
    blueprint_generator: anthropic
    plan_generator: ollama
    run_adapter: claude-code
    commit_generator: ollama
    branch_generator: ollama
"""

from typing import Literal

# Blueprint generation: light doc/planning work → local Ollama
BLUEPRINT_GENERATOR: str = "codex"
BLUEPRINT_ANTHROPIC_MODEL: str = "claude-sonnet-4-6"

# Plan generation: structured YAML reasoning → local Ollama
PLAN_GENERATOR: str = "codex"
PLAN_ANTHROPIC_MODEL: str = "claude-sonnet-4-6"

# Task execution: hands-on implementation → Claude Code (Sonnet)
RUN_ADAPTER: str = "claude-code"
RUN_CLAUDE_MODEL: str = "claude-sonnet-4-6"

# Commit message generation: light text work → local Ollama
COMMIT_GENERATOR: str = "ollama"

# Difficulty router: a local Ollama model rates each task low/medium/high and
# the run is routed to the matching tier below. Disabled by default; enable
# with router.enabled: true in config.yml or --route on sw run.
CodexReasoningEffort = Literal["minimal", "low", "medium", "high", "xhigh"]

ROUTER_LOW_CLAUDE_MODEL: str = "claude-haiku-4-5-20251001"
ROUTER_MEDIUM_CLAUDE_MODEL: str = "claude-sonnet-4-6"
ROUTER_HIGH_CLAUDE_MODEL: str = "claude-opus-4-8"
ROUTER_LOW_CODEX_EFFORT: CodexReasoningEffort = "low"
ROUTER_MEDIUM_CODEX_EFFORT: CodexReasoningEffort = "medium"
ROUTER_HIGH_CODEX_EFFORT: CodexReasoningEffort = "xhigh"

# Branch name generation: classify phase intent (feature/fix/chore/...) → local Ollama
BRANCH_GENERATOR: str = "ollama"
