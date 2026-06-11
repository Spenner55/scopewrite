"""sw validate — run a check command against a task's changes."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from scopewrite import console as c
from scopewrite.commands._helpers import require_project_root
from scopewrite.console import console
from scopewrite.config import load_config
from scopewrite.tasks import load_task
from scopewrite.validator import list_validations, validate_task


def cmd_validate_run(task_id: Optional[str], cmd: Optional[str]) -> None:
    """Run a validation command and record the result."""
    project_root = require_project_root()

    cfg = load_config(project_root)
    effective_task_id = task_id or "global"
    commands = _resolve_validation_commands(
        project_root,
        task_id=task_id,
        explicit_cmd=cmd,
        config_cmd=cfg.validation.cmd,
    )

    if not commands:
        c.error(
            "No validation command specified.\n"
            "Pass --cmd 'npm test', add validation_commands to the task YAML, "
            "or set validation.cmd in .scopewrite/config.yml"
        )
        raise typer.Exit(1)

    c.rule(f"Validating: {effective_task_id}")
    label = "Command" if len(commands) == 1 else "Commands"
    console.print(f"  [dim]{label}:[/dim]")
    for command in commands:
        console.print(f"    {command}")
    console.print()

    for command in commands:
        try:
            exit_code = validate_task(
                project_root,
                effective_task_id,
                command,
                timeout_seconds=cfg.validation.timeout_seconds,
                max_output_bytes=cfg.validation.max_output_bytes,
                shell=cfg.validation.shell,
            )
        except RuntimeError as exc:
            c.error(str(exc))
            raise typer.Exit(1) from exc

        console.print()
        if exit_code != 0:
            c.error(f"Validation failed (exit {exit_code}).")
            raise typer.Exit(exit_code)

    c.success("Validation passed.")
    if task_id:
        c.muted(f"Next: sw audit run {task_id}")


def _resolve_validation_commands(
    project_root: Path,
    *,
    task_id: Optional[str],
    explicit_cmd: Optional[str],
    config_cmd: str,
) -> list[str]:
    """Resolve the commands `sw validate run` should execute, in precedence order."""
    if explicit_cmd:
        return [explicit_cmd]

    if task_id:
        task = load_task(project_root, task_id)
        if task and task.validation_commands:
            return [cmd for cmd in task.validation_commands if cmd]

    return [config_cmd] if config_cmd else []


def cmd_validate_list() -> None:
    """List all validation results."""
    project_root = require_project_root()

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
