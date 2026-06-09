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

# Blueprint generation: light doc/planning work → local Ollama
BLUEPRINT_GENERATOR: str = "ollama"
BLUEPRINT_ANTHROPIC_MODEL: str = "claude-sonnet-4-6"

# Plan generation: structured YAML reasoning → local Ollama
PLAN_GENERATOR: str = "ollama"
PLAN_ANTHROPIC_MODEL: str = "claude-sonnet-4-6"

# Task execution: hands-on implementation → Claude Code (Sonnet)
RUN_ADAPTER: str = "claude-code"
RUN_CLAUDE_MODEL: str = "claude-sonnet-4-6"

# Commit message generation: light text work → local Ollama
COMMIT_GENERATOR: str = "ollama"

# Branch name generation: classify phase intent (feature/fix/chore/...) → local Ollama
BRANCH_GENERATOR: str = "ollama"
