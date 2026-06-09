"""sw history — display the append-only task lifecycle event ledger."""

from __future__ import annotations

from typing import Optional

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.commands._helpers import require_project_root
from scopewrite.ledger import load_history


_EVENT_STYLE: dict[str, str] = {
    "run_started": "cyan",
    "run_finished": "green",
    "validation_recorded": "yellow",
    "audit_generated": "blue",
    "commit_msg_generated": "magenta",
    "pr_desc_generated": "magenta",
    "prompt_generated": "dim",
}


def cmd_history(task_id: Optional[str], limit: int) -> None:
    """Display recent lifecycle events from .scopewrite/history.jsonl."""
    project_root = require_project_root()

    events = load_history(project_root, task_id=task_id, limit=limit)

    if not events:
        if task_id:
            c.muted(f"No history events for task '{task_id}'.")
        else:
            c.muted("No history yet. Run sw commands to record events.")
        return

    title = f"History{' — ' + task_id if task_id else ''}"
    c.rule(title)
    console.print()

    for entry in events:
        event = entry.get("event", "unknown")
        ts = entry.get("timestamp", "")[:19]
        tid = entry.get("task_id", "")
        style = _EVENT_STYLE.get(event, "white")

        # Build a concise one-line summary
        extras: list[str] = []
        if event == "run_started":
            if agent := entry.get("agent"):
                extras.append(f"agent={agent}")
        elif event == "run_finished":
            status = entry.get("status", "")
            exit_code = entry.get("exit_code")
            extras.append(f"status={status}" + (f" exit={exit_code}" if exit_code is not None else ""))
        elif event == "validation_recorded":
            status = entry.get("status", "")
            exit_code = entry.get("exit_code")
            cmd = entry.get("command", "")
            extras.append(f"{status} exit={exit_code} cmd={cmd!r}")
        elif event == "audit_generated":
            if verdict := entry.get("verdict"):
                extras.append(f"verdict={verdict}")
        elif event == "commit_msg_generated":
            if source := entry.get("source"):
                extras.append(f"source={source}")
        elif event == "prompt_generated":
            pass

        if artifact := entry.get("artifact_path"):
            extras.append(f"→ {artifact}")

        extra_str = "  " + "  ".join(extras) if extras else ""
        tid_str = f"[bold]{tid}[/bold]  " if tid else ""
        console.print(
            f"  [dim]{ts}[/dim]  [{style}]{event}[/{style}]  {tid_str}[dim]{extra_str}[/dim]"
        )

    console.print()
    c.muted(f"{len(events)} event(s)")
