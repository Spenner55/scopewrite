"""sw pr-desc — generate a PR description artifact without calling GitHub."""

from __future__ import annotations

import typer

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.commands._helpers import require_audit_gate, require_project_root
from scopewrite.config import load_config
from scopewrite.pr_desc import generate_and_save_pr_desc


def cmd_pr_desc(task_id: str, force: bool = False) -> None:
    """Generate and save a PR description for a task. Does not create a PR."""
    project_root = require_project_root()
    cfg = load_config(project_root)

    require_audit_gate(
        project_root,
        task_id,
        required=cfg.safety.audit_before_commit_required,
        force=force,
    )

    c.rule(f"PR Description: {task_id}")
    console.print()

    try:
        with console.status("Generating PR description…"):
            result = generate_and_save_pr_desc(project_root, task_id)
    except ValueError as exc:
        c.error(str(exc))
        raise typer.Exit(1) from exc

    console.print(result.body)
    c.muted(f"Saved:  {result.artifact_path}")
    console.print()
    c.muted(
        f"Review the description above. Commit with: sw commit task {task_id}, "
        "then open a PR manually."
    )
