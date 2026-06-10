"""Non-mutating commit message generation — saves artifact, never commits."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from scopewrite.git_utils import default_commit_message, generate_commit_message, get_task_title
from scopewrite.ledger import record as _ledger_record
from scopewrite.state import STATE_DIR

_COMMIT_MESSAGES_SUBDIR = "commit-messages"


@dataclass
class CommitMsgResult:
    task_id: str
    message: str
    artifact_path: str
    created_at: str
    source: str  # "ollama" | "default"


def commit_messages_dir(project_root: Path) -> Path:
    return project_root / STATE_DIR / _COMMIT_MESSAGES_SUBDIR


def generate_and_save_commit_msg(
    project_root: Path,
    task_id: str,
    ollama_host: str = "http://localhost:11434",
    ollama_model: str = "mistral",
    ollama_timeout_seconds: int = 300,
    use_ollama: bool = True,
) -> CommitMsgResult:
    """Generate a commit message and save it to .scopewrite/commit-messages/<task-id>.txt.

    Never stages files or runs git commit — purely read + write artifact.
    """
    title = get_task_title(project_root, task_id)
    if title is None:
        raise ValueError(f"Task '{task_id}' not found.")

    source = "default"
    if use_ollama:
        try:
            message = generate_commit_message(
                project_root,
                ollama_host,
                ollama_model,
                timeout_seconds=ollama_timeout_seconds,
            )
            source = "ollama"
        except RuntimeError:
            message = default_commit_message(task_id, title)
    else:
        message = default_commit_message(task_id, title)

    out_dir = commit_messages_dir(project_root)
    out_dir.mkdir(parents=True, exist_ok=True)
    artifact_path = out_dir / f"{task_id}.txt"
    artifact_path.write_text(message + "\n", encoding="utf-8")

    rel_path = str(artifact_path.relative_to(project_root))
    created_at = datetime.now(timezone.utc).isoformat()

    _ledger_record(
        project_root,
        "commit_msg_generated",
        task_id=task_id,
        source=source,
        artifact_path=rel_path,
    )

    return CommitMsgResult(
        task_id=task_id,
        message=message,
        artifact_path=rel_path,
        created_at=created_at,
        source=source,
    )


def load_commit_msg(project_root: Path, task_id: str) -> str | None:
    """Return the saved commit message for a task, or None if not yet generated."""
    path = commit_messages_dir(project_root) / f"{task_id}.txt"
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8").strip()
