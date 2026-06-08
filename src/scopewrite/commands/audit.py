"""sw audit — show git diff and task transcript for review."""

from __future__ import annotations

from pathlib import Path

import typer

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.auditor import get_git_diff, get_git_diff_stat, get_last_transcript
from scopewrite.state import find_project_root


def _require_project() -> Path:
    project_root = find_project_root(Path.cwd())
    if project_root is None:
        c.error("Not inside a ScopeWrite project. Run 'sw init' or 'sw new' first.")
        raise typer.Exit(1)
    return project_root


def cmd_audit_show(task_id: str, full: bool) -> None:
    """Show git diff and transcript for a completed task."""
    project_root = _require_project()

    c.rule(f"Audit: {task_id}")
    console.print()

    # Git diff
    console.print("[heading]Git Changes[/heading]")
    stat = get_git_diff_stat(project_root)
    console.print(stat)

    if full:
        console.print()
        console.print("[heading]Full Diff[/heading]")
        diff = get_git_diff(project_root)
        console.print(diff)

    # Transcript
    console.print()
    console.print("[heading]Last Transcript[/heading]")
    transcript = get_last_transcript(project_root, task_id)
    if transcript is None:
        c.muted(f"No transcript found for task '{task_id}'.")
    else:
        lines = transcript.splitlines()
        if len(lines) > 80 and not full:
            console.print("\n".join(lines[:80]))
            console.print()
            c.muted(f"... ({len(lines) - 80} more lines) — pass --full to see everything")
        else:
            console.print(transcript)

    console.print()
    c.muted("Next: sw validate run  or  sw commit task " + task_id)
