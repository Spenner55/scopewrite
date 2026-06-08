"""sw status — show current project state."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from rich.table import Table

from scopewrite import console as c
from scopewrite.console import console
from scopewrite.state import find_project_root, load_profile, is_initialized
from scopewrite.db.schema import connect


def cmd_status() -> None:
    """Show the current ScopeWrite project state."""
    cwd = Path.cwd()
    root = find_project_root(cwd)

    if root is None or not is_initialized(root):
        c.warn("No ScopeWrite project found in this directory or any parent.")
        c.muted("Run [bold]sw init[/bold] to initialize an existing repo.")
        c.muted("Run [bold]sw new[/bold] to create a new app.")
        return

    profile = load_profile(root)
    if profile is None:
        c.error("Project profile is missing. Re-run sw init.")
        return

    c.heading("ScopeWrite — Project Status")
    console.print(f"  [bold]Name:[/bold]    {profile.name}")
    console.print(f"  [bold]Stack:[/bold]   {profile.stack}")
    console.print(f"  [bold]Status:[/bold]  {profile.status}")
    console.print(f"  [bold]Auth:[/bold]    {profile.auth_mode}")
    console.print(f"  [bold]Billing:[/bold] {profile.billing_mode}")
    console.print(f"  [bold]Size:[/bold]    {profile.app_size}")
    if profile.idea:
        console.print(f"  [bold]Idea:[/bold]    {profile.idea}")
    console.print(f"  [bold]Root:[/bold]    {root}")
    console.print()

    _show_blueprints(root)
    _show_tasks(root)


def _show_blueprints(root: Path) -> None:
    try:
        conn = connect(root)
        rows = conn.execute(
            "SELECT name, approved FROM blueprints ORDER BY name"
        ).fetchall()
        conn.close()
    except sqlite3.Error:
        return

    if not rows:
        c.muted("No blueprints generated yet.")
        return

    table = Table(title="Blueprints", show_header=True, header_style="bold")
    table.add_column("Name")
    table.add_column("Approved")
    for row in rows:
        approved = "[success]yes[/success]" if row["approved"] else "[warning]pending[/warning]"
        table.add_row(row["name"], approved)
    console.print(table)


def _show_tasks(root: Path) -> None:
    try:
        conn = connect(root)
        rows = conn.execute(
            "SELECT task_id, title, status, approved FROM tasks ORDER BY id"
        ).fetchall()
        conn.close()
    except sqlite3.Error:
        return

    if not rows:
        c.muted("No tasks generated yet.")
        return

    table = Table(title="Tasks", show_header=True, header_style="bold")
    table.add_column("ID")
    table.add_column("Title")
    table.add_column("Status")
    table.add_column("Approved")
    for row in rows:
        approved = "[success]yes[/success]" if row["approved"] else "[muted]no[/muted]"
        table.add_row(row["task_id"], row["title"], row["status"], approved)
    console.print(table)
