"""sw scaffold — create a new project from a stack preset directly."""

from __future__ import annotations

import os
from pathlib import Path

import typer
from rich.prompt import Prompt

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.presets import PRESETS
from scopewrite.scaffold import create_project
from scopewrite.templates import available_template_ids


def cmd_scaffold(
    name: str | None,
    stack_id: str | None,
) -> None:
    c.rule("ScopeWrite — Scaffold")

    ready_ids = available_template_ids()
    if not ready_ids:
        c.error("No templates are available.")
        raise typer.Exit(1)

    if not name:
        name = Prompt.ask("[prompt]App name (slug)[/prompt]")
    if not name.strip():
        c.error("App name is required.")
        raise typer.Exit(1)

    if not stack_id:
        c.heading("Choose stack")
        options = list(PRESETS.values())
        for i, p in enumerate(options, 1):
            ready = "[green]ready[/green]" if p.id in ready_ids else "[dim]not ready[/dim]"
            console.print(f"  {i}. {p.name} ({ready})")
        choices = [str(i) for i in range(1, len(options) + 1)]
        choice = Prompt.ask("[prompt]Stack[/prompt]", choices=choices, default="1")
        stack_id = options[int(choice) - 1].id

    if stack_id not in ready_ids:
        c.error(f"Preset {stack_id!r} has no template files yet.")
        raise typer.Exit(1)

    parent = Path(os.getcwd())
    target = parent / name.lower().replace(" ", "-")
    console.print(f"\n  Target directory: [cyan]{target}[/cyan]")

    if not typer.confirm("Create project?", default=False):
        c.muted("Cancelled.")
        raise typer.Exit(0)

    try:
        project_dir = create_project(
            name=name,
            idea="",
            stack_id=stack_id,
            auth_mode="none",
            billing_mode="none",
            app_size="tiny_demo",
            parent_dir=parent,
        )
    except (ValueError, FileExistsError, RuntimeError) as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    c.success(f"Project created: {project_dir}")
    c.muted("Next: run [bold]sw new[/bold] from inside the project for the guided flow.")
