"""sw templates list / show — browse available stack presets."""

from __future__ import annotations

import typer
from rich.table import Table

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.presets import PRESETS
from scopewrite.templates import available_template_ids


def cmd_templates_list() -> None:
    table = Table(title="Available Stack Presets", show_header=True, header_style="bold")
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Name")
    table.add_column("Ready", justify="center")

    ready_ids = set(available_template_ids())
    for preset in PRESETS.values():
        ready = "[green]yes[/green]" if preset.id in ready_ids else "[yellow]soon[/yellow]"
        table.add_row(preset.id, preset.name, ready)

    console.print(table)
    console.print()
    c.muted("Use [bold]sw templates show <id>[/bold] for details.")


def cmd_templates_show(template_id: str) -> None:
    preset = PRESETS.get(template_id)
    if not preset:
        c.error(f"Unknown preset: {template_id!r}")
        c.muted(f"Available: {', '.join(PRESETS)}")
        raise typer.Exit(1)

    c.rule(f"Preset: {preset.id}")
    console.print(f"  [bold]Name:[/bold]        {preset.name}")
    console.print(f"  [bold]Description:[/bold] {preset.description}")
    console.print()

    c.heading("Frontend")
    for k, v in preset.frontend.items():
        console.print(f"  {k}: {v}")

    c.heading("Backend")
    for k, v in preset.backend.items():
        console.print(f"  {k}: {v}")

    c.heading("Database")
    for k, v in preset.database.items():
        console.print(f"  {k}: {v}")

    c.heading("Validation Commands")
    for cmd in preset.validation_commands:
        console.print(f"  • {cmd}")

    c.heading("Risk Rules")
    for action, policy in preset.risk_rules.items():
        console.print(f"  {action}: [yellow]{policy}[/yellow]")

    console.print()
    ready_ids = set(available_template_ids())
    if preset.id in ready_ids:
        c.success("Template files are available. Run [bold]sw new[/bold] to use this preset.")
    else:
        c.warn("Template files are not yet available for this preset.")
