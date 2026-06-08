"""sw new — guided new app creation flow."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
from rich.prompt import Prompt

from scopewrite import console as c
from scopewrite.console import console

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
    idea: Optional[str] = typer.Option(None, "--idea", help="One-line SaaS app idea"),
    from_blueprint: Optional[Path] = typer.Option(
        None, "--from-blueprint", help="Path to a master blueprint markdown file"
    ),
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
        app_idea = f"[from blueprint: {from_blueprint}]"
        c.info(f"Using blueprint: {from_blueprint}")
    else:
        app_idea = Prompt.ask("[prompt]Describe the SaaS idea[/prompt]")

    # Stack
    c.heading("Choose stack")
    for key, (_, label) in _STACKS.items():
        console.print(f"  {key}. {label}")
    console.print("  3. Cancel")
    stack_choice = Prompt.ask("[prompt]Stack[/prompt]", choices=["1", "2", "3"], default="1")
    if stack_choice == "3":
        c.muted("Cancelled.")
        raise typer.Exit(0)
    stack_id, stack_label = _STACKS[stack_choice]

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

    # Preview
    c.rule("Plan Preview")
    console.print(f"  [bold]Name:[/bold]    {app_name}")
    console.print(f"  [bold]Idea:[/bold]    {app_idea}")
    console.print(f"  [bold]Stack:[/bold]   {stack_label}")
    console.print(f"  [bold]Size:[/bold]    {size_id}")
    console.print(f"  [bold]Auth:[/bold]    {auth_id}")
    console.print(f"  [bold]Billing:[/bold] {billing_id}")
    console.print()

    if not typer.confirm("Create project?", default=False):
        c.muted("Cancelled.")
        raise typer.Exit(0)

    # Placeholder — scaffold + blueprint generation will be added in Phase 2-5
    c.info("Project creation is not yet implemented — this is the Phase 1 intake placeholder.")
    c.muted("Intake collected:")
    c.muted(f"  app={app_name}, stack={stack_id}, size={size_id}, auth={auth_id}, billing={billing_id}")
    c.muted("Run [bold]sw doctor[/bold] to check your environment before next steps.")
