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
    approve_scoped_plan,
    blueprint_slug,
    is_plan_approved,
    list_scoped_plans,
    load_approved_blueprints,
    load_plan,
    load_single_blueprint,
    parse_plan,
    prefix_plan_ids,
    resolve_scoped_plan_path,
    save_plan,
    save_scoped_plan,
    stream_plan,
)
from scopewrite.commands._helpers import require_project_root
from scopewrite.git_utils import git_commit_paths_if_changed
from scopewrite.state import STATE_DIR


def cmd_plan_generate(generator: Optional[str] = None, blueprint: Optional[str] = None) -> None:
    """Generate an implementation plan from approved blueprints.

    When blueprint is given, generate a scoped plan from that single blueprint
    and write it to .scopewrite/plans/<slug>.yml, leaving plan.yml untouched.
    """
    project_root = require_project_root()

    if blueprint:
        try:
            blueprints = load_single_blueprint(project_root, blueprint)
        except FileNotFoundError as exc:
            c.error(str(exc))
            raise typer.Exit(1) from exc
    else:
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

    if blueprint:
        c.rule(f"Generating Scoped Plan: {blueprint}")
    else:
        c.rule("Generating Implementation Plan")
    c.info(f"Generator: {resolved_generator}")
    if resolved_generator == "anthropic":
        c.info(f"Model: {cfg.agent.plan_anthropic_model}")
    elif resolved_generator == "ollama":
        c.info(f"Model: {cfg.agent.ollama_model}  Host: {cfg.agent.ollama_host}")
    if blueprint:
        c.info(f"Blueprint: {blueprint} (scoped)")
    else:
        c.info(f"Blueprints: {len(blueprints)}/{len(BLUEPRINT_SPECS)} approved")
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

    auto_approve = not cfg.safety.require_task_approval

    if blueprint:
        phases = prefix_plan_ids(phases, blueprint_slug(blueprint))
        plan_path = save_scoped_plan(
            project_root, phases, source_blueprint=blueprint, approved=auto_approve
        )
    else:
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

    rel_plan = plan_path.relative_to(project_root)
    if blueprint:
        if auto_approve:
            c.success("Scoped plan auto-approved (require_task_approval=false).")
            c.muted(f"Next: sw task create --plan {rel_plan}")
        else:
            c.muted("Review the scoped plan, then run:")
            c.muted(f"  sw plan approve --plan {rel_plan}")
    elif auto_approve:
        approve_plan(project_root)
        c.success("Plan auto-approved (require_task_approval=false).")
        c.muted("Next: sw task create   (then sw prompts generate and sw run next)")
    else:
        c.muted("Review the plan, then run:")
        c.muted("  sw plan approve     (unlock agent execution)")


def cmd_plan_list() -> None:
    """List phases and tasks with their current status, including scoped plans."""
    project_root = require_project_root()

    phases = load_plan(project_root)
    scoped_plans = list_scoped_plans(project_root)
    if phases is None and not scoped_plans:
        c.muted("No plan found. Run 'sw plan generate' first.")
        return

    if phases is not None:
        approved = is_plan_approved(project_root)
        status_label = "[green]approved[/green]" if approved else "[yellow]pending approval[/yellow]"
        c.rule(f"Implementation Plan  ({status_label})")
        console.print()

        for ph in phases:
            console.print(f"[bold cyan]{ph.id}[/bold cyan]  [bold]{ph.title}[/bold]")
            for task in ph.tasks:
                console.print(f"  [dim]{task.id}[/dim]  {task.title}")
            console.print()

    for scoped in scoped_plans:
        status_label = (
            "[green]approved[/green]" if scoped.approved else "[yellow]pending approval[/yellow]"
        )
        source = f", blueprint: {scoped.source_blueprint}" if scoped.source_blueprint else ""
        c.rule(f"Scoped Plan: {scoped.path.name}  ({status_label}{source})")
        console.print()
        for ph in scoped.phases:
            console.print(f"[bold cyan]{ph.id}[/bold cyan]  [bold]{ph.title}[/bold]")
            for task in ph.tasks:
                console.print(f"  [dim]{task.id}[/dim]  {task.title}")
            console.print()


def cmd_plan_approve(plan: Optional[str] = None) -> None:
    """Approve the generated plan (or a scoped plan via --plan) to unlock agent execution."""
    project_root = require_project_root()

    if plan:
        try:
            plan_path = resolve_scoped_plan_path(project_root, plan)
            scoped = approve_scoped_plan(project_root, plan_path)
        except (FileNotFoundError, ValueError) as exc:
            c.error(str(exc))
            raise typer.Exit(1) from exc

        task_total = sum(len(ph.tasks) for ph in scoped.phases)
        rel = plan_path.relative_to(project_root)
        c.success(f"Scoped plan approved — {len(scoped.phases)} phases, {task_total} tasks ready.")
        _auto_commit(project_root, f"Scoped plan added: {rel.name}", [str(rel)])
        c.muted(f"Next: sw task create --plan {rel}")
        return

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
    c.muted("Next: sw task create   (then sw task approve, sw prompts generate, sw run next)")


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
