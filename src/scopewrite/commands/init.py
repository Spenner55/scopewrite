"""sw init — initialize scopewrite state in an existing repo."""

from __future__ import annotations

import subprocess
from pathlib import Path

import typer

from scopewrite import console as c
from scopewrite.config import load_config, write_project_config
from scopewrite.state import ProjectProfile, init_project_state, is_initialized


def cmd_init(
    name: str = typer.Option(None, "--name", "-n", help="Project name (defaults to directory name)"),
    stack: str = typer.Option(
        "react-express-postgres",
        "--stack",
        "-s",
        help="Stack preset ID",
    ),
) -> None:
    """Initialize ScopeWrite state in the current repo."""
    cwd = Path.cwd()

    if is_initialized(cwd):
        c.warn("ScopeWrite already initialized in this directory.")
        raise typer.Exit(0)

    project_name = name or cwd.name

    c.heading("Initializing ScopeWrite")
    c.info(f"Project: [bold]{project_name}[/bold]")
    c.info(f"Stack:   [bold]{stack}[/bold]")
    c.info(f"Root:    {cwd}")

    if not typer.confirm("\nInitialize here?", default=True):
        c.muted("Aborted.")
        raise typer.Exit(0)

    _ensure_git(cwd)

    profile = ProjectProfile(name=project_name, stack=stack)
    init_project_state(cwd, profile)
    write_project_config(cwd)

    load_config(cwd)

    c.success("ScopeWrite initialized.")
    c.muted("  .scopewrite/           — project state")
    c.muted("  .scopewrite/config.yml — project config (safe defaults)")
    c.muted("  Run [bold]sw status[/bold] to see project state.")
    c.muted("  Run [bold]sw scan[/bold] to detect the stack and validation commands.")


def _ensure_git(root: Path) -> None:
    git_dir = root / ".git"
    if not git_dir.exists():
        c.info("No git repo found — running git init.")
        result = subprocess.run(["git", "init"], cwd=root, capture_output=True, text=True)
        if result.returncode != 0:
            c.warn(f"git init failed: {result.stderr.strip()}")
        else:
            c.success("git init complete.")
