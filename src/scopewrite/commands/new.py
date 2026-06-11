"""sw new — guided new app creation flow."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

import typer
from rich.prompt import Prompt

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.git_utils import git_commit_if_changed
from scopewrite.presets import PRESETS
from scopewrite.scaffold import create_project
from scopewrite.templates import available_template_ids

_STACKS = {
    "1": ("react-express-postgres", "React + Vite + Express + PostgreSQL + Prisma"),
    "2": ("django-postgres", "Django + PostgreSQL"),
}

_SIZES = {
    "1": ("tiny_demo", "Tiny demo — minimal shell, no extras"),
    "2": ("mvp_demo", "MVP demo — core workflow, basic data model"),
    "3": ("prototype", "Larger prototype — more complete feature set"),
}

_AUTH_MODES = {
    "1": ("none", "No auth, demo only"),
    "2": ("mock", "Mock auth only"),
    "3": ("basic", "Basic email/password auth"),
}

_BILLING_MODES = {
    "1": ("none", "No billing"),
    "2": ("usage_credits", "Usage-credit model only"),
    "3": ("stripe_stub", "Stripe test-mode stubs only"),
    "4": ("stripe_credits", "Stripe + usage-credit model"),
}


def cmd_new(
    idea: Optional[str] = None,
    from_blueprint: Optional[Path] = None,
) -> None:
    """Start a guided new SaaS app creation flow."""
    c.rule("ScopeWrite — New App")

    # App name
    app_name = Prompt.ask("[prompt]App name[/prompt]")
    if not app_name.strip():
        c.error("App name is required.")
        raise typer.Exit(1)

    # Idea
    if idea:
        app_idea = idea
        c.info(f"Idea: {app_idea}")
    elif from_blueprint:
        if not from_blueprint.exists():
            c.error(f"Blueprint file not found: {from_blueprint}")
            raise typer.Exit(1)
        app_idea = from_blueprint.read_text(encoding="utf-8").strip()
        c.info(f"Using blueprint: {from_blueprint}")
    else:
        app_idea = Prompt.ask("[prompt]Describe the SaaS idea[/prompt]")

    # Stack
    ready_ids = set(available_template_ids())
    c.heading("Choose stack")
    for key, (sid, label) in _STACKS.items():
        ready = " [green](ready)[/green]" if sid in ready_ids else " [dim](not ready)[/dim]"
        console.print(f"  {key}. {label}{ready}")
    console.print("  3. Cancel")
    stack_choice = Prompt.ask("[prompt]Stack[/prompt]", choices=["1", "2", "3"], default="1")
    if stack_choice == "3":
        c.muted("Cancelled.")
        raise typer.Exit(0)
    stack_id, stack_label = _STACKS[stack_choice]

    if stack_id not in ready_ids:
        c.warn(f"Preset {stack_label!r} has no template files yet.")
        c.muted("Only react-express-postgres is available in V1. Switching to it.")
        stack_id = "react-express-postgres"
        stack_label = PRESETS[stack_id].name

    # Size
    c.heading("Choose app size")
    for key, (_, label) in _SIZES.items():
        console.print(f"  {key}. {label}")
    size_choice = Prompt.ask("[prompt]Size[/prompt]", choices=list(_SIZES.keys()), default="1")
    size_id, _ = _SIZES[size_choice]

    # Auth
    c.heading("Include auth?")
    for key, (_, label) in _AUTH_MODES.items():
        console.print(f"  {key}. {label}")
    auth_choice = Prompt.ask("[prompt]Auth[/prompt]", choices=list(_AUTH_MODES.keys()), default="1")
    auth_id, _ = _AUTH_MODES[auth_choice]

    # Billing
    c.heading("Include billing?")
    for key, (_, label) in _BILLING_MODES.items():
        console.print(f"  {key}. {label}")
    billing_choice = Prompt.ask(
        "[prompt]Billing[/prompt]", choices=list(_BILLING_MODES.keys()), default="1"
    )
    billing_id, _ = _BILLING_MODES[billing_choice]

    # Phase 3 — optional richer intake fields
    c.heading("Optional: richer context (helps blueprint generation — press Enter to skip)")
    target_user = Prompt.ask("[prompt]Who is the target user?[/prompt]", default="")
    problem = Prompt.ask("[prompt]What problem does it solve?[/prompt]", default="")
    core_workflow = Prompt.ask("[prompt]Core workflow in one sentence?[/prompt]", default="")

    # Preview
    c.rule("Plan Preview")
    console.print(f"  [bold]Name:[/bold]    {app_name}")
    console.print(f"  [bold]Idea:[/bold]    {app_idea}")
    console.print(f"  [bold]Stack:[/bold]   {stack_label}")
    console.print(f"  [bold]Size:[/bold]    {size_id}")
    console.print(f"  [bold]Auth:[/bold]    {auth_id}")
    console.print(f"  [bold]Billing:[/bold] {billing_id}")
    console.print()

    parent = Path(os.getcwd())
    console.print(f"  [bold]Location:[/bold] {parent / app_name.lower().replace(' ', '-')}")
    console.print()

    if not typer.confirm("Create project?", default=False):
        c.muted("Cancelled.")
        raise typer.Exit(0)

    c.info("Creating project…")

    try:
        project_dir = create_project(
            name=app_name,
            idea=app_idea,
            stack_id=stack_id,
            auth_mode=auth_id,
            billing_mode=billing_id,
            app_size=size_id,
            parent_dir=parent,
            target_user=target_user,
            problem=problem,
            core_workflow=core_workflow,
        )
    except (ValueError, FileExistsError, RuntimeError) as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    c.rule("Project Created")
    c.success(f"Project ready: {project_dir}")
    _auto_commit(project_dir, "Initial commit")
    console.print()
    console.print(f"  cd {project_dir.name}")
    console.print("  cat README.md           # setup instructions")
    console.print("  sw status               # project state")
    console.print("  sw blueprint generate   # generate blueprints from your intake")
    console.print()
    c.muted(
        "Next: [bold]sw blueprint generate[/bold], review .scopewrite/blueprints/, "
        "then [bold]sw blueprint approve --all[/bold]."
    )


def _auto_commit(project_dir: Path, message: str) -> None:
    try:
        sha = git_commit_if_changed(project_dir, message)
    except RuntimeError as exc:
        c.warn(f"Automatic git commit failed: {exc}")
        return

    if sha:
        c.success(f"Committed: {message} \\[{sha}]")
    else:
        c.muted("No git changes to commit.")
