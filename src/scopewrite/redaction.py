"""Secret redaction utilities for stored artifacts."""

from __future__ import annotations

import re
from typing import Any

REDACTION_MARKER = "[REDACTED]"
TRANSCRIPT_TRUNCATION_MARKER = "\n[TRANSCRIPT TRUNCATED: exceeded {limit} bytes]"

_SECRET_ENV_NAME = (
    r"(?:"
    r"anthropic_api_key|openai_api_key|aws_secret_access_key|"
    r"(?:\w+_)?(?:api_key|secret_key|access_key|auth_token|private_key|api_token|"
    r"password|passwd|db_url|db_pass(?:word)?|database_url|redis_url|"
    r"jwt_secret|client_secret|encryption_key|signing_key)"
    r")"
)

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Anthropic API keys: sk-ant-...
    (re.compile(r"sk-ant-[A-Za-z0-9\-_]{20,}"), REDACTION_MARKER),
    # OpenAI API keys: sk-proj-... or long sk-...
    (re.compile(r"sk-(?:proj-)?[A-Za-z0-9]{32,}"), REDACTION_MARKER),
    # AWS Access Key IDs
    (re.compile(r"AKIA[A-Z0-9]{16}"), REDACTION_MARKER),
    # GitHub personal access tokens
    (re.compile(r"gh[poshrs]_[A-Za-z0-9]{36,}"), REDACTION_MARKER),
    # Bearer tokens in Authorization headers
    (re.compile(r"(?i)Bearer\s+[A-Za-z0-9\-._~+/]+=*"), f"Bearer {REDACTION_MARKER}"),
    # Database/connection URLs with embedded credentials: scheme://user:pass@host
    (
        re.compile(
            r"(?i)((?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://)"
            r"[^:@\s]+:[^@\s]+@"
        ),
        r"\1" + REDACTION_MARKER + "@",
    ),
    # PEM private key blocks (multiline)
    (
        re.compile(
            r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"
            r"[\s\S]*?"
            r"-----END (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----",
            re.MULTILINE,
        ),
        "[REDACTED PRIVATE KEY]",
    ),
    # Known secret-like env var assignments: NAME=value or NAME: value
    (
        re.compile(
            r"(?i)(" + _SECRET_ENV_NAME + r"\s*[:=]\s*)[\"']?[^\s\"']{4,}[\"']?",
        ),
        r"\1" + REDACTION_MARKER,
    ),
]


def redact(text: str) -> str:
    """Apply all redaction patterns. Returns a copy with secrets replaced."""
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact_mapping(mapping: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``mapping`` with secrets redacted from string values.

    String values are passed through :func:`redact`. Other types are left
    unchanged. Nested dicts are redacted recursively; lists/tuples have their
    string elements redacted. This is intended for structured artifacts such as
    ledger entries where arbitrary kwargs may carry commands or error strings.
    """
    redacted: dict[str, Any] = {}
    for key, value in mapping.items():
        redacted[key] = _redact_value(value)
    return redacted


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return redact_mapping(value)
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item) for item in value)
    return value


def truncate_transcript(text: str, max_bytes: int) -> str:
    """Truncate text to max_bytes (UTF-8), appending a truncation marker."""
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return text
    truncated = encoded[:max_bytes].decode("utf-8", errors="replace")
    return truncated + TRANSCRIPT_TRUNCATION_MARKER.format(limit=max_bytes)
