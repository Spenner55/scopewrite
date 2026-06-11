"""sw commit-msg — generate a commit message artifact without staging or committing."""

from __future__ import annotations

import typer

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.commands._helpers import require_audit_gate, require_project_root
from scopewrite.commit_msg import generate_and_save_commit_msg
from scopewrite.config import load_config


def cmd_commit_msg(task_id: str, use_ollama: bool, force: bool = False) -> None:
    """Generate and save a commit message for a task. Does not stage or commit."""
    project_root = require_project_root()
    cfg = load_config(project_root)

    require_audit_gate(
        project_root,
        task_id,
        required=cfg.safety.audit_before_commit_required,
        force=force,
    )

    effective_ollama = use_ollama and cfg.agent.commit_generator == "ollama"

    c.rule(f"Commit Message: {task_id}")
    console.print()

    try:
        with console.status("Generating commit message…"):
            result = generate_and_save_commit_msg(
                project_root,
                task_id,
                ollama_host=cfg.agent.ollama_host,
                ollama_model=cfg.agent.ollama_model,
                ollama_timeout_seconds=cfg.agent.ollama_timeout_seconds,
                use_ollama=effective_ollama,
            )
    except ValueError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    console.print(f"[bold]{result.message}[/bold]")
    console.print()
    c.muted(f"Source: {result.source}")
    c.muted(f"Saved:  {result.artifact_path}")
    console.print()
    c.muted(f"Next: sw commit task {task_id}   (optional: sw pr-desc {task_id})")
