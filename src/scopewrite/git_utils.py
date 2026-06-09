"""Git operations: stage, commit, status, and DB recording."""

from __future__ import annotations

import json
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from scopewrite.db.schema import connect

# Paths that should not land in a commit without deliberate intent.
# blueprints/, plan.yml, and intake.yml are source-controlled planning artifacts.
_LOCAL_STATE_GLOBS = (
    ".scopewrite/state.db",
    ".scopewrite/transcripts/",
    ".scopewrite/prompts/",
)


@dataclass
class GitStatusSummary:
    staged: list[str] = field(default_factory=list)
    unstaged: list[str] = field(default_factory=list)
    untracked: list[str] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(self.staged or self.unstaged or self.untracked)

    def local_state_files(self) -> list[str]:
        """Return any files that match known ScopeWrite local-state paths."""
        all_files = self.staged + self.unstaged + self.untracked
        return [
            f for f in all_files
            if any(f == pat or f.startswith(pat) for pat in _LOCAL_STATE_GLOBS)
        ]


def git_status_detailed(project_root: Path) -> GitStatusSummary:
    """Return a categorised view of staged, unstaged, and untracked files."""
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
    summary = GitStatusSummary()
    for line in result.stdout.splitlines():
        if len(line) < 3:
            continue
        x, y = line[0], line[1]
        path = line[3:]
        if " -> " in path:
            path = path.split(" -> ")[-1]
        if x == "?" and y == "?":
            summary.untracked.append(path)
        else:
            if x != " ":
                summary.staged.append(path)
            if y not in (" ", "?"):
                summary.unstaged.append(path)
    return summary


def is_working_tree_clean(project_root: Path) -> bool:
    """Return True when the working tree has no modified, staged, untracked, or deleted files."""
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            return False
        return result.stdout.strip() == ""
    except OSError:
        return False


def get_working_tree_changes(project_root: Path) -> list[str]:
    """Return the file paths reported by git status --porcelain.

    For renamed files the destination path is returned. Returns an empty list
    on git command failure.
    """
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            return []
    except OSError:
        return []

    paths: list[str] = []
    for line in result.stdout.splitlines():
        if len(line) < 3:
            continue
        path = line[3:]
        if " -> " in path:
            path = path.split(" -> ")[-1]
        paths.append(path)
    return paths


def git_status_short(project_root: Path) -> str:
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


def list_commits(project_root: Path) -> list[dict[str, Any]]:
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


def _call_ollama(prompt: str, host: str, model: str) -> str:
    """Blocking Ollama call. Returns the response text."""
    url = f"{host.rstrip('/')}/api/generate"
    payload = json.dumps({"model": model, "prompt": prompt, "stream": False}).encode()
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
            return str(data.get("response", "")).strip()
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Cannot reach Ollama at {host}.\n"
            "Make sure Ollama is running: ollama serve"
        ) from exc


def generate_commit_message(project_root: Path, host: str, model: str) -> str:
    """Ask Ollama to write a conventional commit message from the current git diff."""
    status = subprocess.run(
        ["git", "status", "--short"],
        cwd=str(project_root), capture_output=True, text=True,
    ).stdout.strip()

    diff = subprocess.run(
        ["git", "diff", "HEAD"],
        cwd=str(project_root), capture_output=True, text=True,
    ).stdout[:3000]

    prompt = (
        "Write a git commit message for these changes.\n\n"
        "Rules:\n"
        "- One line only, no newlines\n"
        "- Format: type(scope): description\n"
        "- Types: feat, fix, refactor, docs, test, chore\n"
        "- Description is lowercase, imperative, max 72 chars total\n"
        "- Output ONLY the commit message line, nothing else\n\n"
        f"Git status:\n{status}\n\n"
        f"Diff:\n{diff}"
    )
    return _call_ollama(prompt, host, model)
