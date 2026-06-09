"""Task audit: git diff display and transcript retrieval."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Optional

from scopewrite.runner import transcripts_dir


def get_git_diff_stat(project_root: Path) -> str:
    result = subprocess.run(
        ["git", "diff", "--stat", "HEAD"],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git diff --stat failed (not inside a git repo?):\n{result.stderr.strip()}"
        )
    return result.stdout.strip() or "(no uncommitted changes)"


def get_git_diff(project_root: Path) -> str:
    result = subprocess.run(
        ["git", "diff", "HEAD"],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git diff failed (not inside a git repo?):\n{result.stderr.strip()}"
        )
    return result.stdout or "(no uncommitted changes)"


def get_git_status(project_root: Path) -> str:
    result = subprocess.run(
        ["git", "status", "--short"],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git status failed (not inside a git repo?):\n{result.stderr.strip()}"
        )
    return result.stdout.strip() or "(working tree clean)"


def get_last_transcript(project_root: Path, task_id: str) -> Optional[str]:
    """Return the content of the most recent transcript for a task, or None."""
    t_dir = transcripts_dir(project_root) / task_id
    if not t_dir.exists():
        return None
    transcripts = sorted(t_dir.glob("*.txt"), reverse=True)
    if not transcripts:
        return None
    return transcripts[0].read_text(encoding="utf-8")
