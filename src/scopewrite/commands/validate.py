"""sw validate — run a check command against a task's changes."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.config import load_config
from scopewrite.state import find_project_root
from scopewrite.validator import list_validations, validate_task


def _require_project() -> Path:
    project_root = find_project_root(Path.cwd())
    if project_root is None:
        c.error("Not inside a ScopeWrite project. Run 'sw init' or 'sw new' first.")
        raise typer.Exit(1)
    return project_root


def cmd_validate_run(task_id: Optional[str], cmd: Optional[str]) -> None:
    """Run a validation command and record the result."""
    project_root = _require_project()

    cfg = load_config(project_root)
    if not cmd:
        cmd = cfg.validation.cmd

    if not cmd:
        c.error(
            "No validation command specified.\n"
            "Pass --cmd 'npm test' or set validation.cmd in .scopewrite/config.yml"
        )
        raise typer.Exit(1)

    effective_task_id = task_id or "global"

    c.rule(f"Validating: {effective_task_id}")
    console.print(f"  [dim]Command:[/dim] {cmd}")
    console.print()

    try:
        exit_code = validate_task(
            project_root,
            effective_task_id,
            cmd,
            timeout_seconds=cfg.validation.timeout_seconds,
            max_output_bytes=cfg.validation.max_output_bytes,
            shell=cfg.validation.shell,
        )
    except RuntimeError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    console.print()
    if exit_code == 0:
        c.success("Validation passed.")
    else:
        c.error(f"Validation failed (exit {exit_code}).")
        raise typer.Exit(exit_code)


def cmd_validate_list() -> None:
    """List all validation results."""
    project_root = _require_project()

    validations = list_validations(project_root)
    if not validations:
        c.muted("No validations yet. Use 'sw validate run' to start.")
        return

    c.rule("Validation History")
    console.print()
    for v in validations:
        status_color = "green" if v["status"] == "passed" else "red"
        ts = v["created_at"][:19] if v["created_at"] else "—"
        console.print(
            f"  [bold]{v['task_id']}[/bold]"
            f"  [{status_color}]{v['status']}[/{status_color}]"
            f"  [dim](exit {v['exit_code']})[/dim]"
            f"  [dim]{ts}[/dim]"
            f"  [dim]{v['command']}[/dim]"
        )
    console.print()
    c.muted(f"{len(validations)} validations total")
