"""Tests for first-class task YAML files."""

from pathlib import Path

import pytest
import yaml

from scopewrite.db.schema import connect, init_db
from scopewrite.planner import PlanPhase, PlanTask
from scopewrite.scanner import ScanResult
from scopewrite.state import STATE_DIR
from scopewrite.tasks import (
    TaskFile,
    approve_task,
    create_tasks_from_plan,
    list_tasks,
    load_task,
    save_task,
    task_file_path,
    tasks_dir,
)


def _setup_project(tmp_path: Path) -> Path:
    state_dir = tmp_path / STATE_DIR
    state_dir.mkdir()
    (state_dir / "tasks").mkdir()
    init_db(tmp_path)
    profile = {
        "name": "test-app",
        "stack": "react-express-postgres",
        "status": "active",
        "auth_mode": "none",
        "billing_mode": "none",
        "app_size": "tiny_demo",
        "idea": "",
        "target_user": "",
        "problem": "",
        "core_workflow": "",
        "phases": [],
    }
    (state_dir / "project-profile.yml").write_text(yaml.dump(profile))
    # Insert a plan task into the DB so approve_task can find it
    conn = connect(tmp_path)
    conn.execute("INSERT INTO projects (name, stack) VALUES ('test-app', 'react-express-postgres')")
    conn.execute(
        "INSERT INTO phases (project_id, phase_id, title) VALUES (1, 'p1', 'Foundation')"
    )
    conn.execute(
        "INSERT INTO tasks (phase_id, task_id, title, approved) VALUES ('p1', 'p1-t1', 'Init DB', 0)"
    )
    conn.commit()
    conn.close()
    return tmp_path


_SAMPLE_PHASES = [
    PlanPhase(
        id="p1",
        title="Foundation",
        tasks=[
            PlanTask(id="p1-t1", title="Set up database connection"),
            PlanTask(id="p1-t2", title="Run initial migration"),
        ],
    ),
    PlanPhase(
        id="p2",
        title="Auth Layer",
        tasks=[PlanTask(id="p2-t1", title="Add JWT middleware")],
    ),
]


# --- TaskFile dataclass and serialization ---


def test_taskfile_to_dict_roundtrip():
    task = TaskFile(
        id="p1-t1",
        phase_id="p1",
        title="Init DB",
        goal="Set up Postgres connection",
        allowed_files=["backend/src/**"],
        forbidden_files=["frontend/**"],
        validation_commands=["npm run test"],
        risk_level="medium",
    )
    d = task.to_dict()
    assert d["id"] == "p1-t1"
    assert d["phase_id"] == "p1"
    assert d["goal"] == "Set up Postgres connection"
    assert d["allowed_files"] == ["backend/src/**"]
    assert d["risk_level"] == "medium"
    assert d["approved"] is False


def test_taskfile_defaults():
    task = TaskFile(id="p1-t1", phase_id="p1", title="Init DB")
    assert task.goal == ""
    assert task.allowed_files == []
    assert task.forbidden_files == []
    assert task.validation_commands == []
    assert task.suggested_agent == "claude-code"
    assert task.risk_level == "low"
    assert task.non_goals == []
    assert task.audit_checklist == []
    assert task.status == "planned"
    assert task.approved is False


# --- save / load ---


def test_save_and_load_task(tmp_path):
    _setup_project(tmp_path)
    task = TaskFile(
        id="p1-t1",
        phase_id="p1",
        title="Init DB",
        goal="Configure Postgres",
        validation_commands=["pytest"],
    )
    path = save_task(tmp_path, task)
    assert path.exists()

    loaded = load_task(tmp_path, "p1-t1")
    assert loaded is not None
    assert loaded.id == "p1-t1"
    assert loaded.phase_id == "p1"
    assert loaded.title == "Init DB"
    assert loaded.goal == "Configure Postgres"
    assert loaded.validation_commands == ["pytest"]
    assert loaded.approved is False


def test_load_task_missing_returns_none(tmp_path):
    _setup_project(tmp_path)
    assert load_task(tmp_path, "p99-t99") is None


def test_task_file_path(tmp_path):
    path = task_file_path(tmp_path, "p1-t1")
    assert path == tmp_path / STATE_DIR / "tasks" / "p1-t1.yml"


def test_tasks_dir(tmp_path):
    assert tasks_dir(tmp_path) == tmp_path / STATE_DIR / "tasks"


# --- list_tasks ---


def test_list_tasks_empty(tmp_path):
    _setup_project(tmp_path)
    assert list_tasks(tmp_path) == []


def test_list_tasks_returns_all(tmp_path):
    _setup_project(tmp_path)
    save_task(tmp_path, TaskFile(id="p1-t1", phase_id="p1", title="First"))
    save_task(tmp_path, TaskFile(id="p1-t2", phase_id="p1", title="Second"))
    save_task(tmp_path, TaskFile(id="p2-t1", phase_id="p2", title="Third"))

    tasks = list_tasks(tmp_path)
    assert len(tasks) == 3
    ids = [t.id for t in tasks]
    assert "p1-t1" in ids
    assert "p1-t2" in ids
    assert "p2-t1" in ids


def test_list_tasks_sorted_by_id(tmp_path):
    _setup_project(tmp_path)
    save_task(tmp_path, TaskFile(id="p2-t1", phase_id="p2", title="B"))
    save_task(tmp_path, TaskFile(id="p1-t1", phase_id="p1", title="A"))

    tasks = list_tasks(tmp_path)
    assert tasks[0].id == "p1-t1"
    assert tasks[1].id == "p2-t1"


def test_list_tasks_no_tasks_dir(tmp_path):
    assert list_tasks(tmp_path) == []


# --- approve_task ---


def test_approve_task_sets_approved(tmp_path):
    _setup_project(tmp_path)
    save_task(tmp_path, TaskFile(id="p1-t1", phase_id="p1", title="Init DB"))

    task = approve_task(tmp_path, "p1-t1")
    assert task.approved is True

    reloaded = load_task(tmp_path, "p1-t1")
    assert reloaded is not None
    assert reloaded.approved is True


def test_approve_task_updates_db(tmp_path):
    _setup_project(tmp_path)
    save_task(tmp_path, TaskFile(id="p1-t1", phase_id="p1", title="Init DB"))

    approve_task(tmp_path, "p1-t1")

    conn = connect(tmp_path)
    row = conn.execute("SELECT approved FROM tasks WHERE task_id = 'p1-t1'").fetchone()
    conn.close()
    assert row["approved"] == 1


def test_approve_task_missing_raises(tmp_path):
    _setup_project(tmp_path)
    with pytest.raises(FileNotFoundError, match="p99-t99"):
        approve_task(tmp_path, "p99-t99")


# --- create_tasks_from_plan ---


def test_create_tasks_from_plan_creates_all(tmp_path):
    _setup_project(tmp_path)
    created, skipped = create_tasks_from_plan(tmp_path, _SAMPLE_PHASES)

    assert len(created) == 3
    assert skipped == []
    assert task_file_path(tmp_path, "p1-t1").exists()
    assert task_file_path(tmp_path, "p1-t2").exists()
    assert task_file_path(tmp_path, "p2-t1").exists()


def test_create_tasks_from_plan_phase_id_set(tmp_path):
    _setup_project(tmp_path)
    create_tasks_from_plan(tmp_path, _SAMPLE_PHASES)

    t = load_task(tmp_path, "p1-t1")
    assert t is not None
    assert t.phase_id == "p1"

    t2 = load_task(tmp_path, "p2-t1")
    assert t2 is not None
    assert t2.phase_id == "p2"


def test_create_tasks_from_plan_skips_existing(tmp_path):
    _setup_project(tmp_path)
    save_task(tmp_path, TaskFile(id="p1-t1", phase_id="p1", title="Custom title"))

    created, skipped = create_tasks_from_plan(tmp_path, _SAMPLE_PHASES)
    assert len(created) == 2
    assert skipped == ["p1-t1"]

    # Existing file not overwritten
    t = load_task(tmp_path, "p1-t1")
    assert t is not None
    assert t.title == "Custom title"


def test_create_tasks_from_plan_single_task_id(tmp_path):
    _setup_project(tmp_path)
    created, skipped = create_tasks_from_plan(tmp_path, _SAMPLE_PHASES, only_task_id="p1-t2")

    assert len(created) == 1
    assert created[0].id == "p1-t2"
    assert not task_file_path(tmp_path, "p1-t1").exists()
    assert not task_file_path(tmp_path, "p2-t1").exists()


def test_create_tasks_from_plan_populates_validation_commands(tmp_path):
    _setup_project(tmp_path)
    scan = ScanResult(
        root=tmp_path,
        git_root=tmp_path,
        validation_commands=["uv run pytest", "uv run ruff check ."],
    )
    create_tasks_from_plan(tmp_path, _SAMPLE_PHASES, scan_result=scan)

    t = load_task(tmp_path, "p1-t1")
    assert t is not None
    assert t.validation_commands == ["uv run pytest", "uv run ruff check ."]


def test_create_tasks_from_plan_no_scan_empty_validation(tmp_path):
    _setup_project(tmp_path)
    create_tasks_from_plan(tmp_path, _SAMPLE_PHASES)

    t = load_task(tmp_path, "p1-t1")
    assert t is not None
    assert t.validation_commands == []


def test_create_tasks_from_plan_title_from_plan(tmp_path):
    _setup_project(tmp_path)
    create_tasks_from_plan(tmp_path, _SAMPLE_PHASES)

    t = load_task(tmp_path, "p1-t2")
    assert t is not None
    assert t.title == "Run initial migration"
