"""sw commit — stage and commit changes for a task with an approval gate."""

from __future__ import annotations

import fnmatch
from pathlib import Path
from typing import Optional

import typer

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.commands._helpers import require_audit_gate, require_project_root
from scopewrite.config import load_config
from scopewrite.git_utils import (
    GitStatusSummary,
    commit_task,
    default_commit_message,
    generate_commit_message,
    get_task_title,
    git_status_detailed,
    is_local_state_path,
    list_commits,
)
from scopewrite.tasks import load_task


def _matches_any(path: str, patterns: list[str]) -> bool:
    """Match a path against task file patterns (full path, basename, or dir prefix)."""
    basename = Path(path).name
    for pattern in patterns:
        if pattern.endswith("/") and path.startswith(pattern):
            return True
        if fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(basename, pattern):
            return True
    return False


def _print_file_list(heading: str, files: list[str], style: str) -> None:
    if not files:
        return
    console.print(f"  [bold {style}]{heading}[/bold {style}]")
    for f in files:
        console.print(f"    [{style}]{f}[/{style}]")


def cmd_commit_task(
    task_id: str,
    message: Optional[str],
    yes: bool,
    force: bool = False,
    include_state: bool = False,
) -> None:
    """Stage and commit changes for a task, scoped to the task's file contract."""
    project_root = require_project_root()
    cfg = load_config(project_root)

    # Always verify the task exists, even when a custom message is supplied.
    title = get_task_title(project_root, task_id)
    if title is None:
        c.error(f"Task '{task_id}' not found in the database.")
        raise typer.Exit(1)

    require_audit_gate(
        project_root,
        task_id,
        required=cfg.safety.audit_before_commit_required,
        force=force,
    )

    # Build commit message
    if not message:
        if cfg.agent.commit_generator == "ollama":
            try:
                c.muted("Generating commit message with Ollama...")
                message = generate_commit_message(
                    project_root,
                    cfg.agent.ollama_host,
                    cfg.agent.ollama_model,
                    timeout_seconds=cfg.agent.ollama_timeout_seconds,
                )
            except RuntimeError as exc:
                c.warn(f"Ollama unavailable — using default message. ({exc})")
                message = default_commit_message(task_id, title)
        else:
            message = default_commit_message(task_id, title)

    try:
        summary: GitStatusSummary = git_status_detailed(project_root)
    except RuntimeError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    if not summary.has_changes:
        c.warn("Working tree is clean — nothing to commit.")
        raise typer.Exit(0)

    # Scope the commit to the task's file contract.
    all_changed: list[str] = []
    for f in summary.staged + summary.unstaged + summary.untracked:
        if f not in all_changed:
            all_changed.append(f)

    task_file = load_task(project_root, task_id)

    files_to_commit = list(all_changed)
    out_of_scope: list[str] = []
    if task_file and task_file.allowed_files:
        files_to_commit = [
            f for f in files_to_commit if _matches_any(f, task_file.allowed_files)
        ]
        out_of_scope = [f for f in all_changed if f not in files_to_commit]

    excluded_state: list[str] = []
    if not include_state:
        excluded_state = [f for f in files_to_commit if is_local_state_path(f)]
        files_to_commit = [f for f in files_to_commit if f not in excluded_state]

    # Forbidden-file changes block the commit outright — this is the audit's
    # fail condition and must hold at the commit gate too.
    if task_file and task_file.forbidden_files:
        forbidden = [
            f for f in files_to_commit if _matches_any(f, task_file.forbidden_files)
        ]
        if forbidden:
            c.error(
                f"Refusing to commit: changes touch files forbidden by task '{task_id}':"
            )
            for f in forbidden:
                console.print(f"    [red]{f}[/red]")
            c.muted("Revert these changes or update the task's forbidden_files contract.")
            raise typer.Exit(1)

    if not files_to_commit:
        c.warn("Nothing to commit for this task after exclusions.")
        _print_file_list("Excluded (ScopeWrite local state):", excluded_state, "dim")
        _print_file_list("Out of task scope (allowed_files):", out_of_scope, "dim")
        raise typer.Exit(0)

    c.rule(f"Commit: {task_id}")
    console.print()
    console.print("[heading]Files to commit[/heading]")
    _print_file_list("Will be committed:", files_to_commit, "green")
    _print_file_list(
        "Excluded from this commit (local state; use --include-state to include):",
        excluded_state,
        "dim",
    )
    _print_file_list(
        "Out of task scope (not in allowed_files; left uncommitted):",
        out_of_scope,
        "yellow",
    )
    console.print()

    console.print(f"  [dim]Message:[/dim] {message}")
    console.print()

    # Approval gate
    if cfg.safety.require_commit_approval and not yes:
        confirmed = typer.confirm(
            f"Stage {len(files_to_commit)} file(s) and commit?", default=True
        )
        if not confirmed:
            c.muted("Commit cancelled.")
            raise typer.Exit(0)

    try:
        sha = commit_task(project_root, task_id, message, paths=files_to_commit)
    except RuntimeError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    sha_display = f" \\[{sha}]" if sha else ""
    c.success(f"Committed{sha_display}: {message}")
    c.muted("Next: sw run next   (or sw status to review progress)")


def cmd_commit_list() -> None:
    """List all commits recorded by ScopeWrite."""
    project_root = require_project_root()

    commits = list_commits(project_root)
    if not commits:
        c.muted("No commits yet. Use 'sw commit task <task-id>' after a task runs.")
        return

    c.rule("Commit History")
    console.print()
    for commit in commits:
        sha_display = f"[dim]\\[{commit['sha']}][/dim]" if commit["sha"] else ""
        ts = commit["created_at"][:19] if commit["created_at"] else "—"
        console.print(
            f"  [bold]{commit['task_id']}[/bold]"
            f"  {sha_display}"
            f"  [dim]{ts}[/dim]"
            f"  {commit['message']}"
        )
    console.print()
    c.muted(f"{len(commits)} commits total")
