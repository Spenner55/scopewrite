"""sw run — execute tasks using agent adapters."""

from __future__ import annotations

import sys
from pathlib import Path

import typer

from scopewrite import console as c
from scopewrite.commands._helpers import require_project_root
from scopewrite.config import load_config
from scopewrite.console import console
from scopewrite.planner import has_approved_scoped_plan, is_plan_approved
from scopewrite.runner import VALID_ADAPTERS, find_next_task, list_runs, run_task


def _require_approved_plan(project_root: Path) -> None:
    """Require the main plan or at least one approved scoped plan."""
    if is_plan_approved(project_root) or has_approved_scoped_plan(project_root):
        return
    c.error(
        "No approved plan found.\n"
        "Approve the main plan:  sw plan approve\n"
        "Or a scoped plan:       sw plan approve --plan .scopewrite/plans/<name>.yml"
    )
    raise typer.Exit(1)


_HEADLESS_SAFE_MODES = {"acceptEdits", "auto", "bypassPermissions"}


def _ensure_safe_permission_mode(permission_mode: str) -> str:
    """Warn and optionally upgrade an unsafe permission mode before a headless run."""
    if permission_mode in _HEADLESS_SAFE_MODES:
        return permission_mode
    console.print(
        f"  [yellow]Warning:[/yellow] Permission mode [bold]{permission_mode!r}[/bold] requires "
        "interactive approval — Claude may hang during a headless run."
    )
    enable = typer.confirm("  Enable 'acceptEdits' for this run?", default=True)
    if enable:
        return "acceptEdits"
    console.print("  [dim]Proceeding with original mode. The run may stall.[/dim]")
    return permission_mode


def cmd_run_task(
    task_id: str,
    adapter: str,
    permission_mode: str = "acceptEdits",
    allow_dirty: bool = False,
) -> None:
    """Execute a specific task using an agent adapter."""
    if adapter not in VALID_ADAPTERS:
        c.error(
            f"Unknown adapter '{adapter}'. "
            f"Available: {', '.join(sorted(VALID_ADAPTERS))}"
        )
        raise typer.Exit(1)

    project_root = require_project_root()
    _require_approved_plan(project_root)
    cfg = load_config(project_root)

    permission_mode = _ensure_safe_permission_mode(permission_mode)

    is_interactive = sys.stdin.isatty()
    non_interactive = not is_interactive

    c.rule(f"Running Task: {task_id}")
    console.print(f"  [dim]Agent:[/dim] {adapter}")
    if adapter == "fake":
        console.print("  [dim yellow]Mode:[/dim yellow] [yellow]fake — deterministic demo, no files changed[/yellow]")
    elif adapter == "manual":
        console.print("  [dim yellow]Mode:[/dim yellow] [yellow]manual — prompt exported for offline execution[/yellow]")
    console.print(f"  [dim]Permission mode:[/dim] {permission_mode}")
    if cfg.agent.run_timeout_seconds is not None:
        console.print(f"  [dim]Timeout:[/dim] {cfg.agent.run_timeout_seconds}s")
    if non_interactive:
        console.print(
            "  [yellow]Non-interactive mode:[/yellow] no TTY detected. "
            "Approval prompts will be auto-denied."
        )
        console.print(
            "  [dim]To allow interactive approvals: run from a terminal with a TTY.[/dim]"
        )
        console.print(
            "  [dim]To suppress approval prompts: use --permission-mode bypassPermissions.[/dim]"
        )
    console.print()

    try:
        exit_code = run_task(
            project_root,
            task_id,
            adapter_name=adapter,
            permission_mode=permission_mode,
            claude_code_cmd=cfg.agent.claude_code_cmd,
            codex_cmd=cfg.agent.codex_cmd,
            model=cfg.agent.run_claude_model or None,
            timeout_seconds=cfg.agent.run_timeout_seconds,
            transcript_max_bytes=cfg.agent.transcript_max_bytes,
            non_interactive=non_interactive,
            allow_dirty=allow_dirty,
            require_task_approval=cfg.safety.require_task_approval,
            branch_generator=cfg.agent.branch_generator,
            ollama_host=cfg.agent.ollama_host,
            ollama_model=cfg.agent.ollama_model,
            ollama_timeout_seconds=cfg.agent.ollama_timeout_seconds,
        )
    except RuntimeError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    console.print()
    if exit_code == 0:
        if adapter == "manual":
            c.success(f"Task {task_id} prompt exported.")
            c.muted("Run the agent manually using the exported file, then validate.")
        elif adapter == "fake":
            c.success(f"Task {task_id} fake run complete.")
            c.muted("Next: sw validate  or  sw audit")
        else:
            c.success(f"Task {task_id} completed successfully.")
            c.muted("Next: sw run next  or  sw run list")
    else:
        c.error(f"Task {task_id} exited with code {exit_code}.")
        raise typer.Exit(exit_code)


def cmd_run_next(
    adapter: str,
    permission_mode: str = "acceptEdits",
    allow_dirty: bool = False,
) -> None:
    """Execute the next pending task."""
    project_root = require_project_root()
    _require_approved_plan(project_root)

    task_id = find_next_task(project_root)
    if task_id is None:
        c.success("All tasks are complete — nothing left to run.")
        return

    console.print(f"[dim]Next task:[/dim] [bold]{task_id}[/bold]")
    console.print()
    cmd_run_task(task_id, adapter, permission_mode, allow_dirty=allow_dirty)


def cmd_run_list() -> None:
    """Show run history."""
    project_root = require_project_root()

    runs = list_runs(project_root)
    if not runs:
        c.muted("No runs yet. Use 'sw run task <task-id>' to start.")
        return

    c.rule("Run History")
    console.print()
    for run in runs:
        status_color = {
            "done": "green",
            "failed": "red",
            "running": "yellow",
            "pending": "dim",
        }.get(run["status"], "white")
        exit_info = (
            f"  [dim](exit {run['exit_code']})[/dim]"
            if run["exit_code"] is not None
            else ""
        )
        started = run["started_at"][:19] if run["started_at"] else "—"
        console.print(
            f"  [bold]{run['task_id']}[/bold]"
            f"  [{status_color}]{run['status']}[/{status_color}]{exit_info}"
            f"  [dim]{started}[/dim]"
            f"  [dim]{run['agent']}[/dim]"
        )
    console.print()
    c.muted(f"{len(runs)} runs total")
