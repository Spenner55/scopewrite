"""ScopeWrite CLI entry point."""

from __future__ import annotations

import typer

from scopewrite.commands.doctor import cmd_doctor
from scopewrite.commands.init import cmd_init
from scopewrite.commands.new import cmd_new
from scopewrite.commands.status import cmd_status
from scopewrite.config import ensure_global_config

app = typer.Typer(
    name="sw",
    help="ScopeWrite — local-first AI development foreman for SaaS demo apps.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)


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


@app.command("doctor")
def doctor() -> None:
    """Check environment for required tools."""
    cmd_doctor()


@app.command("status")
def status() -> None:
    """Show current project state."""
    cmd_status()
