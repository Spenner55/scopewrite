"""ScopeWrite CLI entry point."""

from __future__ import annotations

import typer

from scopewrite.commands.blueprint import (
    cmd_blueprint_approve,
    cmd_blueprint_generate,
    cmd_blueprint_list,
)
from scopewrite.commands.doctor import cmd_doctor
from scopewrite.commands.init import cmd_init
from scopewrite.commands.new import cmd_new
from scopewrite.commands.scaffold import cmd_scaffold
from scopewrite.commands.status import cmd_status
from scopewrite.commands.templates import cmd_templates_list, cmd_templates_show
from scopewrite.config import ensure_global_config

app = typer.Typer(
    name="sw",
    help="ScopeWrite — local-first AI development foreman for SaaS demo apps.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)

templates_app = typer.Typer(
    help="Browse and inspect available stack presets.",
    no_args_is_help=True,
)
app.add_typer(templates_app, name="templates")

blueprint_app = typer.Typer(
    help="Generate, list, and approve project blueprints.",
    no_args_is_help=True,
)
app.add_typer(blueprint_app, name="blueprint")


@app.callback()
def _setup() -> None:
    ensure_global_config()


@app.command("init")
def init(
    name: str = typer.Option(None, "--name", "-n", help="Project name"),
    stack: str = typer.Option("react-express-postgres", "--stack", "-s", help="Stack preset ID"),
) -> None:
    """Initialize ScopeWrite in an existing repo."""
    cmd_init(name=name, stack=stack)


@app.command("new")
def new(
    idea: str = typer.Option(None, "--idea", help="One-line SaaS app idea"),
    from_blueprint: str = typer.Option(None, "--from-blueprint", help="Path to master blueprint"),
) -> None:
    """Start a guided new SaaS app creation flow."""
    from pathlib import Path

    bp = Path(from_blueprint) if from_blueprint else None
    cmd_new(idea=idea, from_blueprint=bp)


@app.command("scaffold")
def scaffold(
    name: str = typer.Option(None, "--name", "-n", help="App name"),
    stack: str = typer.Option(None, "--stack", "-s", help="Stack preset ID"),
) -> None:
    """Create a new project from a stack preset (quick, no guided flow)."""
    cmd_scaffold(name=name, stack_id=stack)


@app.command("doctor")
def doctor() -> None:
    """Check environment for required tools."""
    cmd_doctor()


@app.command("status")
def status() -> None:
    """Show current project state."""
    cmd_status()


@blueprint_app.command("generate")
def blueprint_generate(
    model: str = typer.Option(None, "--model", "-m", help="Override Claude model for this run"),
) -> None:
    """Generate all blueprint documents using Claude."""
    cmd_blueprint_generate(model=model)


@blueprint_app.command("list")
def blueprint_list() -> None:
    """List blueprints and their approval status."""
    cmd_blueprint_list()


@blueprint_app.command("approve")
def blueprint_approve(
    name: str = typer.Argument(None, help="Blueprint filename to approve (e.g. product.md)"),
    all_blueprints: bool = typer.Option(False, "--all", "-a", help="Approve all generated blueprints"),
) -> None:
    """Approve one or all blueprints."""
    cmd_blueprint_approve(name=name, all_blueprints=all_blueprints)


@templates_app.command("list")
def templates_list() -> None:
    """List available stack presets."""
    cmd_templates_list()


@templates_app.command("show")
def templates_show(
    template_id: str = typer.Argument(..., help="Stack preset ID"),
) -> None:
    """Show details for a stack preset."""
    cmd_templates_show(template_id)
