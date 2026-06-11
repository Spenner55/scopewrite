"""Append-only task lifecycle event ledger writing .scopewrite/history.jsonl."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from scopewrite.redaction import redact_mapping
from scopewrite.state import STATE_DIR

_HISTORY_FILE = "history.jsonl"


def history_path(project_root: Path) -> Path:
    return project_root / STATE_DIR / _HISTORY_FILE


def record(
    project_root: Path,
    event: str,
    *,
    task_id: Optional[str] = None,
    artifact_path: Optional[str] = None,
    **extra: Any,
) -> None:
    """Append one event line to history.jsonl.

    Never raises — I/O errors are silently swallowed so a ledger write never
    breaks the main command flow.
    """
    entry: dict[str, Any] = {
        "event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if task_id is not None:
        entry["task_id"] = task_id
    if artifact_path is not None:
        entry["artifact_path"] = artifact_path
    entry.update(extra)
    entry = redact_mapping(entry)
    try:
        path = history_path(project_root)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError:
        pass


def load_history(
    project_root: Path,
    task_id: Optional[str] = None,
    limit: Optional[int] = None,
) -> list[dict[str, Any]]:
    """Return events from history.jsonl, oldest first.

    Filters by task_id when provided. Returns the last `limit` events when set.
    Returns [] if the file does not exist or is empty.
    """
    path = history_path(project_root)
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if task_id is not None and entry.get("task_id") != task_id:
            continue
        events.append(entry)
    if limit is not None:
        events = events[-limit:]
    return events
