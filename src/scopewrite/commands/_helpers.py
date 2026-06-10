"""Shared helpers for ScopeWrite command modules."""

from __future__ import annotations

from pathlib import Path

import typer

from scopewrite import console as c
from scopewrite.audit import load_latest_audit
from scopewrite.state import find_project_root


def require_project_root() -> Path:
    """Return the project root or exit with a clear error."""
    project_root = find_project_root(Path.cwd())
    if project_root is None:
        c.error("Not inside a ScopeWrite project. Run 'sw init' or 'sw new' first.")
        raise typer.Exit(1)
    return project_root


def require_audit_gate(
    project_root: Path,
    task_id: str,
    *,
    required: bool,
    force: bool,
) -> None:
    """Enforce safety.audit_before_commit_required for a task.

    Blocks (exit 1) when no audit exists or the latest verdict is 'fail',
    unless force is set, in which case a warning is printed instead.
    """
    if not required:
        return
    audit = load_latest_audit(project_root, task_id)
    if audit is None:
        problem = "No audit found"
    elif audit.verdict == "fail":
        problem = f"Latest audit verdict is FAIL ({audit.created_at})"
    else:
        return
    if force:
        c.warn(f"{problem} for task '{task_id}' — proceeding anyway (--force).")
        return
    c.error(
        f"{problem} for task '{task_id}' and safety.audit_before_commit_required is enabled.\n"
        f"Run: sw audit run {task_id}   (or pass --force to override)"
    )
    raise typer.Exit(1)
