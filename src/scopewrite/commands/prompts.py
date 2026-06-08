"""sw prompts — generate and inspect per-task prompt files."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.planner import is_plan_approved
from scopewrite.prompt_gen import (
    generate_all_prompts,
    list_generated_prompts,
    load_task_prompt,
    prompts_dir,
)
from scopewrite.state import STATE_DIR, find_project_root


def cmd_prompts_generate() -> None:
    """Generate per-task prompt files from the approved plan."""
    project_root = find_project_root(Path.cwd())
    if project_root is None:
        c.error("Not inside a ScopeWrite project. Run 'sw init' or 'sw new' first.")
        raise typer.Exit(1)

    if not is_plan_approved(project_root):
        c.error(
            "Plan is not approved yet.\n"
            "Approve it first:  sw plan approve"
        )
        raise typer.Exit(1)

    c.rule("Generating Task Prompts")

    try:
        written = generate_all_prompts(project_root)
    except RuntimeError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    out_dir = prompts_dir(project_root).relative_to(project_root)
    for path in written:
        rel = path.relative_to(project_root)
        console.print(f"  [dim green]✓[/dim green]  {rel}")

    console.print()
    c.success(f"{len(written)} prompt files written to {out_dir}/")
    c.muted("Next: sw prompts list  or  sw prompts show <task-id>")


def cmd_prompts_list() -> None:
    """List all generated task prompt files."""
    project_root = find_project_root(Path.cwd())
    if project_root is None:
        c.error("Not inside a ScopeWrite project.")
        raise typer.Exit(1)

    entries = list_generated_prompts(project_root)
    if not entries:
        c.muted("No prompts generated yet. Run 'sw prompts generate' first.")
        return

    c.rule("Task Prompts")
    console.print()
    current_phase = None
    for phase_id, task_id, path in entries:
        if phase_id != current_phase:
            console.print(f"[bold cyan]{phase_id}[/bold cyan]")
            current_phase = phase_id
        rel = path.relative_to(project_root)
        console.print(f"  [dim]{task_id}[/dim]  → {rel}")
    console.print()
    c.muted(f"{len(entries)} prompts total")


def cmd_prompts_show(task_id: str) -> None:
    """Print the prompt for a specific task."""
    project_root = find_project_root(Path.cwd())
    if project_root is None:
        c.error("Not inside a ScopeWrite project.")
        raise typer.Exit(1)

    entries = list_generated_prompts(project_root)
    if not entries:
        c.muted("No prompts generated yet. Run 'sw prompts generate' first.")
        raise typer.Exit(1)

    match = next(
        ((phase_id, tid, path) for phase_id, tid, path in entries if tid == task_id),
        None,
    )
    if match is None:
        c.error(f"No prompt found for task '{task_id}'.")
        c.muted(f"Available: {', '.join(tid for _, tid, _ in entries)}")
        raise typer.Exit(1)

    phase_id, tid, path = match
    content = load_task_prompt(project_root, phase_id, tid)
    if content is None:
        c.error(f"Prompt file missing: {path}")
        raise typer.Exit(1)

    console.print(content)
