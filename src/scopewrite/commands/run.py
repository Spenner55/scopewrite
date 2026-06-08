"""sw run — execute tasks using agent adapters."""

from __future__ import annotations

from pathlib import Path

import typer

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.planner import is_plan_approved
from scopewrite.runner import find_next_task, list_runs, run_task
from scopewrite.state import find_project_root


def _require_project() -> Path:
    project_root = find_project_root(Path.cwd())
    if project_root is None:
        c.error("Not inside a ScopeWrite project. Run 'sw init' or 'sw new' first.")
        raise typer.Exit(1)
    return project_root


def _require_approved_plan(project_root: Path) -> None:
    if not is_plan_approved(project_root):
        c.error(
            "Plan is not approved yet.\n"
            "Approve it first:  sw plan approve"
        )
        raise typer.Exit(1)


def cmd_run_task(task_id: str, adapter: str) -> None:
    """Execute a specific task using an agent adapter."""
    project_root = _require_project()
    _require_approved_plan(project_root)

    c.rule(f"Running Task: {task_id}")
    console.print(f"  [dim]Agent:[/dim] {adapter}")
    console.print()

    try:
        exit_code = run_task(project_root, task_id, adapter_name=adapter)
    except RuntimeError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    console.print()
    if exit_code == 0:
        c.success(f"Task {task_id} completed successfully.")
        c.muted("Next: sw run next  or  sw run list")
    else:
        c.error(f"Task {task_id} exited with code {exit_code}.")
        raise typer.Exit(exit_code)


def cmd_run_next(adapter: str) -> None:
    """Execute the next pending task."""
    project_root = _require_project()
    _require_approved_plan(project_root)

    task_id = find_next_task(project_root)
    if task_id is None:
        c.success("All tasks are complete — nothing left to run.")
        return

    console.print(f"[dim]Next task:[/dim] [bold]{task_id}[/bold]")
    console.print()
    cmd_run_task(task_id, adapter)


def cmd_run_list() -> None:
    """Show run history."""
    project_root = _require_project()

    runs = list_runs(project_root)
    if not runs:
        c.muted("No runs yet. Use 'sw run task <task-id>' to start.")
        return

    c.rule("Run History")
    console.print()
    for run in runs:
        status_color = {
            "done": "green",
            "failed": "red",
            "running": "yellow",
            "pending": "dim",
        }.get(run["status"], "white")
        exit_info = (
            f"  [dim](exit {run['exit_code']})[/dim]"
            if run["exit_code"] is not None
            else ""
        )
        started = run["started_at"][:19] if run["started_at"] else "—"
        console.print(
            f"  [bold]{run['task_id']}[/bold]"
            f"  [{status_color}]{run['status']}[/{status_color}]{exit_info}"
            f"  [dim]{started}[/dim]"
            f"  [dim]{run['agent']}[/dim]"
        )
    console.print()
    c.muted(f"{len(runs)} runs total")
