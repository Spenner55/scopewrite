"""sw commit — stage and commit changes for a task with an approval gate."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.config import load_config
from scopewrite.git_utils import (
    GitStatusSummary,
    commit_task,
    default_commit_message,
    generate_commit_message,
    get_task_title,
    git_status_detailed,
    list_commits,
)
from scopewrite.state import find_project_root


def _require_project() -> Path:
    project_root = find_project_root(Path.cwd())
    if project_root is None:
        c.error("Not inside a ScopeWrite project. Run 'sw init' or 'sw new' first.")
        raise typer.Exit(1)
    return project_root


def _print_status_summary(summary: GitStatusSummary) -> None:
    if summary.staged:
        console.print("  [bold green]Staged:[/bold green]")
        for f in summary.staged:
            console.print(f"    [green]{f}[/green]")
    if summary.unstaged:
        console.print("  [bold yellow]Unstaged (will be staged by git add -A):[/bold yellow]")
        for f in summary.unstaged:
            console.print(f"    [yellow]{f}[/yellow]")
    if summary.untracked:
        console.print("  [bold dim]Untracked (will be staged by git add -A):[/bold dim]")
        for f in summary.untracked:
            console.print(f"    [dim]{f}[/dim]")


def cmd_commit_task(task_id: str, message: Optional[str], yes: bool) -> None:
    """Stage and commit all changes for a task."""
    project_root = _require_project()
    cfg = load_config(project_root)

    # Always verify the task exists, even when a custom message is supplied.
    title = get_task_title(project_root, task_id)
    if title is None:
        c.error(f"Task '{task_id}' not found in the database.")
        raise typer.Exit(1)

    # Build commit message
    if not message:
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

    # Show a detailed breakdown of what will be committed.
    try:
        summary = git_status_detailed(project_root)
    except RuntimeError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    if not summary.has_changes:
        c.warn("Working tree is clean — nothing to commit.")
        raise typer.Exit(0)

    c.rule(f"Commit: {task_id}")
    console.print()
    console.print("[heading]Changes to commit[/heading]")
    _print_status_summary(summary)
    console.print()

    # Warn about local state files that should not normally be committed.
    state_files = summary.local_state_files()
    if state_files:
        c.warn(
            "The following ScopeWrite state files would be committed. "
            "Consider adding them to .gitignore:"
        )
        for f in state_files:
            console.print(f"    [yellow]{f}[/yellow]")
        console.print()

    console.print(f"  [dim]Message:[/dim] {message}")
    console.print()

    # Approval gate
    if cfg.safety.require_commit_approval and not yes:
        confirmed = typer.confirm("Stage all changes and commit?", default=True)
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
