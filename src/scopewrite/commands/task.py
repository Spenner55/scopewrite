"""sw task — create, list, show, and approve first-class task YAML files."""

from __future__ import annotations

from typing import Optional

import typer
import yaml

from pathlib import Path

from scopewrite import console as c
from scopewrite.commands._helpers import require_project_root
from scopewrite.console import console
from scopewrite.git_utils import git_commit_paths_if_changed
from scopewrite.planner import (
    is_plan_approved,
    list_scoped_plans,
    load_plan,
    load_scoped_plan,
    resolve_scoped_plan_path,
)
from scopewrite.scanner import load_scan_result
from scopewrite.state import STATE_DIR
from scopewrite.tasks import (
    approve_task,
    create_tasks_from_plan,
    list_tasks,
    load_task,
    task_file_path,
)


def cmd_task_create(task_id: Optional[str] = None, plan: Optional[str] = None) -> None:
    """Create task YAML files from the approved plan (or a scoped plan via --plan)."""
    project_root = require_project_root()

    if plan:
        try:
            plan_path = resolve_scoped_plan_path(project_root, plan)
            scoped = load_scoped_plan(plan_path)
        except (FileNotFoundError, ValueError) as exc:
            c.error(str(exc))
            raise typer.Exit(1) from exc

        if not scoped.approved:
            rel = plan_path.relative_to(project_root)
            c.error(
                f"Scoped plan '{rel}' is not approved yet.\n"
                f"Approve it first:  sw plan approve --plan {rel}"
            )
            raise typer.Exit(1)

        phases = scoped.phases
        if not phases:
            c.error(f"Scoped plan '{plan_path.name}' is empty.")
            raise typer.Exit(1)
    else:
        if not is_plan_approved(project_root):
            c.error(
                "No approved plan found.\n"
                "Generate a plan first:  sw plan generate\n"
                "Then approve it:        sw plan approve"
            )
            raise typer.Exit(1)

        phases = load_plan(project_root) or []
        if not phases:
            c.error("Plan is empty. Run 'sw plan generate' first.")
            raise typer.Exit(1)

    if task_id:
        all_ids = {t.id for ph in phases for t in ph.tasks}
        if task_id not in all_ids:
            c.error(f"Task '{task_id}' not found in plan.")
            raise typer.Exit(1)

    scan_result = load_scan_result(project_root)

    created, skipped = create_tasks_from_plan(
        project_root, phases, scan_result=scan_result, only_task_id=task_id
    )

    if created:
        c.rule("Task Files Created")
        for task in created:
            path = task_file_path(project_root, task.id)
            console.print(
                f"  [bold cyan]{task.id}[/bold cyan]  {task.title}"
                f"  [dim]→ {path.relative_to(project_root)}[/dim]"
            )
        console.print()
        c.success(f"Created {len(created)} task file(s).")
    else:
        c.muted("No new task files created.")

    if skipped:
        c.muted(f"Skipped {len(skipped)} existing: {', '.join(skipped)}")

    if created:
        _auto_commit(project_root, "Task files added", [f"{STATE_DIR}/tasks"])
        c.muted("\nEdit task files to add goals, allowed/forbidden files, and audit checklist.")
        c.muted("Then run:  sw task approve <task-id>")


def cmd_task_list() -> None:
    """List all task YAML files and their status."""
    project_root = require_project_root()

    tasks = list_tasks(project_root)
    if not tasks:
        c.muted("No task files found. Run 'sw task create' to generate them from the plan.")
        return

    c.rule("Tasks")
    console.print()

    current_phase = None
    for task in tasks:
        if task.phase_id != current_phase:
            current_phase = task.phase_id
            console.print(f"  [bold]{task.phase_id}[/bold]")

        approved_label = "[green]approved[/green]" if task.approved else "[dim]pending[/dim]"
        status_label = f"[dim]{task.status}[/dim]"
        console.print(
            f"    [bold cyan]{task.id}[/bold cyan]  {task.title}"
            f"  {approved_label}  {status_label}"
        )

    console.print()
    approved_count = sum(1 for t in tasks if t.approved)
    c.muted(f"{len(tasks)} tasks, {approved_count} approved.")


def cmd_task_show(task_id: str) -> None:
    """Print the task YAML for a specific task ID."""
    project_root = require_project_root()

    task = load_task(project_root, task_id)
    if task is None:
        c.error(
            f"Task file for '{task_id}' not found.\n"
            "Run 'sw task create' to generate task files from the plan."
        )
        raise typer.Exit(1)

    c.rule(f"Task: {task_id}")
    console.print()
    console.print(yaml.dump(task.to_dict(), default_flow_style=False, sort_keys=False))


def cmd_task_approve(task_id: Optional[str], all_tasks: bool = False) -> None:
    """Mark one task (or all tasks with --all) as approved, unlocking them for agent execution."""
    project_root = require_project_root()

    if all_tasks:
        tasks = list_tasks(project_root)
        if not tasks:
            c.warn("No task files found. Run 'sw task create' to generate them from the plan.")
            raise typer.Exit(1)

        pending = [t for t in tasks if not t.approved]
        if not pending:
            c.muted("All tasks are already approved.")
            return

        for task in pending:
            approve_task(project_root, task.id)
            c.success(f"Task '{task.id}' approved: {task.title}")

        console.print()
        c.info(f"{len(pending)} task(s) approved.")
        _auto_commit(project_root, "Tasks approved", [f"{STATE_DIR}/tasks"])
        c.muted("Next: sw prompts generate   then  sw run")
        return

    if not task_id:
        c.error("Provide a task ID or use --all.")
        raise typer.Exit(1)

    try:
        task = approve_task(project_root, task_id)
    except FileNotFoundError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    c.success(f"Task '{task_id}' approved: {task.title}")
    _auto_commit(project_root, f"Task approved: {task_id}", [f"{STATE_DIR}/tasks"])
    prompts_cmd = f"sw prompts generate {task_id}"
    scoped_rel = _scoped_plan_for_task(project_root, task_id)
    if scoped_rel is not None:
        prompts_cmd += f" --plan {scoped_rel}"
    c.muted(f"Next: {prompts_cmd}   then  sw run task {task_id}")


def _scoped_plan_for_task(project_root: Path, task_id: str) -> Optional[Path]:
    """Relative path of the scoped plan containing task_id, or None for main-plan tasks."""
    phases = load_plan(project_root) or []
    if any(t.id == task_id for ph in phases for t in ph.tasks):
        return None
    for scoped in list_scoped_plans(project_root):
        if any(t.id == task_id for ph in scoped.phases for t in ph.tasks):
            return scoped.path.relative_to(project_root)
    return None


def _auto_commit(project_root: Path, message: str, paths: list[str]) -> None:
    try:
        sha = git_commit_paths_if_changed(project_root, paths, message)
    except RuntimeError as exc:
        c.warn(f"Automatic git commit failed: {exc}")
        return

    if sha:
        c.success(f"Committed: {message} \\[{sha}]")
    else:
        c.muted("No git changes to commit.")
