"""First-class task YAML files: read, write, list, and approve per-task scoped contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import yaml

from scopewrite.db.schema import db_transaction
from scopewrite.state import STATE_DIR

if TYPE_CHECKING:
    from scopewrite.planner import PlanPhase
    from scopewrite.scanner import ScanResult

_TASKS_SUBDIR = "tasks"
_VALID_RISK_LEVELS = ("low", "medium", "high")


@dataclass
class TaskFile:
    id: str
    phase_id: str
    title: str
    goal: str = ""
    allowed_files: list[str] = field(default_factory=list)
    forbidden_files: list[str] = field(default_factory=list)
    validation_commands: list[str] = field(default_factory=list)
    suggested_agent: str = "claude-code"
    risk_level: str = "low"
    non_goals: list[str] = field(default_factory=list)
    audit_checklist: list[str] = field(default_factory=list)
    status: str = "planned"
    approved: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "phase_id": self.phase_id,
            "title": self.title,
            "goal": self.goal,
            "allowed_files": self.allowed_files,
            "forbidden_files": self.forbidden_files,
            "validation_commands": self.validation_commands,
            "suggested_agent": self.suggested_agent,
            "risk_level": self.risk_level,
            "non_goals": self.non_goals,
            "audit_checklist": self.audit_checklist,
            "status": self.status,
            "approved": self.approved,
        }


def tasks_dir(project_root: Path) -> Path:
    return project_root / STATE_DIR / _TASKS_SUBDIR


def task_file_path(project_root: Path, task_id: str) -> Path:
    return tasks_dir(project_root) / f"{task_id}.yml"


def save_task(project_root: Path, task: TaskFile) -> Path:
    """Write task YAML to .scopewrite/tasks/<task-id>.yml. Returns the path."""
    path = task_file_path(project_root, task.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.dump(task.to_dict(), default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )
    return path


def load_task(project_root: Path, task_id: str) -> Optional[TaskFile]:
    """Load a task file by ID. Returns None if not found."""
    path = task_file_path(project_root, task_id)
    if not path.exists():
        return None
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return _task_from_dict(raw)


def list_tasks(project_root: Path) -> list[TaskFile]:
    """Return all task files sorted by ID."""
    tdir = tasks_dir(project_root)
    if not tdir.exists():
        return []
    tasks: list[TaskFile] = []
    for yml_file in sorted(tdir.glob("*.yml")):
        raw = yaml.safe_load(yml_file.read_text(encoding="utf-8")) or {}
        tasks.append(_task_from_dict(raw))
    return tasks


def approve_task(project_root: Path, task_id: str) -> TaskFile:
    """Set approved=True in the task file and sync to DB. Returns updated TaskFile."""
    task = load_task(project_root, task_id)
    if task is None:
        raise FileNotFoundError(
            f"Task file for '{task_id}' not found. Run 'sw task create' first."
        )
    task.approved = True
    save_task(project_root, task)

    try:
        with db_transaction(project_root) as conn:
            conn.execute(
                "UPDATE tasks SET approved = 1 WHERE task_id = ?", (task_id,)
            )
    except Exception:
        pass

    return task


def create_tasks_from_plan(
    project_root: Path,
    phases: list["PlanPhase"],
    scan_result: "Optional[ScanResult]" = None,
    only_task_id: Optional[str] = None,
) -> tuple[list[TaskFile], list[str]]:
    """Create task YAML files from plan phases. Returns (created, skipped) lists.

    Skips task files that already exist. Populates validation_commands from
    scan_result when available.
    """
    validation_cmds = scan_result.validation_commands if scan_result else []
    created: list[TaskFile] = []
    skipped: list[str] = []

    for phase in phases:
        for plan_task in phase.tasks:
            if only_task_id and plan_task.id != only_task_id:
                continue
            if task_file_path(project_root, plan_task.id).exists():
                skipped.append(plan_task.id)
                continue
            task = TaskFile(
                id=plan_task.id,
                phase_id=phase.id,
                title=plan_task.title,
                validation_commands=list(validation_cmds),
            )
            save_task(project_root, task)
            created.append(task)

    return created, skipped


def _task_from_dict(raw: dict[str, Any]) -> TaskFile:
    return TaskFile(
        id=raw.get("id", ""),
        phase_id=raw.get("phase_id", ""),
        title=raw.get("title", ""),
        goal=raw.get("goal", ""),
        allowed_files=raw.get("allowed_files", []),
        forbidden_files=raw.get("forbidden_files", []),
        validation_commands=raw.get("validation_commands", []),
        suggested_agent=raw.get("suggested_agent", "claude-code"),
        risk_level=raw.get("risk_level", "low"),
        non_goals=raw.get("non_goals", []),
        audit_checklist=raw.get("audit_checklist", []),
        status=raw.get("status", "planned"),
        approved=bool(raw.get("approved", False)),
    )
