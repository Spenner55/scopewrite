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
from scopewrite.prompt_gen import list_generated_prompts
from scopewrite.runner import SYNTHETIC_ADAPTERS, VALID_ADAPTERS, find_next_task, list_runs, run_task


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


_HEADLESS_SAFE_MODES = {"acceptEdits", "bypassPermissions"}


def _ensure_safe_permission_mode(permission_mode: str, assume_yes: bool = False) -> str:
    """Warn and optionally upgrade an unsafe permission mode before a headless run."""
    if permission_mode in _HEADLESS_SAFE_MODES:
        return permission_mode
    console.print(
        f"  [yellow]Warning:[/yellow] Permission mode [bold]{permission_mode!r}[/bold] requires "
        "interactive approval — Claude may hang during a headless run."
    )
    if assume_yes:
        console.print("  [dim]Autonomous mode — switching to 'acceptEdits' for this run.[/dim]")
        return "acceptEdits"
    enable = typer.confirm("  Enable 'acceptEdits' for this run?", default=True)
    if enable:
        return "acceptEdits"
    console.print("  [dim]Proceeding with original mode. The run may stall.[/dim]")
    return permission_mode


def _require_prompt_review(project_root: Path, task_id: str, non_interactive: bool) -> None:
    """Enforce safety.prompt_review_required: show the prompt path and confirm before running."""
    entries = list_generated_prompts(project_root)
    prompt_path = next((path for _pid, tid, path in entries if tid == task_id), None)
    if prompt_path is not None:
        console.print(f"  [dim]Prompt:[/dim] {prompt_path}")
        console.print()
    if non_interactive:
        c.error(
            "safety.prompt_review_required is enabled, but this is a non-interactive session "
            "so the prompt cannot be reviewed. Run from an interactive terminal, or set "
            "safety.prompt_review_required: false in .scopewrite/config.yml."
        )
        raise typer.Exit(1)
    if not typer.confirm("Run this prompt?", default=False):
        c.muted("Run cancelled.")
        raise typer.Exit(0)


def cmd_run_task(
    task_id: str,
    adapter: str,
    permission_mode: str = "acceptEdits",
    allow_dirty: bool = False,
    route: bool | None = None,
    assume_yes: bool = False,
) -> None:
    """Execute a specific task using an agent adapter.

    assume_yes is for the fully autonomous loop (sw auto): it auto-accepts
    the prompt review and permission-mode confirmations. Never exposed on
    the sw run CLI.
    """
    if adapter not in VALID_ADAPTERS:
        c.error(
            f"Unknown adapter '{adapter}'. "
            f"Available: {', '.join(sorted(VALID_ADAPTERS))}"
        )
        raise typer.Exit(1)

    project_root = require_project_root()
    _require_approved_plan(project_root)
    cfg = load_config(project_root)

    # --route/--no-route overrides router.enabled from config for this run.
    router_cfg = cfg.router if route is None else cfg.router.model_copy(update={"enabled": route})

    permission_mode = _ensure_safe_permission_mode(permission_mode, assume_yes=assume_yes)

    is_interactive = sys.stdin.isatty()
    non_interactive = not is_interactive

    c.rule(f"Running Task: {task_id}")
    console.print(f"  [dim]Agent:[/dim] {adapter}")
    if adapter == "fake":
        console.print("  [dim yellow]Mode:[/dim yellow] [yellow]fake — deterministic demo, no files changed[/yellow]")
    elif adapter == "manual":
        console.print("  [dim yellow]Mode:[/dim yellow] [yellow]manual — prompt exported for offline execution[/yellow]")
    console.print(f"  [dim]Permission mode:[/dim] {permission_mode}")
    if router_cfg.enabled:
        classifier = router_cfg.classifier_model or cfg.agent.ollama_model
        console.print(f"  [dim]Difficulty router:[/dim] enabled (classifier: {classifier})")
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

    # Prompt review gate — skipped for synthetic adapters (fake/manual), which
    # never launch a real agent.
    if cfg.safety.prompt_review_required and adapter not in SYNTHETIC_ADAPTERS:
        if assume_yes:
            console.print("  [dim]Autonomous mode — prompt review auto-approved.[/dim]")
            console.print()
        else:
            _require_prompt_review(project_root, task_id, non_interactive)

    try:
        exit_code = run_task(
            project_root,
            task_id,
            adapter_name=adapter,
            permission_mode=permission_mode,
            claude_code_cmd=cfg.agent.claude_code_cmd,
            codex_cmd=cfg.agent.codex_cmd,
            model=cfg.agent.run_claude_model or None,
            codex_model=cfg.agent.run_codex_model or None,
            timeout_seconds=cfg.agent.run_timeout_seconds,
            transcript_max_bytes=cfg.agent.transcript_max_bytes,
            bridge_enabled=cfg.agent.approval_bridge_enabled,
            approval_prompt_timeout_seconds=cfg.agent.approval_prompt_timeout_seconds,
            approval_unknown_prompt_policy=cfg.agent.approval_unknown_prompt_policy,
            approval_default_response=cfg.agent.approval_default_response,
            non_interactive=non_interactive,
            allow_dirty=allow_dirty,
            require_task_approval=cfg.safety.require_task_approval,
            branch_generator=cfg.agent.branch_generator,
            ollama_host=cfg.agent.ollama_host,
            ollama_model=cfg.agent.ollama_model,
            ollama_timeout_seconds=cfg.agent.ollama_timeout_seconds,
            router_cfg=router_cfg,
        )
    except RuntimeError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    console.print()
    if exit_code == 0:
        if adapter == "manual":
            c.success(f"Task {task_id} prompt exported.")
            c.muted(f"Run the agent manually using the exported file, then: sw validate run {task_id}")
        elif adapter == "fake":
            c.success(f"Task {task_id} fake run complete.")
            c.muted(f"Next: sw validate run {task_id}  then  sw audit run {task_id}")
        else:
            c.success(f"Task {task_id} completed successfully.")
            c.muted(f"Next: sw validate run {task_id}  then  sw audit run {task_id}")
    else:
        c.error(f"Task {task_id} exited with code {exit_code}.")
        raise typer.Exit(exit_code)


def cmd_run_next(
    adapter: str,
    permission_mode: str = "acceptEdits",
    allow_dirty: bool = False,
    route: bool | None = None,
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
    cmd_run_task(task_id, adapter, permission_mode, allow_dirty=allow_dirty, route=route)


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
