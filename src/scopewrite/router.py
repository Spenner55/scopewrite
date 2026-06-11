"""Task difficulty classification and per-task model routing via local Ollama.

A small local model reads the task prompt, labels its difficulty (low, medium,
or high), and the router maps that label onto the execution settings configured
for the tier: the Claude Code model, or the Codex model/reasoning effort.

Classification never blocks a run: any Ollama failure produces a fallback
decision with no overrides, so the caller keeps its configured defaults.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from scopewrite.config import RouterConfig, RouterTierConfig
from scopewrite.git_utils import _call_ollama

DIFFICULTY_LEVELS = ("low", "medium", "high")

_DIFFICULTY_ALIASES = {
    "trivial": "low",
    "easy": "low",
    "simple": "low",
    "moderate": "medium",
    "normal": "medium",
    "standard": "medium",
    "hard": "high",
    "complex": "high",
    "difficult": "high",
}

# Routed adapters: only these execution backends have tiered settings.
ROUTABLE_ADAPTERS = frozenset({"claude-code", "codex"})

_PROMPT_CONTEXT_MAX_CHARS = 4000


@dataclass
class RoutingDecision:
    """Outcome of classify_and_route.

    source is 'ollama' when the difficulty came from the classifier, or
    'fallback' when classification failed (error holds the reason and all
    override fields stay None).
    """

    difficulty: str
    source: str
    claude_model: Optional[str] = None
    codex_model: Optional[str] = None
    codex_reasoning_effort: Optional[str] = None
    error: str = ""


def _parse_difficulty_response(response: str) -> str:
    """Normalise an Ollama response into a difficulty level.

    Accepts output like 'medium', '`High`', or a sentence containing the
    level; common synonyms (easy, hard, complex, …) are mapped onto the
    canonical levels. Raises RuntimeError when no level can be recovered.
    """
    for raw_line in response.splitlines():
        line = raw_line.strip().strip("`\"' .").lower()
        if not line:
            continue
        words: list[str] = re.findall(r"[a-z]+", line)
        for word in words:
            word = _DIFFICULTY_ALIASES.get(word, word)
            if word in DIFFICULTY_LEVELS:
                return word
    raise RuntimeError(f"Ollama returned no difficulty level: {response!r}")


def classify_task_difficulty(
    task_title: str,
    task_prompt: str,
    host: str,
    model: str,
    timeout_seconds: int = 300,
) -> str:
    """Ask Ollama to rate the task's difficulty as low, medium, or high.

    Raises RuntimeError on an unreachable Ollama or an unusable response so
    callers can fall back to their configured defaults.
    """
    prompt = (
        "Rate the difficulty of the coding task below.\n\n"
        "Rules:\n"
        "- low: small mechanical change — config tweaks, renames, docs, "
        "a single-file edit\n"
        "- medium: standard feature work — a few files, straightforward "
        "logic, routine tests\n"
        "- high: complex work — architectural changes, tricky algorithms, "
        "broad refactors, concurrency, security-sensitive code\n"
        "- Output ONLY one word: low, medium, or high\n\n"
        f"Task title: {task_title}\n\n"
        f"Task prompt:\n{task_prompt[:_PROMPT_CONTEXT_MAX_CHARS]}"
    )
    response = _call_ollama(prompt, host, model, timeout_seconds=timeout_seconds)
    return _parse_difficulty_response(response)


def resolve_tier(router_cfg: RouterConfig, difficulty: str) -> RouterTierConfig:
    """Return the tier settings for a difficulty level."""
    if difficulty not in DIFFICULTY_LEVELS:
        raise RuntimeError(
            f"Unknown difficulty level {difficulty!r}. "
            f"Allowed values: {', '.join(DIFFICULTY_LEVELS)}"
        )
    tier: RouterTierConfig = getattr(router_cfg, difficulty)
    return tier


def classify_and_route(
    adapter_name: str,
    task_title: str,
    task_prompt: str,
    router_cfg: RouterConfig,
    host: str,
    model: str,
    timeout_seconds: int = 300,
) -> RoutingDecision:
    """Classify the task's difficulty and resolve tier settings for the adapter.

    Never raises: a classification failure returns source='fallback' with no
    overrides so the run proceeds on the configured defaults.
    """
    try:
        difficulty = classify_task_difficulty(
            task_title, task_prompt, host, model, timeout_seconds=timeout_seconds
        )
    except RuntimeError as exc:
        return RoutingDecision(difficulty="medium", source="fallback", error=str(exc))

    tier = resolve_tier(router_cfg, difficulty)
    if adapter_name == "claude-code":
        return RoutingDecision(
            difficulty=difficulty, source="ollama", claude_model=tier.claude_model
        )
    if adapter_name == "codex":
        return RoutingDecision(
            difficulty=difficulty,
            source="ollama",
            codex_model=tier.codex_model,
            codex_reasoning_effort=tier.codex_reasoning_effort,
        )
    return RoutingDecision(difficulty=difficulty, source="ollama")
