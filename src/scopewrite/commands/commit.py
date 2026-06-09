"""sw commit — stage and commit changes for a task with an approval gate."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.auditor import get_git_status
from scopewrite.config import load_config
from scopewrite.git_utils import (
    commit_task,
    default_commit_message,
    generate_commit_message,
    get_task_title,
    git_status_short,
    list_commits,
)
from scopewrite.state import find_project_root


def _require_project() -> Path:
    project_root = find_project_root(Path.cwd())
    if project_root is None:
        c.error("Not inside a ScopeWrite project. Run 'sw init' or 'sw new' first.")
        raise typer.Exit(1)
    return project_root


def cmd_commit_task(task_id: str, message: Optional[str], yes: bool) -> None:
    """Stage and commit all changes for a task."""
    project_root = _require_project()
    cfg = load_config(project_root)

    # Build commit message
    if not message:
        title = get_task_title(project_root, task_id)
        if title is None:
            c.error(f"Task '{task_id}' not found in the database.")
            raise typer.Exit(1)
        if cfg.agent.commit_generator == "ollama":
            try:
                c.muted("Generating commit message with Ollama...")
                message = generate_commit_message(
                    project_root, cfg.agent.ollama_host, cfg.agent.ollama_model
                )
            except RuntimeError as exc:
                c.warn(f"Ollama unavailable — using default message. ({exc})")
                message = default_commit_message(task_id, title)
        else:
            message = default_commit_message(task_id, title)

    # Show what will be committed
    status = git_status_short(project_root)
    if not status:
        c.warn("Working tree is clean — nothing to commit.")
        raise typer.Exit(0)

    c.rule(f"Commit: {task_id}")
    console.print()
    console.print("[heading]Changes to commit[/heading]")
    console.print(status)
    console.print()
    console.print(f"  [dim]Message:[/dim] {message}")
    console.print()

    # Approval gate
    if cfg.safety.require_commit_approval and not yes:
        confirmed = typer.confirm("Commit these changes?", default=True)
        if not confirmed:
            c.muted("Commit cancelled.")
            raise typer.Exit(0)

    try:
        sha = commit_task(project_root, task_id, message)
    except RuntimeError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    sha_display = f" [{sha}]" if sha else ""
    c.success(f"Committed{sha_display}: {message}")
    c.muted("Next: sw run next  or  sw validate run")


def cmd_commit_list() -> None:
    """List all commits recorded by ScopeWrite."""
    project_root = _require_project()

    commits = list_commits(project_root)
    if not commits:
        c.muted("No commits yet. Use 'sw commit task <task-id>' after a task runs.")
        return

    c.rule("Commit History")
    console.print()
    for commit in commits:
        sha_display = f"[dim][{commit['sha']}][/dim]" if commit["sha"] else ""
        ts = commit["created_at"][:19] if commit["created_at"] else "—"
        console.print(
            f"  [bold]{commit['task_id']}[/bold]"
            f"  {sha_display}"
            f"  [dim]{ts}[/dim]"
            f"  {commit['message']}"
        )
    console.print()
    c.muted(f"{len(commits)} commits total")
