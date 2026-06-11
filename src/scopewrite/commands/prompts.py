"""sw prompts / sw prompt — generate and inspect per-task prompt files."""

from __future__ import annotations

import typer

from scopewrite import console as c
from scopewrite.commands._helpers import require_project_root
from scopewrite.console import console
from scopewrite.planner import (
    is_plan_approved,
    load_scoped_plan,
    load_single_blueprint,
    resolve_scoped_plan_path,
)
from scopewrite.prompt_gen import (
    generate_all_prompts,
    generate_prompt_for_task_id,
    list_generated_prompts,
    load_task_prompt,
    prompts_dir,
)


def cmd_prompts_generate(task_id: str | None = None, plan: str | None = None) -> None:
    """Generate per-task prompt files from task YAML (or plan fallback).

    With plan, generate prompts for a scoped plan's tasks, using only its
    source blueprint as prompt context.
    """
    project_root = require_project_root()

    phases = None
    blueprints = None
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
        if scoped.source_blueprint:
            try:
                blueprints = load_single_blueprint(project_root, scoped.source_blueprint)
            except FileNotFoundError as exc:
                c.error(str(exc))
                raise typer.Exit(1) from exc
        c.rule(f"Generating Task Prompts: {plan_path.name}")
    elif not is_plan_approved(project_root):
        c.error(
            "Plan is not approved yet.\n"
            "Approve it first:  sw plan approve"
        )
        raise typer.Exit(1)
    else:
        c.rule("Generating Task Prompts")

    try:
        if task_id:
            written = [
                generate_prompt_for_task_id(
                    project_root, task_id, phases=phases, blueprints=blueprints
                )
            ]
        else:
            written = generate_all_prompts(project_root, phases=phases, blueprints=blueprints)
    except (RuntimeError, ValueError) as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    out_dir = prompts_dir(project_root).relative_to(project_root)
    for path in written:
        rel = path.relative_to(project_root)
        console.print(f"  [dim green]✓[/dim green]  {rel}")

    console.print()
    c.success(f"{len(written)} prompt file(s) written to {out_dir}/")
    c.muted("Review with: sw prompt show <task-id>   Then: sw run task <task-id>  (or sw run next)")


def cmd_prompts_list() -> None:
    """List all generated task prompt files."""
    project_root = require_project_root()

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
    project_root = require_project_root()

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
