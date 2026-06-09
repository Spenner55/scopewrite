"""Project state: detect, create, and load .scopewrite/ directory."""

from __future__ import annotations

from dataclasses import dataclass, field, fields as dc_fields
from pathlib import Path
from typing import Optional

import yaml

from scopewrite.db.schema import init_db

STATE_DIR = ".scopewrite"
PROFILE_FILE = "project-profile.yml"


@dataclass
class ProjectProfile:
    name: str
    stack: str
    status: str = "active"
    auth_mode: str = "none"
    billing_mode: str = "none"
    app_size: str = "tiny_demo"
    idea: str = ""
    target_user: str = ""
    problem: str = ""
    core_workflow: str = ""
    phases: list[str] = field(default_factory=list)


def find_project_root(start: Path) -> Optional[Path]:
    """Walk up to find a directory containing .scopewrite/."""
    current = start.resolve()
    while True:
        if (current / STATE_DIR).is_dir():
            return current
        parent = current.parent
        if parent == current:
            return None
        current = parent


def init_project_state(project_root: Path, profile: ProjectProfile) -> None:
    """Create .scopewrite/ with initial state for a new or existing project."""
    state_dir = project_root / STATE_DIR
    state_dir.mkdir(parents=True, exist_ok=True)

    for subdir in ("blueprints", "phases", "tasks", "runs", "prompts", "validations"):
        (state_dir / subdir).mkdir(exist_ok=True)

    profile_path = state_dir / PROFILE_FILE
    if not profile_path.exists():
        with profile_path.open("w") as f:
            yaml.dump(
                {
                    "name": profile.name,
                    "stack": profile.stack,
                    "status": profile.status,
                    "auth_mode": profile.auth_mode,
                    "billing_mode": profile.billing_mode,
                    "app_size": profile.app_size,
                    "idea": profile.idea,
                    "target_user": profile.target_user,
                    "problem": profile.problem,
                    "core_workflow": profile.core_workflow,
                    "phases": profile.phases,
                },
                f,
                default_flow_style=False,
            )

    init_db(project_root)


def load_profile(project_root: Path) -> Optional[ProjectProfile]:
    profile_path = project_root / STATE_DIR / PROFILE_FILE
    if not profile_path.exists():
        return None
    with profile_path.open() as f:
        raw = yaml.safe_load(f)
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"{PROFILE_FILE}: expected a YAML mapping at the top level.")
    for required in ("name", "stack"):
        if required not in raw:
            raise ValueError(f"{PROFILE_FILE}: missing required field '{required}'.")
        if not isinstance(raw[required], str):
            raise ValueError(
                f"{PROFILE_FILE}: '{required}' must be a string, "
                f"got {type(raw[required]).__name__}."
            )
    known = {f.name for f in dc_fields(ProjectProfile)}
    filtered = {k: v for k, v in raw.items() if k in known}
    return ProjectProfile(**filtered)


def is_initialized(project_root: Path) -> bool:
    return (project_root / STATE_DIR / PROFILE_FILE).exists()
