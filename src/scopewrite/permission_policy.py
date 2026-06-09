"""Deterministic command permission policy for ScopeWrite-owned execution paths."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

PolicyVerdict = Literal["allow", "ask", "block"]


@dataclass(frozen=True)
class PolicyDecision:
    verdict: PolicyVerdict
    reason: str
    command: str


class CommandBlockedError(RuntimeError):
    """Raised when a command matches a BLOCK rule in the permission policy."""

    def __init__(self, decision: PolicyDecision) -> None:
        self.decision = decision
        super().__init__(
            f"Command blocked by permission policy ({decision.reason}): {decision.command!r}"
        )


# ---------------------------------------------------------------------------
# Rule tables — evaluated top-to-bottom; first match wins within each tier.
# BLOCK is checked before ASK. Unmatched commands are ALLOW.
# ---------------------------------------------------------------------------

# fmt: off
_BLOCK_RULES: list[tuple[re.Pattern[str], str]] = [
    # Remote code execution via pipe to shell
    (re.compile(r"curl\b.+\|\s*(ba)?sh\b", re.IGNORECASE),
     "remote code execution via curl|sh"),
    (re.compile(r"wget\b.+\|\s*(ba)?sh\b", re.IGNORECASE),
     "remote code execution via wget|sh"),

    # Git force push (corrupts shared history)
    (re.compile(r"\bgit\s+push\b.*(\s-f\b|\s--force\b)", re.IGNORECASE),
     "git force push"),

    # Catastrophic deletions of root / home directories
    (re.compile(r"\brm\b.*-[a-z]*r[a-z]*\s+(\/\.?\s*$|\/\*|\~\/?\.?\s*$|\$HOME\/?)", re.IGNORECASE),
     "recursive deletion of root or home path"),

    # Disk / filesystem destruction
    (re.compile(r"\b(mkfs|fdisk|parted)\b", re.IGNORECASE), "filesystem/disk destructive operation"),
    (re.compile(r"\bdd\s+if=", re.IGNORECASE), "raw disk copy (dd)"),

    # Infrastructure / cluster destruction
    (re.compile(r"\bterraform\s+destroy\b", re.IGNORECASE), "terraform destroy"),
    (re.compile(r"\bkubectl\s+(delete|drain)\b", re.IGNORECASE), "kubectl destructive operation"),

    # SQL-level destructive statements
    (re.compile(r"\bDROP\s+(DATABASE|TABLE|SCHEMA)\b", re.IGNORECASE), "SQL DROP statement"),

    # Fork bomb pattern
    (re.compile(r":\(\)\s*\{.*:\s*\|"), "fork bomb"),
]

_ASK_RULES: list[tuple[re.Pattern[str], str]] = [
    # Secret / environment exposure
    (re.compile(r"\bprintenv\b", re.IGNORECASE), "prints environment variables (possible secret exposure)"),
    (re.compile(r"\bcat\b.*\.env\b", re.IGNORECASE), "reads .env file (possible secret exposure)"),

    # Package installation (modifies runtime environment)
    (re.compile(r"\b(pip3?|uv\s+pip)\s+install\b", re.IGNORECASE), "Python package install"),
    (re.compile(r"\bnpm\s+(install|ci)\b", re.IGNORECASE), "npm package install"),
    (re.compile(r"\byarn\s+(install|add)\b", re.IGNORECASE), "yarn package install"),
    (re.compile(r"\b(apt-get|apt)\s+install\b", re.IGNORECASE), "apt package install"),
    (re.compile(r"\bbrew\s+install\b", re.IGNORECASE), "brew package install"),
    (re.compile(r"\bcargo\s+install\b", re.IGNORECASE), "cargo package install"),

    # Elevated privileges
    (re.compile(r"\bsudo\b"), "sudo (elevated privileges)"),

    # File permission / ownership changes
    (re.compile(r"\b(chmod|chown)\b"), "file permission or ownership change"),

    # Network fetch (without shell pipe — already blocked above if piped)
    (re.compile(r"\b(curl|wget)\b"), "network fetch"),
]
# fmt: on


def check_command(cmd: str) -> PolicyDecision:
    """Classify a shell command string as allow/ask/block.

    Verdict semantics:
      block — must not run; caller should raise or abort.
      ask   — elevated concern; caller should warn or require explicit confirmation.
      allow — no policy rule matched; safe to proceed.
    """
    for pattern, reason in _BLOCK_RULES:
        if pattern.search(cmd):
            return PolicyDecision(verdict="block", reason=reason, command=cmd)

    for pattern, reason in _ASK_RULES:
        if pattern.search(cmd):
            return PolicyDecision(verdict="ask", reason=reason, command=cmd)

    return PolicyDecision(verdict="allow", reason="no policy rule matched", command=cmd)
