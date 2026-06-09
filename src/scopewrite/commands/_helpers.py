"""Shared helpers for ScopeWrite command modules."""

from __future__ import annotations

from pathlib import Path

import typer

from scopewrite import console as c
from scopewrite.state import find_project_root


def require_project_root() -> Path:
    """Return the project root or exit with a clear error."""
    project_root = find_project_root(Path.cwd())
    if project_root is None:
        c.error("Not inside a ScopeWrite project. Run 'sw init' or 'sw new' first.")
        raise typer.Exit(1)
    return project_root
