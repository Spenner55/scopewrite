"""Tests for sw guide step detection (scopewrite.commands.guide.next_step)."""

from __future__ import annotations

import json

import pytest
import yaml

from scopewrite.blueprint import save_blueprint
from scopewrite.commands.guide import next_step
from scopewrite.config import load_config
from scopewrite.db.schema import connect
from scopewrite.planner import PlanPhase, PlanTask, approve_plan, save_plan
from scopewrite.prompt_gen import save_task_prompt
from scopewrite.state import STATE_DIR, ProjectProfile, init_project_state
from scopewrite.tasks import approve_task, create_tasks_from_plan

_TASK_ID = "p1-t1"
_PHASE_ID = "p1"


@pytest.fixture()
def fake_global_config(tmp_path, monkeypatch):
    fake_dir = tmp_path / "_global" / ".scopewrite"
    fake_file = fake_dir / "config.yml"
    monkeypatch.setattr("scopewrite.config.GLOBAL_CONFIG_DIR", fake_dir)
    monkeypatch.setattr("scopewrite.config.GLOBAL_CONFIG_FILE", fake_file)
    return fake_dir, fake_file


@pytest.fixture()
def project(tmp_path, fake_global_config):
    init_project_state(tmp_path, ProjectProfile(name="demoapp", stack="react-express-postgres"))
    return tmp_path


def _step_key(root):
    cfg = load_config(root)
    step = next_step(root, cfg)
    return None if step is None else step.key


def _write_intake(root):
    intake = {"app": {"name": "demoapp", "idea": "a demo", "stack_preset": "react-express-postgres"}}
    (root / STATE_DIR / "intake.yml").write_text(yaml.dump(intake), encoding="utf-8")


def _approve_blueprint(root, name):
    conn = connect(root)
    conn.execute(
        "INSERT INTO blueprints (name, path, approved, approved_at)"
        " VALUES (?, ?, 1, datetime('now'))",
        (name, str(root / STATE_DIR / "blueprints" / name)),
    )
    conn.commit()
    conn.close()


def _plan_phases():
    return [PlanPhase(id=_PHASE_ID, title="Phase 1", tasks=[PlanTask(id=_TASK_ID, title="Task 1")])]


def _set_task_done(root):
    conn = connect(root)
    conn.execute("UPDATE tasks SET status = 'done' WHERE task_id = ?", (_TASK_ID,))
    conn.commit()
    conn.close()


def _record_validation(root, status):
    conn = connect(root)
    conn.execute(
        "INSERT INTO validations (task_id, command, status, exit_code) VALUES (?, ?, ?, ?)",
        (_TASK_ID, "true", status, 0 if status == "passed" else 1),
    )
    conn.commit()
    conn.close()


def _record_audit(root, verdict, name="2026-01-01T00-00-00"):
    audit_dir = root / STATE_DIR / "audits" / _TASK_ID
    audit_dir.mkdir(parents=True, exist_ok=True)
    payload = {"task_id": _TASK_ID, "verdict": verdict, "created_at": "2026-01-01T00:00:00"}
    (audit_dir / f"{name}.json").write_text(json.dumps(payload), encoding="utf-8")


def _record_commit(root):
    conn = connect(root)
    conn.execute(
        "INSERT INTO commits (task_id, message, sha) VALUES (?, ?, ?)",
        (_TASK_ID, "done", "abc123"),
    )
    conn.commit()
    conn.close()


def test_guide_walks_full_pipeline(project):
    root = project

    # No intake.yml yet — blueprint generation has nothing to read.
    assert _step_key(root) == "intake-missing"

    _write_intake(root)
    assert _step_key(root) == "blueprint-generate"

    save_blueprint(root, "product.md", "# Product")
    assert _step_key(root) == "blueprint-approve"

    _approve_blueprint(root, "product.md")
    assert _step_key(root) == "plan-generate"

    save_plan(root, _plan_phases())
    assert _step_key(root) == "plan-approve"

    # Plan approval syncs task rows into the DB, but YAML files don't exist
    # yet — the guide must still recommend task creation.
    approve_plan(root)
    assert _step_key(root) == "task-create"

    create_tasks_from_plan(root, _plan_phases(), scan_result=None)
    assert _step_key(root) == f"task-approve:{_TASK_ID}"

    approve_task(root, _TASK_ID)
    assert _step_key(root) == f"prompt-generate:{_TASK_ID}"

    save_task_prompt(root, _PHASE_ID, _TASK_ID, "Do the task.")
    assert _step_key(root) == f"run:{_TASK_ID}"

    _set_task_done(root)
    assert _step_key(root) == f"validate:{_TASK_ID}"

    _record_validation(root, "passed")
    assert _step_key(root) == f"audit:{_TASK_ID}"

    _record_audit(root, "pass")
    assert _step_key(root) == f"commit:{_TASK_ID}"

    _record_commit(root)
    assert _step_key(root) is None


def test_failed_validation_recommends_validate_again(project):
    root = project
    _write_intake(root)
    save_blueprint(root, "product.md", "# Product")
    _approve_blueprint(root, "product.md")
    save_plan(root, _plan_phases())
    approve_plan(root)
    create_tasks_from_plan(root, _plan_phases(), scan_result=None)
    approve_task(root, _TASK_ID)
    save_task_prompt(root, _PHASE_ID, _TASK_ID, "Do the task.")
    _set_task_done(root)

    _record_validation(root, "failed")
    assert _step_key(root) == f"validate:{_TASK_ID}"

    _record_validation(root, "passed")
    assert _step_key(root) == f"audit:{_TASK_ID}"


def test_failed_audit_recommends_audit_again(project):
    root = project
    _write_intake(root)
    save_blueprint(root, "product.md", "# Product")
    _approve_blueprint(root, "product.md")
    save_plan(root, _plan_phases())
    approve_plan(root)
    create_tasks_from_plan(root, _plan_phases(), scan_result=None)
    approve_task(root, _TASK_ID)
    save_task_prompt(root, _PHASE_ID, _TASK_ID, "Do the task.")
    _set_task_done(root)
    _record_validation(root, "passed")

    _record_audit(root, "fail", name="2026-01-01T00-00-00")
    assert _step_key(root) == f"audit:{_TASK_ID}"

    _record_audit(root, "pass", name="2026-01-02T00-00-00")
    assert _step_key(root) == f"commit:{_TASK_ID}"


def test_guide_command_is_registered():
    from scopewrite.cli import app

    registered = {cmd.name for cmd in app.registered_commands}
    assert "guide" in registered


def _next(root):
    return next_step(root, load_config(root))


def test_gate_flags_mark_only_approval_steps(project):
    """Semi-autonomous mode pauses exactly at the human-review approval steps."""
    root = project
    _write_intake(root)
    assert _next(root).gate is False  # blueprint-generate

    save_blueprint(root, "product.md", "# Product")
    assert _next(root).gate is True  # blueprint-approve

    _approve_blueprint(root, "product.md")
    assert _next(root).gate is False  # plan-generate

    save_plan(root, _plan_phases())
    assert _next(root).gate is True  # plan-approve

    approve_plan(root)
    assert _next(root).gate is False  # task-create

    create_tasks_from_plan(root, _plan_phases(), scan_result=None)
    step = _next(root)
    assert step.gate is True  # task-approve
    assert step.task_id == _TASK_ID

    approve_task(root, _TASK_ID)
    for expected_stage in ("prompt", "run"):
        step = _next(root)
        assert step.stage == expected_stage
        assert step.gate is False
        assert step.task_id == _TASK_ID
        if expected_stage == "prompt":
            save_task_prompt(root, _PHASE_ID, _TASK_ID, "Do the task.")

    _set_task_done(root)
    _record_validation(root, "passed")
    _record_audit(root, "pass")
    step = _next(root)
    assert step.stage == "commit"
    # Run and commit rely on their internal safety confirmations, not the gate.
    assert step.gate is False
    assert step.task_id == _TASK_ID


def test_prompt_step_passes_scoped_plan(project):
    """Tasks from a scoped plan get their --plan threaded into prompt generation."""
    from scopewrite.planner import approve_scoped_plan, save_scoped_plan

    root = project
    _write_intake(root)
    save_blueprint(root, "product.md", "# Product")
    _approve_blueprint(root, "product.md")
    save_plan(root, _plan_phases())
    approve_plan(root)
    create_tasks_from_plan(root, _plan_phases(), scan_result=None)
    approve_task(root, _TASK_ID)
    save_task_prompt(root, _PHASE_ID, _TASK_ID, "Do the task.")
    _set_task_done(root)
    _record_validation(root, "passed")
    _record_audit(root, "pass")
    _record_commit(root)

    scoped_phases = [
        PlanPhase(
            id="extra-p1",
            title="Extra",
            tasks=[PlanTask(id="extra-p1-t1", title="Extra task")],
        )
    ]
    plan_path = save_scoped_plan(root, scoped_phases, source_blueprint="extra.md")
    approve_scoped_plan(root, plan_path)
    create_tasks_from_plan(root, scoped_phases, scan_result=None)
    approve_task(root, "extra-p1-t1")

    step = _next(root)
    assert step.key == "prompt-generate:extra-p1-t1"
    assert "--plan .scopewrite/plans/extra.yml" in step.command
