"""sw plan — generate, list, and approve the implementation plan."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from scopewrite import console as c
from scopewrite.blueprint import BLUEPRINT_SPECS
from scopewrite.config import load_config
from scopewrite.console import console
from scopewrite.planner import (
    approve_plan,
    is_plan_approved,
    load_approved_blueprints,
    load_plan,
    parse_plan,
    save_plan,
    stream_plan,
)
from scopewrite.commands._helpers import require_project_root
from scopewrite.git_utils import git_commit_paths_if_changed
from scopewrite.state import STATE_DIR


def cmd_plan_generate(generator: Optional[str] = None) -> None:
    """Generate an implementation plan from approved blueprints."""
    project_root = require_project_root()

    blueprints = load_approved_blueprints(project_root)
    if not blueprints:
        c.error(
            "No approved blueprints found.\n"
            "Generate blueprints first:  sw blueprint generate\n"
            "Then approve them:          sw blueprint approve --all"
        )
        raise typer.Exit(1)

    cfg = load_config(project_root)
    resolved_generator = generator or cfg.agent.plan_generator

    total = len(BLUEPRINT_SPECS)
    approved = len(blueprints)
    c.rule("Generating Implementation Plan")
    c.info(f"Generator: {resolved_generator}")
    if resolved_generator == "anthropic":
        c.info(f"Model: {cfg.agent.plan_anthropic_model}")
    elif resolved_generator == "ollama":
        c.info(f"Model: {cfg.agent.ollama_model}  Host: {cfg.agent.ollama_host}")
    c.info(f"Blueprints: {approved}/{total} approved")
    console.print()

    model = cfg.agent.plan_anthropic_model if resolved_generator == "anthropic" else None

    content_parts: list[str] = []
    try:
        for chunk in stream_plan(
            blueprints,
            project_root,
            generator=resolved_generator,
            agent_cfg=cfg.agent,
            model=model,
            max_tokens=cfg.anthropic.max_tokens,
        ):
            print(chunk, end="", flush=True)
            content_parts.append(chunk)
    except RuntimeError as exc:
        print()
        c.error(str(exc))
        raise typer.Exit(1) from exc

    print()
    raw_yaml = "".join(content_parts)

    try:
        phases = parse_plan(raw_yaml)
    except (ValueError, Exception) as exc:
        c.error(f"Failed to parse plan from output: {exc}")
        c.muted("Raw output saved for debugging — retry 'sw plan generate'.")
        (project_root / STATE_DIR / "plan-raw.txt").write_text(raw_yaml, encoding="utf-8")
        raise typer.Exit(1) from exc

    plan_path = save_plan(project_root, phases)
    console.print()

    c.rule("Plan Summary")
    task_total = sum(len(ph.tasks) for ph in phases)
    c.success(f"{len(phases)} phases, {task_total} tasks → {plan_path.relative_to(project_root)}")
    console.print()

    for ph in phases:
        console.print(f"  [bold cyan]{ph.id}[/bold cyan]  {ph.title}")
        for task in ph.tasks:
            console.print(f"       [dim]{task.id}[/dim]  {task.title}")
    console.print()

    if not cfg.safety.require_task_approval:
        approve_plan(project_root)
        c.success("Plan auto-approved (require_task_approval=false).")
        c.muted("Next: sw run next  to start the first task.")
    else:
        c.muted("Review the plan, then run:")
        c.muted("  sw plan approve     (unlock agent execution)")


def cmd_plan_list() -> None:
    """List phases and tasks with their current status."""
    project_root = require_project_root()

    phases = load_plan(project_root)
    if phases is None:
        c.muted("No plan found. Run 'sw plan generate' first.")
        return

    approved = is_plan_approved(project_root)
    status_label = "[green]approved[/green]" if approved else "[yellow]pending approval[/yellow]"
    c.rule(f"Implementation Plan  ({status_label})")
    console.print()

    for ph in phases:
        console.print(f"[bold cyan]{ph.id}[/bold cyan]  [bold]{ph.title}[/bold]")
        for task in ph.tasks:
            console.print(f"  [dim]{task.id}[/dim]  {task.title}")
        console.print()


def cmd_plan_approve() -> None:
    """Approve the generated plan to unlock agent execution."""
    project_root = require_project_root()

    if is_plan_approved(project_root):
        c.warn("Plan is already approved.")
        return

    try:
        approve_plan(project_root)
    except RuntimeError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    phases = load_plan(project_root)
    task_total = sum(len(ph.tasks) for ph in phases) if phases else 0
    c.success(f"Plan approved — {len(phases) if phases else 0} phases, {task_total} tasks ready.")
    _auto_commit(project_root, "Plan added", [f"{STATE_DIR}/plan.yml"])
    c.muted("Next: sw run next  to start the first task.")


def _auto_commit(project_root: Path, message: str, paths: list[str]) -> None:
    try:
        sha = git_commit_paths_if_changed(project_root, paths, message)
    except RuntimeError as exc:
        c.warn(f"Automatic git commit failed: {exc}")
        return

    if sha:
        c.success(f"Committed: {message} [{sha}]")
    else:
        c.muted("No git changes to commit.")
