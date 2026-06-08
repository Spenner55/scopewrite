"""Tests for prompt_gen module."""

from pathlib import Path

import pytest
import yaml

from scopewrite.db.schema import connect, init_db
from scopewrite.planner import PlanPhase, PlanTask, approve_plan, save_plan
from scopewrite.prompt_gen import (
    build_task_prompt,
    generate_all_prompts,
    list_generated_prompts,
    load_task_prompt,
    prompts_dir,
    save_task_prompt,
)
from scopewrite.state import STATE_DIR


def _setup_project(tmp_path: Path) -> Path:
    state_dir = tmp_path / STATE_DIR
    state_dir.mkdir()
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
    return tmp_path


def _add_approved_blueprint(project_root: Path, filename: str, content: str) -> None:
    bp_dir = project_root / STATE_DIR / "blueprints"
    bp_dir.mkdir(exist_ok=True)
    (bp_dir / filename).write_text(content, encoding="utf-8")
    conn = connect(project_root)
    conn.execute(
        "INSERT OR REPLACE INTO blueprints (name, path, approved, approved_at) VALUES (?, ?, 1, datetime('now'))",
        (filename, str(bp_dir / filename)),
    )
    conn.commit()
    conn.close()


_PHASES = [
    PlanPhase(id="p1", title="Foundation", tasks=[
        PlanTask(id="p1-t1", title="Set up database"),
        PlanTask(id="p1-t2", title="Add auth middleware"),
    ]),
    PlanPhase(id="p2", title="Features", tasks=[
        PlanTask(id="p2-t1", title="Build dashboard API"),
    ]),
]


def test_prompts_dir(tmp_path):
    assert prompts_dir(tmp_path) == tmp_path / STATE_DIR / "prompts"


def test_build_task_prompt_contains_task_info(tmp_path):
    _setup_project(tmp_path)
    phase = _PHASES[0]
    task = phase.tasks[0]
    content = build_task_prompt(tmp_path, phase, task, _PHASES, {})
    assert "Set up database" in content
    assert "p1-t1" in content
    assert "Foundation" in content


def test_build_task_prompt_marks_current_task(tmp_path):
    _setup_project(tmp_path)
    phase = _PHASES[0]
    task = phase.tasks[1]
    content = build_task_prompt(tmp_path, phase, task, _PHASES, {})
    assert "YOU ARE HERE" in content
    assert "p1-t2" in content


def test_build_task_prompt_includes_blueprints(tmp_path):
    _setup_project(tmp_path)
    phase = _PHASES[0]
    task = phase.tasks[0]
    blueprints = {"product.md": "# Product\nGreat app."}
    content = build_task_prompt(tmp_path, phase, task, _PHASES, blueprints)
    assert "# Product" in content
    assert "Great app." in content


def test_build_task_prompt_includes_stack(tmp_path):
    _setup_project(tmp_path)
    phase = _PHASES[0]
    task = phase.tasks[0]
    content = build_task_prompt(tmp_path, phase, task, _PHASES, {})
    assert "react-express-postgres" in content


def test_build_task_prompt_commit_message_hint(tmp_path):
    _setup_project(tmp_path)
    phase = _PHASES[0]
    task = phase.tasks[0]
    content = build_task_prompt(tmp_path, phase, task, _PHASES, {})
    assert "p1-t1: Set up database" in content


def test_save_and_load_task_prompt(tmp_path):
    _setup_project(tmp_path)
    content = "# Test Prompt\n\nDo stuff."
    path = save_task_prompt(tmp_path, "p1", "p1-t1", content)
    assert path.exists()
    loaded = load_task_prompt(tmp_path, "p1", "p1-t1")
    assert loaded == content


def test_load_task_prompt_missing(tmp_path):
    _setup_project(tmp_path)
    assert load_task_prompt(tmp_path, "p1", "p1-t1") is None


def test_save_task_prompt_creates_dirs(tmp_path):
    _setup_project(tmp_path)
    path = save_task_prompt(tmp_path, "p3", "p3-t5", "content")
    assert path.exists()
    assert path.parent.name == "p3"


def test_generate_all_prompts_creates_files(tmp_path):
    _setup_project(tmp_path)
    save_plan(tmp_path, _PHASES)
    approve_plan(tmp_path)
    _add_approved_blueprint(tmp_path, "product.md", "# Product")

    written = generate_all_prompts(tmp_path)
    assert len(written) == 3  # p1-t1, p1-t2, p2-t1
    for p in written:
        assert p.exists()


def test_generate_all_prompts_correct_paths(tmp_path):
    _setup_project(tmp_path)
    save_plan(tmp_path, _PHASES)
    approve_plan(tmp_path)

    written = generate_all_prompts(tmp_path)
    names = {p.name for p in written}
    assert "p1-t1.md" in names
    assert "p1-t2.md" in names
    assert "p2-t1.md" in names


def test_generate_all_prompts_no_plan_raises(tmp_path):
    _setup_project(tmp_path)
    with pytest.raises(RuntimeError, match="No plan found"):
        generate_all_prompts(tmp_path)


def test_list_generated_prompts_empty(tmp_path):
    _setup_project(tmp_path)
    assert list_generated_prompts(tmp_path) == []


def test_list_generated_prompts_returns_entries(tmp_path):
    _setup_project(tmp_path)
    save_task_prompt(tmp_path, "p1", "p1-t1", "content a")
    save_task_prompt(tmp_path, "p1", "p1-t2", "content b")
    save_task_prompt(tmp_path, "p2", "p2-t1", "content c")

    entries = list_generated_prompts(tmp_path)
    assert len(entries) == 3
    phase_ids = [e[0] for e in entries]
    task_ids = [e[1] for e in entries]
    assert "p1" in phase_ids
    assert "p2" in phase_ids
    assert "p1-t1" in task_ids
    assert "p2-t1" in task_ids


def test_list_generated_prompts_sorted(tmp_path):
    _setup_project(tmp_path)
    save_task_prompt(tmp_path, "p2", "p2-t1", "c")
    save_task_prompt(tmp_path, "p1", "p1-t1", "a")
    save_task_prompt(tmp_path, "p1", "p1-t2", "b")

    entries = list_generated_prompts(tmp_path)
    task_ids = [e[1] for e in entries]
    assert task_ids == ["p1-t1", "p1-t2", "p2-t1"]


def test_generate_all_overwrites_existing(tmp_path):
    _setup_project(tmp_path)
    save_plan(tmp_path, _PHASES)
    approve_plan(tmp_path)

    generate_all_prompts(tmp_path)
    written = generate_all_prompts(tmp_path)
    assert len(written) == 3
