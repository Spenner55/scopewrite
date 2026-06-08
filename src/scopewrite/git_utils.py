"""Git operations: stage, commit, status, and DB recording."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Optional

from scopewrite.db.schema import connect


def git_status_short(project_root: Path) -> str:
    result = subprocess.run(
        ["git", "status", "--short"],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def git_stage_all(project_root: Path) -> None:
    result = subprocess.run(
        ["git", "add", "-A"],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git add failed:\n{result.stderr}")


def git_commit(project_root: Path, message: str) -> str:
    """Stage all changes and commit. Returns the short SHA."""
    git_stage_all(project_root)
    result = subprocess.run(
        ["git", "commit", "-m", message],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git commit failed:\n{result.stderr}")
    sha = _extract_sha(result.stdout)
    return sha


def _extract_sha(commit_output: str) -> str:
    """Parse short SHA from git commit output like '[branch abc1234] message'."""
    for line in commit_output.splitlines():
        if line.startswith("["):
            parts = line.split()
            if len(parts) >= 2:
                return parts[1].rstrip("]")
    return ""


def commit_task(project_root: Path, task_id: str, message: str) -> str:
    """Commit changes for a task, record in DB. Returns short SHA."""
    sha = git_commit(project_root, message)
    _record_commit(project_root, task_id, message, sha)
    return sha


def _record_commit(project_root: Path, task_id: str, message: str, sha: str) -> None:
    conn = connect(project_root)
    conn.execute(
        "INSERT INTO commits (task_id, message, sha) VALUES (?, ?, ?)",
        (task_id, message, sha),
    )
    conn.commit()
    conn.close()


def list_commits(project_root: Path) -> list[dict]:
    conn = connect(project_root)
    rows = conn.execute(
        "SELECT id, task_id, message, sha, created_at FROM commits ORDER BY id DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_task_title(project_root: Path, task_id: str) -> Optional[str]:
    conn = connect(project_root)
    row = conn.execute(
        "SELECT title FROM tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    conn.close()
    return row["title"] if row else None


def default_commit_message(task_id: str, task_title: str) -> str:
    return f"feat({task_id}): {task_title}"
